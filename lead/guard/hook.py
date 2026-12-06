#!/usr/bin/env python3
"""hook.py — the guard client for agy and Kimi (`hook.py [agy|kimi]`): forward the hook payload to the
broker, answer what it says in the runtime's own shape.

Kimi (PreToolUse, checked 2026-12-01 in print mode): no output allows; a JSON
`hookSpecificOutput.permissionDecision = "deny"` stops the call before it runs. A Kimi lead runs
unattended (`--auto`), so a guard `ask` is a deny with the reason: nobody is there to answer.

Thin on purpose. Normalisation and every decision live in the broker. This process has mode
logic only for failure: an unreachable broker, an error or malformed reply, or no reply within
the deadline is "allow plus a marker line" in shadow and "deny" in acting. It is inert (no
opinion) only when BW_GUARD_MODE is unset; BW_GUARD_MODE set with the socket or token missing
is a failure. Python 3.9+ standard library only. bw copies this file to a dir no lead can write.
"""
CLIENT_DEADLINE = 20  # s: the whole client, well inside the runtimes' 60 s hook timeout (a timeout is an allow)

if __name__ == "__main__":
    # First, before the other imports: SIGALRM ends this process at CLIENT_DEADLINE, and hook.sh then
    # answers a deny. A process may always signal itself, also under a guarded lead's strict signal rule,
    # where a watchdog process could not signal this one (measured 2026-12-05). The default action and an
    # unblocked signal are set here, because a disposition or mask inherited from the runtime would
    # otherwise outlast the deadline. Only the interpreter's own start runs before this line.
    import signal
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGALRM])
    signal.alarm(CLIENT_DEADLINE)

import json
import os
import socket
import stat
import sys
import time

# agy 1.5.15 (measured 2026-12-05): {"decision": "allow"} and no output both let the call run;
# {"decision": "deny", "reason": …} stops it, and so does "{}". A guarded agy answer is never empty, so
# hook.sh can read empty output as a failure. INERT_ANSWER is the answer with no BW_GUARD_MODE.
INERT_ANSWER = ""
AGY_ALLOW = '{"decision": "allow"}'
DEADLINE = 2.0
MAX_REQUEST = 1024 * 1024  # a request line over this is replaced by a stub
RUNTIME = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("agy", "kimi") else "agy"
DECISIONS = ("allow", "ask", "block")  # the broker's answers; answer() puts each in the runtime's shape


def drain():
    """Read all of stdin so the writer never sees a closed pipe, whatever happens next."""
    chunks = []
    try:
        while True:
            c = os.read(0, 1 << 20)
            if not c:
                break
            chunks.append(c)
    except OSError:
        pass
    return b"".join(chunks)


def write_marker(path, mode, why):
    if not path:
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError:  # includes a FIFO with no reader (ENXIO): never wait on a planted node
        return
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        line = json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "runtime": RUNTIME,
                           "mode": mode, "why": why}) + "\n"
        os.write(fd, line.encode())
    except OSError:
        pass
    finally:
        os.close(fd)


def tool_name(payload):
    if isinstance(payload, dict):
        tc = payload.get("toolCall")  # agy: {toolCall: {name, args}}
        t = (tc.get("name") if isinstance(tc, dict) else None) or payload.get("toolName") or payload.get("tool_name")
        if isinstance(t, str):
            return t
    return "unknown"


def ask_broker(sock_path, token, payload, cwd):
    """Returns (decision, reason); raises on any failure."""
    req = {"v": 1, "token": token, "runtime": RUNTIME, "cwd": cwd, "payload": payload}
    data = json.dumps(req).encode() + b"\n"
    if len(data) > MAX_REQUEST:
        req["payload"] = {"oversized": True, "tool": tool_name(payload)}
        data = json.dumps(req).encode() + b"\n"
    end = time.monotonic() + DEADLINE
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(DEADLINE)
        s.connect(sock_path)
        s.settimeout(max(0.05, end - time.monotonic()))
        s.sendall(data)
        buf = b""
        while b"\n" not in buf:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("no reply within %.1fs" % DEADLINE)
            s.settimeout(left)
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    if not buf.strip():
        raise ValueError("empty reply")
    try:
        rep = json.loads(buf.split(b"\n", 1)[0])
    except ValueError:
        raise ValueError("malformed reply")
    if not isinstance(rep, dict) or rep.get("v") != 1:
        raise ValueError("malformed reply")
    if "error" in rep:
        raise ValueError("broker error: %s" % str(rep["error"])[:100])
    decision = rep.get("decision")
    if decision not in DECISIONS:
        raise ValueError("unknown decision")
    reason = rep.get("reason")
    return decision, reason if isinstance(reason, str) else ""


def answer(decision, reason):
    if RUNTIME == "kimi":
        if decision == "allow":
            return ""
        why = reason if decision == "block" else "bw guard would ask, and this lead runs unattended: " + reason
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": why}})
    if decision == "allow":  # explicit, so that empty output can only mean the client failed (hook.sh)
        return AGY_ALLOW
    why = reason if decision == "block" else "bw guard would ask, and this lead runs unattended: " + reason
    return json.dumps({"decision": "deny", "reason": why})


def run():
    raw = drain()
    mode = os.environ.get("BW_GUARD_MODE")
    if not mode:
        return INERT_ANSWER
    markers = os.environ.get("BW_GUARD_MARKERS")
    try:
        sock_path, token = os.environ.get("BW_GUARD_SOCKET"), os.environ.get("BW_GUARD_TOKEN")
        if not sock_path:
            raise ValueError("BW_GUARD_SOCKET is not set")
        if not token:
            raise ValueError("BW_GUARD_TOKEN is not set")
        if mode not in ("shadow", "acting"):
            raise ValueError("BW_GUARD_MODE is neither shadow nor acting")
        try:
            payload = json.loads(raw)
        except ValueError:
            raise ValueError("unparsable hook input")
        if len(raw) > MAX_REQUEST:  # not parsed into the request: the stub carries only the tool
            payload = {"oversized": True, "tool": tool_name(payload)}
        cwd = payload.get("cwd") if isinstance(payload, dict) else None
        decision, reason = ask_broker(sock_path, token, payload, cwd if isinstance(cwd, str) and cwd else os.getcwd())
        return answer(decision, reason)
    except Exception as exc:
        why = "%s: %s" % (type(exc).__name__, exc) if not isinstance(exc, ValueError) else str(exc)
        if mode == "shadow":
            write_marker(markers, mode, why)
            return answer("allow", "guard unavailable: " + why)
        return answer("block", "guard unavailable: " + why)


def main():
    try:
        out = run()
    except BaseException as exc:  # last resort: a hook that dies silently has no opinion, so fail closed
        shadow = os.environ.get("BW_GUARD_MODE") == "shadow"
        out = answer("allow" if shadow else "block", "guard unavailable: %s" % type(exc).__name__)
    if out:  # agy and Kimi read no output as "no opinion"
        sys.stdout.write(out + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

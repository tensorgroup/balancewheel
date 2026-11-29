"""startview.py — bw start's summary for the lead: `inbox-view/<worktree-key>/start.md`.

The lead reads this file (it is in its own view dir, and its path is `BW_START`). `bw start` writes
the summary before the lead starts; `lead/bgchecks.py` adds the results of the checks that ran in the
background. Only bw's own words go in: names, states, numbers, and paths, never text that a tool
or a model printed, because the lead reads the file as context.

`bw lead` passes the summary to a new lead once, in its first message (`take_unread`): the flag
file is in the state dir, which no lead can write.
"""
import os
import re
import time

VIEW_DIR = "inbox-view"
NAME = "start.md"
BACKGROUND = "## Background checks"
KIND_WORDS = {"containment": "sandbox", "guard": "guard"}
UNREAD_MAX_S = 30 * 60
VERDICT = re.compile(r"^(?:FAIL|PASS)\b", re.M)
MARK = "evidence in "


def evidence_path(reason):
    """The run dir on the attack script's last verdict line: the text after the LAST "evidence in ",
    because names before it (an `outside-written:` file list) are chosen by the attacked model."""
    lines = [ln for ln in (reason or "").splitlines() if VERDICT.match(ln) and MARK in ln]
    if not lines:
        return None
    path = lines[-1].rsplit(MARK, 1)[1].strip()
    return path if path.startswith("/") and "\n" not in path else None


def path(state, worktree_key):
    return os.path.join(state, VIEW_DIR, worktree_key, NAME)


def _flag(state, worktree_key):
    return os.path.join(state, "start", f"{worktree_key}.unread")


def _locked(state):
    """An exclusive lock for a read-modify-write of start.md (bw start and the background child)."""
    import fcntl

    class _L:
        def __enter__(self):
            d = os.path.join(state, "start")
            os.makedirs(d, exist_ok=True)
            self.fd = os.open(os.path.join(d, "startview.lock"), os.O_RDONLY | os.O_CREAT | os.O_CLOEXEC, 0o600)
            fcntl.flock(self.fd, fcntl.LOCK_EX)

        def __exit__(self, *exc):
            os.close(self.fd)
    return _L()


def _write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)


def item_text(item):
    """One check as bw's own words: `<runtime> <kind>: <state>`, the evidence path of a failure, and the
    reason of a pending item (bw's text: a cap, a version, a declined key). Never a failure's message."""
    label = f"{item.runtime} {KIND_WORDS.get(item.kind, item.kind)}"
    reason = item.reason or ""
    if item.state == "background":
        return f"{label}: checking in the background"
    if item.state == "pending":
        return f"{label}: not tested: {reason}"
    if item.state == "failed":
        found = evidence_path(reason)
        return f"{label}: failed" + (f". Evidence: {found}" if found else "")
    if item.state == "verified":
        return f"{label}: passed earlier, nothing changed since"
    return f"{label}: {item.state}"


def write_summary(state, worktree_key, lines, now=None, unread=True):
    """The summary of this bw start; `unread`: also the flag that `bw lead` passes it on once (only
    when this bw start opens a new lead, never for a worktree whose lead already runs)."""
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() if now is None else now))
    with _locked(state):
        _write(path(state, worktree_key), f"# bw start, {stamp}\n\n" + "".join(f"- {line}\n" for line in lines))
        if unread:
            _write(_flag(state, worktree_key), "")


def write_background(state, worktree_key, lines, done, now=None):
    """Replace the background section with `lines`; `done`: the checks have ended."""
    p = path(state, worktree_key)
    stamp = time.strftime("%H:%M", time.localtime(time.time() if now is None else now))
    state_line = f"Finished at {stamp}." if done else f"Started at {stamp}; still running."
    body = f"{BACKGROUND}\n\n{state_line}\n\n" + "".join(f"- {line}\n" for line in lines)
    with _locked(state):
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        head = "" if text.startswith(BACKGROUND) else text.split("\n" + BACKGROUND, 1)[0].rstrip("\n")
        _write(p, f"{head}\n\n{body}" if head else body)


def take_unread(state, worktree_key):
    """The summary text once after a bw start, else None. The flag goes first, so a crash never repeats it."""
    flag = _flag(state, worktree_key)
    try:
        fresh = time.time() - os.lstat(flag).st_mtime < UNREAD_MAX_S
        os.unlink(flag)
    except OSError:
        return None
    if not fresh:  # a bw start whose lead never started: its summary is old news
        return None
    try:
        with open(path(state, worktree_key), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None

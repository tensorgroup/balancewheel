"""install.py — the one guard file bw writes outside its own state dir: agy's user-level hooks file.

`bw guard install agy` adds a single entry, "bw-guard", and keeps every other key as it was.
The command is inert unless bw set BW_GUARD_MODE (a hand-run agy answers "no opinion" without
starting Python or touching bw's checkout); a guarded session runs its own copy of hook.py
from BW_GUARD_DIR. pi needs no install: bw passes its client with `-e` per session.
"""
import json
import os


ENTRY = "bw-guard"
EVENT = "PreToolUse"
MATCHER = "*"
TIMEOUT = 60  # agy honours it (measured 2026-12-05); hook.py answers within its own 2 s deadline


def hooks_path():
    return os.environ.get("BW_AGY_HOOKS") or os.path.expanduser("~/.gemini/config/hooks.json")


def pi_agent_dir():
    return os.environ.get("BW_PI_AGENT_DIR") or os.path.expanduser("~/.pi/agent")


def _command():
    return _runtime_command("agy")


def _runtime_command(runtime):
    """Inert (no Python) unless bw set BW_GUARD_MODE; then hook.sh, which fails closed when hook.py does."""
    return ("/bin/sh -c '[ -n \"$BW_GUARD_MODE\" ] || { cat >/dev/null; exit 0; }; "
            f"exec /bin/sh \"$BW_GUARD_DIR/hook.sh\" {runtime}'")


def _entry():
    return {EVENT: [{"matcher": MATCHER, "hooks": [{"type": "command", "command": _command(), "timeout": TIMEOUT}]}]}


def _load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"{path} is not valid JSON ({e}); fix or move it, bw wrote nothing") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object; bw wrote nothing")
    return data


def _write(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def install_agy(path, state_dir):
    data = _load(path)
    data[ENTRY] = _entry()
    _write(path, data)
    return (f"bw: installed the agy guard hook in {path} (listed in setup/paths.txt). It does nothing for a hand-run agy. "
            "Every agy-based seat must be re-verified: run `bw guard verify` again.")


def uninstall_agy(path):
    if not os.path.exists(path):
        return
    data = _load(path)
    if ENTRY in data:
        del data[ENTRY]
        _write(path, data)


def agy_installed(path):
    try:
        entry = _load(path).get(ENTRY)
    except ValueError:
        return False
    return entry == _entry()


def other_pretooluse_entries(path):
    try:
        data = _load(path)
    except ValueError:
        return []
    return sorted(k for k, v in data.items() if k != ENTRY and isinstance(v, dict) and v.get(EVENT))


# ---- Kimi: one marked [[hooks]] block in Kimi's config.toml (Kimi runs a hook command through a shell,
# checked 2026-12-01). The block is inert unless bw set BW_GUARD_MODE: a hand-run Kimi starts no Python.
KIMI_BEGIN = "# >>> bw-guard (written by `bw guard install kimi`; `bw guard uninstall kimi` removes it)"
KIMI_END = "# <<< bw-guard"
KIMI_TIMEOUT = 60


def kimi_config_path():
    return os.path.join(os.environ.get("KIMI_CODE_HOME") or os.path.expanduser("~/.kimi-code"), "config.toml")


def _kimi_block():
    cmd = _runtime_command("kimi")
    return "\n".join([KIMI_BEGIN, "[[hooks]]", 'event = "PreToolUse"', f"command = {json.dumps(cmd)}",
                      f"timeout = {KIMI_TIMEOUT}", KIMI_END]) + "\n"


def _kimi_read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _kimi_without(text):
    """The text with bw's block removed (every copy)."""
    out, skip = [], False
    for line in text.splitlines(keepends=True):
        if line.rstrip("\n") == KIMI_BEGIN:
            skip = True
            continue
        if skip and line.rstrip("\n") == KIMI_END:
            skip = False
            continue
        if not skip:
            out.append(line)
    if skip:
        raise ValueError("bw's guard block in Kimi's config.toml has no end marker; fix it by hand, bw wrote nothing")
    return "".join(out)


def _kimi_write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600)
    os.replace(tmp, path)


def install_kimi(path=None):
    path = path or kimi_config_path()
    rest = _kimi_without(_kimi_read(path))
    _kimi_write(path, rest + ("" if rest.endswith("\n") or not rest else "\n") + "\n" + _kimi_block())
    return (f"bw: installed the Kimi guard hook in {path}. It does nothing for a hand-run Kimi. "
            "Run `bw guard verify kimi` before a guarded Kimi lead can act.")


def uninstall_kimi(path=None):
    path = path or kimi_config_path()
    text = _kimi_read(path)
    if KIMI_BEGIN in text:
        _kimi_write(path, _kimi_without(text).rstrip("\n") + "\n")


def kimi_installed(path=None):
    text = _kimi_read(path or kimi_config_path())
    try:
        return _kimi_block() in text and _kimi_without(text).count(KIMI_BEGIN) == 0
    except ValueError:
        return False

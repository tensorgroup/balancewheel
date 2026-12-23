"""install.py — the guard's hook entry for agy. lead/agyhome.py writes it into a contained agy
lead's private gemini dir at each start. `bw guard install agy` writes nothing now; `bw guard uninstall agy` removes an old entry from ~/.gemini/config/hooks.json.

The command is inert unless bw set BW_GUARD_MODE (a hand-run runtime gets no answer without starting
Python or touching bw's checkout). A guarded session runs hook.sh and hook.py from BW_GUARD_DIR, bw's copy
that no lead can write. pi needs no install: bw passes its client with `-e` per session.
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
    if os.path.islink(path):
        raise ValueError(f"{path} is a symlink; bw does not write through one")
    _write_text(path, json.dumps(data, indent=2) + "\n")  # the same exclusive, no-follow temp file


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


STAGING = ".bw-staging"


def _write_text(path, text):
    """Stage in `<dir>/.bw-staging` (a new file only bw made: O_EXCL, O_NOFOLLOW, a random name), then
    rename it into place by dir fds. A link planted at the temp name is refused, never followed."""
    import secrets
    import stat
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    mode = os.lstat(path).st_mode & 0o777 if os.path.lexists(path) else 0o600
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.mkdir(STAGING, 0o700, dir_fd=dfd)
        except FileExistsError:
            pass
        st = os.lstat(STAGING, dir_fd=dfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise ValueError(f"{os.path.join(d, STAGING)} is not bw's own dir; bw wrote nothing")
        sfd = os.open(STAGING, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
        try:
            tmp = f"{os.path.basename(path)}.{secrets.token_hex(8)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=sfd)
            try:
                with os.fdopen(fd, "w", newline="") as f:
                    f.write(text)
                    os.fchmod(f.fileno(), mode)
                if os.path.islink(path):
                    raise ValueError(f"{path} became a symlink; bw wrote nothing")
                os.replace(tmp, os.path.basename(path), src_dir_fd=sfd, dst_dir_fd=dfd)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=sfd)
                except OSError:
                    pass
                raise
        finally:
            os.close(sfd)
    finally:
        os.close(dfd)

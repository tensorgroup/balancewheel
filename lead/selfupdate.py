"""selfupdate.py — bw updates its own checkout at `bw start`, with no wait for the network.

`bw start` fast-forwards the checkout to what the last fetch brought (`git merge --ff-only @{u}`, local
and quick), then starts `git fetch --no-write-fetch-head` in a detached child for the next start. So a
pushed version runs from the first `bw start` after a successful fetch completes; a `git pull` in the
clone applies it at once. A failed background fetch is recorded in `bw-fetch.err` next to the lock and
reported on the next `bw start`. It moves only to commits already pushed to the branch's upstream, and
never touches a checkout with local changes (tracked files; untracked ones do not count), a detached
HEAD, or one with no upstream: it says why and goes on. When HEAD moved cleanly, `bw start` starts again
once on the new code (RESTARTED_ENV). `updates.self_update: false` or `--no-self-update` turns it off.
"""
import fcntl
import os
import subprocess
import sys
from collections import namedtuple

from . import proc

PULL_TIMEOUT_S = 60
GIT_TIMEOUT_S = 10
RESTARTED_ENV = "BW_SELF_UPDATED"  # "<before> <after>" in the restarted bw start; never passed on to a lead
FETCH_LOCK = "bw-fetch.lock"
FETCH_ERR = "bw-fetch.err"

# state: updated, current, skipped, failed, incomplete
Result = namedtuple("Result", "state before after detail fetch_error spawn_error", defaults=("", ""))


def merge_argv(root):
    return ["git", "-C", root, "merge", "--ff-only", "--quiet", "@{u}"]


def fetch_argv(root):
    return ["git", "-C", root, "fetch", "--quiet", "--no-write-fetch-head"]


def _common_dir(root, run=proc.run, environ=None):
    """The clone's git common directory (`.git` is a file in a linked worktree)."""
    r = run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"], GIT_TIMEOUT_S,
            env=git_env(environ))
    if r.rc != 0 or r.timed_out or not r.out.strip():
        return None
    return r.out.strip()


def _lock_path(root, run=proc.run, environ=None):
    """`bw-fetch.lock` in the clone's git directory (`.git` is a file in a linked worktree)."""
    common = _common_dir(root, run, environ)
    return os.path.join(common, FETCH_LOCK) if common else None


def _err_path(common):
    return os.path.join(common, FETCH_ERR) if common else None


def _read_fetch_error(common) -> str:
    path = _err_path(common)
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return ""


def _write_fetch_error(common, text):
    path = _err_path(common)
    if not path:
        return
    if not text:
        try:
            os.unlink(path)
        except OSError:
            pass
        return
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text.strip() + "\n")
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def fetch(root, run=proc.run, environ=None):
    """The fetch for the next start, with its timeout; skipped while another one holds the lock.
    Records a failure in `bw-fetch.err` next to the lock and clears it when a fetch passes."""
    common = _common_dir(root, run, environ)
    path = os.path.join(common, FETCH_LOCK) if common else None
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600) if path else None
    except OSError:
        fd = None
    if fd is None:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        r = run(fetch_argv(root), PULL_TIMEOUT_S, env=git_env(environ))
        if r.timed_out:
            _write_fetch_error(common, f"git fetch gave no result after {PULL_TIMEOUT_S} s")
        elif r.rc != 0:
            _write_fetch_error(common, _reason(r, cmd="git fetch"))
        else:
            _write_fetch_error(common, "")
        return r
    finally:
        os.close(fd)


def spawn_fetch(root, environ=None):
    """Start `fetch` in a detached child that outlives bw start; it writes only inside `root`'s git dir."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from lead import selfupdate; "
            "selfupdate.fetch(sys.argv[2])")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return subprocess.Popen([sys.executable, "-I", "-c", code, here, root], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env=git_env(environ), cwd="/")


def git_env(environ=None):
    """The user's environment without GIT_* (a GIT_DIR or GIT_WORK_TREE from a hook would point git at
    another repository), and with no prompt for a password: git fails at once instead."""
    env = {k: v for k, v in (os.environ if environ is None else environ).items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _reason(r, cmd="git merge"):
    """git's own error line: the `fatal:` or `error:` line, not a hint before it."""
    lines = [ln.strip() for ln in ((r.err or "") + "\n" + (r.out or "")).splitlines() if ln.strip()]
    for ln in lines:
        if ln.startswith(("fatal:", "error:")):
            text = ln
            break
    else:
        text = lines[0] if lines else f"{cmd} exit {r.rc}"
    if "index.lock" in text:
        text += " (when no git runs there, delete that file and run bw start again)"
    return text


def update(root, run=proc.run, environ=None, spawn=spawn_fetch) -> Result:
    """Fast-forward to the last fetch, then `spawn` the next fetch (not for a skipped or incomplete checkout)."""
    env = git_env(environ)

    def git(*args, timeout=GIT_TIMEOUT_S):
        return run(["git", "-C", root, *args], timeout, env=env)

    head = git("rev-parse", "--short", "HEAD")
    if head.rc != 0 or head.timed_out:
        return Result("skipped", None, None, f"{root} is not a git checkout")
    before = head.out.strip()
    if git("symbolic-ref", "-q", "HEAD").rc != 0:
        return Result("skipped", before, before, f"{root} is not on a branch (detached HEAD)")
    if git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").rc != 0:
        return Result("skipped", before, before, "its branch has no upstream to pull from")
    dirty = git("status", "--porcelain", "--untracked-files=no")
    if dirty.rc != 0 or dirty.out.strip():
        return Result("skipped", before, before, f"{root} has local changes")
    common_r = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    common = common_r.out.strip() if common_r.rc == 0 and not common_r.timed_out else None
    fetch_err = _read_fetch_error(common)

    def start_fetch() -> str:
        try:
            spawn(root, environ)
            return ""
        except Exception as e:  # the next start tries again; this one goes on
            return str(e) or type(e).__name__

    r = run(merge_argv(root), GIT_TIMEOUT_S, env=env)
    if r.timed_out or r.rc != 0:
        reason = f"git merge gave no result after {GIT_TIMEOUT_S} s" if r.timed_out else _reason(r)
        after_r = git("rev-parse", "--short", "HEAD")
        clean_r = git("status", "--porcelain", "--untracked-files=no")
        clean = clean_r.rc == 0 and not clean_r.timed_out and not clean_r.out.strip()
        git_dir_r = git("rev-parse", "--path-format=absolute", "--git-dir")
        locked = (git_dir_r.rc == 0 and not git_dir_r.timed_out and bool(git_dir_r.out.strip())
                  and os.path.exists(os.path.join(git_dir_r.out.strip(), "index.lock")))
        if after_r.rc != 0 or after_r.timed_out or not clean:
            after = after_r.out.strip() if after_r.rc == 0 and not after_r.timed_out else before
            return Result("incomplete", before, after,
                          f"{reason}; {root} may be partly updated — check git status there before running bw start again",
                          fetch_err, "")
        after = after_r.out.strip()
        if after != before and locked:
            return Result("incomplete", before, after,
                          f"{reason}; {root} moved to {after} with index.lock present — check git status there before running bw start again",
                          fetch_err, "")
        spawn_err = start_fetch()
        if after != before:
            return Result("updated", before, after, reason, fetch_err, spawn_err)
        return Result("failed", before, before, reason, fetch_err, spawn_err)

    after_r = git("rev-parse", "--short", "HEAD")
    if after_r.rc != 0 or after_r.timed_out:
        return Result("incomplete", before, before,
                      f"could not read HEAD after git merge; check git status in {root} before running bw start again",
                      fetch_err, "")
    after = after_r.out.strip()
    spawn_err = start_fetch()
    return Result("updated" if after != before else "current", before, after, "", fetch_err, spawn_err)

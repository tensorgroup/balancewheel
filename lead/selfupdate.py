"""selfupdate.py — bw updates its own checkout at `bw start`, with no wait for the network.

`bw start` fast-forwards the checkout to what the last fetch brought (`git merge --ff-only @{u}`, local
and quick), then starts `git fetch` in a detached child for the next start. So a pushed version runs
from the second `bw start` after the push; a `git pull` in the clone applies it at once. It moves only to
commits already pushed to the branch's upstream, and never touches a checkout with local changes
(tracked files; untracked ones do not count), a detached HEAD, or one with no upstream: it says why and
goes on. When HEAD moved, `bw start` starts again once on the new code (RESTARTED_ENV).
`updates.self_update: false` or `--no-self-update` turns it off.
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

Result = namedtuple("Result", "state before after detail")  # state: updated, current, skipped, failed


def merge_argv(root):
    return ["git", "-C", root, "merge", "--ff-only", "--quiet", "@{u}"]


def fetch_argv(root):
    return ["git", "-C", root, "fetch", "--quiet"]


def _lock_path(root, run=proc.run, environ=None):
    """`bw-fetch.lock` in the clone's git directory (`.git` is a file in a linked worktree)."""
    r = run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"], GIT_TIMEOUT_S,
            env=git_env(environ))
    if r.rc != 0 or r.timed_out or not r.out.strip():
        return None
    return os.path.join(r.out.strip(), "bw-fetch.lock")


def fetch(root, run=proc.run, environ=None):
    """The fetch for the next start, with its timeout; skipped while another one holds the lock."""
    path = _lock_path(root, run, environ)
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
        return run(fetch_argv(root), PULL_TIMEOUT_S, env=git_env(environ))
    finally:
        os.close(fd)


def spawn_fetch(root, environ=None):
    """Start `fetch` in a detached child that outlives bw start; it writes only inside `root/.git`."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from lead import selfupdate; "
            "selfupdate.fetch(sys.argv[2])")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    subprocess.Popen([sys.executable, "-I", "-c", code, here, root], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                     env=git_env(environ), cwd="/")


def git_env(environ=None):
    """The user's environment without GIT_* (a GIT_DIR or GIT_WORK_TREE from a hook would point git at
    another repository), and with no prompt for a password: git fails at once instead."""
    env = {k: v for k, v in (os.environ if environ is None else environ).items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _reason(r):
    """git's own error line: the `fatal:` or `error:` line, not a hint before it."""
    lines = [ln.strip() for ln in ((r.err or "") + "\n" + (r.out or "")).splitlines() if ln.strip()]
    for ln in lines:
        if ln.startswith(("fatal:", "error:")):
            text = ln
            break
    else:
        text = lines[0] if lines else f"git merge exit {r.rc}"
    if "index.lock" in text:
        text += " (when no git runs there, delete that file and run bw start again)"
    return text


def update(root, run=proc.run, environ=None, spawn=spawn_fetch) -> Result:
    """Fast-forward to the last fetch, then `spawn` the next fetch (not for a skipped checkout)."""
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
    r = run(merge_argv(root), GIT_TIMEOUT_S, env=env)
    try:
        spawn(root, environ)
    except Exception:  # the next start tries again; this one goes on
        pass
    if r.timed_out:
        return Result("failed", before, before, f"git merge gave no result after {GIT_TIMEOUT_S} s")
    if r.rc != 0:
        return Result("failed", before, before, _reason(r))
    after = git("rev-parse", "--short", "HEAD")
    after = after.out.strip() if after.rc == 0 else before
    return Result("updated" if after != before else "current", before, after, "")

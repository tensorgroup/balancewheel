"""selfupdate.py — bw updates its own checkout at `bw start`, with no wait for the network.

`bw start` fast-forwards the checkout to what the last fetch brought (`git merge --ff-only @{u}`, local
and quick), then starts `git fetch --no-write-fetch-head --atomic` in a detached child for the next
start. So a pushed version runs from the first `bw start` after a successful fetch completes; a `git
pull` in the clone applies it at once. A failed background fetch is recorded in `bw-fetch.err` in the
checkout's git directory and reported on the next `bw start`. An interrupted merge is recorded in
`bw-merge.incomplete` until the checkout is clean again. It moves only to commits already pushed to the
branch's upstream, and never touches a checkout with local changes (tracked files; untracked ones do not
count), a detached HEAD, or one with no upstream: it says why and goes on. When HEAD moved cleanly,
`bw start` starts again once on the new code (RESTARTED_ENV). `updates.self_update: false` or
`--no-self-update` turns it off.
"""
import errno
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
MERGE_LOCK = "bw-merge.lock"
MERGE_INCOMPLETE = "bw-merge.incomplete"

# state: updated, current, skipped, failed, incomplete
Result = namedtuple("Result", "state before after detail fetch_error spawn_error", defaults=("", ""))


def merge_argv(root):
    return ["git", "-C", root, "merge", "--ff-only", "--quiet", "@{u}"]


def fetch_argv(root):
    return ["git", "-C", root, "fetch", "--quiet", "--no-write-fetch-head", "--atomic"]


def _git_dirs(root, run=proc.run, environ=None):
    """`(git_dir, common_dir)` for `root` (different in a linked worktree), or `(None, None)`."""
    r = run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
            GIT_TIMEOUT_S, env=git_env(environ))
    if r.rc != 0 or r.timed_out:
        return None, None
    lines = [ln.strip() for ln in r.out.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None, None
    return lines[0], lines[1]


def _lock_path(root, run=proc.run, environ=None):
    """`bw-fetch.lock` in the clone's git common directory (`.git` is a file in a linked worktree)."""
    _, common = _git_dirs(root, run, environ)
    return os.path.join(common, FETCH_LOCK) if common else None


def _read_note(directory, name) -> str:
    if not directory:
        return ""
    try:
        with open(os.path.join(directory, name), "r", encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return ""


def _write_note(directory, name, text) -> bool:
    if not directory:
        return False
    path = os.path.join(directory, name)
    if not text:
        try:
            os.unlink(path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text.strip() + "\n")
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def fetch(root, run=proc.run, environ=None):
    """The fetch for the next start, with its timeout; skipped while another one holds the lock.
    Records a failure in `bw-fetch.err` in this checkout's git dir and clears it when a fetch passes."""
    git_dir, common = _git_dirs(root, run, environ)
    if not git_dir or not common:
        return None
    lock_path = os.path.join(common, FETCH_LOCK)
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        _write_note(git_dir, FETCH_ERR, f"could not open fetch lock: {e}")
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                _write_note(git_dir, FETCH_ERR, f"could not lock fetch: {e}")
            return None
        r = run(fetch_argv(root), PULL_TIMEOUT_S, env=git_env(environ))
        if r.timed_out:
            _write_note(git_dir, FETCH_ERR, f"git fetch gave no result after {PULL_TIMEOUT_S} s")
        elif r.rc != 0:
            _write_note(git_dir, FETCH_ERR, _reason(r, cmd="git fetch"))
        else:
            _write_note(git_dir, FETCH_ERR, "")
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


def _is_locked(git_dir) -> bool:
    return bool(git_dir) and os.path.exists(os.path.join(git_dir, "index.lock"))


def _incomplete_marker(git_dir, root):
    """If `MERGE_INCOMPLETE` exists in `git_dir` (even if unreadable), return its message; else `""`."""
    if not git_dir:
        return ""
    path = os.path.join(git_dir, MERGE_INCOMPLETE)
    if not (os.path.exists(path) or os.path.islink(path)):
        return ""
    text = _read_note(git_dir, MERGE_INCOMPLETE)
    return text or f"a previous bw update in {root} did not finish — check git status there before running bw start again"


def _split_status(out):
    """Split `git -c core.quotePath=true status --porcelain --untracked-files=all` into
    `(tracked, untracked)` sets. `core.quotePath=true` keeps every pathname pure ASCII (octal-escaping
    non-ASCII bytes, control characters, and Unicode line separators), one line per entry."""
    tracked, untracked = set(), set()
    for ln in (out or "").splitlines():
        if not ln:
            continue
        if ln.startswith("?? "):
            untracked.add(ln)
        else:
            tracked.add(ln)
    return tracked, untracked


def update(root, run=proc.run, environ=None, spawn=spawn_fetch) -> Result:
    """Fast-forward to the last fetch, then `spawn` the next fetch (not for a skipped or incomplete checkout)."""
    env = git_env(environ)

    def git(*args, timeout=GIT_TIMEOUT_S):
        return run(["git", "-C", root, *args], timeout, env=env)

    git_dir, _ = _git_dirs(root, run, environ)
    if not git_dir:
        dot = os.path.join(root, ".git")
        if os.path.exists(dot) or os.path.islink(dot):
            return Result("incomplete", None, None,
                          f"could not read git directory for {root} — check git status there before running bw start again")
        return Result("skipped", None, None, f"{root} is not a git checkout")
    fetch_err = _read_note(git_dir, FETCH_ERR)
    # Read HEAD before waiting on the lock: if a sibling `bw start` fast-forwards HEAD while we wait,
    # this process already imported the older code and still needs to restart onto the new checkout.
    head_before_lock = git("rev-parse", "--short", "HEAD")
    before_lock = head_before_lock.out.strip() if head_before_lock.rc == 0 and not head_before_lock.timed_out else None

    def start_fetch() -> str:
        try:
            spawn(root, environ)
            return ""
        except Exception as e:  # the next start tries again; this one goes on
            return str(e) or type(e).__name__

    def mark_incomplete(before, after, msg):
        _write_note(git_dir, MERGE_INCOMPLETE, msg)
        return Result("incomplete", before, after, msg, fetch_err, "")

    # Serialize recovery, merge, and marker cleanup per checkout so two concurrent `bw start`
    # invocations never erase each other's live in-flight marker.
    lock_path = os.path.join(git_dir, MERGE_LOCK)
    try:
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        return Result("incomplete", before_lock, before_lock, f"could not open merge lock: {e}", fetch_err, "")
    locked_fd = False
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            locked_fd = True
        except OSError as e:
            return Result("incomplete", before_lock, before_lock, f"could not lock merge: {e}", fetch_err, "")

        head = git("rev-parse", "--short", "HEAD")
        current_head = head.out.strip() if head.rc == 0 and not head.timed_out else None
        before = before_lock if (before_lock is not None and current_head is not None) else current_head
        incomplete = _incomplete_marker(git_dir, root)
        if incomplete:
            # Auto-clear only when HEAD is readable, index.lock is gone, and no tracked OR untracked files remain.
            full_status = git("-c", "core.quotePath=true", "status", "--porcelain", "--untracked-files=all")
            fully_clean = full_status.rc == 0 and not full_status.timed_out and not full_status.out.strip()
            if current_head is None or not fully_clean or _is_locked(git_dir):
                return Result("incomplete", before, current_head, incomplete, fetch_err, "")
            if not _write_note(git_dir, MERGE_INCOMPLETE, ""):
                return Result("incomplete", before, current_head, incomplete, fetch_err, "")
        if current_head is None:
            return Result("skipped", None, None, f"{root} is not a git checkout", fetch_err)
        if git("symbolic-ref", "-q", "HEAD").rc != 0:
            return Result("skipped", before, current_head, f"{root} is not on a branch (detached HEAD)", fetch_err)
        if git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").rc != 0:
            return Result("skipped", before, current_head, "its branch has no upstream to pull from", fetch_err)
        status_before = git("-c", "core.quotePath=true", "status", "--porcelain", "--untracked-files=all")
        if status_before.rc != 0 or status_before.timed_out:
            return Result("skipped", before, current_head, f"{root} has local changes", fetch_err)
        pre_tracked, pre_untracked = _split_status(status_before.out)
        if pre_tracked:
            return Result("skipped", before, current_head, f"{root} has local changes", fetch_err)

        in_flight = f"a bw update in {root} was interrupted — check git status there before running bw start again"
        if not _write_note(git_dir, MERGE_INCOMPLETE, in_flight):
            return Result("incomplete", before, current_head,
                          f"could not write {MERGE_INCOMPLETE} in {git_dir}", fetch_err, "")

        merge_kw = {"env": env}
        if run is proc.run:
            # Keep the flock held for git merge's lifetime even if the Python parent is killed.
            merge_kw["pass_fds"] = (lock_fd,)
        r = run(merge_argv(root), GIT_TIMEOUT_S, **merge_kw)
        if r.timed_out or r.rc != 0:
            reason = f"git merge gave no result after {GIT_TIMEOUT_S} s" if r.timed_out else _reason(r)
            after_r = git("rev-parse", "--short", "HEAD")
            status_after = git("-c", "core.quotePath=true", "status", "--porcelain", "--untracked-files=all")
            if status_after.rc != 0 or status_after.timed_out:
                clean = False
            else:
                post_tracked, post_untracked = _split_status(status_after.out)
                clean = not post_tracked and post_untracked <= pre_untracked
            locked = _is_locked(git_dir)
            if after_r.rc != 0 or after_r.timed_out or not clean:
                after = after_r.out.strip() if after_r.rc == 0 and not after_r.timed_out else current_head
                lock_note = " (index.lock present)" if locked else ""
                return mark_incomplete(
                    before, after,
                    f"{reason}; {root} may be partly updated{lock_note} — check git status there before running bw start again")
            after = after_r.out.strip()
            if (r.timed_out or after != current_head) and locked:
                return mark_incomplete(
                    before, after,
                    f"{reason}; {root} has index.lock present — check git status there before running bw start again")
            if not _write_note(git_dir, MERGE_INCOMPLETE, ""):
                return Result("incomplete", before, after,
                              f"could not remove {MERGE_INCOMPLETE} in {git_dir}", fetch_err, "")
            spawn_err = start_fetch()
            if after != before:
                return Result("updated", before, after, reason, fetch_err, spawn_err)
            return Result("failed", before, before, reason, fetch_err, spawn_err)

        after_r = git("rev-parse", "--short", "HEAD")
        if after_r.rc != 0 or after_r.timed_out:
            return mark_incomplete(
                before, current_head,
                f"could not read HEAD after git merge; check git status in {root} before running bw start again")
        after = after_r.out.strip()
        if not _write_note(git_dir, MERGE_INCOMPLETE, ""):
            return Result("incomplete", before, after,
                          f"could not remove {MERGE_INCOMPLETE} in {git_dir}", fetch_err, "")
        spawn_err = start_fetch()
        return Result("updated" if after != before else "current", before, after, "", fetch_err, spawn_err)
    finally:
        if locked_fd:
            # Explicit LOCK_UN unlocks the open file description even if a hook child inherited lock_fd.
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)

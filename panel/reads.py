"""reads.py — the repos the user lets panel seats read (2026-12-05, `bw panel reads`).

A seat sends what it reads to another vendor, so a lead's request alone must not choose a repo outside its
own worktree. The user keeps a list (`state_dir/panel-reads.json`, 0600, written only by bw; every contained
lead's sandbox denies writes to it, its lock, and `state_dir/panels`, where bw stages the next copy). Each
entry is the pair the user approved: the worktree and its git common dir. A lead's panel request may name a
listed worktree, and git must still give the approved common dir; the user's own `bw panel --read DIR` needs
no list entry. A lead that bw does not contain can run `bw` as the user can: the list binds contained leads.

`check` runs before bw runs any git in a read dir (seats.readdirs has the path checks). `recheck` runs
before the brief and at each seat launch; it and `add`/`remove` hold the list lock, so a removal and an
authorization never interleave. A seat launch checks the dir pair again itself (`bw seat --read`).
"""
import contextlib
import fcntl
import json
import os
import shlex
import stat
import tempfile
from typing import Optional

from lead.guard.review import safe
from seats import readdirs

FILE = "panel-reads.json"
LOCK = "panel-reads.lock"
READ_LIMIT = 512 * 1024  # MAX_ENTRIES pairs of long paths fit
MAX_ENTRIES = 100
LIMIT = readdirs.READS_LIMIT
PAIR = ("worktree", "common_dir")
STAGE = "panels"  # the temp copy is made here: a contained lead cannot write in it (lead/sandbox.py)


def path(state) -> str:
    return os.path.join(state, FILE)


@contextlib.contextmanager
def locked(state):
    os.makedirs(state, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(state, LOCK), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def load(state) -> list:
    """The listed pairs, each {"worktree", "common_dir"} (real paths). A missing file is []; a link, a
    non-file, or bad content raises ValueError."""
    try:
        fd = os.open(path(state), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return []
    except OSError as e:
        raise ValueError(f"the panel reads list could not be read ({type(e).__name__})") from None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("the panel reads list is not a regular file")
        data = f.read(READ_LIMIT + 1)
    try:
        obj = json.loads(data.decode("utf-8")) if len(data) <= READ_LIMIT else None
    except ValueError:
        obj = None
    dirs = obj.get("dirs") if isinstance(obj, dict) else None
    if not isinstance(dirs, list) or not all(
            isinstance(d, dict) and all(isinstance(d.get(k), str) and os.path.isabs(d[k]) for k in PAIR)
            for d in dirs):
        raise ValueError(f"the panel reads list is malformed: {path(state)}")
    return [{k: d[k] for k in PAIR} for d in dirs]


def worktrees(state) -> list:
    return [d["worktree"] for d in load(state)]


def _save(state, dirs) -> None:
    """mkstemp in `state/panels` (0600 from creation; a dir no contained lead can write, so it cannot change
    the copy before the rename), write, fsync, then rename over the list."""
    stage = os.path.join(state, STAGE)
    os.makedirs(stage, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=stage, prefix="." + FILE + ".", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"v": 1, "dirs": dirs}, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path(state))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


user_path = readdirs.user_path


def add(state, p, git=None) -> str:
    """Add the dir `p` (a user path) to the list after the full check; returns its real path."""
    r = readdirs.resolve(user_path(p), state, git=git)
    with locked(state):
        dirs = [d for d in load(state) if d["worktree"] != r["worktree"]]  # added again: the pair git gives now
        if len(dirs) >= MAX_ENTRIES:
            raise ValueError(f"the panel reads list holds at most {MAX_ENTRIES} dirs")
        _save(state, dirs + [r])
    return r["worktree"]


def remove(state, p) -> bool:
    """Take `p` off the list (as typed, or as its real path). True when it was there."""
    with locked(state):
        dirs = load(state)
        typed = (os.path.normpath(os.path.abspath(os.path.expanduser(p))), user_path(p))
        keep = [d for d in dirs if d["worktree"] not in typed]
        if keep == dirs:
            return False
        _save(state, keep)
        return True


def add_hint(p) -> str:
    return f"ask the user to add this dir: bw panel reads add {safe(shlex.quote(p))}"


def _outside(project, p) -> None:
    """The lead's own worktree is granted already (and a seat writes there): a read dir is not it, not
    inside it, and does not hold it. Another worktree of the same repository may be read."""
    own = project.worktree
    if isinstance(own, str) and readdirs._overlaps(p, os.path.realpath(own)):
        raise ValueError(f"a read dir must not hold or lie inside this worktree (already granted): {p}")


def check(state, project, paths, from_lead, user_home=None, git=None) -> list:
    """The checked read dirs, each {"worktree", "common_dir"}; ValueError with one plain reason otherwise.
    `from_lead`: a lead's request (each dir must be on the list, exactly as listed); else the user's own
    `--read` (a path is expanded to its real path, no list entry needed). No git runs for a path that
    fails a check before the last."""
    if not isinstance(paths, list) or len(paths) > LIMIT:
        raise ValueError(f"reads must be a list of at most {LIMIT} absolute paths")
    if not all(isinstance(p, str) and p and "\0" not in p for p in paths):
        raise ValueError(f"reads must be a list of at most {LIMIT} absolute paths")
    if from_lead:
        if not all(os.path.isabs(p) for p in paths):
            raise ValueError(f"reads must be a list of at most {LIMIT} absolute paths")
        with locked(state):
            listed = {d["worktree"]: d for d in load(state)}
        wanted = [os.path.normpath(p) for p in paths]
        for p in wanted:
            if p not in listed:
                raise ValueError(f"{safe(p)} is not on the panel reads list; {add_hint(p)}")
    else:
        wanted = [user_path(p) for p in paths]
    wanted = list(dict.fromkeys(wanted))
    for p in wanted:  # every path check first, then git
        readdirs.check_dir(p, state, user_home)
        _outside(project, p)
    out = []
    for p in wanted:
        r = readdirs.resolve(p, state, user_home, git)
        if from_lead and r != listed[p]:
            raise ValueError(f"{safe(p)} now belongs to another git repository than the one listed; "
                             f"{add_hint(p)}")
        out.append(r)
    return out


def recheck(state, panel, user_home=None, git=None) -> Optional[str]:
    """None when every read dir stored in `panel` still passes; else the reason. A lead's dir must still be
    on the list; each pair must still be what git says now."""
    stored = panel.get("reads") or []
    if not stored:
        return None
    if not isinstance(stored, list):
        return "a stored read dir is malformed"
    try:
        with locked(state):
            listed = load(state) if panel.get("reads_from_lead") else None
            for r in stored:
                if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in PAIR):
                    return "a stored read dir is malformed"
                if listed is not None and {k: r[k] for k in PAIR} not in listed:
                    return f"{safe(str(r.get('worktree')))} is no longer on the panel reads list"
            readdirs.bind([(r.get("worktree"), r.get("common_dir")) for r in stored], state, user_home, git)
    except ValueError as e:
        return safe(str(e))
    return None


def shown(reads) -> list:
    """The read dirs for a record or a line: the home as `~`, escaped."""
    home = os.path.expanduser("~")
    out = []
    for r in reads or []:
        w = r.get("worktree") if isinstance(r, dict) else None
        if isinstance(w, str):
            out.append(safe("~" + w[len(home):] if w == home or w.startswith(home + "/") else w))
    return out

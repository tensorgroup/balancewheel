"""taskworktree.py — task worktrees: a second lead in a new git worktree, removed once merged.

The pure half: IDs and places, the removal rule (`decide`), and the per-repo record. The git half
(`make`, the resume list `idle`; facts and removal later) runs every subprocess through `run=`,
always with handoff.SAFE and handoff._env(), from the main worktree.
"""
import collections
import fcntl
import fnmatch
import hashlib
import json
import os
import secrets
import time
from typing import Optional

from . import handoff
from .paths import locked_dir, write_json_atomic
from .projects import worktree_key
from config import TASK_WORKTREE_DISPOSABLE  # noqa: E402,F401  (metrics/config.py; lead.paths put metrics/ on sys.path)
import store  # noqa: E402  (metrics/store.py)

EMPTY_MAX_S = 86400  # an empty task worktree is removed after this many seconds
RESUME_MAX = 5  # task worktrees offered for resume, newest first
ID_DRAWS = 20
ENTRY_KEYS = ("id", "path", "admin", "branch", "base", "created", "phase", "tip", "shown")
PHASES = ("active", "removing", "branch-pending")
GIT_TIMEOUT = 30  # seconds for each git call here
MARKER = "bw-task"  # in the task worktree's own admin dir: {"id": ..., "base": ...}
REMOTE_HEAD = "refs/remotes/origin/HEAD"
REMOTE_PREFIX = "refs/remotes/origin/"
NO_DEFAULT = "no default branch; run git remote set-head origin -a"

Facts = collections.namedtuple("Facts", (
    "exists", "listed", "marker_ok", "lead_free", "panels_open", "branch", "head_ref", "branch_tip", "base",
    "dirty", "op_in_progress", "ignored", "probe_failed", "default_ref", "gh", "ancestor", "created", "now"))


def _rand_hex():
    return secrets.token_hex(2)


def new_id(now, taken, rand=_rand_hex):
    """`YYMMDD-HHMM-<4 hex>` in local time; draws again while `taken(id)`."""
    stamp = time.strftime("%y%m%d-%H%M", time.localtime(now))
    for _ in range(ID_DRAWS):
        tid = f"{stamp}-{rand()}"
        if not taken(tid):
            return tid
    raise RuntimeError(f"no free task worktree id after {ID_DRAWS} draws")


def repo_key(common_dir):
    return hashlib.sha1(os.path.realpath(common_dir).encode()).hexdigest()[:12]


def task_folder(main_worktree, tid):
    main = main_worktree.rstrip(os.sep) or os.sep
    return os.path.join(os.path.dirname(main), os.path.basename(main) + ".bw", tid)


def disposable(path, patterns):
    """True when an ignored path (as `git status --porcelain --ignored` prints it) is build or
    dependency output. A pattern ending in `/` matches only a directory of that name, at any depth."""
    is_dir = path.endswith("/")
    name = path.rstrip("/").rsplit("/", 1)[-1]
    for pat in patterns:
        if pat.endswith("/"):
            if is_dir and name == pat[:-1]:
                return True
        elif not is_dir and fnmatch.fnmatchcase(name, pat):
            return True
    return False


def decide(f, patterns):
    """("drop" | "keep" | "remove", reason), by the rules of spec §4 in order."""
    if not f.exists:
        return "drop", "folder is gone"
    if not f.listed:
        return "drop", "git does not list it"
    if not f.marker_ok:
        return "drop", "marker does not match"
    if not f.lead_free:
        return "keep", "a lead runs"
    if f.panels_open:
        return "keep", "a panel is open"
    if f.head_ref != "refs/heads/" + f.branch:
        return "keep", f"HEAD is not on {f.branch}"
    if f.dirty:
        return "keep", "uncommitted changes"
    if f.op_in_progress:
        return "keep", "a git operation is in progress"
    if f.probe_failed is not None:
        return "keep", f"could not check: {f.probe_failed}"
    for p in f.ignored:
        if not disposable(p, patterns):
            return "keep", f"ignored file {p}"
    if f.default_ref is None:
        return "keep", "no default branch; run git remote set-head origin -a"
    if f.branch_tip == f.base:
        if f.now - f.created >= EMPTY_MAX_S:
            return "remove", "empty for 24 hours"
        return "keep", "no commits yet"
    if f.gh == "merged" or f.ancestor:
        return "remove", f"{f.branch} merged"
    return "keep", "not merged"


def _valid(data):
    return isinstance(data, dict) and isinstance(data.get("entries"), list) and all(
        isinstance(e, dict) for e in data["entries"])


def _parse(raw):
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # bad UTF-8 is a ValueError too
        return None
    return data if _valid(data) else None


def usable(entry):
    """True for an entry that readers may act on: every ENTRY_KEYS key, a known phase, and strings
    where a path or a ref is built from the value. An unusable entry stays in the file untouched."""
    if not all(k in entry for k in ENTRY_KEYS):
        return False
    if not isinstance(entry["phase"], str) or entry["phase"] not in PHASES:
        return False
    created = entry["created"]
    return all(isinstance(entry[k], str) and entry[k] for k in ("id", "path", "admin", "branch", "base")) and \
        isinstance(created, (int, float)) and not isinstance(created, bool)


def _record_path(state, common_dir):
    return os.path.join(state, "worktrees", repo_key(common_dir) + ".json")


def read_entries(state, common_dir):
    """The usable entries of the record, read with no lock; creates and renames nothing."""
    try:
        with open(_record_path(state, common_dir), "rb") as f:
            data = _parse(f.read())
    except OSError:
        return []
    return [e for e in data["entries"] if usable(e)] if data else []


class Record:
    """The task worktrees of one repository, `<state>/worktrees/<repo_key>.json`. Every change is a
    read-modify-write inside the record lock: use it as a context manager, change `entries`, `save()`."""

    def __init__(self, state, common_dir):
        self.lock = locked_dir(os.path.join(state, "worktrees.lock.d"))
        self.path = _record_path(state, common_dir)
        self.entries = []

    def __enter__(self):
        self.lock.__enter__()
        try:
            self.entries = self._load()
        except BaseException:
            self.lock.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        self.lock.__exit__(*exc)

    def _load(self):
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return []
        data = _parse(raw)
        if data is not None:
            return data["entries"]  # unusable entries too: save() writes them back untouched
        # Kept aside as <name>.<unix-time>.bad, never overwritten in place; an older .bad is kept too.
        stamp = int(time.time())
        dest, n = f"{self.path}.{stamp}.bad", 0
        while os.path.lexists(dest):
            n += 1
            dest = f"{self.path}.{stamp}-{n}.bad"
        os.replace(self.path, dest)
        return []

    def save(self):
        write_json_atomic(self.path, {"entries": self.entries})


class TaskWorktreeError(Exception):
    """A task worktree could not be made; the text is the plain reason for the user."""


def _ok(r):
    return r.rc == 0 and not r.timed_out


def _git(run, d, *args, env=None):
    return run(["git", "-C", d, *handoff.SAFE, *args], GIT_TIMEOUT, env=env if env is not None else handoff._env())


def _first_line(text):
    return (text.strip().splitlines() or [""])[0]


def default_ref(worktree, run) -> Optional[str]:
    """The target of origin/HEAD (`refs/remotes/origin/main`), or None when it is not set."""
    r = _git(run, worktree, "symbolic-ref", "-q", REMOTE_HEAD)
    ref = r.out.strip()
    if _ok(r) and ref.startswith(REMOTE_PREFIX) and len(ref) > len(REMOTE_PREFIX):
        return ref
    return None


def _short(ref):
    return ref[len(REMOTE_PREFIX):]


def default_local(worktree, run) -> Optional[str]:
    """The local branch of the default branch's short name (`refs/heads/main`) when it has a commit."""
    ref = default_ref(worktree, run)
    if ref is None:
        return None
    local = "refs/heads/" + _short(ref)
    r = _git(run, worktree, "rev-parse", "-q", "--verify", local + "^{commit}")
    return local if _ok(r) and r.out.strip() else None


def _state_used(state, key):
    return any(os.path.lexists(os.path.join(state, d, key)) for d in ("handoffs", "inbox-view"))


def make(state, project, run, now, config):
    """Make a task worktree from the local default branch and record it; returns the new entry.
    Raises TaskWorktreeError with a plain reason. Git runs from the main worktree, with SAFE flags."""
    main = project.main_worktree
    ref = default_ref(main, run)
    if ref is None:
        raise TaskWorktreeError(NO_DEFAULT)
    local = default_local(main, run)
    if local is None:
        short = _short(ref)
        raise TaskWorktreeError(f"no local {short} branch; run git branch {short} origin/{short}")
    r = _git(run, main, "rev-parse", "-q", "--verify", local + "^{commit}")
    sha = r.out.strip()
    if not _ok(r) or not sha:
        raise TaskWorktreeError(NO_DEFAULT)
    env = handoff._env()
    off = handoff._filter_off(main, env)
    if off is None:
        raise TaskWorktreeError("could not check: filters")
    env.update(off)

    try:
        return _make_locked(state, project, run, now, main, sha, env)
    except OSError as e:  # an unwritable folder or state dir: a plain reason, never a traceback
        raise TaskWorktreeError(f"could not make the task worktree: {e.strerror or e}") from None


def _make_locked(state, project, run, now, main, sha, env):
    with Record(state, project.common_dir) as rec:
        def taken(tid):
            folder = task_folder(main, tid)
            if os.path.lexists(folder) or _state_used(state, worktree_key(folder)):
                return True
            if any(e.get("id") == tid for e in rec.entries):
                return True
            refs = _git(run, main, "for-each-ref", "--format=%(refname)", "refs/heads/bw/" + tid,
                        "refs/remotes/*/bw/" + tid)
            if not _ok(refs):
                raise TaskWorktreeError("could not check: branches")
            return bool(refs.out.strip())

        def draw():
            try:
                return new_id(now, taken, rand=_rand_hex)
            except RuntimeError as e:
                raise TaskWorktreeError(str(e)) from None

        def add(tid):
            folder = task_folder(main, tid)
            os.makedirs(os.path.dirname(folder), exist_ok=True)
            return folder, _git(run, main, "worktree", "add", "-q", "-b", "bw/" + tid, folder, sha, env=env)

        tid = draw()
        folder, r = add(tid)
        if not _ok(r) and not r.timed_out and taken(tid):  # the branch or folder appeared meanwhile: one more draw
            tid = draw()
            folder, r = add(tid)
        if r.timed_out:
            raise TaskWorktreeError(f"git worktree add timed out after {GIT_TIMEOUT} s")
        if not _ok(r):
            raise TaskWorktreeError("git worktree add failed: " + (_first_line(r.err) or f"exit {r.rc}"))
        g = _git(run, folder, "rev-parse", "--absolute-git-dir")
        if not _ok(g) or not g.out.strip():
            raise TaskWorktreeError("could not find the task worktree's git dir")
        admin = os.path.realpath(g.out.strip())
        write_json_atomic(os.path.join(admin, MARKER), {"id": tid, "base": sha})
        entry = {"id": tid, "path": os.path.realpath(folder), "admin": admin, "branch": "bw/" + tid,
                 "base": sha, "created": now, "phase": "active", "tip": None, "shown": None}
        rec.entries.append(entry)
        rec.save()
        return dict(entry)


def lock_free(state, key):
    """True when no lead holds the worktree's lock. Read-only: never creates the lock file."""
    path = os.path.join(state, "locks", f"{key}.lock")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)  # releases the probe's own lock


def marker_matches(entry):
    try:
        with open(os.path.join(entry["admin"], MARKER)) as f:
            m = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(m, dict) and m.get("id") == entry["id"] and m.get("base") == entry["base"]


def idle(state, project, run):
    """Task worktrees to offer for resume: folder there, marker matches, lock free; newest first,
    at most RESUME_MAX. Each is a copy with `commits` (None when git could not count them)."""
    free = [e for e in read_entries(state, project.common_dir)
            if os.path.isdir(e["path"]) and marker_matches(e) and lock_free(state, worktree_key(e["path"]))]
    free.sort(key=lambda e: e["created"], reverse=True)
    out = []
    for e in free[:RESUME_MAX]:
        r = _git(run, project.main_worktree, "rev-list", "--count", f"{e['base']}..refs/heads/{e['branch']}")
        n = r.out.strip()
        out.append(dict(e, commits=int(n) if _ok(r) and n.isdigit() else None))
    return out


def log_event(config, ev):
    """One `task_worktree` record in the metrics log; `ev` holds `phase` and `id`, never a path."""
    try:
        store.append(store.log_path(config), {"type": "task_worktree", "ts": store.now_ts(), **ev})
    except Exception:  # metrics never stop bw
        pass

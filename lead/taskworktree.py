"""taskworktree.py — task worktrees: a second lead in a new git worktree, removed once merged.

The pure half: IDs and places, the removal rule (`decide`), and the per-repo record. The git half
(`make`, the resume list `idle`, the facts, the removal, the sweep, and the exit hook) runs every
subprocess through `run=`, always with handoff.SAFE and handoff._env(), from the main worktree.
A removal never loses work: any probe that fails keeps the entry, and only a proven absence drops it.
"""
import collections
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import secrets
import stat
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
# The entry field `partial` is optional and is not in ENTRY_KEYS on purpose.
ENTRY_KEYS = ("id", "path", "admin", "branch", "base", "created", "phase", "tip", "shown")
PHASES = ("active", "removing", "branch-pending")
GIT_TIMEOUT = 30  # seconds for each git call here
GIT_LONG_TIMEOUT = 300  # seconds for `git worktree add` and `git worktree remove`: they copy or delete a whole tree
MARKER = "bw-task"  # in the task worktree's own admin dir: {"id": ..., "base": ...}
REMOTE_HEAD = "refs/remotes/origin/HEAD"
REMOTE_PREFIX = "refs/remotes/origin/"
LOCAL_PREFIX = "refs/heads/"
TASK_PREFIX = "refs/heads/bw/"
NO_DEFAULT = "no default branch; run git remote set-head origin -a"
# With no `origin` remote, the main checkout's own branch is the default (2026-12-05). Why there is none:
NO_DEFAULT_DETACHED = "no default branch: the main checkout has a detached HEAD"
NO_DEFAULT_UNBORN = "no default branch: the main checkout's branch has no commit"
NO_DEFAULT_TASK = "no default branch: the main checkout is on a bw task branch"
COULD_NOT_CHECK_DEFAULT = "could not check: default branch"
NO_DEFAULTS = (NO_DEFAULT, NO_DEFAULT_DETACHED, NO_DEFAULT_UNBORN, NO_DEFAULT_TASK)
GH_TIMEOUT = 20  # seconds for `gh pr view`
GH_EVERY_S = 1800  # `gh` is asked at most once in this many seconds per entry (`gh_at` in the entry)
ONCE = "once"  # a keep line shown when it happens, outside the daily throttle
NOTICE_S = 86400  # an actionable keep reason prints at most once in this many seconds per entry
ID_RE = re.compile(r"[0-9]{6}-[0-9]{4}-[0-9a-f]{4}")  # ASCII digits only
SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
FLAGGED = "files marked assume-unchanged or skip-worktree"
SUBMODULES = "has submodules"
UNLISTED = "git does not list it; run git worktree repair "
# `host/owner/repo` from an https, ssh, or scp-style remote URL; anything else is not parsed.
_NAME = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
_HOST = r"(?P<host>[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)"
_PATH = r"(?P<owner>" + _NAME + r")/(?P<repo>" + _NAME + r"?)(?:\.git)?/?"
_URL_RES = (
    re.compile(r"https?://(?:[^@/\s]+@)?" + _HOST + r"(?::[0-9]+)?/" + _PATH),
    re.compile(r"ssh://(?:[^@/\s]+@)?" + _HOST + r"(?::[0-9]+)?/" + _PATH),
    re.compile(r"(?:[A-Za-z0-9._-]+@)?" + _HOST + r":" + _PATH),
)
# In the worktree's own admin dir while a merge, rebase, cherry-pick, revert, or bisect is under way.
OPS = ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")

Facts = collections.namedtuple("Facts", (
    "exists", "listed", "marker_ok", "lead_free", "panels_open", "branch", "head_ref", "branch_tip", "base",
    "dirty", "op_in_progress", "ignored", "probe_failed", "default_ref", "gh", "ancestor", "created", "now",
    "submodules", "flagged", "path", "no_default"), defaults=(False, False, "", None))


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
    if not f.listed:  # the folder is there: a move by hand or a lost admin dir; git worktree repair can fix it
        return "keep", UNLISTED + tilde(f.path)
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
    if f.submodules:
        return "keep", SUBMODULES
    if f.flagged:
        return "keep", FLAGGED
    if f.op_in_progress:
        return "keep", "a git operation is in progress"
    if f.probe_failed is not None:
        return "keep", f"could not check: {f.probe_failed}"
    for p in f.ignored:
        if not disposable(p, patterns):
            return "keep", f"ignored file {p}"
    if f.default_ref is None:
        return "keep", f.no_default or NO_DEFAULT
    if f.branch_tip == f.base:
        if f.now - f.created >= EMPTY_MAX_S and f.ancestor:  # its base is on the default branch: nothing to lose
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
    """True for an entry that readers may act on: every ENTRY_KEYS key, a known phase, strings where a
    path or a ref is built from the value, an id of the bw form, the branch `bw/<id>`, and full shas (`tip`
    may be None). An unusable entry stays in the file untouched."""
    if not all(k in entry for k in ENTRY_KEYS):
        return False
    if not isinstance(entry["phase"], str) or entry["phase"] not in PHASES:
        return False
    created, tip = entry["created"], entry["tip"]
    return all(isinstance(entry[k], str) and entry[k] for k in ("id", "path", "admin", "branch", "base")) and \
        isinstance(created, (int, float)) and not isinstance(created, bool) and \
        ID_RE.fullmatch(entry["id"]) is not None and entry["branch"] == "bw/" + entry["id"] and \
        SHA_RE.fullmatch(entry["base"]) is not None and \
        (tip is None or (isinstance(tip, str) and SHA_RE.fullmatch(tip) is not None)) and \
        ("base_ref" not in entry or _local_default_ok(entry["base_ref"]))


def _local_default_ok(ref):
    """A local default branch bw may base on or judge against: `refs/heads/<name>`, not a task branch."""
    return isinstance(ref, str) and ref.startswith(LOCAL_PREFIX) and len(ref) > len(LOCAL_PREFIX) and \
        not ref.startswith(TASK_PREFIX)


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
        self.lock = locked_dir(os.path.join(state, "worktrees.lock.d", repo_key(common_dir)))  # per repo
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


def _git(run, d, *args, env=None, timeout=GIT_TIMEOUT):
    return run(["git", "-C", d, *handoff.SAFE, *args], timeout, env=env if env is not None else handoff._env())


def _first_line(text):
    return (text.strip().splitlines() or [""])[0]


def _ref_line(out):
    """Git's one-line answer without its final newline only: a ref name may end in other white space."""
    return out[:-1] if out.endswith("\n") else out


def _failed(r):
    return r.timed_out or r.rc not in (0, 1)


def _default(worktree, run, local=True):
    """(the default branch ref, None) or (None, why). With an `origin` remote the default is origin/HEAD's
    target; with none it is the main checkout's own branch (`refs/heads/<name>`, with a commit, not a bw
    task branch), unless `local` is False (an entry made from origin/HEAD keeps that rule: NO_DEFAULT).
    `worktree` is the main worktree. A failed git call is COULD_NOT_CHECK_DEFAULT, never a fallback."""
    remotes = _git(run, worktree, "remote")
    if not _ok(remotes):
        return None, COULD_NOT_CHECK_DEFAULT
    has_origin = "origin" in remotes.out.split("\n")
    if has_origin or not local:
        r = _git(run, worktree, "symbolic-ref", "-q", REMOTE_HEAD)
        ref = _ref_line(r.out)
        if _ok(r) and ref.startswith(REMOTE_PREFIX) and len(ref) > len(REMOTE_PREFIX):
            return ref, None
        return None, (COULD_NOT_CHECK_DEFAULT if _failed(r) else NO_DEFAULT)
    h = _git(run, worktree, "symbolic-ref", "-q", "HEAD")
    if _failed(h):
        return None, COULD_NOT_CHECK_DEFAULT
    ref = _ref_line(h.out)
    if not _ok(h) or not ref.startswith(LOCAL_PREFIX) or len(ref) == len(LOCAL_PREFIX):
        return None, NO_DEFAULT_DETACHED
    if ref.startswith(TASK_PREFIX):
        return None, NO_DEFAULT_TASK
    c = _git(run, worktree, "rev-parse", "-q", "--verify", ref + "^{commit}")
    if _failed(c):
        return None, COULD_NOT_CHECK_DEFAULT
    if not _ok(c) or not c.out.strip():
        return None, NO_DEFAULT_UNBORN
    return ref, None


def _default_ref(worktree, run):
    """(the default branch ref or None, failed): failed when git timed out or failed."""
    ref, why = _default(worktree, run)
    return ref, why == COULD_NOT_CHECK_DEFAULT


def default_ref(worktree, run) -> Optional[str]:
    """The target of origin/HEAD (`refs/remotes/origin/main`), or None when it is not set or git failed."""
    return _default_ref(worktree, run)[0]


def _short(ref):
    """`main` from `refs/remotes/origin/main` or from a local default `refs/heads/main`."""
    for prefix in (REMOTE_PREFIX, LOCAL_PREFIX):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def default_local(worktree, run) -> Optional[str]:
    """The local branch of the default branch's short name (`refs/heads/main`) when it has a commit."""
    ref = default_ref(worktree, run)
    if ref is None:
        return None
    if ref.startswith(LOCAL_PREFIX):  # a local default: `_default` checked its commit
        return ref
    local = "refs/heads/" + _short(ref)
    r = _git(run, worktree, "rev-parse", "-q", "--verify", local + "^{commit}")
    return local if _ok(r) and r.out.strip() else None


def no_local(short, local=False):
    """Why no task worktree can be made when the default branch `short` has no local branch, and the fix.
    `local`: the default is the main checkout's own branch (no `origin`), which then has no commit."""
    if local:
        return f"no commit on {short}"
    return f"no local {short} branch; run git branch {short} origin/{short}"


def _state_used(state, key):
    return any(os.path.lexists(os.path.join(state, d, key)) for d in ("handoffs", "inbox-view"))


def make(state, project, run, now, config):
    """Make a task worktree from the local default branch and record it; returns the new entry.
    Raises TaskWorktreeError with a plain reason. Git runs from the main worktree, with SAFE flags."""
    main = project.main_worktree
    ref, why = _default(main, run)
    if ref is None:
        raise TaskWorktreeError(why or NO_DEFAULT)
    # a local default is used as `_default` read it: a second read could see another branch (HEAD moved)
    local = ref if ref.startswith(LOCAL_PREFIX) else default_local(main, run)
    if local is None:
        raise TaskWorktreeError(no_local(_short(ref)))
    r = _git(run, main, "rev-parse", "-q", "--verify", local + "^{commit}")
    sha = r.out.strip()
    if not _ok(r) or not sha:
        raise TaskWorktreeError(no_local(_short(ref), local=True) if ref.startswith(LOCAL_PREFIX) else NO_DEFAULT)
    env = handoff._env()
    off = handoff._filter_off(main, env)
    if off is None:
        raise TaskWorktreeError("could not check: filters")
    env.update(off)

    try:
        return _make_locked(state, project, run, now, main, sha, env,
                            base_ref=ref if ref.startswith(LOCAL_PREFIX) else None)
    except OSError as e:  # an unwritable folder or state dir: a plain reason, never a traceback
        raise TaskWorktreeError(f"could not make the task worktree: {e.strerror or e}") from None


def _branch_free(run, main, branch):
    """True when no worktree that git lists (a stale one of a hand-deleted folder too) has `branch` checked
    out; False when one has, or when git cannot tell."""
    r = _git(run, main, "worktree", "list", "--porcelain", "-z")
    return _ok(r) and ("branch refs/heads/" + branch) not in r.out.split("\0")


def _undo_add(run, main, folder, branch, sha, env):
    """Remove a task worktree that `make` just added and could not finish: it is new and empty."""
    r = _git(run, main, "worktree", "remove", "--force", folder, env=env, timeout=GIT_LONG_TIMEOUT)
    if _ok(r) and _branch_free(run, main, branch):
        _git(run, main, "update-ref", "-d", "refs/heads/" + branch, sha)


def _make_locked(state, project, run, now, main, sha, env, base_ref=None):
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
            return folder, _git(run, main, "worktree", "add", "-q", "-b", "bw/" + tid, folder, sha, env=env,
                                timeout=GIT_LONG_TIMEOUT)

        tid = draw()
        folder, r = add(tid)
        if not _ok(r) and not r.timed_out and taken(tid):  # the branch or folder appeared meanwhile: one more draw
            tid = draw()
            folder, r = add(tid)
        if r.timed_out:
            raise TaskWorktreeError(f"git worktree add timed out after {GIT_LONG_TIMEOUT} s")
        if not _ok(r):
            raise TaskWorktreeError("git worktree add failed: " + (_first_line(r.err) or f"exit {r.rc}"))
        entry = None
        try:
            g = _git(run, folder, "rev-parse", "--absolute-git-dir")
            if not _ok(g) or not g.out.strip():
                raise TaskWorktreeError("could not find the task worktree's git dir")
            admin = os.path.realpath(g.out.strip())
            write_json_atomic(os.path.join(admin, MARKER), {"id": tid, "base": sha})
            entry = {"id": tid, "path": os.path.realpath(folder), "admin": admin, "branch": "bw/" + tid,
                     "base": sha, "created": now, "phase": "active", "tip": None, "shown": None}
            if base_ref is not None:  # a local default: the sweep judges a merge against this branch
                entry["base_ref"] = base_ref
            rec.entries.append(entry)
            rec.save()
        except BaseException:  # the add worked, a later step did not: no half-made task worktree stays
            if entry is not None and entry in rec.entries:
                rec.entries.remove(entry)
            _undo_add(run, main, folder, "bw/" + tid, sha, env)
            raise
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
        # This short exclusive probe can make a lead that starts at the same moment see "busy" for
        # microseconds; that is accepted (the lead then reports the worktree busy, nothing is lost).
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


def _same_git_dir(run, entry):
    """True when the folder's own git dir is the entry's admin dir (not so after a git worktree move)."""
    g = _git(run, entry["path"], "rev-parse", "--absolute-git-dir")
    return _ok(g) and bool(g.out.strip()) and os.path.realpath(g.out.strip()) == os.path.realpath(entry["admin"])


def idle(state, project, run):
    """Task worktrees to offer for resume: folder there, marker matches, its git dir is the entry's, lock
    free; newest first, at most RESUME_MAX. Each is a copy with `commits` (None when git could not count them)."""
    free = [e for e in read_entries(state, project.common_dir)
            if e["phase"] == "active" and os.path.isdir(e["path"]) and marker_matches(e) and lock_free(state, worktree_key(e["path"]))]
    free.sort(key=lambda e: e["created"], reverse=True)
    free = [e for e in free if _same_git_dir(run, e)]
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


# ---- facts, removal, sweep, exit hook (spec §4) ----

def tilde(path):
    """`path` with the home folder shown as `~`."""
    home = os.path.expanduser("~").rstrip(os.sep)
    if home and path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def _gone(path):
    """True only when the folder is proven not to exist and its parent (`<main>.bw/`) is there: a
    missing parent (an unmounted volume looks the same) is not a proof. The branch delete needs this proof."""
    return _absent(path) and os.path.isdir(os.path.dirname(path)) and not os.path.islink(os.path.dirname(path))


def _gone_or_parent(path):
    """`_gone`, or `<main>.bw/` itself proven missing while `<main>` is there (one volume): the folder is
    gone too. Enough to forget an entry; never enough to delete a branch."""
    if _gone(path):
        return True
    parent = os.path.dirname(path)
    name = os.path.basename(parent)
    if not name.endswith(".bw") or len(name) <= len(".bw"):
        return False
    main = os.path.join(os.path.dirname(parent), name[:-len(".bw")])
    return _absent(path) and _absent(parent) and os.path.isdir(main) and not os.path.islink(main)


def _absent(path):
    """True only when the path is proven not to exist; any other error is not a proof."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _patterns(config):
    return (((config or {}).get("task_worktrees") or {}).get("disposable", TASK_WORKTREE_DISPOSABLE))


def _panels_open(state, key):
    """True when a panel of this worktree is open, or when its panel dir is there but cannot be listed;
    None when a panel that is not marked logged cannot be read; False otherwise."""
    from panel import state as pstate
    ids = pstate.panel_ids(state, key)
    if ids is None:
        return True
    for pid in ids:
        p = pstate.load(state, key, pid)
        if p is None:
            return None
        if p.get("state") in pstate.OPEN:
            return True
    return False


def _listed(out, path):
    real = os.path.realpath(path)
    return any(rec.startswith("worktree ") and os.path.realpath(rec[len("worktree "):]) == real
               for rec in out.split("\0"))


def _read_marker(admin):
    """(ok, failed): ok is False only when the marker is proven absent; failed when it cannot be read."""
    try:
        with open(os.path.join(admin, MARKER), "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, True
    try:
        return json.loads(raw), False
    except (ValueError, RecursionError):
        return None, True


def _status_records(out):
    """(dirty, ignored paths) from `git status --porcelain -z --ignored=matching` records."""
    recs, dirty, ignored, i = out.split("\0"), False, [], 0
    while i < len(recs):
        rec = recs[i]
        i += 1
        if not rec:
            continue
        if rec.startswith("!! "):
            ignored.append(rec[3:])
            continue
        dirty = True
        if "R" in rec[:2] or "C" in rec[:2]:
            i += 1  # a rename or copy: its original path is the next record
    return dirty, ignored


def _scan(run, path, env):
    """(dirty, ignored, submodules, flagged, failed) for the worktree at `path`: status (with `env`, its
    filters off; no submodule is entered), the ignored files, any gitlink in the index, and index entries
    marked assume-unchanged or skip-worktree. `failed` names the scans that did not finish."""
    failed, dirty, ignored, subs, flagged = [], False, (), False, False
    s = _git(run, path, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=all", env=env)
    if _ok(s):
        dirty = bool(s.out.strip("\0"))
    else:
        failed.append("status")
    i = _git(run, path, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=all",
             "--ignore-submodules=all", env=env)
    if _ok(i):
        d, found = _status_records(i.out)
        dirty, ignored = dirty or d, tuple(found)
    else:
        failed.append("ignored files")
    ls = _git(run, path, "ls-files", "-s", "-z")
    if _ok(ls):
        for rec in ls.out.split("\0"):
            meta, tab, name = rec.partition("\t")
            if tab and meta.startswith("160000 "):  # any gitlink: git worktree remove refuses it, even empty
                subs = True
    else:
        failed.append("submodules")
    v = _git(run, path, "ls-files", "-v", "-z")
    if _ok(v):
        flagged = any(rec[:1].islower() or rec[:1] == "S" for rec in v.out.split("\0") if rec)
    else:
        failed.append("file flags")
    return dirty, ignored, subs, flagged, failed


def _facts1(state, entry, project, run, now, lead_free):
    """Facts for rules 1-6 of spec §4, with gh "unknown" and ancestor False."""
    main, path, admin, branch = project.main_worktree, entry["path"], entry["admin"], entry["branch"]
    failed = []
    v = dict(exists=True, listed=True, marker_ok=True, lead_free=lead_free, panels_open=False, branch=branch,
             head_ref="refs/heads/" + branch, branch_tip=None, base=entry["base"], dirty=False,
             op_in_progress=False, ignored=(), probe_failed=None, default_ref=None, gh="unknown",
             ancestor=False, created=entry["created"], now=now, submodules=False, flagged=False, path=path)

    def done():
        v["probe_failed"] = failed[0] if failed else None
        return Facts(**v)

    try:
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            failed.append("folder")
    except FileNotFoundError:
        if not _gone_or_parent(path):
            failed.append("folder")
            return done()
        v["exists"] = False
        return done()
    except OSError:
        failed.append("folder")

    r = _git(run, main, "worktree", "list", "--porcelain", "-z")
    if _ok(r):
        v["listed"] = _listed(r.out, path)
    else:
        failed.append("worktree list")
    m, unreadable = _read_marker(admin)
    if unreadable:
        failed.append("marker")
    else:
        v["marker_ok"] = isinstance(m, dict) and m.get("id") == entry["id"] and m.get("base") == entry["base"]
    if not v["listed"] or not v["marker_ok"]:
        return done()

    g = _git(run, path, "rev-parse", "--absolute-git-dir")
    if not _ok(g) or not g.out.strip():
        failed.append("git dir")
    elif os.path.realpath(g.out.strip()) != os.path.realpath(admin):
        v["marker_ok"] = False  # the folder's git dir is not the one bw made: not bw's task worktree now
        return done()

    panels = _panels_open(state, worktree_key(path))
    if panels is None:
        failed.append("panels")
    else:
        v["panels_open"] = panels

    h = _git(run, path, "symbolic-ref", "-q", "HEAD")
    if _ok(h):
        v["head_ref"] = h.out.strip()
    elif h.rc == 1 and not h.timed_out:
        v["head_ref"] = ""  # detached
    else:
        failed.append("HEAD")

    t = _git(run, main, "rev-parse", "-q", "--verify", f"refs/heads/{branch}^{{commit}}")
    if _ok(t) and SHA_RE.fullmatch(t.out.strip()):
        v["branch_tip"] = t.out.strip()
    else:
        failed.append("branch")

    env = handoff._env()
    off = handoff._filter_off(path, env)
    if off is None:
        failed.append("filters")
    else:
        env.update(off)
        v["dirty"], v["ignored"], v["submodules"], v["flagged"], bad = _scan(run, path, env)
        failed.extend(bad)

    for name in OPS:
        try:
            os.lstat(os.path.join(admin, name))
            v["op_in_progress"] = True
        except FileNotFoundError:
            pass
        except OSError:
            failed.append("git operation")

    if "base_ref" in entry:  # made from a local default: judged against that branch, wherever HEAD is now
        v["default_ref"] = entry["base_ref"]
    else:
        v["default_ref"], v["no_default"] = _default(main, run, local=False)  # made from origin/HEAD
        if v["no_default"] == COULD_NOT_CHECK_DEFAULT:
            failed.append("default branch")
    return done()


def repo_slug(url) -> Optional[str]:
    """`host/owner/repo` from an https, ssh, or scp-style remote URL (user info and a port dropped), or None."""
    for pat in _URL_RES:
        m = pat.fullmatch(url or "")
        if m and m.group("repo"):
            return f"{m.group('host')}/{m.group('owner')}/{m.group('repo')}"
    return None


def _origin_slug(run, main):
    r = _git(run, main, "remote", "get-url", "origin")
    return repo_slug(r.out.strip()) if _ok(r) else None


def _gh(run, main, slug, branch, tip, short):
    """"merged", "no", or "unknown" (an error, a timeout, no PR, bad JSON, or no gh: no answer). `gh` is
    told the repository (`--repo`); GH_REPO and GH_HOST never choose another one."""
    env = {k: v for k, v in handoff._env().items() if k not in ("GH_REPO", "GH_HOST")}
    r = run(["gh", "pr", "view", branch, "--repo", slug, "--json", "state,headRefOid,baseRefName"], GH_TIMEOUT,
            cwd=main, env=env)
    if not _ok(r):
        return "unknown"
    try:
        d = json.loads(r.out)
    except (ValueError, RecursionError):
        return "unknown"
    if not isinstance(d, dict):
        return "unknown"
    ok = d.get("state") == "MERGED" and d.get("headRefOid") == tip and d.get("baseRefName") == short
    return "merged" if ok else "no"


def _gh_due(gh_at, now):
    """Whether `gh` may be asked: no `gh_at`, a bad one, one in the future, or one GH_EVERY_S ago."""
    if not isinstance(gh_at, (int, float)) or isinstance(gh_at, bool):
        return True
    return not 0 <= now - gh_at < GH_EVERY_S


def facts(state, entry, project, run, now, lead_free, patterns=TASK_WORKTREE_DISPOSABLE):
    """The Facts for `decide`, in two stages so `gh` runs only when needed: rules 1-6 first; then, only
    when that says "not merged", ancestry; then, only when ancestry does not prove it, `gh`. `gh` is
    asked at most once per GH_EVERY_S per entry: a call sets `entry["gh_at"] = now` (the caller saves
    it), and between calls `gh` is "unknown"."""
    f = _facts1(state, entry, project, run, now, lead_free)
    verdict = decide(f, patterns)
    old_empty = verdict == ("keep", "no commits yet") and f.now - f.created >= EMPTY_MAX_S
    if verdict != ("keep", "not merged") and not old_empty:
        return f
    main = project.main_worktree
    a = _git(run, main, "merge-base", "--is-ancestor", f.branch_tip, f.default_ref)
    if _ok(a):
        return f._replace(ancestor=True)
    if a.rc != 1 or a.timed_out:
        return f._replace(probe_failed="ancestry")
    if old_empty or "base_ref" in entry or not _gh_due(entry.get("gh_at"), now):
        return f  # a task made from a local branch is merged only when that branch holds it
    slug = _origin_slug(run, main)
    if slug is None:  # gh could answer for another repository: no answer
        return f
    entry["gh_at"] = now
    return f._replace(gh=_gh(run, main, slug, f.branch, f.branch_tip, _short(f.default_ref)))


def _actionable(reason):
    return reason in NO_DEFAULTS + (SUBMODULES, FLAGGED) or \
        reason.startswith(("ignored file ", "HEAD is not on ", "could not check: ", UNLISTED))


def _forget(state, rec, cur, key, runner):
    """Drop the entry only. An admin dir is never deleted here: its index and HEAD reflog can hold the only
    reference to a commit, and git's own prune (with its expiry) owns that cleanup."""
    runner.write_pin(state, key, None)
    rec.entries.remove(cur)
    rec.save()


def _finish(state, rec, cur, key, config, runner):
    runner.write_pin(state, key, None)
    rec.entries.remove(cur)
    rec.save()
    log_event(config, {"phase": "removed", "id": cur["id"]})


def _settle_locked(state, rec, cur, project, run, now, config, lead_free, key):
    """(kind, reason, show) for one entry, under the record lock and its lead lock."""
    from . import runner
    main, path, branch = project.main_worktree, cur["path"], cur["branch"]
    if cur["phase"] != "active":
        if _gone(path) and cur["tip"] is not None:
            if not _branch_free(run, main, branch) or not _still_in_base(run, main, cur, cur["tip"]):
                return None, None, False  # checked out in a listed worktree, or no longer in its local base
            d = _git(run, main, "update-ref", "-d", "refs/heads/" + branch, cur["tip"])
            if _ok(d):
                _finish(state, rec, cur, key, config, runner)
                return None, None, False
            v = _git(run, main, "rev-parse", "-q", "--verify", "refs/heads/" + branch)
            if v.rc == 1 and not v.timed_out and not v.out.strip():  # the branch is proven gone
                _forget(state, rec, cur, key, runner)
            return None, None, False  # the branch moved, or git failed: kept, quietly
        if _absent(path):
            if cur.get("partial") is True and cur["phase"] == "removing":
                return "kept", "could not check: folder", True
            if _gone_or_parent(path):  # <main>.bw/ is gone: forget the entry; the branch stays
                _forget(state, rec, cur, key, runner)
            return None, None, False
        if cur.get("partial") is True and cur["phase"] == "removing":
            return "kept", f"partly removed; copy what you need from {tilde(path)}, then delete the folder", True
        cur["phase"], cur["tip"] = "active", None  # its folder is still there: judge it again
        cur.pop("partial", None)
        rec.save()

    patterns = _patterns(config)
    gh_at = cur.get("gh_at")
    f = facts(state, cur, project, run, now, lead_free, patterns)
    if cur.get("gh_at") != gh_at:
        rec.save()
    verdict, reason = decide(f, patterns)
    if verdict == "drop":
        _forget(state, rec, cur, key, runner)
        return "dropped", reason, False
    if verdict == "keep":
        return "kept", reason, _actionable(reason)

    tip = f.branch_tip
    env = handoff._env()
    off = handoff._filter_off(path, env)
    if off is None:
        return "kept", "could not check: filters", True
    env.update(off)
    why = _recheck(run, cur, f, env, patterns)
    if why is None and not _still_in_base(run, main, cur, tip):
        why = "changed during the check"
    if why is not None:
        return "kept", why, _actionable(why)
    cur["phase"], cur["tip"] = "removing", tip
    rec.save()
    r = _git(run, main, "worktree", "remove", path, env=env, timeout=GIT_LONG_TIMEOUT)
    if not _ok(r):
        why = _first_line(r.err) or f"git worktree remove failed: exit {r.rc}"
        if not r.timed_out and _untouched(run, main, cur):  # a refusal: git deleted nothing
            cur["phase"], cur["tip"] = "active", None
            cur.pop("partial", None)
            rec.save()
            return "kept", why, True
        cur["partial"] = True  # git may have deleted part of the folder: keep the phase and the tip
        rec.save()
        if r.timed_out:
            return "kept", f"git worktree remove timed out after {GIT_LONG_TIMEOUT} s", ONCE
        return "kept", why, True
    cur["phase"] = "branch-pending"
    rec.save()
    if _branch_free(run, main, branch) and _still_in_base(run, main, cur, tip):
        d = _git(run, main, "update-ref", "-d", "refs/heads/" + branch, tip)
        if _ok(d):
            _finish(state, rec, cur, key, config, runner)
    return "removed", reason, True


def _untouched(run, main, cur):
    """True when a failed `git worktree remove` provably deleted nothing: git still lists the folder, its git
    dir is the entry's admin dir, and the marker matches. Any failed check is False (partly removed)."""
    r = _git(run, main, "worktree", "list", "--porcelain", "-z")
    if not _ok(r) or not _listed(r.out, cur["path"]) or not _same_git_dir(run, cur):
        return False
    m, unreadable = _read_marker(cur["admin"])
    return not unreadable and isinstance(m, dict) and m.get("id") == cur["id"] and m.get("base") == cur["base"]


def _head_recheck(run, cur, f):
    """None when HEAD is still on the branch at the judged tip and no git operation is under way; else the
    keep reason."""
    path, branch = cur["path"], cur["branch"]
    h = _git(run, path, "symbolic-ref", "-q", "HEAD")
    if not _ok(h):
        return f"HEAD is not on {branch}" if h.rc == 1 and not h.timed_out else "could not check: HEAD"
    if h.out.strip() != "refs/heads/" + branch:
        return f"HEAD is not on {branch}"
    t = _git(run, path, "rev-parse", "-q", "--verify", "HEAD")
    if not _ok(t):
        return "could not check: HEAD"
    if t.out.strip() != f.branch_tip:
        return "changed during the check"
    for name in OPS:
        try:
            os.lstat(os.path.join(cur["admin"], name))
            return "a git operation is in progress"
        except FileNotFoundError:
            pass
        except OSError:
            return "could not check: git operation"
    return None


def _still_in_base(run, main, cur, tip):
    """For a task made from a local branch (`base_ref`): that branch still holds `tip` (the user may have
    undone a merge since the facts). True for any other entry: its removal rules are unchanged."""
    if "base_ref" not in cur:
        return True
    return _ok(_git(run, main, "merge-base", "--is-ancestor", tip, cur["base_ref"]))


def _recheck(run, cur, f, env, patterns):
    """None when the worktree is still what the facts said right before `git worktree remove`; else the
    keep reason. The scans and the identity check run again: a file made since then is never deleted."""
    dirty, ignored, subs, flagged, failed = _scan(run, cur["path"], env)
    if failed:
        return "could not check: " + failed[0]
    head = _head_recheck(run, cur, f)
    if head is not None:
        return head
    if not _same_git_dir(run, cur):  # the identity last: nothing slow runs between it and the remove
        return "marker does not match"
    m, unreadable = _read_marker(cur["admin"])
    if unreadable:
        return "could not check: marker"
    if not isinstance(m, dict) or m.get("id") != cur["id"] or m.get("base") != cur["base"]:
        return "marker does not match"
    now = (dirty, set(ignored), subs, flagged)
    if now == (f.dirty, set(f.ignored), f.submodules, f.flagged):
        return None
    verdict, reason = decide(f._replace(dirty=dirty, ignored=ignored, submodules=subs, flagged=flagged), patterns)
    return reason if verdict == "keep" else "changed during the check"


def _settle(state, entry, project, run, now, config, gate):
    """(kind, reason, show): kind is "removed", "kept", "dropped", or None. Never raises; with `gate`,
    an actionable keep reason shows at most once per NOTICE_S per entry (`shown` in the entry)."""
    try:
        from . import runner
        tid = entry.get("id")
        with Record(state, project.common_dir) as rec:
            cur = next((e for e in rec.entries if isinstance(e, dict) and e.get("id") == tid), None)
            if cur is None or not usable(cur) or cur["branch"] != "bw/" + cur["id"] or \
                    not os.path.isabs(cur["path"]) or not os.path.isabs(cur["admin"]):
                return None, None, False
            key = worktree_key(cur["path"])
            lock = runner.Lock(state, key)
            try:
                if not lock.acquire():  # a lead runs: change nothing, not even a gone folder's entry
                    return "kept", "a lead runs", False
                kind, reason, show = _settle_locked(state, rec, cur, project, run, now, config, True, key)
                if kind == "kept" and show is True and gate:  # ONCE: the event itself, never throttled
                    shown = cur.get("shown")
                    if isinstance(shown, (int, float)) and not isinstance(shown, bool) and now - shown < NOTICE_S:
                        show = False
                    else:
                        cur["shown"] = now
                        rec.save()
                return kind, reason, show
            finally:
                os.close(lock.fd)
    except Exception:  # a failure keeps the entry; never stops bw start or bw lead
        return None, None, False


def _line(path, kind, reason, show):
    if kind == "removed":
        return f"removed task worktree {tilde(path)} ({reason})"
    if kind == "kept" and show:
        return f"kept task worktree {tilde(path)} ({reason})"
    return None


def remove_if_done(state, entry, project, run, now, config) -> Optional[str]:
    """Judge one entry under the record lock and its lead lock, and remove it when spec §4 allows.
    Returns the line for a removal, an actionable keep reason, or None. Never raises."""
    return _line(entry.get("path", ""), *_settle(state, entry, project, run, now, config, gate=False))


def sweep(state, project, run, now, config, skip) -> list:
    """Every entry of the repo except those whose folder is, or holds, a path in `skip`; the lines to print."""
    try:
        skip = {os.path.realpath(p) for p in skip}
        lines = []
        for e in read_entries(state, project.common_dir):
            real = os.path.realpath(e["path"])
            if any(p == real or p.startswith(real.rstrip(os.sep) + os.sep) for p in skip):
                continue
            line = _line(e["path"], *_settle(state, e, project, run, now, config, gate=True))
            if line:
                lines.append(line)
        return lines
    except Exception:
        return []


def _own_entry(state, project):
    real = os.path.realpath(project.worktree)
    return next((e for e in read_entries(state, project.common_dir) if os.path.realpath(e["path"]) == real), None)


def is_task(state, project, run) -> Optional[dict]:
    """The entry for `project.worktree` when the record, the marker, and the folder's git dir agree and
    HEAD is on the entry's branch, else None."""
    try:
        e = _own_entry(state, project)
        if e is None or e["phase"] != "active" or not marker_matches(e) or not _same_git_dir(run, e):
            return None
        h = _git(run, project.worktree, "symbolic-ref", "-q", "HEAD")
        if not _ok(h) or h.out.strip() != "refs/heads/" + e["branch"]:
            return None
        return dict(e)
    except Exception:
        return None


def on_exit(state, project, run, config, say, now=None):
    """At `bw lead` exit: judge the lead's own worktree when it is in the record, and tell the user
    when it was removed. Never raises."""
    try:
        now = time.time() if now is None else now
        e = _own_entry(state, project)
        if e is None:
            return
        kind, reason, _ = _settle(state, e, project, run, now, config, gate=False)
        if kind == "removed":
            say(f"bw: task worktree removed ({reason}). If a shell is in {tilde(e['path'])}, cd elsewhere.")
    except Exception:
        pass

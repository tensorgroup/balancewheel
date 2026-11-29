"""taskworktree.py — task worktrees: a second lead in a new git worktree, removed once merged.

This is the pure half: IDs and places, the removal rule (`decide`), and the per-repo record.
The git half (make, facts, removal) runs every subprocess through `run=`.
"""
import collections
import fnmatch
import hashlib
import json
import os
import secrets
import time

from .paths import locked_dir, write_json_atomic
from config import TASK_WORKTREE_DISPOSABLE  # noqa: E402,F401  (metrics/config.py; lead.paths put metrics/ on sys.path)

EMPTY_MAX_S = 86400  # an empty task worktree is removed after this many seconds
RESUME_MAX = 5  # task worktrees offered for resume, newest first
ID_DRAWS = 20
ENTRY_KEYS = ("id", "path", "admin", "branch", "base", "created", "phase", "tip", "shown")
PHASES = ("active", "removing", "branch-pending")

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


class Record:
    """The task worktrees of one repository, `<state>/worktrees/<repo_key>.json`. Every change is a
    read-modify-write inside the record lock: use it as a context manager, change `entries`, `save()`."""

    def __init__(self, state, common_dir):
        self.lock = locked_dir(os.path.join(state, "worktrees.lock.d"))
        self.path = os.path.join(state, "worktrees", repo_key(common_dir) + ".json")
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
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):  # bad UTF-8 is a ValueError too
            data = None
        if _valid(data):
            return data["entries"]
        os.replace(self.path, self.path + ".bad")  # kept aside, never overwritten in place
        return []

    def save(self):
        write_json_atomic(self.path, {"entries": self.entries})

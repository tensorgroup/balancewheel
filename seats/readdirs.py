"""readdirs.py — the other repos a seat may read (2026-12-05, `bw seat --read`, a panel's `reads`).

A read dir is a git worktree top level that a seat reads and never writes. bw grants it and its git common
dir. Each one is checked before bw runs any git in it, and again at each seat launch:

- it is an absolute path that is its own real path (no link anywhere in it), and a directory;
- it overlaps no seat secret, bw's state dir, the seat scratch root, a lead session store, or the seat
  attack root (in either direction: neither holds the other);
- git, run the safe way (`handoff._git_rc`: no hook, filter, or fsmonitor runs), names it as its own top
  level; its common dir passes the same check; and its git dir is `<dir>/.git` or a dir in
  `<common>/worktrees/` (any other layout is refused).

`bind` is the seat-side check: the pair it was given must still be what git says now, so a `.git` file
or `commondir` changed since the panel's check cannot point the grant at another repository.

On nono, a read grant is what lets a seat open the dir. On sandbox-exec a seat already reads every path
no rule denies, so there the list limits what a seat is told about, not what it can open.
"""
import os
import stat

from lead import handoff, sandbox
from seats import grants

READS_LIMIT = 4


def _scratch_root():
    """The seat scratch root as a path, without making it (a check has no side effect)."""
    return os.path.join(os.path.realpath(grants._system_temp_root()), "bw-seats")


def _overlaps(a, b) -> bool:
    a, b = a.rstrip("/") or "/", b.rstrip("/") or "/"
    return a == b or a.startswith(b + "/") or b.startswith(a + "/") or b == "/" or a == "/"


def check_dir(path, state, user_home=None) -> str:
    """`path` when it may be granted read-only to a seat; ValueError with one plain reason otherwise.
    No git runs here."""
    if not isinstance(path, str) or not path or "\0" in path or not os.path.isabs(path):
        raise ValueError("a read dir must be an absolute path")
    if "=" in path:  # `bw seat --read` takes `<dir>=<common dir>`
        raise ValueError(f"a read dir must not have '=' in its path: {path}")
    path = os.path.normpath(path)
    sandbox.check_path(path)  # no quote, backslash, or control character: a profile names it
    if os.path.realpath(path) != path:
        raise ValueError(f"a read dir must be its own real path (no symlink in it): {path}")
    try:
        st = os.stat(path)
    except OSError:
        raise ValueError(f"a read dir must exist: {path}") from None
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"a read dir must be a directory: {path}")
    home = user_home or os.path.expanduser("~")
    if path == os.path.realpath(home):
        raise ValueError("a read dir must not be the home folder")
    for secret in grants.secret_paths(home):
        if _overlaps(path, secret):
            raise ValueError(f"a read dir must not overlap the secret path {secret}")
    attack_root = os.path.realpath(os.path.expanduser(sandbox.SEAT_ATTACK_ROOT))
    run = os.path.dirname(os.path.realpath(state))
    # The seat attack's own read dir lies in its run dir (`<attack root>/run.X`, beside its state dir): the
    # grant re-allows only this run's exact paths (seats.grants, attack_run), never another run's.
    in_attack_run = os.path.dirname(run) == attack_root and path.startswith(run + "/")
    forbidden = [os.path.realpath(state), _scratch_root()] + ([] if in_attack_run else [attack_root])
    forbidden += grants.lead_store_paths(home)
    for f in forbidden:
        if _overlaps(path, f):
            raise ValueError(f"a read dir must not overlap {f}")
    return path


def resolve(path, state, user_home=None, git=None) -> dict:
    """{"worktree", "common_dir"} for the read dir `path`, after `check_dir` on it; ValueError otherwise.
    `git(worktree, *args) -> (rc, out, err)` defaults to `handoff._git_rc` (the safe way)."""
    path = check_dir(path, state, user_home)
    git = git or handoff._git_rc
    rc, out, err = git(path, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir",
                       "--git-dir")
    lines = out.split("\n") if rc == 0 else []
    if len(lines) != 3:
        raise ValueError(f"a read dir must be a git worktree: {path}")
    top, common, gitdir = (os.path.realpath(x) for x in lines)
    if top != path:
        raise ValueError(f"a read dir must be a worktree's top level (git says {top}): {path}")
    common = check_dir(common, state, user_home)
    own = os.path.join(path, ".git")
    if gitdir == own:
        # A main checkout's common dir is its own .git: a `commondir` file there could name any repository.
        if common != own:
            raise ValueError(f"a read dir's git dir names another repository (a commondir file): {path}")
    elif os.path.dirname(gitdir) == os.path.join(common, "worktrees"):
        # A linked worktree: the repository must name this worktree back, or its .git file was pointed there.
        if _back_pointer(gitdir) != own:
            raise ValueError(f"a read dir's repository does not list it as a worktree: {path}")
    else:
        raise ValueError(f"unsupported git layout for a read dir: {path}")
    return {"worktree": path, "common_dir": common}


def _back_pointer(gitdir):
    """The real path in `<common>/worktrees/<name>/gitdir` (the worktree's .git file), or None."""
    try:
        fd = os.open(os.path.join(gitdir, "gitdir"), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        text = f.read(8192).decode("utf-8", "replace").strip()
    return os.path.realpath(text) if os.path.isabs(text) else None


def user_path(p) -> str:
    """A path typed at the user's own terminal: `~` and a relative path expand, then the real path."""
    if not isinstance(p, str) or not p.strip():
        raise ValueError("a read dir must not be empty")
    return os.path.realpath(os.path.abspath(os.path.expanduser(p)))


def parse_arg(value) -> tuple:
    """`<worktree>=<common dir>` from `bw seat --read` -> (worktree, common dir). A bare dir is
    (dir, None): `bind` then takes git's answer (a user at a terminal)."""
    if not isinstance(value, str) or not value:
        raise ValueError("--read takes a directory")
    w, sep, c = value.partition("=")
    return (w, c if sep else None)


def bind(pairs, state, user_home=None, git=None) -> list:
    """The checked read dirs for a seat launch: each (worktree, common dir) resolved again now. A pair
    whose common dir differs from git's answer is refused. At most READS_LIMIT."""
    pairs = list(pairs)
    if len(pairs) > READS_LIMIT:
        raise ValueError(f"at most {READS_LIMIT} read dirs")
    out = []
    for w, c in pairs:
        r = resolve(w, state, user_home, git)
        if c is not None and os.path.normpath(c) != r["common_dir"]:
            raise ValueError(f"a read dir changed since it was checked: {r['worktree']}")
        if r not in out:
            out.append(r)
    return out


def arg(r) -> str:
    """The `bw seat --read` value for a checked read dir."""
    return f"{r['worktree']}={r['common_dir']}"

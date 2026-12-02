"""projects.py — resolve a working directory to its worktree, repository, and profile.

The profile belongs to the repository (every worktree of a repo gets it); the lock and the
handoff directory belong to the worktree (two worktrees are two independent tasks).
"""
import hashlib
import os
import stat
from collections import namedtuple
from typing import Optional

from . import proc

Project = namedtuple("Project", "worktree worktree_key common_dir main_worktree profile")


class NotARepository(ValueError):
    """`path` is not inside a git repository. `repos` are the repositories directly under it,
    most recently used first, so a caller can say which path to give instead."""

    def __init__(self, path):
        self.path = path
        super().__init__(f"not a git repository: {path}")

    @property
    def repos(self):  # read only by the help that prints them; most callers only need the message
        return child_repositories(self.path)


def child_repositories(path):
    """The git repositories one level under `path` (a `.git` file or dir), newest `.git` first."""
    try:
        names = os.listdir(path)
    except OSError:
        return []
    found = []
    for name in names:
        if name.startswith("."):
            continue
        git_entry = os.path.join(path, name, ".git")
        try:
            found.append((os.stat(git_entry).st_mtime, os.path.join(path, name)))
        except OSError:
            continue
    return [p for _, p in sorted(found, key=lambda t: (-t[0], t[1]))]


def _git(run, cwd, *args):
    r = run(["git", "-C", cwd, *args], 30)
    if r.rc != 0:
        if not os.path.exists(cwd):
            raise ValueError(f"no such directory: {cwd}")
        if not os.path.isdir(cwd):
            raise ValueError(f"not a directory: {cwd}")
        err = r.err.strip()
        if not err or "not a git repository" in err:
            raise NotARepository(cwd)
        # Another reason (for example "dubious ownership") tells the user what to fix: keep git's words.
        raise ValueError(f"git failed in {cwd}: {err}")
    return r.out


def worktree_key(worktree):
    return hashlib.sha1(os.path.realpath(worktree).encode()).hexdigest()[:12]


def _components(path):
    return [p for p in os.path.realpath(os.path.expanduser(path)).split(os.sep) if p]


def _match_profile(main_worktree, projects, default_profile):
    target = _components(main_worktree)
    best, best_len = default_profile, -1
    for key, profile in projects.items():
        parts = _components(key)
        if len(parts) > best_len and target[:len(parts)] == parts:
            best, best_len = profile, len(parts)
    return best


def resolve_project(cwd, config, run=proc.run):
    cwd = os.path.realpath(cwd)
    if _git(run, cwd, "rev-parse", "--is-bare-repository").strip() == "true":
        raise ValueError(f"bare repository not supported as a lead workspace: {cwd}")
    out = _git(run, cwd, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir").splitlines()
    if len(out) < 2:
        raise NotARepository(cwd)
    worktree, common_dir = os.path.realpath(out[0]), os.path.realpath(out[1])
    main_worktree = None
    for line in _git(run, cwd, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            main_worktree = os.path.realpath(line[len("worktree "):])
            break
    if not main_worktree or main_worktree == common_dir:
        raise ValueError(f"unsupported repository layout (no main worktree) for {cwd}")
    profile = _match_profile(main_worktree, config.get("projects", {}), config.get("default_profile"))
    return Project(worktree, worktree_key(worktree), common_dir, main_worktree, profile)


def _inside(path, root):
    if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
        return True
    if not os.path.exists(root):
        return False
    cur = path
    while True:
        try:
            if os.path.exists(cur) and os.path.samefile(cur, root):
                return True
        except OSError:
            pass
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def _read_regular_line(path):
    """Read the first stripped line of a regular file (never blocking on a FIFO/socket/device)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as e:
        return None, f"could not open {path}: {e}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"git metadata at {path} is not a regular file"
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            fd = -1  # owned by f now
            return f.readline().strip(), None
    except (OSError, UnicodeDecodeError) as e:
        return None, f"could not read {path}: {e}"
    finally:
        if fd >= 0:
            os.close(fd)


def _git_common_dir(path):
    """`(common_dir, error)` for the checkout holding `path`, read from `.git` with no subprocess.
    Returns `(None, None)` when `path` is outside any git checkout, and `(None, reason)` when
    `.git` metadata exists but cannot be read, parsed, or resolved to an accessible directory."""
    cur = os.path.realpath(path)
    if not os.path.isdir(cur):
        cur = os.path.dirname(cur)
    while True:
        dot = os.path.join(cur, ".git")
        if os.path.exists(dot) or os.path.islink(dot):
            if os.path.isdir(dot):
                gitdir = os.path.realpath(dot)
            else:
                line, err = _read_regular_line(dot)
                if err:
                    return None, err
                if not line.startswith("gitdir:"):
                    return None, f"unrecognized git metadata at {dot}"
                raw = line[len("gitdir:"):].strip()
                if not raw:
                    return None, f"empty gitdir at {dot}"
                gitdir = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(cur, raw))
            if not (os.path.isdir(gitdir) and os.access(gitdir, os.R_OK | os.X_OK)):
                return None, f"gitdir {gitdir} is not an accessible directory"
            commondir = os.path.join(gitdir, "commondir")
            if os.path.exists(commondir) or os.path.islink(commondir):
                rel, err = _read_regular_line(commondir)
                if err:
                    return None, err
                if not rel:
                    return None, f"empty commondir at {commondir}"
                common = os.path.realpath(rel if os.path.isabs(rel) else os.path.join(gitdir, rel))
                if not (os.path.isdir(common) and os.access(common, os.R_OK | os.X_OK)):
                    return None, f"commondir {common} is not an accessible directory"
                return common, None
            return gitdir, None
        parent = os.path.dirname(cur)
        if parent == cur:
            return None, None
        cur = parent


def refuse_inside(project, bw_path, config_path=None) -> Optional[str]:
    """Why bw must not run against `project`, or None. bw's own code and its config (whose
    `tools.*.update`/`version` argv bw runs unsandboxed) must lie outside the target worktree and
    its common git dir, and bw's checkout must not share a git common dir with `project`: a lead
    there has write access to refs in `project.common_dir` and could edit the next `bw lead` or
    what `bw start` merges."""
    for what, p, why in (("bw", bw_path, "a lead there could edit the next `bw lead` — run bw from a "
                                          "checkout outside the target repository"),
                         ("the config", config_path, "a lead there could edit what bw runs — keep the "
                                                     "config outside the target repository")):
        if not p:
            continue
        real = os.path.realpath(p)
        for root in (project.worktree, project.common_dir):
            if _inside(real, root):
                return f"refusing: {what} ({real}) lies inside {root}; {why}"
    if bw_path:
        real = os.path.realpath(bw_path)
        bw_common, meta_err = _git_common_dir(real)
        if meta_err:
            return (f"refusing: bw ({real}) has unreadable git metadata ({meta_err}); "
                    f"cannot verify that bw is outside {project.worktree}")
        if bw_common:
            for root in (project.worktree, project.common_dir):
                if _inside(bw_common, os.path.realpath(root)):
                    return (f"refusing: bw ({real}) shares git directory {bw_common} with {project.worktree}; "
                            f"a lead there could write refs in that git directory and change what `bw start` runs — "
                            f"run bw from a separate clone")
    return None

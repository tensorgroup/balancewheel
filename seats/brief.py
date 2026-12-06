"""The shared brief a seat reads at the start of a new session.

bw builds it outside the sandbox, from a worktree that a lead could write. So every git call
runs the safe way (`lead.handoff._git_rc`) and adds --no-ext-diff --no-textconv, and every file
opens with O_NOFOLLOW as a regular file. The brief is cached by a key of everything it shows.
"""
import hashlib
import os
import stat

from lead.handoff import _git_rc

HEAD_LINES = 80
DIFF_LINES = 3000
DIFF_BYTES = 256 * 1024
CALLERS_PER_FILE = 5
MIN_STEM = 4
GENERIC_STEMS = {"index", "utils", "util", "types", "init", "__init__", "main",
                 "config", "common", "helpers", "setup", "test", "tests"}
FILE_BYTES = 64 * 1024
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
READ_NEXT = ("docs/architecture.md", "ARCHITECTURE.md", "README.md")
NO_BASE = "base unknown; diff against HEAD"
DIFF_FLAGS = ("--no-ext-diff", "--no-textconv")
BRIEF_FORMAT = "3"  # in the cache key: a change to what a brief shows rebuilds every cached brief
OTHER_STAT_LINES = 40  # diffstat lines per other repo


def _out(target, *args, failed=None):
    """stdout when git succeeds, else None. Status 1 is git's "no such ref or base" answer; any other
    failure is also added to `failed`, so a brief built on it is never cached."""
    rc, out, err = _git_rc(target, *args)
    if rc == 0:
        return out
    if rc != 1 and failed is not None:
        failed.append(f"(git {args[0]} failed: {err[:200]})")
    return None


def _run(target, *args):
    """(ok, text): stdout when git succeeds, else its error line."""
    rc, out, err = _git_rc(target, *args)
    return (True, out) if rc == 0 else (False, f"(git {args[0]} failed: {err[:200]})")


def _a_ref(ref) -> bool:
    """A ref name bw may pass to git: under refs/, no option, no space or control character."""
    return ref.startswith("refs/") and all(c.isprintable() and not c.isspace() for c in ref) and ".." not in ref


def resolve_base(target, failed=None):
    """merge-base(first of origin/HEAD's target, main, master; HEAD), or None. A git failure other
    than "not found" goes to `failed`."""
    candidates = []
    ref = _out(target, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", failed=failed)
    if ref and _a_ref(ref):  # a hand-written symref may hold any text, an option too
        candidates.append(ref)
    candidates += ["refs/heads/main", "refs/heads/master"]
    for cand in candidates:
        if _out(target, "rev-parse", "--verify", "-q", cand + "^{commit}", failed=failed) is None:
            continue
        base = _out(target, "merge-base", cand, "HEAD", failed=failed)
        if base:
            return base
    return None


def safe_paths(target, paths):
    """Each path relative to `target`; ValueError names the first that resolves outside it."""
    root = os.path.realpath(target)
    result = []
    for p in paths:
        if any(ord(c) < 32 or ord(c) == 127 for c in p):
            raise ValueError(f"control character in path: {p!r}")
        real = os.path.realpath(os.path.join(root, p))
        if real != root and not real.startswith(root + os.sep):
            raise ValueError(f"path outside the target: {p}")
        rel = os.path.relpath(real, root)
        if rel == ".":
            raise ValueError(f"path is the target itself: {p}")
        result.append(rel)
    return result


def _read_file(path):
    """Text of a regular file (no symlink), up to FILE_BYTES; None otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NONBLOCK: a FIFO must not hang the open
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            return f.read(FILE_BYTES).decode("utf-8", "replace")
    finally:
        os.close(fd)


def _first_existing(target, names):
    for name in names:
        if _read_file(os.path.join(target, name)) is not None:
            return name
    return None


def _sha(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _cap_diff(diff):
    lines = diff.split("\n")
    cut = None
    if len(lines) > DIFF_LINES:
        lines, cut = lines[:DIFF_LINES], DIFF_LINES
    text = "\n".join(lines)
    raw = text.encode("utf-8", "replace")
    if len(raw) > DIFF_BYTES:
        text = raw[:DIFF_BYTES].decode("utf-8", "replace")
        cut = len(text.split("\n"))
    if cut is not None:
        text += f"\n[cut at {cut} lines — open the rest from the stat]"
    return text


def _callers(target, changed):
    lines, seen = [], set()
    for name in changed:
        stem = os.path.splitext(os.path.basename(name))[0]
        if len(stem) < MIN_STEM or stem.lower() in GENERIC_STEMS or stem in seen:
            continue
        seen.add(stem)
        hits = (_out(target, "grep", "-l", "-z", "-w", "-e", stem) or "").split("\0")
        hits = [h for h in hits if h and h != name][:CALLERS_PER_FILE]
        if hits:
            lines.append(f"- {stem}: " + ", ".join(hits))
    return lines


def other_repo(worktree, failed):
    """(the brief's lines for one other repo, its cache-key text). Only committed history is read: the
    branch, HEAD, and `git diff --stat <origin/HEAD>...HEAD` (no work-tree diff, so no clean filter runs)."""
    branch = _out(worktree, "symbolic-ref", "-q", "--short", "HEAD", failed=failed) or "(detached)"
    head = _out(worktree, "rev-parse", "--verify", "-q", "HEAD^{commit}", failed=failed) or "unborn"
    base = _out(worktree, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", failed=failed)
    if base and not (base.startswith("refs/remotes/") and _a_ref(base)):
        base = None  # a hand-written symref may hold any text, an option too: never pass it to git
    sha = base and _out(worktree, "rev-parse", "--verify", "-q", "--end-of-options", base + "^{commit}", failed=failed)
    if not sha:
        base = None  # a stale origin/HEAD: no base, and the brief can still be cached
    stat_text = ""
    if base and head != "unborn":
        mb = _out(worktree, "merge-base", sha, head, failed=failed)  # two SHAs: no text from the repo
        if mb:
            stat_text = _out(worktree, "diff", *DIFF_FLAGS, "--stat", mb, head, "--", failed=failed) or ""
    lines = stat_text.split("\n") if stat_text else []
    if len(lines) > OTHER_STAT_LINES:
        lines = lines[:OTHER_STAT_LINES] + [f"… {len(lines) - OTHER_STAT_LINES} more"]
    name = base.rsplit("/", 1)[-1] if base else ""
    if not base or head == "unborn":
        note = " (no base to compare)"
    else:
        note = f", changes against {name}:" if lines else f", no committed changes against {name}"
    # The real path: a seat with its own HOME would read `~` as its own home folder.
    body = [f"- {worktree} — branch {branch}, HEAD {head[:12]}{note}"] + [f"      {ln}" for ln in lines]
    return body, "\0".join([worktree, branch, head, base or "", _sha(stat_text)])


def build(state, target, paths=(), reads=()):
    """Path of the cached brief for this target, built if absent. `reads`: the checked other repos
    (each {"worktree", ...}); each gets a line and a diffstat, and is in the cache key.

    A brief with a failed git call is written beside the cache, not in it, so the next call retries."""
    paths = sorted(safe_paths(target, paths))
    failed = []
    base = resolve_base(target, failed)
    head = _out(target, "rev-parse", "--verify", "-q", "HEAD^{commit}", failed=failed)
    ref = base or head

    def section(empty, *args):
        if not ref and args[0] == "diff":
            return empty
        ok, text = _run(target, *args)
        if not ok:
            failed.append(text)
            return text
        return text or empty

    diff = section("", "diff", *DIFF_FLAGS, *([ref] if ref else []))
    untracked = section("", "ls-files", "-z", "--others", "--exclude-standard").replace("\0", "\n").strip()
    # The instruction and read-next files are in the key by content: an untracked or ignored one
    # changes no diff, and its edit must still rebuild the brief.
    shown = [_sha(_read_file(os.path.join(target, n)) or "") for n in INSTRUCTION_FILES + READ_NEXT]
    others = [other_repo(r["worktree"], failed) for r in reads or () if isinstance(r, dict) and r.get("worktree")]
    key = hashlib.sha256("\n".join([
        BRIEF_FORMAT, os.path.realpath(target), base or "none", head or "unborn", _sha(diff), _sha(untracked),
        "\0".join(paths), *shown, *[k for _, k in others]]).encode()).hexdigest()[:16]
    out_dir = os.path.join(state, "seats", "briefs")
    path = os.path.join(out_dir, key + ".md")
    if os.path.isfile(path):
        return path

    parts = []
    name = _first_existing(target, INSTRUCTION_FILES)
    if name:
        body = _read_file(os.path.join(target, name)) or ""
        parts.append(f"## Instructions (head of {name})\n\n" + "\n".join(body.split("\n")[:HEAD_LINES]))
    pointer = _first_existing(target, READ_NEXT)
    if pointer:
        parts.append(f"## Read next\n\n- {pointer}")
    if paths:
        parts.append("## Start with\n\n" + "\n".join(f"- {p}" for p in paths))
    parts.append("## Base\n\n" + (base or NO_BASE))
    parts.append("## Diff stat\n\n" + (section("(no changes)", "diff", *DIFF_FLAGS, "--stat", ref) if ref else "(no changes)"))
    parts.append("## Diff\n\n" + (_cap_diff(diff) if diff and not diff.startswith("(git ") else (diff or "(no changes)")))
    parts.append("## Untracked files\n\n" + (untracked or "(none)"))
    if others:
        parts.append("## Other repos (read only; open files there only to check a claim)\n\n"
                     + "\n".join(ln for body, _ in others for ln in body))
    changed = section("", "diff", *DIFF_FLAGS, "-z", "--name-only", ref) if ref else ""
    names = [c for c in changed.split("\0") if c] if not changed.startswith("(git ") else []
    callers = _callers(target, names)
    parts.append("## Direct callers (a starting point from git grep, not a call graph)\n\n"
                 + ("\n".join(callers) if callers else "(none)"))

    if failed:
        path = os.path.join(out_dir, key + ".failed.md")  # not a cache hit: the next call retries
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n\n".join(parts) + "\n")
    os.replace(tmp, path)
    return path

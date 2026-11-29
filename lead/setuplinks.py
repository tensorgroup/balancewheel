"""setuplinks.py — `bw setup skills` and `bw setup commands`: links from this clone into the home.

`bw setup skills` makes one link per user skill into the home skill dirs. `bw setup commands` links `bw` and
`bw-statusline` into ~/.local/bin. Both own their link step and share one record (`links.json` in the state
dir), read and written under the state dir's lock. A link is recorded only when it is an absolute link to
the source's real path, so cleanup can check it later. When the clone holds no skills, cleanup is skipped: a
broken clone must not remove every recorded link. It decides what a path is (`lstat`, `readlink`) before it
follows it, refuses a symlinked parent, a real directory, a foreign link, a symlink anywhere in a source
skill (a dangling one too), and a source that leaves the clone, and removes only a link it recorded itself.

A path can change between the check and the unlink. That race is accepted: the linker runs in the user's
own home, and by design nothing else writes there at the same time."""
import contextlib
import os

from lead import paths
from lead.paths import ConfigError, locked_dir, read_json, write_json_atomic  # noqa: F401  (ConfigError re-exported)
import config  # noqa: E402  (metrics/config.py; lead.paths put metrics/ on sys.path)

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SKILL_DIRS = (".claude/skills", ".agents/skills")
LINKS_FILE = "links.json"
PREFIX = "bw setup skills: "
COMMANDS = ("bw", "bw-statusline")
BIN_DIR = ".local/bin"
CMD_PREFIX = "bw setup commands: "


def resolve_state(home):
    """BW_STATE_DIR; else the config's state_dir when a config file exists; else the default."""
    env = os.environ.get("BW_STATE_DIR")
    if env:
        return os.path.realpath(env)
    if os.path.exists(config.config_path()):
        return os.path.realpath(paths.load_config()["state_dir"])
    return os.path.join(home, ".local", "state", "balancewheel")


def find_skills(root):
    base = os.path.join(root, "skills")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    return [n for n in names
            if os.path.isdir(os.path.join(base, n)) and os.path.isfile(os.path.join(base, n, "SKILL.md"))]


def _inside(path, real_root):
    r = os.path.realpath(path)
    return r == real_root or r.startswith(real_root + os.sep)


def dangling_skills(root):
    """Each entry under <root>/skills that is a symlink find_skills skips: a link to nothing, or to no skill."""
    base = os.path.join(root, "skills")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    found = set(find_skills(root))
    return [n for n in names if n not in found and os.path.islink(os.path.join(base, n))]


def source_problem(root, name):
    """Why a skill cannot be linked, or None. A symlink anywhere inside it is refused, whatever it points at: a
    link that stays in the clone today can be pointed out of it later, and a skill never needs one."""
    d = os.path.join(root, "skills", name)
    if os.path.islink(d):
        return "a symlink"
    real_root = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(d, followlinks=False):
        for entry in dirnames + filenames:
            p = os.path.join(dirpath, entry)
            if os.path.islink(p):
                return f"{os.path.relpath(p, d)} is a symlink"
            if not _inside(p, real_root):
                return f"{os.path.relpath(p, d)} resolves outside the clone"
    return None


def parent_problem(home, rel):
    """Walk <home>/<first> down to <home>/<rel>; a link or a non-directory anywhere is a problem."""
    cur = home
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        try:
            os.lstat(cur)
        except FileNotFoundError:
            return None  # nothing below a missing parent exists either; it is made later
        except OSError as e:
            return f"{cur} cannot be read: {e.strerror}"
        if os.path.islink(cur):
            return f"{cur} is a symlink; move it aside or link by hand"
        if not os.path.isdir(cur):
            return f"{cur} is not a directory"
    return None


def _load_records(state):
    """(records, ok). ok is False when links.json exists but does not hold a record."""
    f = os.path.join(state, LINKS_FILE)
    if not os.path.lexists(f):
        return {}, True
    obj = read_json(f, None)
    links = obj.get("links") if isinstance(obj, dict) else None
    if not isinstance(links, dict):
        return {}, False
    return {k: v for k, v in links.items() if isinstance(k, str) and isinstance(v, str)}, True


def _link_path(path, src, check, records, say, not_link_msg):
    """One path's states table. Returns True when the path is a failure."""
    if os.path.islink(path):
        if os.path.realpath(path) == src:
            if os.readlink(path) == src:
                if not check:
                    records[path] = src
                say(f"ok {path}")
            else:
                say(f"ok {path} (not recorded: not an absolute link to {src})")
            return False
        say(f"refusing {path}: links to {os.readlink(path)}; move it aside to link {os.path.basename(path)}")
        return True
    if os.path.lexists(path):
        say(f"refusing {path}: {not_link_msg}")
        return True
    if check:
        say(f"would link {path}")
        return True
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(src, path)
    except OSError as e:
        say(f"cannot link {path}: {e.strerror}")
        return True
    records[path] = src
    say(f"linked {path} -> {src}")
    return False


def _cleanup(records, safe_dirs, real_base, still_there, check, say):
    """Forget replaced records; remove a recorded link whose target is gone. Returns True on a failure."""
    failed = False
    for path in sorted(records):
        target = records[path]
        if os.path.dirname(path) not in safe_dirs:
            continue  # another home, or a parent we refused: leave the record and the path alone
        if not (os.path.islink(path) and os.readlink(path) == target):
            del records[path]  # replaced or gone: forget it, never touch it
            continue
        if still_there(target):
            continue
        if os.path.realpath(os.path.dirname(target)) != real_base:
            continue
        if check:
            say(f"stale link {path}")
            failed = True
        else:
            try:
                os.unlink(path)
            except OSError as e:
                say(f"cannot remove {path}: {e.strerror}")
                failed = True
                continue
            del records[path]
            say(f"removed stale link {path}")
    return failed


def _save_records(state, records, say):
    try:
        os.makedirs(state, mode=0o700, exist_ok=True)
        write_json_atomic(os.path.join(state, LINKS_FILE), {"v": 1, "links": records})
    except OSError as e:
        say(f"cannot write {os.path.join(state, LINKS_FILE)}: {e.strerror}")
        return True
    return False


def link_skills(root=ROOT, home=None, state=None, check=False):
    """Returns (code, lines): code 0 when every skill is linked and nothing is stale, else 1."""
    home = home or os.path.expanduser("~")
    state = state or resolve_state(home)
    out = []
    failed = False

    def say(msg):
        out.append(PREFIX + msg)

    skills_dir = os.path.join(root, "skills")
    if os.path.islink(skills_dir):
        say(f"refusing {skills_dir}: a symlink")
        say(f"source {skills_dir}")
        return 1, out
    names = find_skills(root)
    if not names:
        say(f"no skills under {skills_dir}")
        say(f"source {skills_dir}")
        return 1, out
    for name in dangling_skills(root):
        say(f"refusing skill {name}: a symlink that is not a skill")
        failed = True
    lock = _records_lock(state, check, say)
    if lock is None:
        say(f"source {skills_dir}")
        return 1, out
    with lock:
        failed |= _link_skills(root, home, state, check, names, skills_dir, say)
    say(f"source {skills_dir}")
    return (1 if failed else 0), out


def _records_lock(state, check, say):
    """The state dir's lock around a read-modify-write of links.json, already taken, or None after one
    "cannot write" line when the state dir cannot hold it (unwritable, or a file at its path): the same line
    and exit code as `_save_records`. --check writes nothing, so it takes none (taking it would make the state dir)."""
    held = contextlib.ExitStack()
    if check:
        return held
    try:
        os.makedirs(state, mode=0o700, exist_ok=True)
        held.enter_context(locked_dir(os.path.join(state, "links.lock.d")))  # both setup commands update the same file
    except OSError as e:
        say(f"cannot write {os.path.join(state, LINKS_FILE)}: {e.strerror or e}")
        return None
    return held


def _link_skills(root, home, state, check, names, skills_dir, say):
    failed = False
    records, records_ok = _load_records(state)
    start = dict(records)
    if not records_ok:
        say(f"warning: {os.path.join(state, LINKS_FILE)} is not a valid record; ignoring it and leaving it as it is")

    usable = []
    for name in names:
        problem = source_problem(root, name)
        if problem:
            say(f"refusing skill {name}: {problem}")
            failed = True
        else:
            usable.append(name)

    open_dirs = []
    for d in SKILL_DIRS:
        problem = parent_problem(home, d)
        if problem:
            say(f"refusing {os.path.join(home, d)}: {problem}")
            failed = True
        else:
            open_dirs.append(d)

    for d in open_dirs:
        for name in usable:
            path = os.path.join(home, d, name)
            src = os.path.realpath(os.path.join(skills_dir, name))
            failed |= _link_path(path, src, check, records, say,
                                 f"not a link; move it aside to link {name}")

    real_skills = os.path.realpath(skills_dir)
    safe_dirs = {os.path.join(home, d) for d in open_dirs}
    failed |= _cleanup(records, safe_dirs, real_skills,
                       lambda t: os.path.isfile(os.path.join(t, "SKILL.md")), check, say)

    if not check and records_ok and records != start:
        failed |= _save_records(state, records, say)
    return failed


def link_commands(root=ROOT, home=None, state=None, check=False):
    """Returns (code, lines): `bw` and `bw-statusline` linked into <home>/.local/bin. Never replaces a file."""
    home = home or os.path.expanduser("~")
    state = state or resolve_state(home)
    out = []
    failed = False

    def say(msg):
        out.append(CMD_PREFIX + msg)

    bin_dir = os.path.join(root, "bin")
    if os.path.islink(bin_dir):
        say(f"refusing {bin_dir}: a symlink")
        say(f"source {bin_dir}")
        return 1, out
    usable = []
    for name in COMMANDS:
        f = os.path.join(bin_dir, name)
        if os.path.islink(f):  # the rule for a skill: a link, even into the clone, is never a source
            say(f"refusing command {name}: a symlink")
            failed = True
        elif not os.path.isfile(f):
            say(f"refusing command {name}: {f} is missing")
            failed = True
        else:
            usable.append(name)
    if not usable:
        say(f"source {bin_dir}")
        return 1, out
    lock = _records_lock(state, check, say)
    if lock is None:
        say(f"source {bin_dir}")
        return 1, out
    with lock:
        failed |= _link_commands(home, state, check, usable, bin_dir, say)
    say(f"source {bin_dir}")
    return (1 if failed else 0), out


def _link_commands(home, state, check, usable, bin_dir, say):
    failed = False
    records, records_ok = _load_records(state)
    start = dict(records)
    if not records_ok:
        say(f"warning: {os.path.join(state, LINKS_FILE)} is not a valid record; ignoring it and leaving it as it is")

    problem = parent_problem(home, BIN_DIR)
    open_dir = None
    if problem:
        say(f"refusing {os.path.join(home, BIN_DIR)}: {problem}")
        failed = True
    else:
        open_dir = os.path.join(home, BIN_DIR)
        for name in usable:
            failed |= _link_path(os.path.join(open_dir, name), os.path.realpath(os.path.join(bin_dir, name)),
                                 check, records, say, "not a link; another program may own it; move it aside or link it by hand")

    failed |= _cleanup(records, {open_dir} if open_dir else set(), os.path.realpath(bin_dir),
                       os.path.exists, check, say)
    if not check and records_ok and records != start:
        failed |= _save_records(state, records, say)
    return failed

"""instructions.py — `bw setup instructions`: one set of user instructions for every lead runtime.

Each runtime reads its own user-level instructions file (Codex `~/.codex/AGENTS.md`, pi
`~/.pi/agent/AGENTS.md`, Kimi `~/.kimi-code/AGENTS.md`, agy `~/.gemini/GEMINI.md`, Claude Code
`~/.claude/CLAUDE.md`), and none reads another's. This copies the user's source file (default
`~/.claude/CLAUDE.md`) into each target as a marked block:

    <!-- bw:instructions begin sha256=<hex of the body> -->
    ...the source, word for word...
    <!-- bw:instructions end -->

Text outside the block is the user's own (runtime-specific notes) and is never changed; bytes are read
and written as they are (CRLF stays CRLF). A block whose body no longer matches its recorded hash was
edited by hand: it is reported and left alone until `--force`. Anything but exactly one well-ordered
begin/end pair is "malformed" and never written, `--force` included. A source that itself holds a
marker is refused (it would nest blocks). Before bw first writes a file that exists, and before a
`--force`, the file is copied to `<state>/backups/instructions/` (mode 600, never overwriting a backup).

`bw setup instructions` adds the block (the user's consent); after that `bw start` refreshes a stale
block on its own (`refresh`), adds none, and says nothing about a runtime with no block. A target that
is the source is skipped. A write re-reads the target just before the rename and gives up when the file
changed meanwhile, so a concurrent edit is never lost."""
import hashlib
import os
import re
import tempfile
import time

DEFAULT_SOURCE = "~/.claude/CLAUDE.md"
# runtime -> (the env var that moves its home, the file name, the default home). Kimi has no env var
# here: bw's Kimi lead always runs with KIMI_CODE_HOME=~/.kimi-code (lead/runtimes.py).
RUNTIME_FILES = {
    "claude-code": ("CLAUDE_CONFIG_DIR", "CLAUDE.md", "~/.claude"),
    "codex": ("CODEX_HOME", "AGENTS.md", "~/.codex"),
    "pi": ("PI_CODING_AGENT_DIR", "AGENTS.md", "~/.pi/agent"),
    "kimi": (None, "AGENTS.md", "~/.kimi-code"),
    "agy": (None, "GEMINI.md", "~/.gemini"),
}
# a file that a runtime reads in place of its target: the block there would not be read
OVERRIDES = {"codex": "AGENTS.override.md", "pi": "AGENTS.override.md"}
SIZE_WARN = 32 * 1024  # Codex stops reading instructions past 32 KiB (project_doc_max_bytes)
# Anthropic's Claude Code memory docs: "target under 200 lines per CLAUDE.md file. Longer files consume
# more context and reduce adherence." Every lead reads the whole block in every session.
LINES_WARN = 200
PREFIX = "bw setup instructions: "
MARK = re.compile(r"^<!-- bw:instructions (begin|end)\b.*?$", re.M)
BEGIN = re.compile(r"<!-- bw:instructions begin sha256=([0-9a-f]{64}) -->\r?$", re.M)
END_LINE = "<!-- bw:instructions end -->"
NOTE = ("<!-- Copied by `bw setup instructions` from {src}. Edit that file, not this block; "
        "bw start refreshes the block. Text outside the block is yours. -->\n")
WARN_WORDS = ("edited by hand", "could not", "marker", "instead", "32 KiB", "changed while")


class Changed(Exception):
    """The target changed between bw's read and its write."""


def _expand(p, env):
    if p == "~" or p.startswith("~/"):
        p = (env.get("HOME") or os.path.expanduser("~")) + p[1:]
    return os.path.abspath(p)


def default_target(runtime, env=os.environ):
    var, name, home = RUNTIME_FILES[runtime]
    base = env.get(var) if var and env.get(var) else home
    return _expand(os.path.join(base, name), env)


def plan(config, env=os.environ):
    """(source path, [(runtime, target path)]): one target per lead runtime that has a known file, then
    the config's `targets` on top (a path replaces that runtime's target, false drops it, a runtime with
    no lead is added). A target that is the source is left out."""
    sec = config.get("instructions") or {}
    source = _expand(sec.get("source") or DEFAULT_SOURCE, env)
    runtimes = {(lead or {}).get("runtime") for lead in (config.get("leads") or {}).values()} & set(RUNTIME_FILES)
    pairs = {rt: default_target(rt, env) for rt in runtimes}
    for rt, p in (sec.get("targets") or {}).items():
        if p is False:
            pairs.pop(rt, None)
        elif isinstance(p, str):
            pairs[rt] = _expand(p, env)
    real = os.path.realpath(source)
    return source, [(rt, p) for rt, p in sorted(pairs.items()) if os.path.realpath(p) != real]


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def block(source_text, source_path):
    body = NOTE.format(src=source_path) + source_text + ("" if source_text.endswith("\n") else "\n")
    return f"<!-- bw:instructions begin sha256={_sha(body)} -->\n{body}{END_LINE}\n"


def find(text):
    """(start, end, recorded sha, body) of the one well-formed block in `text`; None when there is no
    marker; "malformed" when the markers are anything but one valid begin line followed by one end line
    (the end line may close the file without a newline)."""
    marks = list(MARK.finditer(text))
    if not marks:
        return None
    if len(marks) != 2 or marks[0].group(1) != "begin" or marks[1].group(1) != "end":
        return "malformed"
    b = BEGIN.match(text, marks[0].start())
    if not b or b.end() != marks[0].end() or marks[1].group(0).rstrip("\r") != END_LINE:
        return "malformed"
    body_start = b.end() + 1  # past the begin line's newline
    end = marks[1].end()
    if text.startswith("\r\n", end):
        end += 2
    elif text.startswith("\n", end):
        end += 1
    return marks[0].start(), end, b.group(1), text[body_start:marks[1].start()]


def status(text, want):
    """"missing", "current", "stale", "edited", or "malformed" for a target's text against the wanted block."""
    found = find(text or "")
    if found is None:
        return "missing"
    if found == "malformed":
        return "malformed"
    start, end, sha, body = found
    if _sha(body) != sha:
        return "edited"
    return "current" if text[start:end] == want else "stale"


def _read(path):
    """The file's text, bytes kept as they are (no newline translation); None when it is not there.
    Other errors (a directory, no permission, not UTF-8) raise OSError or UnicodeDecodeError."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_text_atomic(path, text, expect=False, mode=None):
    """A unique temp file next to the real file (a symlinked target is written through), then rename.
    The mode of a file that is there is kept; a new file gets `mode` or the umask's default. `expect`:
    the text bw read (None: no file); when the file no longer holds it just before the rename, Changed
    is raised and nothing is written."""
    real = os.path.realpath(path)
    try:
        keep = os.stat(real).st_mode & 0o777
    except FileNotFoundError:
        keep = mode
    if keep is None:
        um = os.umask(0)
        os.umask(um)
        keep = 0o666 & ~um
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real), prefix=f".{os.path.basename(real)}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, keep)
        if expect is not False and _read(real) != expect:
            raise Changed(real)
        os.replace(tmp, real)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _backup(state, runtime, text, now):
    d = os.path.join(state, "backups", "instructions")
    os.makedirs(d, mode=0o700, exist_ok=True)
    stem = os.path.join(d, f"{runtime}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime(now))}")
    n = 1
    while True:
        dest = f"{stem}.md" if n == 1 else f"{stem}-{n}.md"
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            n += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return dest


def _write(path, old, want, state, runtime, now, keep=False):
    """`keep`: back up the file even though it has a block (a forced replacement of a hand edit)."""
    found = find(old or "")
    if isinstance(found, tuple):
        new = old[:found[0]] + want + old[found[1]:]
        backup = _backup(state, runtime, old, now) if keep else None
    else:
        backup = _backup(state, runtime, old, now) if old is not None else None
        new = want + ("\n" + old if old else "")  # the block first: the user's own text after it reads last
    os.makedirs(os.path.dirname(os.path.realpath(path)), exist_ok=True)
    write_text_atomic(path, new, expect=old)
    return backup


def sync(config, state, check=False, force=False, add=True, env=os.environ, now=None, say=print):
    """Bring every target's block up to date. `add` False (bw start): only blocks already there are
    refreshed, and a runtime with no block is not mentioned. -> exit code: 0 all current (or brought
    current), 1 drift under --check or any problem, 2 no target applies."""
    now = time.time() if now is None else now
    source, targets = plan(config, env)
    try:
        text = _read(source)
    except (OSError, UnicodeDecodeError) as e:
        if not add:
            return 0
        say(f"{PREFIX}could not read the source {source}: {getattr(e, 'strerror', None) or e}")
        return 1
    if not add and (text is None or not targets):
        return 0  # bw start: nothing set up here, so nothing to say
    if text is None:
        say(f"{PREFIX}the source {source} does not exist; set instructions.source in the config")
        return 1
    if not targets:
        say(f"{PREFIX}no target: no lead runtime other than the source's has a known instructions file")
        return 2
    source_marked = bool(MARK.search(text))
    want = block(text, source)
    code, sized = 0, False
    for rt, path in targets:
        try:
            old = _read(path)
        except (OSError, UnicodeDecodeError) as e:
            say(f"{PREFIX}{rt}: could not read {path}: {getattr(e, 'strerror', None) or e}")
            code = 1
            continue
        st = status(old, want)
        if st == "missing" and not add:
            continue
        if source_marked:  # copying it would nest blocks
            say(f"{PREFIX}the source {source} holds a bw:instructions marker (it was a target); remove "
                f"the block from it first, then run bw setup instructions")
            return 1
        if not sized and len(text.encode("utf-8")) > SIZE_WARN:
            sized = True
            say(f"{PREFIX}{source} is over 32 KiB; Codex reads only the first 32 KiB of its instructions")
        lines = text.count("\n")
        if not sized and add and lines > LINES_WARN:
            sized = True
            say(f"{PREFIX}{source} has {lines} lines; Anthropic suggests under {LINES_WARN}, because every "
                f"lead reads all of it in every session. Move procedures into skills.")
        over = OVERRIDES.get(rt)
        if over and os.path.exists(os.path.join(os.path.dirname(path), over)):
            say(f"{PREFIX}{rt}: {over} is next to {path}; {rt} reads it instead, so the block is not read")
        if st == "current":
            if add:
                say(f"{PREFIX}{rt}: {path} is current")
            continue
        if st == "malformed":
            say(f"{PREFIX}{rt}: {path} has a broken or repeated bw:instructions marker; fix or remove the "
                f"markers by hand, then run bw setup instructions")
            code = 1
            continue
        if st == "edited" and not force:
            say(f"{PREFIX}{rt}: the block in {path} was edited by hand; edit {source} instead, "
                f"then run bw setup instructions --force")
            code = 1
            continue
        if check:
            say(f"{PREFIX}{rt}: {path} is {st}; run bw setup instructions")
            code = 1
            continue
        try:
            backup = _write(path, old, want, state, rt, now, keep=st == "edited")
        except Changed:
            say(f"{PREFIX}{rt}: {path} changed while bw was writing it; nothing written, run it again")
            code = 1
            continue
        except OSError as e:
            say(f"{PREFIX}{rt}: could not write {path}: {e.strerror or e}")
            code = 1
            continue
        verb = {"missing": "added to", "stale": "refreshed in", "edited": "replaced (--force) in"}[st]
        say(f"{PREFIX}{rt}: {source} {verb} {path}" + (f" (backup: {backup})" if backup else ""))
    return code


def refresh(config, state, env=os.environ, now=None):
    """bw start's step: refresh the blocks already there; never adds one. -> [(state, text)] lines."""
    lines = []
    try:
        sync(config, state, add=False, env=env, now=now,
             say=lambda m: lines.append(("warn" if any(w in m for w in WARN_WORDS) else "ok", m[len(PREFIX):])))
    except Exception as e:  # never the start's end
        lines.append(("warn", f"could not refresh ({type(e).__name__})"))
    return [(s, f"instructions: {t}") for s, t in lines]

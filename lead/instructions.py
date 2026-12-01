"""instructions.py — `bw setup instructions`: one set of user instructions for every lead runtime.

Each runtime reads its own user-level instructions file (Codex `~/.codex/AGENTS.md`, pi
`~/.pi/agent/AGENTS.md`, Kimi `~/.kimi-code/AGENTS.md`, agy `~/.gemini/GEMINI.md`, Claude Code
`~/.claude/CLAUDE.md`), and none reads another's. This copies the user's source file (default
`~/.claude/CLAUDE.md`) into each target as a marked block:

    <!-- bw:instructions begin sha256=<hex of the body> -->
    ...the source, word for word...
    <!-- bw:instructions end -->

Text outside the block is the user's own (runtime-specific notes) and is never changed. A block whose
body no longer matches its recorded hash was edited by hand: it is reported and left alone until
`--force`. The first write to a file that exists copies it to `<state>/backups/instructions/` first.

`bw setup instructions` adds the block (the user's consent); after that `bw start` refreshes a stale
block on its own (`refresh`) and adds none. A target equal to the source is skipped."""
import hashlib
import os
import re
import time


DEFAULT_SOURCE = "~/.claude/CLAUDE.md"
# runtime -> (the env var that moves its home, the path under that home, the default home)
RUNTIME_FILES = {
    "claude-code": ("CLAUDE_CONFIG_DIR", "CLAUDE.md", "~/.claude"),
    "codex": ("CODEX_HOME", "AGENTS.md", "~/.codex"),
    "pi": ("PI_CODING_AGENT_DIR", "AGENTS.md", "~/.pi/agent"),
    "kimi": ("KIMI_CODE_HOME", "AGENTS.md", "~/.kimi-code"),
    "agy": (None, "GEMINI.md", "~/.gemini"),
}
# a file that a runtime reads in place of its target: the block there would not be read
OVERRIDES = {"codex": "AGENTS.override.md", "pi": "AGENTS.override.md"}
SIZE_WARN = 32 * 1024  # Codex stops reading instructions past 32 KiB (project_doc_max_bytes)
PREFIX = "bw setup instructions: "
BEGIN = re.compile(r"^<!-- bw:instructions begin sha256=([0-9a-f]{64}) -->\n", re.M)
END = "<!-- bw:instructions end -->\n"
NOTE = ("<!-- Copied by `bw setup instructions` from {src}. Edit that file, not this block; "
        "bw start refreshes the block. Text outside the block is yours. -->\n")


def _expand(p, env):
    if p == "~" or p.startswith("~/"):
        p = (env.get("HOME") or os.path.expanduser("~")) + p[1:]
    return os.path.abspath(p)


def write_text_atomic(path, text):
    """A temp file next to the real file (a symlinked target is written through), then rename; the mode
    of a file that is there is kept."""
    path = os.path.realpath(path)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        mode = os.stat(path).st_mode & 0o777
    except FileNotFoundError:
        mode = 0o644
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def default_target(runtime, env=os.environ):
    var, name, home = RUNTIME_FILES[runtime]
    base = env.get(var) if var and env.get(var) else home
    return _expand(os.path.join(base, name), env)


def plan(config, env=os.environ):
    """(source path, [(runtime, target path)]) from the config's `instructions` section: its targets, or
    by default one per lead runtime that has a known file. A target that is the source is left out."""
    sec = config.get("instructions") or {}
    source = _expand(sec.get("source") or DEFAULT_SOURCE, env)
    given = sec.get("targets")
    if given is None:
        runtimes = sorted({(lead or {}).get("runtime") for lead in (config.get("leads") or {}).values()} & set(RUNTIME_FILES))
        pairs = [(rt, default_target(rt, env)) for rt in runtimes]
    else:
        pairs = [(rt, _expand(p, env) if isinstance(p, str) else default_target(rt, env))
                 for rt, p in sorted(given.items()) if p is not False and (isinstance(p, str) or rt in RUNTIME_FILES)]
    real = os.path.realpath(source)
    return source, [(rt, p) for rt, p in pairs if os.path.realpath(p) != real]


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def block(source_text, source_path):
    body = NOTE.format(src=source_path) + source_text + ("" if source_text.endswith("\n") else "\n")
    return f"<!-- bw:instructions begin sha256={_sha(body)} -->\n{body}{END}"


def find(text):
    """(start, end, recorded sha, body) of the block in `text`, or None."""
    m = BEGIN.search(text)
    if not m:
        return None
    end = text.find(END, m.end())
    if end < 0:
        return None
    return m.start(), end + len(END), m.group(1), text[m.end():end]


def status(text, want):
    """"missing", "current", "stale", "edited", or "malformed" (not exactly one begin and one end marker:
    who owns which text is unclear, so nothing writes it, --force included)."""
    text = text or ""
    begins = len(BEGIN.findall(text)) + len(re.findall(r"^<!-- bw:instructions begin(?! sha256=[0-9a-f]{64} -->$)", text, re.M))
    ends = len(re.findall(r"^" + re.escape(END.rstrip("\n")) + r"$", text, re.M))
    if (begins, ends) != (1, 1) and (begins or ends):
        return "malformed"
    found = find(text)
    if not found:
        return "missing"
    _, _, sha, body = found
    if _sha(body) != sha:
        return "edited"
    return "current" if text[found[0]:found[1]] == want else "stale"


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _backup(state, runtime, path, text, now):
    d = os.path.join(state, "backups", "instructions")
    os.makedirs(d, exist_ok=True)
    dest = os.path.join(d, f"{runtime}-{time.strftime('%Y%m%dT%H%M%S', time.gmtime(now))}.md")
    write_text_atomic(dest, text)
    return dest


def _write(path, old, want, state, runtime, now, keep=False):
    """`keep`: back up the file even though it has a block (a forced replacement of a hand edit)."""
    found = find(old or "")
    if found:
        new = old[:found[0]] + want + old[found[1]:]
        backup = _backup(state, runtime, path, old, now) if keep else None
    else:
        backup = _backup(state, runtime, path, old, now) if old is not None else None
        new = want + ("\n" + old if old else "")  # the block first: the user's own text after it reads last
    os.makedirs(os.path.dirname(os.path.realpath(path)), exist_ok=True)
    write_text_atomic(path, new)
    return backup


def sync(config, state, check=False, force=False, add=True, env=os.environ, now=None, say=print):
    """Bring every target's block up to date. `add` False (bw start): only blocks already there are
    refreshed. -> exit code: 0 all current (or brought current), 1 drift under --check, a hand-edited
    block, or a missing source, 2 nothing to do because no target applies."""
    now = time.time() if now is None else now
    source, targets = plan(config, env)
    text = _read(source)
    if not add and (text is None or not targets):
        return 0  # bw start: nothing set up here, so nothing to say
    if text is None:
        say(f"{PREFIX}the source {source} does not exist; set instructions.source in the config")
        return 1
    if not targets:
        say(f"{PREFIX}no target: no lead runtime other than the source's has a known instructions file")
        return 2
    if len(text.encode("utf-8")) > SIZE_WARN:
        say(f"{PREFIX}{source} is over 32 KiB; Codex reads only the first 32 KiB of its instructions")
    want = block(text, source)
    code = 0
    for rt, path in targets:
        old = _read(path)
        st = status(old, want)
        over = OVERRIDES.get(rt)
        if over and os.path.exists(os.path.join(os.path.dirname(path), over)):
            say(f"{PREFIX}{rt}: {over} is next to {path}; {rt} reads it instead, so the block is not read")
        if st == "current":
            say(f"{PREFIX}{rt}: {path} is current") if add else None
            continue
        if st == "missing" and not add:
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
             say=lambda m: lines.append(("warn" if any(w in m for w in ("edited by hand", "could not", "marker", "instead"))
                                         else "ok",
                                         m[len(PREFIX):])))
    except Exception as e:  # never the start's end
        lines.append(("warn", f"instructions: could not refresh ({type(e).__name__})"))
    return [(s, t if t.startswith("instructions") else f"instructions: {t}") for s, t in lines]

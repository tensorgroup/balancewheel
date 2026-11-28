"""The skill lint: every skill an agent reads from this repo passes these checks.

A skill is an instruction an agent runs on a user's machine. The lint checks that each `bw` command
in a skill exists with the flags it uses, that each required safety line and command is present,
that each human-yes gate comes before the action it gates, and that the prose stays short. Each
checker has negative tests, so a lint that stopped catching mistakes fails here too.
"""
import ast
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

from lead import runtimes
from lead.setuplinks import find_skills

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BW = os.path.join(ROOT, "bin", "bw")
EXAMPLE = os.path.join(ROOT, "balancewheel.example.json")
CLONE = "~/.local/share/balancewheel/"

USER_SKILLS = ("bw-setup",)
MAINTAINER_SKILLS = ()

EXPLICIT = {("bw", "seat"): {"list", "verify"}, ("bw", "panel"): {"ask", "log", "amend", "status"}}

KEEP_CHAIN = "If the existing command already runs bw-statusline, keep its `BW_STATUSLINE_CHAIN` value."
CHAIN_NEW = "Otherwise, if a `statusLine` command exists, put it in `BW_STATUSLINE_CHAIN` in front of the new command."
ESCAPE_CHAIN = "The previous command goes inside a JSON string, so escape each quote in it."

REQUIRED = {
    "bw-setup": [
        "Read every skill from the clone, never from the GitHub page.",
        "Show the human the backup directory.",
        "Give the human a merge plan, section by section.",
        "Wait for the human's yes on the roster and the merge plan.",
        "The roster is the human's decision.",
        "Exit 0 alone does not mean verified.",
        "Stop on any line that is not a recorded pass.",
        "Stop when no seat is enabled.",
        "Never run bw start with --no-verify.",
        "Never edit an esc managed block.",
        "Never search the disk for repos.",
        "Report with evidence: the command output, never your own account.",
        KEEP_CHAIN,
        "Replace only the plan name.",
        ESCAPE_CHAIN,
    ],
}

REQUIRED_COMMANDS = {
    "bw-setup": [
        "bw seat verify <id>",
        "bw seat list --json",
        "~/.local/share/balancewheel/bin/bw setup commands",
        "bw setup skills",
        "~/.local/share/balancewheel/setup/backup.sh",
        "python3 ~/.local/share/balancewheel/metrics/log.py config",
    ],
}

YES = "Wait for the human's yes on the roster and the merge plan."
GATES = [
    ("bw-setup", YES, "Apply only the approved merges."),
    ("bw-setup", YES, "`mkdir -p ~/.config/balancewheel`"),
    ("bw-setup", YES, "`~/.local/bin/bw-statusline <plan>`"),
    ("bw-setup", YES, "`~/.local/share/balancewheel/bin/bw setup commands`"),
    ("bw-setup", YES, "`bw setup skills`"),
    # A re-run must not nest bw-statusline inside its own chain: the keep rule comes first.
    ("bw-setup", KEEP_CHAIN, CHAIN_NEW),
]
# A flag the skills may name only to forbid it, in a prose sentence that says never.
FORBIDDEN_FLAGS = ("--no-verify", "--changed")
# Where the quoted output lines of a skill must exist, as string literals.
OUTPUT_SOURCES = ("seats", "lead")

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SPAN_RE = re.compile(r"`([^`\n]+)`")
TOKEN_RE = re.compile(r'"[^"]*"|\'[^\']*\'|\S+')
# A line of output that names a bw command, such as `bw seat: unknown seat ...`, is not a command.
OUTPUT_RE = re.compile(r"^bw(?: [\w-]+)?: ")
COMMAND_RE = re.compile(r"^(?:bw|python3|git|esc)(?:\s|:|$)")
SEPARATORS = ("&&", "||", ";", "|")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
BW_PATHS = (CLONE + "bin/bw", "~/.local/bin/bw", "$HOME/.local/bin/bw")
REPO_PATH_RE = re.compile(r"^(?:setup|metrics|tests|docs|bin|lead|seats|panel|skills)/\S+")
LOG_SUB_RE = re.compile(r"metrics/log\.py (\w+)")
MAX_WORDS = 25


def _load_example():
    with open(EXAMPLE, encoding="utf-8") as f:
        return json.load(f)


def _placeholder_values():
    c = _load_example()
    seats = set(c["seats"])
    checkpoints = {k for p in c["profiles"].values() for k in p.get("checkpoints", {})}
    return {"<id>": seats, "<seat>": seats, "<checkpoint>": checkpoints, "<plan>": set(c["plans"]),
            "<lead>": set(c["leads"]), "<runtime>": set(runtimes.ADAPTERS)}


PLACEHOLDER_VALUES = _placeholder_values()


def skill_files() -> list:
    """Every SKILL.md under skills/ and .claude/skills/."""
    out = []
    for base in ("skills", os.path.join(".claude", "skills")):
        out += glob.glob(os.path.join(ROOT, base, "**", "SKILL.md"), recursive=True)
    return sorted(out)


def skill_name(path) -> str:
    return os.path.basename(os.path.dirname(path))


def read(path) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def frontmatter(text) -> dict:
    """The `---` / `key: value` / `---` block at the top. Any other shape raises ValueError."""
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        raise ValueError("no opening ---")
    out = {}
    for i, line in enumerate(lines[1:], 1):
        if line == "---":
            if not out:
                raise ValueError("empty frontmatter")
            return out
        m = re.match(r"^([a-z][a-z0-9_-]*): (\S.*)$", line)
        if not m:
            raise ValueError(f"line {i + 1} is not key: value")
        if m.group(1) in out:
            raise ValueError(f"duplicate key {m.group(1)}")
        out[m.group(1)] = m.group(2)
    raise ValueError("no closing ---")


def body(text) -> str:
    """The text after the frontmatter."""
    lines = text.split("\n")
    end = lines.index("---", 1)
    return "\n".join(lines[end + 1:])


def code_spans(text) -> list:
    """Each inline code span, and each non-empty line inside a fence, in order. A fenced line that
    holds inline spans (a markdown block) gives the line and then its spans."""
    out, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced and line.strip():
            out.append(line.strip())
        out += SPAN_RE.findall(line)
    return out


# One shell piece: a quoted string, a separator (`&&`, `||`, `;`, `|`, `&`, `$(`, `(`, `)`), a run of
# spaces, or a run of other characters. Separators split with or without spaces around them.
PIECE_RE = re.compile(r'"[^"]*"|\'[^\']*\'|&&|\|\||\$\(|[;|&()]|\s+|(?:\$(?!\()|[^\s"\'&|;()$])+')
PREFIX_WORDS = ("env", "sudo", "exec", "command", "time")


def segments(span) -> list:
    """The simple commands of one span, as token lists: split at `&&`, `||`, `;`, `|`, `&`, `$(`, and
    parentheses, spaces or not; env assignments and prefix words such as `sudo` dropped."""
    out, cur, word = [], [], ""
    for piece in PIECE_RE.findall(span):
        if piece.isspace() or piece in ("&&", "||", "$(", ";", "|", "&", "(", ")"):
            if word:
                cur.append(word)
                word = ""
            if not piece.isspace():
                out.append(cur)
                cur = []
            continue
        word += piece  # quoted and plain parts with no space between are one word: A="x y"
    if word:
        cur.append(word)
    out.append(cur)
    cmds = []
    for seg in out:
        while seg and (ENV_RE.match(seg[0]) or seg[0] in PREFIX_WORDS):
            seg = seg[1:]
        if seg:
            cmds.append(seg)
    return cmds


def bw_commands(text) -> list:
    """Each bw command in a code span or fenced line, as text: one segment of `segments`. A path to bw
    is written as bw. Output lines are left out."""
    out = []
    for s in code_spans(text):
        if OUTPUT_RE.match(s):
            continue
        for seg in segments(s):
            if seg[0] in BW_PATHS:
                seg = ["bw"] + seg[1:]
            if seg[0] == "bw" and len(seg) > 1:
                out.append(" ".join(seg))
    return out


def command_texts(text) -> list:
    """The code spans that are commands for the each-command-once rule."""
    return [s for s in code_spans(text) if COMMAND_RE.match(s) or s.startswith(CLONE)]


def usages() -> list:
    """The usage token lists from the bin/bw docstring: each line that starts with `  bw`, cut at the
    first run of two or more spaces."""
    with open(BW, encoding="utf-8") as f:
        doc = ast.get_docstring(ast.parse(f.read()), clean=False)
    out = []
    for line in doc.split("\n"):
        if line.startswith("  bw"):
            out.append(TOKEN_RE.findall(re.split(r"\s{2,}", line[2:].rstrip())[0]))
    return out


def _literal(toks) -> list:
    out = []
    for t in toks:
        if t[0] in "<[-\"":
            break
        out.append(t)
    return out


def _norm(t) -> str:
    """`[<id>...]`, `[path]`, `"prompt"`, `<id>` -> `<id>`, `<path>`, `<prompt>`, `<id>`."""
    t = t.strip("[]()\"'").replace("...", "")
    return t if t.startswith("<") else f"<{t}>"


def _parse_usage(toks):
    """(literal tokens, positional placeholders, {flag: placeholder for its value})."""
    lit = _literal(toks)
    rest = toks[len(lit):]
    pos, flags = [], {}
    i = 0
    while i < len(rest):
        raw = rest[i]
        t = raw.strip("[]()")
        if raw == "<":  # a stdin redirect: the rest is not an argument
            break
        if t in ("", "|"):
            i += 1
            continue
        if t.startswith("-"):
            nxt = rest[i + 1] if i + 1 < len(rest) else None
            if not raw.endswith("]") and nxt and nxt[0] not in "[-" and nxt != "|":
                flags[t] = _norm(nxt)
                i += 2
                continue
            flags.setdefault(t, None)
        else:
            pos.append(_norm(t))
        i += 1
    return lit, pos, flags


_HELP = {}


def _help(lit) -> str:
    key = tuple(lit)
    if key not in _HELP:
        with tempfile.TemporaryDirectory() as state:
            env = dict(os.environ, BALANCEWHEEL_CONFIG=EXAMPLE, BW_STATE_DIR=state)
            r = subprocess.run([sys.executable, BW, *lit[1:], "--help"], env=env, capture_output=True,
                               text=True, timeout=60, cwd=state)
        _HELP[key] = r.stdout + r.stderr
    return _HELP[key]


def _check_value(value, name):
    """None when `value` may stand at placeholder `name`, else the reason."""
    if value.startswith("<") and value.endswith(">"):
        return None if _norm(value) == name else f"placeholder {value} where the usage has {name}"
    if name in PLACEHOLDER_VALUES:
        if value in PLACEHOLDER_VALUES[name]:
            return None
        return f"{value!r} is not a known {name}"
    if value[0] in ".~/$" or value[0] in "\"'":
        return None
    return f"{value!r} at {name} is not a path or a quoted string"


def _check_against(toks, usage):
    lit, pos, flags = _parse_usage(usage)
    rest = toks[len(lit):]
    help_text = None
    i, n = 0, 0
    while i < len(rest):
        t = rest[i]
        if t == "<":
            break
        if t.startswith("-"):
            if help_text is None:
                help_text = _help(lit)
                for f, meta in re.findall(r"(-{1,2}[\w-]+)[ =]([A-Z][A-Z_]*\b|<[\w-]+>)", help_text):
                    flags.setdefault(f, _norm(meta))
            if not re.search(r"(?<![\w-])" + re.escape(t) + r"(?![\w-])", help_text):
                return f"{t} is not a flag of {' '.join(lit)}"
            if flags.get(t):
                if i + 1 >= len(rest):
                    return f"{t} needs a value"
                why = _check_value(rest[i + 1], flags[t])
                if why:
                    return why
                i += 2
                continue
            i += 1
            continue
        if n >= len(pos):
            if t[0] not in "<\"'":
                return f"no usage has the literal tokens {' '.join(_literal(toks))!r}"
            return f"unexpected argument {t} for {' '.join(lit)}"
        why = _check_value(t, pos[n])
        if why:
            return why
        n += 1
        i += 1
    return None


def check_command(cmd: str):
    """None when `cmd` is a valid bw command, else the reason."""
    toks = TOKEN_RE.findall(cmd)
    if not toks or toks[0] != "bw":
        return "not a bw command"
    all_usages = usages()
    key = tuple(toks[:2])
    if key in EXPLICIT:
        want = list(toks[:3]) if len(toks) > 2 and toks[2] in EXPLICIT[key] else list(key)
        cands = [u for u in all_usages if _literal(u) == want]
    else:
        cands = [u for u in all_usages if _literal(u) == toks[:len(_literal(u))]]
        if cands:
            longest = max(len(_literal(u)) for u in cands)
            cands = [u for u in cands if len(_literal(u)) == longest]
    if not cands:
        return f"no usage matches {cmd!r}"
    reasons = []
    for u in cands:
        why = _check_against(toks, u)
        if why is None:
            return None
        reasons.append(why)
    return reasons[0]


def gate_before(text: str, gate: str, gated: str) -> bool:
    """True when both are present and the first `gate` comes before the first `gated`."""
    return gate in text and gated in text and text.index(gate) < text.index(gated)


def missing_commands(skill, text) -> list:
    spans = code_spans(text)
    return [c for c in REQUIRED_COMMANDS.get(skill, []) if not any(c in s for s in spans)]


def missing_lines(skill, text) -> list:
    return [line for line in REQUIRED.get(skill, []) if line not in text]


def repeated_commands(text) -> list:
    seen, out = set(), []
    for c in command_texts(text):
        if c in seen and c not in out:
            out.append(c)
        seen.add(c)
    return out


def prose_sentences(text, keep_spans=False) -> list:
    """Sentences outside frontmatter, fences, table rows, and headings. A code span counts as one word
    (`keep_spans`: the span text stays in the sentence)."""
    paras, cur, fenced = [], [], False
    for line in body(text).split("\n"):
        s = line.strip()
        if s.startswith("```"):
            fenced = not fenced
            continue
        if fenced or s.startswith("|") or s.startswith("#"):
            continue
        item = re.match(r"^(?:[-*]|\d+\.)\s+", s)
        if not s or item:
            if cur:
                paras.append(" ".join(cur))
            cur = []
            if not s:
                continue
            s = s[item.end():]
        cur.append(s)
    if cur:
        paras.append(" ".join(cur))
    out = []
    for p in paras:
        spans = SPAN_RE.findall(p)
        p = SPAN_RE.sub("\x00", p)
        for x in re.split(r"(?<=[.!?])\s+", p):
            if not x.strip():
                continue
            if keep_spans:
                while "\x00" in x:
                    x = x.replace("\x00", "`" + spans.pop(0) + "`", 1)
            else:
                spans = spans[x.count("\x00"):]
                x = x.replace("\x00", "X")
            out.append(x)
    return out


def forbidden_flag_problems(text) -> list:
    """Each use of a FORBIDDEN_FLAGS flag that is not a plain-prose sentence with never in it."""
    # This reads words, not meaning; test_required_lines is the guard that the true never lines stay.
    out = [f"code span {s!r}" for s in code_spans(text) if any(f in s for f in FORBIDDEN_FLAGS)]
    sentences = prose_sentences(text, keep_spans=True)
    for flag in FORBIDDEN_FLAGS:
        covered = sum(s.count(flag) for s in sentences
                      if re.search(r"[Nn]ever", s) and not any(flag in c for c in SPAN_RE.findall(s)))
        if text.count(flag) != covered:
            out.append(f"{flag}: {text.count(flag) - covered} use(s) outside a never sentence")
    return out


# A second imperative joined to the first: ", then run", ", and give", " and ask".
JOINED_RE = re.compile(r"(?:,\s+(?:and\s+)?then\b|\band\s+(?:then\s+)?(?:run|show|ask|stop|give|follow|fix|write"
                       r"|tell|set|wait|read)\b)")


def two_instruction_sentences(text) -> list:
    """Sentences that join two instructions (JOINED_RE)."""
    return [s for s in prose_sentences(text) if JOINED_RE.search(s)]


def _source_literals():
    """Each string literal in OUTPUT_SOURCES as its constant parts, one list per literal. In an
    f-string, a formatted value sits between two parts (an empty part where two values touch)."""
    out = []
    for d in OUTPUT_SOURCES:
        for path in glob.glob(os.path.join(ROOT, d, "**", "*.py"), recursive=True):
            for node in ast.walk(ast.parse(read(path))):
                if isinstance(node, ast.JoinedStr):
                    parts, last_const = [], False
                    for v in node.values:
                        if isinstance(v, ast.Constant):
                            parts.append(v.value)
                            last_const = True
                        else:
                            if not last_const:
                                parts.append("")
                            last_const = False
                    if not last_const:
                        parts.append("")
                    out.append(parts)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    out.append([node.value])
    return out


_LITERALS = []
# The prefixes that the code adds in front of a message (`PREFIX`, `"bw: " + msg`).
OUTPUT_PREFIXES = ("bw seat: ", "bw: ")
VALUE = r"[\w.-]+"
LAST = r"(?:[\w.-]+(?: [\w.-]+)?)?"  # a value at the end, such as `seat <id>`, may be two words


def _suffixes(s):
    return "(?:" + "|".join(re.escape(s[i:]) for i in range(len(s) + 1)) + ")"


def _prefixes(s):
    return "(?:" + "|".join(re.escape(s[:i]) for i in range(len(s) + 1)) + ")"


def _fragment_in_source(frag) -> bool:
    """True when `frag` can be part of what one literal prints: a run of its constant parts, in
    order, with one value (a word) for each formatted value between them."""
    if not _LITERALS:
        _LITERALS.extend(_source_literals())
    for parts in _LITERALS:
        if any(frag in p for p in parts):
            return True
        for i in range(len(parts)):
            for k in range(i + 1, len(parts)):
                body = VALUE.join(re.escape(p) for p in parts[i + 1:k])
                pat = (f"(?:{VALUE})?" if not parts[i] else _suffixes(parts[i])) + VALUE + (
                    body + VALUE if body or k > i + 1 else "") + (_prefixes(parts[k]) if parts[k] else LAST)
                if re.fullmatch(pat, frag):
                    return True
    return False


def output_lines(text, heading) -> list:
    """The quoted output line at the head of each list item in the section that starts with `heading`."""
    m = re.search(r"^" + re.escape(heading) + r".*?(?=^## |\Z)", text, re.M | re.S)
    return re.findall(r"^\s*- `([^`]+)`", m.group(0), re.M) if m else []


def missing_outputs(lines) -> list:
    """The lines that no string literal in OUTPUT_SOURCES can print, after the prefix the code adds."""
    out = []
    for line in lines:
        text = line
        for pre in OUTPUT_PREFIXES:
            if text.startswith(pre):
                text = text[len(pre):]
                break
        # A placeholder stands for one value; the whole line must fit one literal.
        if not _fragment_in_source(re.sub(r"<[\w-]+>|\.\.\.", "X", text)):
            out.append(line)
    return out


def long_sentences(text) -> list:
    return [s for s in prose_sentences(text) if len(s.split()) > MAX_WORDS]


def _gate_mutations(text, gate, gated):
    deleted = text.replace(gate, "")
    at = deleted.index(gated) + len(gated) if gated in deleted else len(deleted)
    moved = deleted[:at] + " " + gate + deleted[at:]
    return deleted, moved


class SkillLint(unittest.TestCase):
    def setUp(self):
        self.files = skill_files()

    def each(self):
        for path in self.files:
            yield path, skill_name(path), read(path)

    def test_skills_present(self):
        self.assertEqual(sorted(find_skills(ROOT)), sorted(USER_SKILLS))
        base = os.path.join(ROOT, ".claude", "skills")
        maint = sorted(n for n in (os.listdir(base) if os.path.isdir(base) else [])
                       if os.path.isfile(os.path.join(base, n, "SKILL.md")))
        self.assertEqual(maint, sorted(MAINTAINER_SKILLS))
        self.assertEqual(sorted(skill_name(p) for p in self.files), sorted(USER_SKILLS + MAINTAINER_SKILLS))

    def test_frontmatter(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                fm = frontmatter(text)
                self.assertEqual(set(fm), {"name", "description"})
                self.assertEqual(fm["name"], name)
                self.assertRegex(fm["name"], NAME_RE)
                self.assertLessEqual(len(fm["name"]), 64)
                d = fm["description"]
                self.assertLessEqual(len(d), 1024)
                self.assertNotRegex(d, r"[<>]")
                self.assertIn("Use when", d)
                # A plain YAML scalar breaks on ": " and " #"; a real parser would reject the skill.
                self.assertNotIn(": ", d)
                self.assertNotIn(" #", d)
                self.assertNotIn(d[0], "\"'[{&*!|>%@`")

    def test_frontmatter_rejects_other_shapes(self):
        for bad in ("name: x\n", "---\nname: x\n", "---\n---\n", "---\nname x\n---\n", "---\nname: x\nname: y\n---\n",
                    "---\n  name: x\n---\n"):
            with self.subTest(text=bad):
                with self.assertRaises(ValueError):
                    frontmatter(bad)
        self.assertEqual(frontmatter("---\nname: a\ndescription: b\n---\nbody\n"), {"name": "a", "description": "b"})

    def test_bw_commands_exist(self):
        for path, name, text in self.each():
            for cmd in bw_commands(text):
                with self.subTest(skill=name, cmd=cmd):
                    self.assertIsNone(check_command(cmd))

    def test_check_command_rejects_typos(self):
        for bad in ("bw seat verfy", "bw seat lst --json", "bw panel desgin", "bw start --frobnicate", "bw setup",
                    "bw setup skils", "bw seat verify ghost", "bw seat list --jsn", "bw frob"):
            with self.subTest(cmd=bad):
                self.assertIsNotNone(check_command(bad))
        for good in ("bw seat verify <id>", "bw seat list --json", "bw panel design", 'bw seat <id> -r -d . "<prompt>"',
                     "bw setup skills --check", "bw start --dry-run <path>", "bw seat verify opus", "bw status"):
            with self.subTest(cmd=good):
                self.assertIsNone(check_command(good))

    def test_lint_catches_a_bad_command_in_the_skill(self):
        text = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        for good, bad in (("bw seat verify <id>", "bw seat verfy <id>"), ("bw seat list --json", "bw seat list --jsn"),
                          ("bw setup skills", "bw setup skils")):
            with self.subTest(bad=bad):
                self.assertIn(good, text)
                found = [c for c in bw_commands(text.replace(good, bad)) if check_command(c)]
                self.assertEqual(found, [bad])

    def test_command_finder_reads_each_segment(self):
        for span in ("cd x && bw seat verfy <id>", "FOO=1 bw start --frob", "true; bw setup skils",
                     "echo x | bw panel desgin", "env A=b ~/.local/bin/bw seat lst --json", "cd x&&bw seat verfy <id>",
                     "bw seat lst & bw setup skils", "$(bw seat lst)", "sudo bw setup skils", 'A="x y" bw frob',
                     "true;bw panel desgin", "x||bw seat verfy", "(bw setup skils)"):
            with self.subTest(span=span):
                text = f"---\nname: x\ndescription: y\n---\nRun `{span}`.\n"
                found = bw_commands(text)
                self.assertGreaterEqual(len(found), 1)
                self.assertEqual([c for c in found if check_command(c) is None], [])
        self.assertEqual(bw_commands("`bw seat lst & bw setup skils`"), ["bw seat lst", "bw setup skils"])
        self.assertEqual(bw_commands('`export PATH="$HOME/.local/bin:$PATH"`'), [])
        self.assertEqual(bw_commands("`bw panel log <panel-id> < verdicts.json`"),
                         ["bw panel log <panel-id> < verdicts.json"])
        fenced = "---\nname: x\ndescription: y\n---\n```sh\nA=1 bw seat verfy <id>\n```\n"
        self.assertIsNotNone(check_command(bw_commands(fenced)[0]))
        block = "---\nname: x\ndescription: y\n---\n```markdown\n- Log it: `bw panel lgo <panel-id>`.\n```\n"
        self.assertEqual(bw_commands(block), ["bw panel lgo <panel-id>"])
        self.assertIsNotNone(check_command("bw panel lgo <panel-id>"))

    def test_bw_commands_skip_output_lines(self):
        text = "---\nname: x\ndescription: y\n---\nSee `bw seat: unknown seat ...` and `bw seat list`.\n"
        self.assertEqual(bw_commands(text), ["bw seat list"])

    def test_required_commands(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(missing_commands(name, text), [])

    def test_required_commands_catch_a_deletion(self):
        for skill, cmds in REQUIRED_COMMANDS.items():
            text = read(os.path.join(ROOT, "skills", skill, "SKILL.md"))
            for cmd in cmds:
                with self.subTest(skill=skill, cmd=cmd):
                    self.assertIn(cmd, missing_commands(skill, text.replace(cmd, "")))

    def test_each_command_once(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(repeated_commands(text), [])
        self.assertEqual(repeated_commands("`git init` and `git init`, `bw status`"), ["git init"])

    def test_log_subcommands_exist(self):
        with open(os.path.join(ROOT, "metrics", "log.py"), encoding="utf-8") as f:
            names = set(re.findall(r'add_parser\("([\w-]+)"', f.read()))
        for path, name, text in self.each():
            for word in LOG_SUB_RE.findall(text):
                with self.subTest(skill=name, word=word):
                    self.assertIn(word, names)

    def test_repo_paths_exist(self):
        for path, name, text in self.each():
            for span in code_spans(text):
                for tok in TOKEN_RE.findall(span):
                    tok = tok.strip("\"'").rstrip(".,;:)")
                    if tok.startswith(CLONE):
                        tok = tok[len(CLONE):]
                    if not REPO_PATH_RE.match(tok):
                        continue
                    with self.subTest(skill=name, path=tok):
                        if "*" in tok:
                            self.assertTrue(glob.glob(os.path.join(ROOT, tok)))
                        else:
                            self.assertTrue(os.path.exists(os.path.join(ROOT, tok)))

    def test_no_verify_is_only_forbidden(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(forbidden_flag_problems(text), [])

    def test_forbidden_flag_checker_catches_mutations(self):
        head = "---\nname: x\ndescription: y\n---\n"
        for bad in ("Never skip a check. Run `bw start --no-verify <path>`.\n",
                    "Run bw start with --no-verify. Never skip the check.\n",
                    "Use `--changed` here, never the full run.\n",
                    "Run it again.\n```sh\nbw seat verify --changed\n```\n",
                    "| never | --no-verify |\n",
                    "## Never --changed\n"):
            with self.subTest(text=bad):
                self.assertNotEqual(forbidden_flag_problems(head + bad), [])
        self.assertEqual(forbidden_flag_problems(head + "Never run bw start with --no-verify. Never use --changed.\n"),
                         [])
        text = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        self.assertNotEqual(forbidden_flag_problems(text.replace("`bw start --dry-run <path>`",
                                                                 "`bw start --no-verify <path>`")), [])

    def test_one_instruction_per_sentence(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(two_instruction_sentences(text), [])
        for bad in ("Fix it, then run it.", "Show the line and ask the human.", "Read X, and follow that copy.",
                    "Say keep or drop, and give a reason."):
            with self.subTest(text=bad):
                self.assertEqual(len(two_instruction_sentences(f"---\nname: x\ndescription: y\n---\n{bad}\n")), 1)
        self.assertEqual(two_instruction_sentences("---\nname: x\ndescription: y\n---\nFix the login or wait.\n"), [])

    def test_output_lines_exist_in_the_code(self):
        lines = output_lines(read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md")), "## 8.")
        self.assertGreaterEqual(len(lines), 10)
        self.assertEqual(missing_outputs(lines), [])

    def test_output_checker_catches_mutations(self):
        for bad in ("bw: recorded a seat win for <runtime> on seat <id>", "seat <id>: waiting — <reason>",
                    "bw seat: another seat check is running", "the seat attack was refused",
                    "bw: not recorded — the seat attack is fine"):
            with self.subTest(line=bad):
                self.assertEqual(missing_outputs([bad]), [bad])

    def test_privacy_check_passes(self):
        if not self.files:
            self.skipTest("no skills")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "privacy_check.py"), "--files",
                            *[os.path.relpath(p, ROOT) for p in self.files]], cwd=ROOT, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_sentences_are_short(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(long_sentences(text), [])

    def test_sentence_counter_catches_a_long_sentence(self):
        long = " ".join(["word"] * 26) + "."
        text = f"---\nname: x\ndescription: y\n---\n# A heading that is not counted at all here\n{long}\n"
        self.assertEqual(len(long_sentences(text)), 1)
        self.assertEqual(long_sentences(text.replace(long, "Run `a b c d e f g h i j k l m n o p q r s t u v w x y z`.")),
                         [])

    def test_required_lines_catch_a_deletion(self):
        for skill, lines in REQUIRED.items():
            text = read(os.path.join(ROOT, "skills", skill, "SKILL.md"))
            for line in lines:
                with self.subTest(skill=skill, line=line):
                    self.assertIn(line, missing_lines(skill, text.replace(line, "")))

    def test_required_lines(self):
        for path, name, text in self.each():
            with self.subTest(skill=name):
                self.assertEqual(missing_lines(name, text), [])

    def test_gates_come_first(self):
        for skill, gate, gated in GATES:
            with self.subTest(skill=skill, gate=gate):
                self.assertTrue(gate_before(read(os.path.join(ROOT, "skills", skill, "SKILL.md")), gate, gated))

    def test_gate_checker_catches_mutations(self):
        for skill, gate, gated in GATES:
            text = read(os.path.join(ROOT, "skills", skill, "SKILL.md"))
            deleted, moved = _gate_mutations(text, gate, gated)
            with self.subTest(skill=skill, gated=gated, mutation="deleted"):
                self.assertFalse(gate_before(deleted, gate, gated))
            with self.subTest(skill=skill, gated=gated, mutation="moved"):
                self.assertFalse(gate_before(moved, gate, gated))
        # The write commands moved above the gate: each later gate entry catches it.
        text = read(os.path.join(ROOT, "skills", "bw-setup", "SKILL.md"))
        for skill, gate, gated in GATES[1:]:
            with self.subTest(gated=gated, mutation="command moved up"):
                early = text.replace(gated, "", 1).replace("## 1.", gated + "\n\n## 1.", 1)
                self.assertFalse(gate_before(early, gate, gated))
        synthetic = "Wait for a yes. Then run `x`."
        self.assertTrue(gate_before(synthetic, "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`. Wait for a yes.", "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`.", "Wait for a yes.", "`x`"))


if __name__ == "__main__":
    unittest.main()

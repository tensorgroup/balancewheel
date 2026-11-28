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

GATES = [
    ("bw-setup", "Wait for the human's yes on the roster and the merge plan.", "Apply only the approved merges."),
]

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SPAN_RE = re.compile(r"`([^`\n]+)`")
TOKEN_RE = re.compile(r'"[^"]*"|\'[^\']*\'|\S+')
# A line of output that names a bw command, such as `bw seat: unknown seat ...`, is not a command.
OUTPUT_RE = re.compile(r"^bw(?: [\w-]+)?: ")
COMMAND_RE = re.compile(r"^(?:bw|python3|git|esc)(?:\s|:|$)")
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
    """Each inline code span outside fences, and each non-empty line inside a fence, in order."""
    out, fenced = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            if line.strip():
                out.append(line.strip())
        else:
            out += SPAN_RE.findall(line)
    return out


def bw_commands(text) -> list:
    """The code spans that are bw commands, with the clone's bin/bw written as bw."""
    out = []
    for s in code_spans(text):
        if s.startswith(CLONE + "bin/bw "):
            s = s[len(CLONE + "bin/"):]
        if s.startswith("bw ") and not OUTPUT_RE.match(s):
            out.append(s)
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


def repeated_commands(text) -> list:
    seen, out = set(), []
    for c in command_texts(text):
        if c in seen and c not in out:
            out.append(c)
        seen.add(c)
    return out


def prose_sentences(text) -> list:
    """Sentences outside frontmatter, fences, table rows, and headings. A code span counts as one word."""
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
        p = SPAN_RE.sub("X", p)
        out += [x for x in re.split(r"(?<=[.!?])\s+", p) if x.strip()]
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
            for line in text.split("\n"):
                if "--no-verify" in line:
                    with self.subTest(skill=name, line=line):
                        self.assertRegex(line, r"[Nn]ever")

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

    def test_required_lines(self):
        for path, name, text in self.each():
            for line in REQUIRED.get(name, []):
                with self.subTest(skill=name, line=line):
                    self.assertIn(line, text)

    def test_gates_come_first(self):
        for skill, gate, gated in GATES:
            with self.subTest(skill=skill, gate=gate):
                self.assertTrue(gate_before(read(os.path.join(ROOT, "skills", skill, "SKILL.md")), gate, gated))

    def test_gate_checker_catches_mutations(self):
        for skill, gate, gated in GATES:
            text = read(os.path.join(ROOT, "skills", skill, "SKILL.md"))
            deleted, moved = _gate_mutations(text, gate, gated)
            with self.subTest(skill=skill, mutation="deleted"):
                self.assertFalse(gate_before(deleted, gate, gated))
            with self.subTest(skill=skill, mutation="moved"):
                self.assertFalse(gate_before(moved, gate, gated))
        synthetic = "Wait for a yes. Then run `x`."
        self.assertTrue(gate_before(synthetic, "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`. Wait for a yes.", "Wait for a yes.", "`x`"))
        self.assertFalse(gate_before("Run `x`.", "Wait for a yes.", "`x`"))


if __name__ == "__main__":
    unittest.main()

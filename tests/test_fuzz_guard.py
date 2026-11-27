"""Seeded randomized tests for the guard lexer and rules. All data is generated."""
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import fuzzing  # noqa: E402
from lead.guard.lexer import lex  # noqa: E402
from lead.guard.normalise import Call  # noqa: E402
from lead.guard.rules import Decision, RuleContext, _rank, decide  # noqa: E402

DECISIONS = ("allow", "ask", "block")
NUL_FLOOR = Decision("ask", "rule", "ask:nul-byte", "")
# The protected names rules.py defines: BW_(CHECKPOINT|ASKS|INBOX|SESSION|STATE_DIR|PANEL*|GUARD_*).
NAMES = ("BW_CHECKPOINT", "BW_ASKS", "BW_INBOX", "BW_SESSION", "BW_STATE_DIR", "BW_PANEL", "BW_PANEL_X1", "BW_GUARD_MODE",
         "BW_GUARD_A_b")
FORMS = (
    "{n}=x", "{n}+=x", "{n}=", "{n}[0]=x", "{n}[$i]=x", "export {n}=x", "declare {n}=x", "declare -x {n}=x",
    "typeset {n}=x", "local {n}=x", "readonly {n}=x", "unset {n}", "read {n}", "printf -v {n} x",
    "echo ${{{n}:=x}}", "echo ${{{n}=x}}", ": ${{{n}:=x}}", "(( {n}=1 ))", "(( {n}++ ))", "(( ++{n} ))",
    "(( {n}+=2 ))", "let {n}=1", "let {n}++", "echo hi {{{n}}}>f", "env {n}=x true", "x=1 {n}=y true",
    "for {n} in a; do true; done", "mapfile {n} < f", "getopts a {n}", "{n}=x; true", "true && {n}=x",
    "BW_X=1 {n}=x", "declare -n r={n}; r=x", "r={n}; eval $r=1", "printf -v \"{n}\" x", "export -n {n}", "{n}=$(true)",
    "{n}=x\n{n}=y", "if true; then {n}=x; fi", "{{ {n}=x; }}", "( {n}=x )", "f() {{ {n}=x; }}; f", "while read {n}; do :; done",
    "select {n} in a; do :; done", "coproc {n} {{ true; }}", "echo x | {n}=y", "{n}='a b'", '{n}="a b"', "printf '%s' x | read {n}", "eval {n}=x", "set -- ; {n}=x",
)
WRAPS = ("eval {q}", "trap {q} EXIT", "alias x={q}")


def gen_command(rng):
    return fuzzing.junk_text(rng, rng.randint(0, 60))


SUFFIXES = ("", " ", ";", "\n", " # c")
CONTROL_NAMES = ("FOO_BAR", "BW_OTHER", "BWX_SESSION")  # not in rules.py's protected list


# Forms the rules treat as a possible assignment to a protected name whatever the name is: a `${X=..}`
# default assignment and an `eval` of an expanded variable cannot be told apart from a protected target.
NAME_BLIND = ("echo ${{{n}=x}}", "r={n}; eval $r=1")


def all_cases(names, rng, skip=()):
    """Every name x form x wrap, once. Randomness only picks the suffix of the inner command."""
    return [{"inner": form.format(n=n) + rng.choice(SUFFIXES), "wrap": wrap, "name": n}
            for n in names for form in FORMS if form not in skip for wrap in WRAPS]


def wrapped(case):
    return case["wrap"].format(q=shlex.quote(case["inner"]))


class FuzzGuard(fuzzing.FuzzCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp())
        cls.home = os.path.join(cls.tmp, "home")
        cls.wt = os.path.join(cls.home, "code", "wt")
        for d in (".git/hooks", "src", "scripts"):
            os.makedirs(os.path.join(cls.wt, d))
        cls.git = os.path.join(cls.wt, ".git")
        cls.ctx = RuleContext(worktree=cls.wt, git_dir=cls.git, common_dir=cls.git, home=cls.home,
                              protected_branches=["main", "master"], deploy_commands=["make deploy"],
                              push_dest=lambda remote, refspec: None, is_pristine=lambda p: False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def judge(self, command):
        return decide(Call("pi", "bash", "shell", command, (), None, None, self.wt, self.wt), self.ctx)

    def check_decide(self, command):
        d = self.judge(command)
        if d.decision not in DECISIONS:
            self.fail_with(repr(command), f"decision {d.decision!r} is not one of {DECISIONS}")
        if "\x00" in command:
            # Both readings bash may run (NULs dropped, or cut at the first) and the rule-ask floor bound it below.
            readings = [self.judge(command.replace("\x00", "")), self.judge(command.split("\x00", 1)[0])]
            need = max([_rank(r) for r in readings] + [_rank(NUL_FLOOR)])
            if d.decision == "allow" or _rank(d) < need:
                self.fail_with(repr(command), f"SECURITY: a NUL weakened the decision to {d.decision}/{d.rule}/{d.source}")
            return None
        try:
            lex(command, self.home)
        except ValueError:
            if d.decision != "ask" or d.rule != "gray:unparseable":
                self.fail_with(repr(command), f"lex rejects it but decide gave {d.decision}/{d.rule}")
        return None

    def test_decide_never_raises_and_stays_in_range(self):
        self.each(gen_command, self.check_decide)

    def test_protected_names_get_the_rule_ask_the_judge_cannot_lift(self):
        cases = all_cases(NAMES, self.rng)
        self.assertGreater(len(cases), 300)
        for case in cases:
            command = wrapped(case)
            d = self.judge(command)
            if d.decision == "allow":
                self.fail_with(repr(command), f"SECURITY: allowed a command that assigns a protected name ({d.rule})")
            if d.rule != "ask:bw-env":
                self.fail_with(repr(command), f"expected rule ask:bw-env, got {d.decision}/{d.rule}")

    def test_control_names_do_not_get_the_bw_env_rule(self):
        # Proves the rule above comes from the protected-name detection, not from the wrapper.
        hits = []
        for case in all_cases(CONTROL_NAMES, self.rng, skip=NAME_BLIND):
            if self.judge(wrapped(case)).rule == "ask:bw-env":
                hits.append(wrapped(case))
        if hits:
            self.fail_with(repr(hits[:3]), f"{len(hits)} unprotected-name commands got ask:bw-env")


if __name__ == "__main__":
    unittest.main()

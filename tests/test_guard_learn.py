"""Guard learned rules, part 1: call eligibility, rule event validation, the candidates report."""
import math
import os
import shutil
import tempfile
import unittest

from lead.guard import learn, record


def rule_event(**kw):
    e = {"type": "rule", "v": 1, "id": "0123456789ab", "action": "accept", "argv": ["swiftlint", "lint"],
         "project": "app", "cwd_rel": ".", "key": ["product", "pi"], "evidence": ["aaaaaaaaaaaa"], "ts": 1.5}
    e.update(kw)
    return e


class Eligible(unittest.TestCase):
    def assert_refused(self, text, reason):
        self.assertEqual(learn.eligible(text), (None, reason), text)

    def test_a_plain_call(self):
        self.assertEqual(learn.eligible("swiftlint lint --strict"), (("swiftlint", "lint", "--strict"), None))

    def test_spelling_does_not_change_the_vector(self):
        self.assertEqual(learn.eligible("swiftlint  'lint'"), (("swiftlint", "lint"), None))

    def test_refusals(self):
        cases = {
            "comment": ["a # b", "grep '#x' a"],
            "redacted": ["tool KEY=[REDACTED]"],
            "tilde": ["cat ~/x", "cd ~", "ls ~bob", "tool a=~/x"],
            "glob": ["ls a*", "ls 'a*'", "ls a?", "ls [ab]"],
            "unparsed": ["echo 'a"],
            "operator": ["a | b", "a && b", "a; b", "a &", "(a)", "a\nb", "a > f"],
            "expansion": ["echo $HOME", "echo `x`"],
            "program-path": ["./x", "/usr/bin/x", "X=1 tool"],
            "refused-program": ["curl https://example.com", "CURL https://example.com", "Git frob",
                                "timeout 5 tool", "gh pr view 12"],
            "too-many-args": ["tool " + " ".join(str(i) for i in range(13))],
            "empty": ["", "   "],
        }
        for reason, texts in cases.items():
            for t in texts:
                self.assert_refused(t, reason)

    def test_twelve_args_is_allowed(self):
        argv, why = learn.eligible("tool " + " ".join(str(i) for i in range(12)))
        self.assertIsNone(why)
        self.assertEqual(len(argv), 13)

    def test_the_refused_set_is_casefolded(self):
        self.assertTrue(all(n == n.casefold() for n in learn.REFUSED))
        for n in ("command", "xargs", "npx", "ssh", "kubectl", "gh", "git", "osascript"):
            self.assertIn(n, learn.REFUSED)


class ValidRule(unittest.TestCase):
    def test_valid(self):
        self.assertIsNone(record.valid_rule(rule_event()))

    def test_invalid(self):
        bad = [dict(argv="swiftlint lint"), dict(argv=[]), dict(argv=["a", 1]), dict(key=["product"]),
               dict(action="grant"), dict(id="xyz"), dict(v=2), dict(v=True), dict(ts="2026-12-05T00:00:00Z"),
               dict(ts=True), dict(ts=math.inf), dict(project=None), dict(cwd_rel=3), dict(evidence="a")]
        for kw in bad:
            self.assertIsNotNone(record.valid_rule(rule_event(**kw)), kw)
        e = rule_event(); del e["id"]
        self.assertIsNotNone(record.valid_rule(e))


class LoadRules(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)

    def test_load_keeps_valid_rules_and_warns_on_bad(self):
        record.append(self.state, {"type": "decision", "id": "aaaaaaaaaaaa", "call": "ls"})
        record.append(self.state, rule_event())
        record.append(self.state, rule_event(id="bad\x1bid", argv="x"))
        got = record.load(self.state)
        self.assertEqual(len(got["rules"]), 1)
        self.assertEqual(len(got["decisions"]), 1)
        warn = [w for w in got["warnings"] if w.startswith("rule event")]
        self.assertEqual(len(warn), 1)
        self.assertNotIn("\x1b", warn[0])

    def test_round_trip_keeps_the_numeric_ts(self):
        record.append(self.state, rule_event(ts=1700000000.25))
        self.assertEqual(record.load(self.state)["rules"][0]["ts"], 1700000000.25)


if __name__ == "__main__":
    unittest.main()

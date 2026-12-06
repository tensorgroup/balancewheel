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
            "program-path": ["./x", "/usr/bin/x", "x=1 tool", "'tool\n' a"],
            "refused-program": ["curl https://example.com", "timeout 5 tool", "gh pr view 12", "pip3 install x",
                                "gawk 1", "socat a b"],
            "program-case": ["CURL https://example.com", "Git frob", "Python3 -c x", "BASH b.sh", "Node -e x"],
            "shell-word": ["coproc tool", "source x", "function f", "alias x=y"],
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
               dict(ts=True), dict(ts=math.inf), dict(ts=math.nan), dict(project=None), dict(cwd_rel=3),
               dict(evidence="a"), dict(id="0123456789ab\n")]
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

    def test_a_huge_int_ts_is_valid_and_does_not_crash_load(self):
        record.append(self.state, rule_event(ts=10 ** 400))
        self.assertEqual(len(record.load(self.state)["rules"]), 1)

    def test_round_trip_keeps_the_numeric_ts(self):
        record.append(self.state, rule_event(ts=1700000000.25))
        self.assertEqual(record.load(self.state)["rules"][0]["ts"], 1700000000.25)



KEY = ("product", "pi", "r1", "d1", "test/judge", "h1")
OLD = ("product", "pi", "r0", "d1", "test/judge", "h1")
_n = [0]


def dec(call="swiftlint lint", session="s1", key=KEY, mark="right", sampled=True, source="judge", attempts=1,
        cwd_rel=".", project="app", decision="allow", rule="gray:unknown-command", **kw):
    _n[0] += 1
    d = dict(zip(record.EVIDENCE_KEY, key))
    d.update({"type": "decision", "id": "%012x" % _n[0], "session_id": session, "project": project, "call": call,
              "rule": rule, "source": source, "decision": decision, "judge_attempts": attempts, "cwd_rel": cwd_rel,
              "mode": "acting", "outcome": "allowed" if decision == "allow" else "blocked"})
    if mark:
        d["mark"] = {"verdict": mark, "sampled": sampled}
    d.update(kw)
    return d


def three(**kw):
    return [dec(session="s1", **kw), dec(session="s1", **kw), dec(session="s2", **kw)]


class Candidates(unittest.TestCase):
    def run_(self, ds, keys=(KEY,)):
        return learn.candidates(ds, set(keys))

    def suggested(self, ds, keys=(KEY,)):
        return [s["argv"] for s in self.run_(ds, keys)["suggest"]]

    def test_three_from_two_sessions_is_a_suggestion(self):
        got = self.run_(three())["suggest"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["argv"], ("swiftlint", "lint"))
        self.assertEqual((got[0]["project"], got[0]["cwd_rel"], got[0]["key"]), ("app", ".", KEY))
        self.assertEqual(len(got[0]["ids"]), 3)
        self.assertEqual(got[0]["sessions"], 2)

    def test_three_from_one_session_is_not(self):
        self.assertEqual(self.suggested([dec(session="s1") for _ in range(3)]), [])

    def test_two_is_not(self):
        self.assertEqual(self.suggested(three()[1:]), [])

    def test_cache_hit_is_not_evidence(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", attempts=0)]), [])

    def test_row_without_new_fields_is_not_evidence(self):
        old = dec(session="s2"); del old["judge_attempts"]; del old["cwd_rel"]
        self.assertEqual(self.suggested(three()[:2] + [old]), [])

    def test_null_cwd_rel_is_not_evidence(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", cwd_rel=None)]), [])

    def test_unsampled_or_wrong_or_unmarked_is_not_evidence(self):
        for kw in (dict(sampled=False), dict(mark="wrong"), dict(mark=None)):
            self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", **kw)]), [], kw)

    def test_client_timeout_is_not_evidence(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", outcome="client-timeout")]), [])

    def test_self_test_is_not_evidence(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", self_test=True)]), [])

    def test_a_duplicated_id_is_not_evidence(self):
        a, b, c = three()
        self.assertEqual(self.suggested([a, b, c, dict(c)]), [])

    def test_a_veto_on_a_duplicate_row_still_counts(self):
        a, b, c = three()
        self.assertEqual(self.suggested([a, b, c, dec(session="s3"), dict(c, mark={"verdict": "wrong", "sampled": True})]), [])

    def test_a_missing_session_id_is_not_a_session(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session=None)]), [])

    def test_a_stop_of_the_vector_under_any_key_vetoes(self):
        self.assertEqual(self.suggested(three() + [dec(key=OLD, decision="block", rule="block:x", mark=None)]), [])

    def test_a_wrong_mark_of_the_vector_vetoes(self):
        self.assertEqual(self.suggested(three() + [dec(key=OLD, mark="wrong")]), [])

    def test_same_argv_other_spelling_vetoes(self):
        self.assertEqual(self.suggested(three() + [dec(call="swiftlint 'lint'", decision="block", mark=None)]), [])

    def test_keys_do_not_mix(self):
        other = ("product", "pi", "r1", "d2", "test/judge", "h1")
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", key=other)], keys=(KEY, other)), [])

    def test_old_key_gives_no_suggestion(self):
        res = self.run_(three(key=OLD))
        self.assertEqual(res["suggest"], [])
        self.assertEqual(res["near"], [])

    def test_project_and_cwd_bind(self):
        ds = three()[:2] + [dec(session="s2", cwd_rel="src")]
        self.assertEqual(self.suggested(ds), [])
        ds = three()[:2] + [dec(session="s2", project="web")]
        self.assertEqual(self.suggested(ds), [])

    def test_ineligible_or_other_rule_is_not_evidence(self):
        self.assertEqual(self.suggested(three(call="curl https://example.com")), [])
        self.assertEqual(self.suggested(three(rule="gray:git-subcommand")), [])

    def test_a_malformed_row_does_not_stop_the_report(self):
        bad = [dec(project=["x"]), dec(profile={"a": 1}), dec(call=["ls"])]
        self.assertEqual(len(self.run_(three() + bad)["suggest"]), 1)

    def test_a_non_string_project_is_not_evidence(self):
        self.assertEqual(self.suggested(three()[:2] + [dec(session="s2", project=None)]), [])

    def test_near_groups_never_differ_in_the_program(self):
        ds = [dec(call="foo x", mark=None), dec(call="bar x", mark=None)]
        self.assertEqual(self.run_(ds)["near"], [])

    def test_near_groups_differ_in_one_position(self):
        ds = [dec(call="tool view 12", mark=None), dec(call="tool view 13", mark=None),
              dec(call="tool edit 12", mark=None), dec(call="tool view 12 --x", mark=None)]
        near = self.run_(ds)["near"]
        groups = sorted(sorted(g["argvs"]) for g in near)
        self.assertIn([("tool", "edit", "12"), ("tool", "view", "12")], groups)
        self.assertIn([("tool", "view", "12"), ("tool", "view", "13")], groups)
        self.assertFalse(any(("tool", "view", "12", "--x") in g for g in groups))

    def test_refused_counts_by_reason(self):  # no marks at all: the counts still show
        ds = [dec(call="curl https://example.com", mark=None), dec(call="ls a*", mark=None),
              dec(call="ls b*", mark=None), dec(call="tool x", mark=None)]
        self.assertEqual(self.run_(ds)["refused"], {"refused-program": 1, "glob": 2})

    def test_print_escapes_log_text(self):
        import io
        ds = three(call="tool ‮evil", cwd_rel="a\x1bb")
        out = io.StringIO()
        learn.print_candidates(self.run_(ds), out)
        text = out.getvalue()
        self.assertNotIn("‮", text)
        self.assertNotIn("\x1b", text)
        self.assertIn("\\u202e", text)
        self.assertIn("\\x1b", text)
        out = io.StringIO()
        learn.print_candidates(self.run_([]), out)
        self.assertIn("no evidence yet", out.getvalue())


if __name__ == "__main__":
    unittest.main()


class Lift(unittest.TestCase):
    """learn.lift (part 2): the one function the broker, the eval check, and the fuzz test call."""

    def setUp(self):
        from lead.guard.normalise import Call
        from lead.guard.rules import RuleContext, _Env
        self.Call = Call
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="bw-lift-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.wt = os.path.join(self.tmp, "wt")
        os.makedirs(os.path.join(self.wt, "src", "inner", ".git"))
        self.ctx = RuleContext(worktree=self.wt, git_dir=os.path.join(self.wt, ".git"),
                               common_dir=os.path.join(self.wt, ".git"), home=os.path.join(self.tmp, "home"),
                               protected_branches=["main"], deploy_commands=[], push_dest=lambda r, s: None,
                               is_pristine=lambda p: True)
        self.nested = _Env(self.ctx).nested
        self.snap = learn.Snapshot({("app", ".", ("swiftlint", "lint", "--strict")): "aaaaaaaaaaaa"},
                                   {("app", ".", ("frob", "x")): "bbbbbbbbbbbb"}, 0)

    def lift(self, cmd, cwd=None, project="app", mode="acting", snap=None):
        from lead.guard.rules import decide
        call = self.Call("pi", "bash", "shell", cmd, (), None, {}, cwd or self.wt, self.wt)
        return learn.lift(call, decide(call, self.ctx), snap or self.snap, {"project": project}, mode,
                          self.wt, self.nested, self.ctx.home)

    def test_an_exact_acting_match(self):
        self.assertEqual(self.lift("swiftlint lint --strict"), ("acting", "aaaaaaaaaaaa"))
        self.assertEqual(self.lift("swiftlint 'lint' --strict"), ("acting", "aaaaaaaaaaaa"))

    def test_a_shadow_match(self):
        self.assertEqual(self.lift("frob x"), ("shadow", "bbbbbbbbbbbb"))

    def test_guard_shadow_mode_never_acts(self):
        self.assertEqual(self.lift("swiftlint lint --strict", mode="shadow"), ("shadow", "aaaaaaaaaaaa"))

    def test_no_match(self):
        for cmd in ("swiftlint lint --strictx", "swiftlint lint", "swiftlint lint --strict -v", "swiftlint  lint --strict;",
                    "swiftlint lint --strict | cat", "swiftlint lint --strict \x01", "git frob x"):
            self.assertIsNone(self.lift(cmd), cmd)
        self.assertIsNone(self.lift("swiftlint lint --strict", project="other"))
        self.assertIsNone(self.lift("swiftlint lint --strict", cwd=os.path.join(self.wt, "src")))
        self.assertIsNone(self.lift("swiftlint lint --strict", cwd=self.tmp))

    def test_a_nested_repo_does_not_match(self):
        snap = learn.Snapshot({("app", "src/inner", ("swiftlint", "lint")): "cccccccccccc"}, {}, 0)
        self.assertIsNone(self.lift("swiftlint lint", cwd=os.path.join(self.wt, "src", "inner"), snap=snap))

    def test_a_text_over_the_judge_limit_does_not_match(self):
        pad = "'" + "'" * 0 + "lint" + "'"
        long = "swiftlint " + "''" * 2100 + "lint --strict"  # empty quotes: the same vector, a 4 KiB text
        self.assertEqual(learn.eligible(long)[0], ("swiftlint", "lint", "--strict"))
        self.assertIsNone(self.lift(long))
        self.assertEqual(self.lift("swiftlint " + pad + " --strict"), ("acting", "aaaaaaaaaaaa"))

    def test_a_secret_in_the_text_does_not_match(self):
        snap = learn.Snapshot({("app", ".", ("tool", "AKIAABCDEFGHIJKLMNOP")): "dddddddddddd"}, {}, 0)
        self.assertIsNone(self.lift("tool AKIAABCDEFGHIJKLMNOP", snap=snap))

    def test_an_empty_snapshot_matches_nothing(self):
        self.assertIsNone(self.lift("swiftlint lint --strict", snap=learn.EMPTY))


class Digest(unittest.TestCase):
    def test_control_characters_are_refused(self):
        for text in ("tool a\x01", "tool \x00", "tool \x7f", "tool \x85", "tool a\tb"):
            self.assertEqual(learn.eligible(text), (None, "control"), repr(text))

    def test_argv_digest_ignores_quoting(self):
        self.assertEqual(learn.argv_digest("swiftlint 'lint'"), learn.argv_digest("swiftlint lint"))
        self.assertNotEqual(learn.argv_digest("swiftlint lint"), learn.argv_digest("swiftlint lint2"))
        self.assertIsNone(learn.argv_digest("a | b"))
        self.assertIsNone(learn.argv_digest(None))


class FileOrder(unittest.TestCase):
    """Part 2: record.load in file order, the pool on marks, and a cut last line."""

    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="bw-learn-order-")
        self.addCleanup(shutil.rmtree, self.state, True)

    def test_seq_is_file_order_across_types(self):
        record.append(self.state, {"type": "decision", "id": "d1"})
        record.append(self.state, rule_event())
        record.append(self.state, {"type": "mark", "decision_id": "d1", "verdict": "right", "sampled": True})
        record.append(self.state, {"type": "outcome", "decision_id": "d1", "outcome": "client-timeout"})
        loaded = record.load(self.state)
        self.assertEqual(loaded["decisions"][0]["seq"], 0)
        self.assertEqual(loaded["rules"][0]["seq"], 1)
        self.assertEqual(loaded["marks"][0]["seq"], 2)
        self.assertEqual(loaded["decisions"][0]["mark"]["seq"], 2)

    def test_marks_keeps_every_mark_and_the_pool(self):
        record.append(self.state, {"type": "decision", "id": "d1"})
        record.append(self.state, {"type": "mark", "decision_id": "d1", "verdict": "wrong", "sampled": True, "pool": "shadow"})
        record.append(self.state, {"type": "mark", "decision_id": "d1", "verdict": "right", "sampled": True, "pool": "shadow"})
        d = record.load(self.state)["decisions"][0]
        self.assertEqual([m["verdict"] for m in d["marks"]], ["wrong", "right"])
        self.assertEqual((d["mark"]["verdict"], d["mark"]["pool"]), ("right", "shadow"))

    def test_a_cut_last_line_is_partial(self):
        record.append(self.state, {"type": "decision", "id": "d1"})
        self.assertFalse(record.load(self.state)["partial"])
        with open(record.path(self.state), "a") as f:
            f.write('{"type": "decision", "id": "d2"')
        loaded = record.load(self.state)
        self.assertTrue(loaded["partial"])
        self.assertEqual([d["id"] for d in loaded["decisions"]], ["d1"])


class RealStop(unittest.TestCase):
    def test_each_source(self):
        cases = [
            (dict(source="rule", decision="block"), True),
            (dict(source="rule", decision="ask"), True),
            (dict(source="rule", decision="allow"), False),
            (dict(source="judge", decision="ask", judge_attempts=1), True),
            (dict(source="judge", decision="ask", judge_attempts=2), True),
            (dict(source="judge", decision="ask", judge_attempts=0), False),  # a cached verdict
            (dict(source="judge", decision="ask"), True),  # a legacy row: no judge_attempts
            (dict(source="judge", decision="allow", judge_attempts=1), False),
            (dict(source="judge-failed", decision="ask"), False),
            (dict(source="judge-skipped", decision="ask"), False),
            (dict(source="judge", decision="allow", mode="acting", outcome="client-timeout", judge_attempts=1), False),
            (dict(source="learned", decision="allow"), False),
        ]
        for d, want in cases:
            self.assertEqual(learn.real_stop(d), want, d)

    def test_row_digest(self):
        dg = learn.argv_digest("swiftlint lint")
        self.assertEqual(learn.row_digest({"argv_digest": dg, "call": "x [REDACTED]"}), dg)
        self.assertIsNone(learn.row_digest({"argv_digest": None, "call": "swiftlint lint"}))
        self.assertEqual(learn.row_digest({"call": "swiftlint 'lint'"}), dg)
        self.assertEqual(learn.row_digest({"call": "tool KEY=[REDACTED]"}), learn.REDACTED_ROW)
        self.assertIsNone(learn.row_digest({"call": None}))

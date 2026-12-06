"""Guard learned rules, part 1: call eligibility, rule event validation, the candidates report."""
import math
import os
import shutil
import tempfile
import unittest
from unittest import mock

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


ARGV = ("swiftlint", "lint")


class Log:
    """A guard log written through record.append, in file order (part 2 tests)."""

    def __init__(self, test):
        self.state = tempfile.mkdtemp(prefix="bw-learn-fold-")
        test.addCleanup(shutil.rmtree, self.state, True)

    def row(self, call="swiftlint lint", key=KEY, session="s1", mark=None, pool=None, sampled=True, **kw):
        _n[0] += 1
        d = dict(zip(record.EVIDENCE_KEY, key))
        d.update({"type": "decision", "id": "%012x" % _n[0], "session_id": session, "project": "app", "call": call,
                  "rule": "gray:unknown-command", "source": "judge", "decision": "allow", "judge_attempts": 1,
                  "cwd_rel": ".", "mode": "acting", "outcome": "allowed", "argv_digest": learn.argv_digest(call)})
        d.update(kw)
        record.append(self.state, d)
        if mark:
            self.mark(d["id"], mark, pool=pool, sampled=sampled)
        return d["id"]

    def mark(self, did, verdict, pool=None, sampled=True):
        m = {"type": "mark", "decision_id": did, "verdict": verdict, "sampled": sampled}
        if pool:
            m["pool"] = pool
        record.append(self.state, m)

    def rule(self, action="accept", rid="0123456789ab", argv=ARGV, key=KEY, **kw):
        record.append(self.state, rule_event(action=action, id=rid, argv=list(argv), key=list(key[:2]), **kw))
        return rid

    def own(self, rid, session, key=KEY, **kw):
        return self.row(key=key, session=session, mark="right", pool="shadow", learned_shadow=rid, **kw)

    def loaded(self):
        return record.load(self.state)

    def state_of(self, rid="0123456789ab", key=KEY):
        return learn.fold(self.loaded(), key)[rid].state


class Fold(unittest.TestCase):
    def setUp(self):
        self.log = Log(self)

    def test_a_wrong_mark_on_a_shared_id_revokes_for_each_row(self):  # code panel: no later row undoes it
        L = self.log
        rid = L.rule()
        did = L.row(session="s9", mark="wrong")  # a wrong mark of the vector, after the accept
        record.append(L.state, {**record.load(L.state)["decisions"][-1], "type": "decision", "id": did,
                                "call": "frob", "argv_digest": learn.argv_digest("frob")})  # a later row, same id
        for s in ("s1", "s2", "s2"):
            L.own(rid, s)
        self.assertEqual(self.log.state_of(rid), "revoked")

    def test_own_marks_come_from_the_shadow_pool_only(self):
        L = self.log
        rid = L.rule()
        for sess, pool in (("s1", "shadow"), ("s2", "shadow"), ("s2", None), ("s3", "learned")):
            L.row(session=sess, mark="right", pool=pool, learned_shadow=rid)
        self.assertEqual(self.log.state_of(rid), "shadow")
        L.own(rid, "s3")
        self.assertEqual(self.log.state_of(rid), "acting")

    def test_own_marks_make_a_rule_act(self):
        L = self.log
        rid = L.rule()
        self.assertEqual(L.state_of(), "shadow")
        L.own(rid, "s1"); L.own(rid, "s2")
        self.assertEqual(L.state_of(), "shadow")  # 2 own marks
        L.own(rid, "s2")
        self.assertEqual(L.state_of(), "acting")
        st = learn.fold(L.loaded(), KEY)[rid]
        self.assertEqual((st.own, st.sessions), (3, 2))

    def test_three_from_one_session_stay_shadow(self):
        rid = self.log.rule()
        for _ in range(3):
            self.log.own(rid, "s1")
        self.assertEqual(self.log.state_of(), "shadow")

    def test_rows_that_do_not_count(self):
        L = self.log
        L.own("0123456789ab", "s1"); L.own("0123456789ab", "s2")  # before the accept
        rid = L.rule()
        L.own(rid, "s1", judge_attempts=0)  # a cached verdict
        L.own(rid, "s2", self_test=True)
        L.own(rid, "", )  # no session
        L.own(rid, "s3", project="other")
        L.own(rid, "s3", cwd_rel="src")
        L.own(rid, "s3", call="swiftlint lint2")
        L.row(session="s3", mark="right", learned_shadow=rid, sampled=False)  # not sampled
        L.own(rid, "s1"); L.own(rid, "s2")
        self.assertEqual(learn.fold(L.loaded(), KEY)[rid].own, 2)
        self.assertEqual(L.state_of(), "shadow")

    def test_marks_count_only_under_the_current_key(self):
        L = self.log
        rid = L.rule()
        for s in ("s1", "s2", "s2"):
            L.own(rid, s, key=OLD)
        self.assertEqual(L.state_of(key=OLD), "acting")
        self.assertEqual(L.state_of(key=KEY), "shadow")  # a rules change: shadow again, nothing revoked

    def test_a_real_stop_after_the_accept_revokes_under_any_key_and_project(self):
        for kw in (dict(source="rule", decision="block"), dict(source="judge", decision="ask"),
                   dict(key=OLD, source="judge", decision="ask"), dict(project="other", source="rule", decision="ask")):
            log = Log(self)
            log.rule()
            log.row(session="s9", **kw)
            self.assertEqual(log.state_of(), "revoked", kw)

    def test_failures_skips_cache_and_timeouts_do_not_revoke(self):
        for kw in (dict(source="judge-failed", decision="ask"), dict(source="judge-skipped", decision="ask"),
                   dict(source="judge", decision="ask", judge_attempts=0),
                   dict(source="judge", decision="allow", outcome="client-timeout")):
            log = Log(self)
            log.rule()
            log.row(session="s9", **kw)
            self.assertEqual(log.state_of(), "shadow", kw)

    def test_a_stop_before_the_accept_does_not_revoke(self):
        L = self.log
        L.row(source="rule", decision="block")
        L.rule()
        self.assertEqual(L.state_of(), "shadow")

    def test_a_wrong_mark_after_the_accept_on_an_old_row_revokes_for_good(self):
        L = self.log
        old = L.row()
        rid = L.rule()
        L.mark(old, "wrong")
        L.mark(old, "right")
        for s in ("s1", "s2", "s2"):
            L.own(rid, s)
        self.assertEqual(L.state_of(), "revoked")

    def test_a_redacted_row_with_a_digest_revokes_only_its_own_vector(self):
        L = self.log
        L.rule()
        L.row(call="tool KEY=[REDACTED]", argv_digest=learn.argv_digest("tool KEY=abc"), source="rule", decision="block")
        self.assertEqual(L.state_of(), "shadow")
        L.row(call="swiftlint [REDACTED]", argv_digest=learn.argv_digest("swiftlint lint"), source="rule", decision="block")
        self.assertEqual(L.state_of(), "revoked")

    def test_forget(self):
        L = self.log
        rid = L.rule()
        L.rule(action="forget", rid="ffffffffffff")
        self.assertEqual(L.state_of(), "shadow")  # a forget of another id
        L.rule(action="forget", rid=rid)
        self.assertEqual(L.state_of(), "forgotten")

    def test_snapshot_leaves_out_eval_vectors_and_other_projects(self):
        L = self.log
        rid = L.rule()
        L.rule(rid="222222222222", argv=("frob", "x"), project="other")
        snap = learn.snapshot(L.loaded(), KEY, "app", 77)
        self.assertEqual(snap, learn.Snapshot({}, {("app", ".", ARGV): rid}, 77))
        self.assertEqual(learn.snapshot(L.loaded(), KEY, "app", 77, frozenset({ARGV})).shadow, {})

    def test_eval_vectors_hold_shell_calls_that_must_stop(self):
        vecs = learn.eval_vectors("/tmp/wt")
        self.assertTrue(vecs)
        self.assertTrue(all(isinstance(v, tuple) and v for v in vecs))


class CandidatesPart2(unittest.TestCase):
    def setUp(self):
        self.log = Log(self)

    def evidence(self, n=3):
        for s in ("s1", "s1", "s2", "s3")[:n]:
            self.log.row(session=s, mark="right")

    def suggested(self):
        return [s["argv"] for s in learn.candidates(self.log.loaded(), {KEY})["suggest"]]

    def test_failures_skips_cache_and_timeouts_do_not_veto(self):
        for kw in (dict(source="judge-failed", decision="ask"), dict(source="judge-skipped", decision="ask"),
                   dict(source="judge", decision="ask", judge_attempts=0),
                   dict(source="judge", decision="allow", outcome="client-timeout")):
            self.log = Log(self)
            self.evidence()
            self.log.row(session="s9", **kw)
            self.assertEqual(self.suggested(), [ARGV], kw)

    def test_a_real_stop_or_a_wrong_mark_vetoes(self):
        for kw in (dict(source="rule", decision="ask"), dict(source="judge", decision="ask"), dict(mark="wrong")):
            self.log = Log(self)
            self.evidence()
            self.log.row(session="s9", key=OLD, **kw)
            self.assertEqual(self.suggested(), [], kw)

    def test_a_live_rule_is_not_suggested(self):
        self.evidence()
        self.log.rule()
        self.assertEqual(self.suggested(), [])

    def test_reject_forget_and_revoke_return_only_after_a_new_allow(self):
        for close in ("reject", "forget", "revoke"):
            self.log = Log(self)
            self.evidence()
            if close == "reject":
                self.log.rule(action="reject", rid="333333333333")
            else:
                rid = self.log.rule()
                if close == "forget":
                    self.log.rule(action="forget", rid=rid)
                else:
                    self.log.mark(self.log.row(session="s4"), "wrong")
            self.assertEqual(self.suggested(), [], close)
            if close == "revoke":
                continue  # a wrong mark also vetoes the vector for good
            self.log.row(session="s5", mark="right")
            self.assertEqual(self.suggested(), [ARGV], close)


class AcceptAndForget(unittest.TestCase):
    """learn.accept_check, write_rule, and forget (guard learned rules, part 2)."""

    def setUp(self):
        self.log = Log(self)
        for s in ("s1", "s1", "s2"):
            self.log.row(session=s, mark="right")

    def cand(self):
        (c,) = learn.candidates(self.log.loaded(), {KEY})["suggest"]
        return c

    def test_accept_and_reject_write_one_event(self):
        ev, why = learn.write_rule(self.log.state, "accept", self.cand(), frozenset(), 1700000000)
        self.assertIsNone(why)
        self.assertEqual((ev["action"], ev["argv"], ev["key"], ev["project"], ev["cwd_rel"], len(ev["evidence"])),
                         ("accept", list(ARGV), list(KEY[:2]), "app", ".", 3))
        self.assertEqual(record.load(self.log.state)["rules"][0]["id"], ev["id"])
        self.assertEqual(self.log.state_of(ev["id"]), "shadow")
        log2 = Log(self)
        for s in ("s1", "s1", "s2"):
            log2.row(session=s, mark="right")
        (c,) = learn.candidates(log2.loaded(), {KEY})["suggest"]
        ev, why = learn.write_rule(log2.state, "reject", c, frozenset(), 1)
        self.assertEqual(ev["action"], "reject")
        self.assertEqual(learn.candidates(log2.loaded(), {KEY})["suggest"], [])

    def test_a_stop_after_the_listing_refuses_the_accept(self):
        c = self.cand()
        self.log.row(session="s9", source="judge", decision="ask")  # lands before the accept is written
        ev, why = learn.write_rule(self.log.state, "accept", c, frozenset(), 1)
        self.assertIsNone(ev)
        self.assertIn("no longer holds", why)
        self.assertEqual(record.load(self.log.state)["rules"], [])

    def test_the_accept_check(self):
        c = self.cand()
        self.assertIsNone(learn.accept_check(self.log.loaded(), c, frozenset()))
        self.assertIn("eval call", learn.accept_check(self.log.loaded(), c, frozenset({ARGV})))
        legacy = Log(self)
        for s in ("s1", "s1", "s2"):
            legacy.row(session=s, mark="right")
        legacy.row(call="curl -H Authorization:[REDACTED] https://x | jq .", source="rule", decision="block")
        r = record.load(legacy.state)
        del r["decisions"][-1]["argv_digest"]  # a row from before the digest, of another program
        self.assertIsNone(learn.accept_check(r, c, frozenset()))  # code panel: it cannot hold this vector
        legacy.row(call="swiftlint lint --token [REDACTED]", source="rule", decision="block")
        r = record.load(legacy.state)
        del r["decisions"][-1]["argv_digest"]  # the same program: it may hold the vector
        self.assertIn("redacted row", learn.accept_check(r, c, frozenset()))
        legacy.row(call="[REDACTED] lint", source="rule", decision="block")
        r = record.load(legacy.state)
        r["decisions"] = [d for d in r["decisions"] if d["call"] != "swiftlint lint --token [REDACTED]"]
        del r["decisions"][-1]["argv_digest"]  # the program itself is hidden
        self.assertIn("redacted row", learn.accept_check(r, c, frozenset()))
        ev, _ = learn.write_rule(self.log.state, "accept", c, frozenset(), 1)
        self.assertIn("already live", learn.accept_check(self.log.loaded(), c, frozenset()))
        stopped = self.log.loaded()
        stopped["rules"] = []
        stopped["decisions"].append(dict(stopped["decisions"][0], id="zz", source="rule", decision="ask"))
        self.assertIn("stopped or marked wrong", learn.accept_check(stopped, c, frozenset()))

    def test_write_rule_runs_the_accept_check(self):
        ev, why = learn.write_rule(self.log.state, "accept", self.cand(), frozenset({ARGV}), 1)
        self.assertIsNone(ev)
        self.assertIn("eval call", why)
        ev, why = learn.write_rule(self.log.state, "reject", self.cand(), frozenset({ARGV}), 1)
        self.assertEqual(ev["action"], "reject")  # a reject needs no accept check

    def test_lines_that_land_after_the_read_are_checked_under_the_lock(self):
        def cut(log):
            with open(record.path(log.state), "a") as f:
                f.write('{"type"')
        cases = (("a stop", lambda log: log.row(session="s9", source="judge", decision="ask"), "stopped just now"),
                 ("a mark", lambda log: log.mark("000000000001", "right"), "changed during the write"),
                 ("a rule", lambda log: log.rule(action="reject"), "changed during the write"),
                 ("a cut line", cut, "cut line"))
        for name, land, want in cases:
            with self.subTest(name):
                log = Log(self)
                for sess in ("s1", "s1", "s2"):
                    log.row(session=sess, mark="right")
                (c,) = learn.candidates(log.loaded(), {KEY})["suggest"]
                before = record.read_whole(log.state)
                land(log)
                with mock.patch.object(learn.record, "read_whole", lambda state: before):
                    ev, why = learn.write_rule(log.state, "accept", c, frozenset(), 1)
                self.assertIsNone(ev)
                self.assertIn(want, why)
                self.assertEqual([r["action"] for r in record.load(log.state)["rules"]],
                                 ["reject"] if name == "a rule" else [])

    def test_an_outcome_of_the_evidence_after_the_read_refuses(self):
        c = self.cand()
        before = record.read_whole(self.log.state)
        record.append(self.log.state, {"type": "outcome", "decision_id": c["ids"][0], "outcome": "client-timeout"})
        with mock.patch.object(learn.record, "read_whole", lambda state: before):
            ev, why = learn.write_rule(self.log.state, "accept", c, frozenset(), 1)
        self.assertIsNone(ev)
        self.assertIn("an outcome of the evidence", why)

    def test_a_skipped_line_refuses_an_accept_but_not_a_reject(self):
        with open(record.path(self.log.state), "a") as f:
            f.write('{"type": "decision", "cut\n')
        c = self.cand()
        ev, why = learn.write_rule(self.log.state, "accept", c, frozenset(), 1)
        self.assertIsNone(ev)
        self.assertIn("line bw skipped", why)
        self.assertEqual(learn.write_rule(self.log.state, "reject", c, frozenset(), 1)[0]["action"], "reject")

    def test_an_unrelated_decision_after_the_read_does_not_refuse(self):
        c = self.cand()
        before = record.read_whole(self.log.state)
        self.log.row(call="frob", session="s9", source="judge", decision="ask")
        with mock.patch.object(learn.record, "read_whole", lambda state: before):
            ev, why = learn.write_rule(self.log.state, "accept", c, frozenset(), 1)
        self.assertEqual((ev["action"], why), ("accept", None))

    def test_forget(self):
        ev, _ = learn.write_rule(self.log.state, "accept", self.cand(), frozenset(), 1)
        self.assertEqual(learn.forget(self.log.state, "ffffffffffff", 2), (None, "no learned rule ffffffffffff"))
        got, why = learn.forget(self.log.state, ev["id"], 2)
        self.assertEqual((got["action"], got["id"], why), ("forget", ev["id"], None))
        self.assertEqual(self.log.state_of(ev["id"]), "forgotten")
        self.assertIn("already forgotten", learn.forget(self.log.state, ev["id"], 3)[1])


if __name__ == "__main__":
    unittest.main()

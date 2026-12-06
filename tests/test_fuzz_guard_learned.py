"""Seeded randomized tests for learned rules (guard learned rules, part 2): the lift changes a decision
only from the learnable gray to a learned allow, only on an exact eligible match, and only while the
guard acts; a shadow rule changes no decision. All data is generated."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import fuzzing  # noqa: E402
from lead.guard import learn  # noqa: E402
from lead.guard.normalise import Call  # noqa: E402
from lead.guard.rules import RuleContext, _Env, decide  # noqa: E402

PROGRAMS = ("swiftlint", "tool", "make-docs", "frob", "curl", "git", "gh", "timeout", "Python3", "./x", "sed", "cat",
            "ls", "rm", "make", "python3", "node")
ARGS = ("lint", "--strict", "a", "'a b'", '"q"', "x*", "~/y", "#c", "$HOME", "a;b", "|", "\x01", "\x00", "1", "-v",
        "src/x.c", "'lint'", "\\-n", "[REDACTED]", "‮z")
PROJECTS = ("app", "other")
MODES = ("acting", "shadow")


class FuzzLearned(fuzzing.FuzzCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp(prefix="bw-learn-fuzz-"))
        cls.wt = os.path.join(cls.tmp, "wt")
        os.makedirs(os.path.join(cls.wt, "src", "inner", ".git"))
        cls.ctx = RuleContext(worktree=cls.wt, git_dir=os.path.join(cls.wt, ".git"),
                              common_dir=os.path.join(cls.wt, ".git"), home=os.path.join(cls.tmp, "home"),
                              protected_branches=["main"], deploy_commands=[], push_dest=lambda r, s: None,
                              is_pristine=lambda p: True)
        cls.env = _Env(cls.ctx)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def gen(self, rng):
        cmd = " ".join([rng.choice(PROGRAMS)] + [rng.choice(ARGS) for _ in range(rng.randint(0, 4))])
        cwd = rng.choice((self.wt, os.path.join(self.wt, "src"), os.path.join(self.wt, "src", "inner"), self.tmp))
        call = Call("pi", "bash", "shell", cmd, (), None, {}, cwd, self.wt)
        # a snapshot from vectors of other generated calls, and sometimes this call's own vector
        pool = [" ".join([rng.choice(PROGRAMS)] + [rng.choice(ARGS) for _ in range(rng.randint(0, 3))])
                for _ in range(4)] + ([cmd] if rng.random() < 0.6 else [])
        acting, shadow = {}, {}
        project = rng.choice(PROJECTS)
        for i, text in enumerate(pool):
            argv = learn.eligible(text)[0]
            if argv is None:
                continue
            here = rng.random() < 0.7  # mostly this session's project and the call's own cwd, so matches happen
            k = (project if here else rng.choice(PROJECTS),
                 (learn.cwd_rel(cwd, self.wt) if here else None) or rng.choice((".", "src", "src/inner")), argv)
            (acting if rng.random() < 0.5 else shadow)[k] = "%012x" % i
        mode = rng.choice(MODES)
        if rng.random() < 0.1:  # a sure acting match, so no seed can leave the acting path unexercised
            cmd = " ".join(["swiftlint"] + [rng.choice(("lint", "--strict", "-v", "src/x.c")) for _ in range(rng.randint(0, 3))])
            cwd = rng.choice((self.wt, os.path.join(self.wt, "src")))
            call = Call("pi", "bash", "shell", cmd, (), None, {}, cwd, self.wt)
            acting[(project, learn.cwd_rel(cwd, self.wt), learn.eligible(cmd)[0])] = "%012x" % 99
            mode = "acting"
        return call, learn.Snapshot(acting, shadow, 0), {"project": project}, mode

    def test_shadow_rules_change_no_decision(self):
        def check(v):
            call, snap, session, mode = v
            snap = learn.Snapshot({}, {**snap.shadow, **snap.acting}, 0)
            got = learn.lift(call, decide(call, self.ctx), snap, session, mode, self.wt, self.env.nested)
            self.assertNotEqual((got or ("",))[0], "acting", call.command)
        self.each(self.gen, check)

    def test_acting_lift_only_on_exact_eligible_gray(self):
        acted = []

        def check(v):
            call, snap, session, mode = v
            d = decide(call, self.ctx)
            got = learn.lift(call, d, snap, session, mode, self.wt, self.env.nested)
            if got is None:
                return
            kind, rid = got
            argv = learn.eligible(call.command)[0]
            self.assertIsNotNone(argv, call.command)
            self.assertEqual((d.decision, d.source, d.rule), ("ask", "gray", "gray:unknown-command"))
            rel = learn.cwd_rel(call.cwd, self.wt)
            self.assertFalse(self.env.nested(call.cwd))
            k = (session["project"], rel, argv)
            if kind == "acting":
                acted.append(call.command)
                self.assertEqual(mode, "acting")
                self.assertEqual(snap.acting.get(k), rid)
            else:
                self.assertIn(rid, (snap.shadow.get(k), snap.acting.get(k)))
                self.assertTrue(k in snap.shadow or mode == "shadow")
        self.each(self.gen, check)
        if fuzzing.iterations() >= 100:  # the invariant must have been exercised, not passed vacuously
            self.assertTrue(acted, f"seed={fuzzing.seed()}: no acting lift in the run")


if __name__ == "__main__":
    unittest.main()

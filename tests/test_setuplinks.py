import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from lead import setuplinks
from lead.paths import ConfigError

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BW = os.path.join(REPO, "bin", "bw")
NAMES = ("alpha", "beta")
DIRS = (".claude/skills", ".agents/skills")


def spit(path, text="x\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def slurp(path):
    with open(path) as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = os.path.realpath(self.tmp.name)
        self.t = t
        self.root = os.path.join(t, "clone")
        self.home = os.path.join(t, "home")
        self.state = os.path.join(t, "state")
        os.makedirs(self.home)
        for n in NAMES:
            spit(os.path.join(self.root, "skills", n, "SKILL.md"), f"---\nname: {n}\n---\n")
        spit(os.path.join(self.root, "skills", "README.md"), "map\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_links(self, check=False):
        return setuplinks.link_skills(root=self.root, home=self.home, state=self.state, check=check)

    def p(self, d, n):
        return os.path.join(self.home, d, n)

    def src(self, n):
        return os.path.realpath(os.path.join(self.root, "skills", n))

    def records(self):
        return json.loads(slurp(os.path.join(self.state, "links.json")))

    def text(self, lines):
        return "\n".join(lines)


class FindTest(Base):
    def test_find_skills_ignores_files(self):
        self.assertEqual(setuplinks.find_skills(self.root), ["alpha", "beta"])


class LinkTest(Base):
    def test_links_every_skill_into_both_dirs(self):
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)
        for d in DIRS:
            for n in NAMES:
                self.assertTrue(os.path.islink(self.p(d, n)))
                self.assertEqual(os.path.realpath(self.p(d, n)), self.src(n))
        rec = self.records()
        self.assertEqual(rec["v"], 1)
        self.assertEqual(set(rec["links"]), {self.p(d, n) for d in DIRS for n in NAMES})
        self.assertEqual(rec["links"][self.p(DIRS[0], "alpha")], self.src("alpha"))
        self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o700)
        self.assertTrue(all(l.startswith("bw setup skills: ") for l in lines))
        self.assertEqual(lines[-1], f"bw setup skills: source {self.root}/skills")

    def test_second_run_is_ok_and_writes_nothing(self):
        self.run_links()
        watched = [self.state, os.path.join(self.state, "links.json")]
        watched += [os.path.join(self.home, d) for d in (".claude", ".claude/skills", ".agents", ".agents/skills")]
        before = [os.lstat(w).st_mtime_ns for w in watched]
        code, lines = self.run_links()
        self.assertEqual(code, 0)
        self.assertEqual([os.lstat(w).st_mtime_ns for w in watched], before)
        body = [l for l in lines if " source " not in l]
        self.assertEqual(len(body), 4)
        self.assertTrue(all(" ok " in l for l in body), body)

    def test_adopts_an_existing_correct_link(self):
        os.makedirs(os.path.join(self.home, ".claude", "skills"))
        os.symlink(os.path.join(self.root, "skills", "alpha"), self.p(DIRS[0], "alpha"))
        code, lines = self.run_links()
        self.assertEqual(code, 0)
        self.assertIn(f"bw setup skills: ok {self.p(DIRS[0], 'alpha')}", lines)
        self.assertIn(self.p(DIRS[0], "alpha"), self.records()["links"])

    def test_relative_hand_link_is_ok_but_not_recorded(self):
        os.makedirs(os.path.join(self.home, ".claude", "skills"))
        rel = os.path.relpath(os.path.join(self.root, "skills", "alpha"), os.path.join(self.home, ".claude", "skills"))
        os.symlink(rel, self.p(DIRS[0], "alpha"))
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)
        self.assertTrue(any(l.startswith(f"bw setup skills: ok {self.p(DIRS[0], 'alpha')} (not recorded") for l in lines), lines)
        self.assertNotIn(self.p(DIRS[0], "alpha"), self.records()["links"])
        self.assertEqual(os.readlink(self.p(DIRS[0], "alpha")), rel)

    def test_corrupt_links_json_warns_and_is_kept(self):
        spit(os.path.join(self.state, "links.json"), "{not json")
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)
        self.assertEqual(len([l for l in lines if "warning" in l]), 1, lines)
        self.assertEqual(slurp(os.path.join(self.state, "links.json")), "{not json")
        self.assertTrue(os.path.islink(self.p(DIRS[0], "alpha")))

    def test_symlinked_skills_dir_is_refused_once(self):
        real = os.path.join(self.t, "realskills")
        os.rename(os.path.join(self.root, "skills"), real)
        os.symlink(real, os.path.join(self.root, "skills"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        self.assertEqual([l for l in lines if "refusing" in l], [f"bw setup skills: refusing {self.root}/skills: a symlink"])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude")))

    def test_permission_error_is_one_line_not_a_traceback(self):
        with mock.patch("os.symlink", side_effect=PermissionError(13, "Permission denied")):
            code, lines = self.run_links()
        self.assertEqual(code, 1)
        self.assertEqual(len([l for l in lines if "cannot link" in l]), 4, lines)
        self.run_links()
        shutil.rmtree(os.path.join(self.root, "skills", "alpha"))
        with mock.patch("os.unlink", side_effect=PermissionError(13, "Permission denied")):
            code, lines = self.run_links()
        self.assertEqual(code, 1)
        self.assertTrue(any("cannot remove" in l for l in lines), lines)

    def test_state_write_error_is_one_line(self):
        with mock.patch("lead.setuplinks.write_json_atomic", side_effect=PermissionError(13, "Permission denied")):
            code, lines = self.run_links()
        self.assertEqual(code, 1)
        self.assertEqual(len([l for l in lines if "cannot write" in l]), 1, lines)

    def test_an_unwritable_state_dir_is_one_line(self):   # B5: the lock used to raise a traceback
        spit(self.state, "a file where the state dir goes\n")
        for label, run in (("skills", self.run_links),
                           ("commands", lambda: setuplinks.link_commands(root=self.root, home=self.home, state=self.state))):
            if label == "commands":
                for n in setuplinks.COMMANDS:
                    spit(os.path.join(self.root, "bin", n), "#!/bin/sh\n")
            with self.subTest(label):
                code, lines = run()
                self.assertEqual(code, 1)
                bad = [l for l in lines if "cannot write" in l]
                self.assertEqual(bad, [l for l in lines if os.path.join(self.state, "links.json") in l], lines)
                self.assertEqual(len(bad), 1, lines)
                self.assertTrue(lines[-1].endswith("source " + os.path.join(self.root, "skills" if label == "skills" else "bin")))
                for d in (".claude", ".agents", ".local"):
                    self.assertFalse(os.path.lexists(os.path.join(self.home, d)), "nothing linked without the lock")
                self.assertEqual(slurp(self.state), "a file where the state dir goes\n")

    def test_keeps_other_skills(self):
        mine = os.path.join(self.home, ".claude", "skills", "mine", "SKILL.md")
        spit(mine, "mine\n")
        self.run_links()
        self.assertEqual(slurp(mine), "mine\n")

    def test_refuses_real_dir_and_foreign_link(self):
        other = os.path.join(self.t, "other", "skills", "beta")
        spit(os.path.join(other, "SKILL.md"))
        spit(os.path.join(self.p(DIRS[0], "alpha"), "SKILL.md"), "theirs\n")
        os.makedirs(os.path.join(self.home, ".agents", "skills"))
        os.symlink(other, self.p(DIRS[1], "beta"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        txt = self.text(lines)
        self.assertIn(f"refusing {self.p(DIRS[0], 'alpha')}: not a link; move it aside to link alpha", txt)
        self.assertIn(f"refusing {self.p(DIRS[1], 'beta')}: links to {other}", txt)
        self.assertEqual(slurp(os.path.join(self.p(DIRS[0], "alpha"), "SKILL.md")), "theirs\n")
        self.assertEqual(os.readlink(self.p(DIRS[1], "beta")), other)
        self.assertTrue(os.path.islink(self.p(DIRS[0], "beta")))
        self.assertTrue(os.path.islink(self.p(DIRS[1], "alpha")))
        self.assertNotIn(self.p(DIRS[0], "alpha"), self.records()["links"])

    def test_refuses_symlinked_parent(self):
        dot = os.path.join(self.t, "dotfiles", "claude")
        os.makedirs(os.path.join(dot, "skills"))
        os.symlink(dot, os.path.join(self.home, ".claude"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        refusing = [l for l in lines if "refusing" in l]
        self.assertEqual(len(refusing), 1, lines)
        self.assertIn(os.path.join(self.home, ".claude"), refusing[0])
        self.assertIn("is a symlink", refusing[0])
        self.assertEqual(os.listdir(os.path.join(dot, "skills")), [])
        for n in NAMES:
            self.assertTrue(os.path.islink(self.p(DIRS[1], n)))

    def test_refuses_symlinked_skills_dir(self):
        dot = os.path.join(self.t, "dotfiles", "skills")
        os.makedirs(dot)
        os.makedirs(os.path.join(self.home, ".agents"))
        os.symlink(dot, os.path.join(self.home, ".agents", "skills"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        refusing = [l for l in lines if "refusing" in l]
        self.assertEqual(len(refusing), 1, lines)
        self.assertIn(os.path.join(self.home, ".agents", "skills"), refusing[0])
        self.assertEqual(os.listdir(dot), [])
        for n in NAMES:
            self.assertTrue(os.path.islink(self.p(DIRS[0], n)))

    def test_refuses_a_parent_that_is_a_file(self):
        spit(os.path.join(self.home, ".agents", "skills"), "file\n")
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        refusing = [l for l in lines if "refusing" in l]
        self.assertEqual(len(refusing), 1, lines)
        self.assertIn("is not a directory", refusing[0])

    def test_refuses_source_escape(self):
        outside = os.path.join(self.t, "outside")
        spit(os.path.join(outside, "SKILL.md"))
        spit(os.path.join(outside, "x"))
        shutil.rmtree(os.path.join(self.root, "skills", "alpha"))
        os.symlink(outside, os.path.join(self.root, "skills", "alpha"))
        os.symlink(os.path.join(outside, "x"), os.path.join(self.root, "skills", "beta", "notes.md"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        txt = self.text(lines)
        self.assertIn("refusing skill alpha: a symlink", txt)
        self.assertIn("refusing skill beta: notes.md is a symlink", txt)
        for d in DIRS:
            for n in NAMES:
                self.assertFalse(os.path.lexists(self.p(d, n)))

    def test_source_problem_directly(self):
        self.assertIsNone(setuplinks.source_problem(self.root, "alpha"))
        # A link that stays in the clone is refused too: it can be pointed out of the clone later.
        os.symlink(os.path.join(self.root, "skills", "beta", "SKILL.md"),
                   os.path.join(self.root, "skills", "alpha", "inner.md"))
        self.assertEqual(setuplinks.source_problem(self.root, "alpha"), "inner.md is a symlink")

    def test_a_directory_link_inside_a_skill_is_refused_with_its_descendants(self):
        # os.walk does not follow a directory link, so the files behind it were never checked.
        outside = os.path.join(self.t, "outside")
        spit(os.path.join(outside, "deep", "x.md"))
        os.makedirs(os.path.join(self.root, "skills", "alpha", "sub"))
        os.symlink(outside, os.path.join(self.root, "skills", "alpha", "sub", "ref"))
        self.assertEqual(setuplinks.source_problem(self.root, "alpha"), os.path.join("sub", "ref") + " is a symlink")
        os.remove(os.path.join(self.root, "skills", "alpha", "sub", "ref"))
        os.symlink(os.path.join(self.root, "skills", "beta"), os.path.join(self.root, "skills", "alpha", "sub", "ref"))
        self.assertIsNotNone(setuplinks.source_problem(self.root, "alpha"))
        os.remove(os.path.join(self.root, "skills", "alpha", "sub", "ref"))
        os.symlink(os.path.join(self.t, "gone"), os.path.join(self.root, "skills", "alpha", "sub", "ref"))
        self.assertIsNotNone(setuplinks.source_problem(self.root, "alpha"))

    def test_a_dangling_skill_link_is_refused_not_ignored(self):
        os.symlink(os.path.join(self.t, "gone"), os.path.join(self.root, "skills", "gamma"))
        code, lines = self.run_links()
        self.assertEqual(code, 1, lines)
        self.assertIn("refusing skill gamma: a symlink that is not a skill", self.text(lines))
        for d in DIRS:  # the real skills are still linked
            for n in NAMES:
                self.assertTrue(os.path.islink(self.p(d, n)))
            self.assertFalse(os.path.lexists(self.p(d, "gamma")))
        self.assertEqual(self.run_links(check=True)[0], 1)

    def test_a_link_run_takes_the_state_lock(self):
        taken = []
        real = setuplinks.locked_dir

        def spy(d):
            taken.append(d)
            return real(d)
        with mock.patch.object(setuplinks, "locked_dir", spy):
            self.run_links()
            self.run_links(check=True)
        self.assertEqual(taken, [os.path.join(self.state, "links.lock.d")])

    def test_check_writes_nothing(self):
        code, lines = self.run_links(check=True)
        self.assertEqual(code, 1)
        self.assertEqual(len([l for l in lines if "would link" in l]), 4)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".agents")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "links.json")))
        self.assertFalse(os.path.exists(self.state))

    def test_check_passes_after_a_link_run(self):
        self.run_links()
        code, lines = self.run_links(check=True)
        self.assertEqual(code, 0, lines)

    def test_no_skills_exits_1(self):
        shutil.rmtree(os.path.join(self.root, "skills"))
        os.makedirs(os.path.join(self.root, "skills"))
        code, lines = self.run_links()
        self.assertEqual(code, 1)
        self.assertIn(f"bw setup skills: no skills under {self.root}/skills", lines)
        self.assertEqual(lines[-1], f"bw setup skills: source {self.root}/skills")


class CleanupTest(Base):
    def test_removes_only_recorded_stale_links(self):
        self.run_links()
        shutil.rmtree(os.path.join(self.root, "skills", "alpha"))
        os.symlink(os.path.join(self.root, "skills", "gone"), self.p(DIRS[0], "gone"))
        os.symlink("/nonexistent/x", self.p(DIRS[0], "theirs"))
        code, lines = self.run_links(check=True)
        self.assertEqual(code, 1)
        stale = [l for l in lines if "stale link" in l]
        self.assertEqual(len(stale), 2, lines)
        self.assertTrue(all("alpha" in l for l in stale))
        self.assertTrue(os.path.islink(self.p(DIRS[0], "alpha")))
        self.assertIn(self.p(DIRS[0], "alpha"), self.records()["links"])
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)
        self.assertEqual(len([l for l in lines if "removed stale link" in l]), 2)
        for d in DIRS:
            self.assertFalse(os.path.lexists(self.p(d, "alpha")))
            self.assertTrue(os.path.islink(self.p(d, "beta")))
        self.assertTrue(os.path.islink(self.p(DIRS[0], "gone")))
        self.assertTrue(os.path.islink(self.p(DIRS[0], "theirs")))
        self.assertNotIn(self.p(DIRS[0], "alpha"), self.records()["links"])

    def test_removes_link_whose_target_lost_its_skill_md(self):
        self.run_links()
        os.remove(os.path.join(self.root, "skills", "beta", "SKILL.md"))
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)
        for d in DIRS:
            self.assertFalse(os.path.lexists(self.p(d, "beta")))
            self.assertTrue(os.path.islink(self.p(d, "alpha")))

    def test_never_touches_a_replaced_entry(self):
        self.run_links()
        victim = self.p(DIRS[0], "alpha")
        os.remove(victim)
        spit(os.path.join(victim, "SKILL.md"), "mine\n")
        shutil.rmtree(os.path.join(self.root, "skills", "alpha"))
        code, lines = self.run_links()
        self.assertEqual(code, 0, lines)  # alpha left the clone, so nothing refuses
        self.assertEqual(slurp(os.path.join(victim, "SKILL.md")), "mine\n")
        self.assertNotIn(victim, self.records()["links"])

    def test_target_outside_the_clone_skills_is_never_removed(self):
        self.run_links()
        link = self.p(DIRS[0], "alpha")
        rec = self.records()
        elsewhere = os.path.join(self.t, "elsewhere", "alpha")
        rec["links"][link] = elsewhere
        os.remove(link)
        os.symlink(elsewhere, link)
        with open(os.path.join(self.state, "links.json"), "w") as f:
            json.dump(rec, f)
        self.run_links()
        self.assertTrue(os.path.islink(link))


class StateTest(unittest.TestCase):
    def test_state_dir_resolution(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            env = {"BW_STATE_DIR": os.path.join(t, "s"), "BALANCEWHEEL_CONFIG": os.path.join(t, "missing.json")}
            with mock.patch.dict(os.environ, env):
                self.assertEqual(setuplinks.resolve_state(t), os.path.join(t, "s"))
            del env["BW_STATE_DIR"]
            with mock.patch.dict(os.environ, env):
                os.environ.pop("BW_STATE_DIR", None)
                self.assertEqual(setuplinks.resolve_state(t), os.path.join(t, ".local", "state", "balancewheel"))
                spit(env["BALANCEWHEEL_CONFIG"], "{not json")
                with self.assertRaises(ConfigError):
                    setuplinks.resolve_state(t)


class CommandsTest(Base):
    def setUp(self):
        super().setUp()
        for n in setuplinks.COMMANDS:
            spit(os.path.join(self.root, "bin", n), "#!/bin/sh\n")
        self.bin = os.path.join(self.home, ".local", "bin")

    def run_cmds(self, check=False):
        return setuplinks.link_commands(root=self.root, home=self.home, state=self.state, check=check)

    def test_a_commands_run_takes_the_state_lock(self):
        # The same lock as bw setup skills: both commands read and write the one links.json.
        taken = []
        real = setuplinks.locked_dir

        def spy(d):
            taken.append(d)
            return real(d)
        with mock.patch.object(setuplinks, "locked_dir", spy):
            self.assertEqual(self.run_cmds()[0], 0)
            self.run_cmds(check=True)
        self.assertEqual(taken, [os.path.join(self.state, "links.lock.d")])
        self.assertIs(setuplinks.locked_dir, __import__("lead.paths", fromlist=["locked_dir"]).locked_dir)

    def csrc(self, n):
        return os.path.realpath(os.path.join(self.root, "bin", n))

    def test_links_both_commands(self):
        code, lines = self.run_cmds()
        self.assertEqual(code, 0, lines)
        for n in setuplinks.COMMANDS:
            self.assertEqual(os.readlink(os.path.join(self.bin, n)), self.csrc(n))
            self.assertEqual(self.records()["links"][os.path.join(self.bin, n)], self.csrc(n))
        self.assertTrue(all(l.startswith("bw setup commands: ") for l in lines))
        self.assertEqual(lines[-1], f"bw setup commands: source {self.root}/bin")
        code, lines = self.run_cmds()
        self.assertEqual(code, 0)
        self.assertEqual(len([l for l in lines if " ok " in l]), 2, lines)

    def test_refuses_foreign_bw(self):
        spit(os.path.join(self.bin, "bw"), "#!/bin/sh\necho other\n")
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertIn(f"bw setup commands: refusing {self.bin}/bw: not a link; another program may own it; move it aside or link it by hand", lines)
        self.assertEqual(slurp(os.path.join(self.bin, "bw")), "#!/bin/sh\necho other\n")
        self.assertFalse(os.path.islink(os.path.join(self.bin, "bw")))
        self.assertEqual(os.readlink(os.path.join(self.bin, "bw-statusline")), self.csrc("bw-statusline"))
        self.assertNotIn(os.path.join(self.bin, "bw"), self.records()["links"])

    def test_refuses_link_to_other_clone(self):
        other = os.path.join(self.t, "other", "bin", "bw")
        spit(other, "x\n")
        os.makedirs(self.bin)
        os.symlink(other, os.path.join(self.bin, "bw"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertIn(f"bw setup commands: refusing {self.bin}/bw: links to {other}; move it aside to link bw", lines)
        self.assertEqual(os.readlink(os.path.join(self.bin, "bw")), other)

    def test_refuses_symlinked_bin_dir(self):
        real = os.path.join(self.t, "dotfiles-bin")
        os.makedirs(real)
        os.makedirs(os.path.join(self.home, ".local"))
        os.symlink(real, self.bin)
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertTrue(any(f"refusing {self.bin}: {self.bin} is a symlink" in l for l in lines), lines)
        self.assertEqual(os.listdir(real), [])

    def test_check_writes_nothing(self):
        code, lines = self.run_cmds(check=True)
        self.assertEqual(code, 1)
        self.assertEqual(len([l for l in lines if "would link" in l]), 2)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local")))
        self.assertFalse(os.path.exists(self.state))

    def test_missing_source_is_refused(self):
        os.unlink(os.path.join(self.root, "bin", "bw-statusline"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertTrue(any("refusing command bw-statusline" in l for l in lines), lines)
        self.assertTrue(os.path.islink(os.path.join(self.bin, "bw")))

    def test_removes_only_its_own_dangling_link(self):
        self.run_cmds()
        spit(os.path.join(self.bin, "mine"), "x\n")
        os.unlink(os.path.join(self.root, "bin", "bw-statusline"))
        code, lines = self.run_cmds()
        self.assertTrue(any("removed stale link" in l for l in lines), lines)
        self.assertFalse(os.path.lexists(os.path.join(self.bin, "bw-statusline")))
        self.assertTrue(os.path.exists(os.path.join(self.bin, "mine")))
        self.assertTrue(os.path.islink(os.path.join(self.bin, "bw")))

    def test_keeps_recorded_dangling_link_outside_clone_bin(self):
        gone = os.path.join(self.t, "elsewhere", "bw")
        os.makedirs(self.bin)
        os.symlink(gone, os.path.join(self.bin, "bw"))
        os.makedirs(self.state)
        spit(os.path.join(self.state, "links.json"),
             json.dumps({"v": 1, "links": {os.path.join(self.bin, "bw"): gone}}))
        code, lines = self.run_cmds()
        self.assertEqual(os.readlink(os.path.join(self.bin, "bw")), gone)
        self.assertFalse(any("removed stale" in l for l in lines), lines)
        self.assertEqual(self.records()["links"].get(os.path.join(self.bin, "bw")), gone)

    def test_symlinked_clone_bin_is_refused(self):
        real = os.path.join(self.t, "realbin")
        os.rename(os.path.join(self.root, "bin"), real)
        os.symlink(real, os.path.join(self.root, "bin"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertEqual(lines[0], f"bw setup commands: refusing {self.root}/bin: a symlink")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local")))

    def test_source_outside_clone_is_refused(self):
        out = os.path.join(self.t, "outside", "bw")
        spit(out, "x\n")
        os.unlink(os.path.join(self.root, "bin", "bw"))
        os.symlink(out, os.path.join(self.root, "bin", "bw"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertIn("bw setup commands: refusing command bw: a symlink", lines)
        self.assertFalse(os.path.lexists(os.path.join(self.bin, "bw")))
        self.assertTrue(os.path.islink(os.path.join(self.bin, "bw-statusline")))

    def test_a_symlink_source_inside_the_clone_is_refused(self):   # B6: the same rule as a skill
        os.unlink(os.path.join(self.root, "bin", "bw"))
        spit(os.path.join(self.root, "lead", "bw-real"), "#!/bin/sh\n")
        os.symlink(os.path.join(self.root, "lead", "bw-real"), os.path.join(self.root, "bin", "bw"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertIn("bw setup commands: refusing command bw: a symlink", lines)
        self.assertFalse(os.path.lexists(os.path.join(self.bin, "bw")))
        self.assertNotIn(os.path.join(self.bin, "bw"), self.records()["links"])
        self.assertTrue(os.path.islink(os.path.join(self.bin, "bw-statusline")))

    def test_dangling_link_at_bw_is_refused_and_unchanged(self):
        os.makedirs(self.bin)
        os.symlink(os.path.join(self.t, "nowhere"), os.path.join(self.bin, "bw"))
        code, lines = self.run_cmds()
        self.assertEqual(code, 1)
        self.assertTrue(any(f"refusing {self.bin}/bw: links to " in l and "move it aside to link bw" in l for l in lines), lines)
        self.assertEqual(os.readlink(os.path.join(self.bin, "bw")), os.path.join(self.t, "nowhere"))

    def test_skills_and_commands_share_one_record(self):
        self.run_links()
        self.run_cmds()
        self.assertEqual(len(self.records()["links"]), 6)
        self.run_links()
        self.assertEqual(len(self.records()["links"]), 6)


class CliTest(unittest.TestCase):
    def bw(self, t, *args, config=None, state=True):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BW_", "BALANCEWHEEL"))}
        env.update(HOME=t, BALANCEWHEEL_CONFIG=config or os.path.join(t, "missing.json"))
        # Some interpreters (Apple's Python 3.9) put their bytecode cache under ~/Library/Caches. That write is the
        # interpreter's, not bw's: keep it out so "writes nothing to HOME" checks bw alone.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if state:
            env["BW_STATE_DIR"] = os.path.join(t, "state")
        return subprocess.run([sys.executable, BW, "setup", *args], env=env, capture_output=True, text=True, cwd=t)

    def test_cli_needs_no_config(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.bw(t, "skills", "--check")
            self.assertIn(r.returncode, (0, 1), r.stderr)
            self.assertNotIn("config error", r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(t, ".claude")))

    def test_cli_broken_config_exits_2(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = os.path.join(t, "bad.json")
            spit(cfg, "{not json")
            r = self.bw(t, "skills", config=cfg, state=False)
            self.assertEqual(r.returncode, 2)
            self.assertIn("bw setup: config error:", r.stdout + r.stderr)

    def test_cc_switch_refuses_check(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.bw(t, "cc-switch", "--check")
            self.assertEqual(r.returncode, 2)
            self.assertIn("bw setup: --check applies to skills and commands only", r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(t, ".cc-switch")))

    def test_cli_setup_commands(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.bw(t, "commands", "--check")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertEqual(r.stdout.count("would link"), 2, r.stdout)
            self.assertEqual(os.listdir(t), [])

    def test_help_lists_setup_commands(self):
        with open(BW) as f:
            self.assertIn("  bw setup commands [--check]", f.read())

    def test_help_lists_setup_skills(self):
        with open(BW) as f:
            self.assertIn("  bw setup skills [--check]", f.read())


if __name__ == "__main__":
    unittest.main()

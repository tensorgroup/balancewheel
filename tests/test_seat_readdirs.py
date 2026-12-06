"""seats.readdirs and the read grants of seats.grants: other repos a seat may read (2026-12-05). Synthetic."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lead import handoff, sandbox  # noqa: E402
from lead.projects import resolve_project  # noqa: E402
from seats import grants, readdirs  # noqa: E402

GITENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, env=GITENV, text=True).stdout


def repo(where):
    where = Path(where)
    where.mkdir(parents=True, exist_ok=True)
    git(where, "init", "-q")
    (where / "f").write_text("x")
    git(where, "add", ".")
    git(where, "commit", "-qm", "i")
    return str(where)


class ReadDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        os.makedirs(os.path.join(self.home, ".ssh"))
        self.state = os.path.join(self.root, "state")
        os.mkdir(self.state)
        self.other = repo(os.path.join(self.root, "code", "other"))
        self.calls = []

    def git(self, wt, *args):
        self.calls.append(args)
        return handoff._git_rc(wt, *args)

    def resolve(self, path):
        return readdirs.resolve(path, self.state, self.home, git=self.git)

    def test_a_main_checkout_resolves_to_itself_and_its_git_dir(self):
        self.assertEqual(self.resolve(self.other),
                         {"worktree": self.other, "common_dir": os.path.join(self.other, ".git")})

    def test_a_linked_worktree_resolves_to_its_common_dir(self):
        wt = os.path.join(self.root, "code", "other-wt")
        git(self.other, "worktree", "add", "-q", wt)
        self.assertEqual(self.resolve(wt), {"worktree": wt, "common_dir": os.path.join(self.other, ".git")})

    def test_refusals_before_any_git_call(self):
        link = os.path.join(self.root, "link")
        os.symlink(self.other, link)
        cases = {"relative": "code/other", "link": link, "missing": os.path.join(self.root, "nope"),
                 "file": os.path.join(self.other, "f"), "home": self.home, "secret": os.path.join(self.home, ".ssh"),
                 "state": self.state, "holds the state": self.root, "root": "/"}
        for name, p in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    self.resolve(p)
        self.assertEqual(self.calls, [])

    def test_the_scratch_root_and_a_lead_store_are_refused(self):
        scratch = os.path.join(self.root, "tmp")
        store = os.path.join(self.home, ".codex", "sessions")
        os.makedirs(os.path.join(scratch, "bw-seats"))
        os.makedirs(store)
        with mock.patch.object(grants, "_system_temp_root", return_value=scratch):
            with self.assertRaises(ValueError):
                readdirs.check_dir(os.path.join(scratch, "bw-seats"), self.state, self.home)
        with mock.patch.object(grants, "lead_store_paths", return_value=[store]):
            with self.assertRaises(ValueError):
                readdirs.check_dir(store, self.state, self.home)

    def test_not_a_top_level_is_refused(self):
        sub = os.path.join(self.other, "sub")
        os.mkdir(sub)
        with self.assertRaises(ValueError) as cm:
            self.resolve(sub)
        self.assertIn("top level", str(cm.exception))

    def test_not_a_git_worktree_is_refused(self):
        plain = os.path.join(self.root, "plain")
        os.mkdir(plain)
        with self.assertRaises(ValueError):
            self.resolve(plain)

    def test_git_runs_the_safe_way(self):
        seen, real_run = [], subprocess.run

        def spy(argv, **kw):
            seen.append((argv, kw.get("env")))
            return real_run(argv, **kw)
        with mock.patch.object(handoff.subprocess, "run", spy):
            readdirs.resolve(self.other, self.state, self.home)
        rev = [(a, e) for a, e in seen if "rev-parse" in a]
        self.assertEqual(len(rev), 1)
        argv, env = rev[0]
        self.assertTrue(set(handoff.SAFE) <= set(argv))
        self.assertNotIn("GIT_DIR", env)

    def test_bind_refuses_a_common_dir_that_changed(self):
        wt = os.path.join(self.root, "code", "other-wt")
        git(self.other, "worktree", "add", "-q", wt)
        checked = self.resolve(wt)
        third = repo(os.path.join(self.root, "code", "third"))
        git(third, "worktree", "add", "-q", os.path.join(self.root, "code", "third-wt"))
        with open(os.path.join(wt, ".git"), "w") as f:  # the .git file now names another repository
            f.write("gitdir: " + os.path.join(third, ".git", "worktrees", "third-wt") + "\n")
        with self.assertRaises(ValueError) as cm:  # the other repository does not name it back
            readdirs.bind([(checked["worktree"], checked["common_dir"])], self.state, self.home)
        self.assertIn("does not list it", str(cm.exception))
        with open(os.path.join(third, ".git", "worktrees", "third-wt", "gitdir"), "w") as f:  # it does now
            f.write(os.path.join(wt, ".git") + "\n")
        with self.assertRaises(ValueError) as cm:  # the approved pair still differs
            readdirs.bind([(checked["worktree"], checked["common_dir"])], self.state, self.home)
        self.assertIn("changed", str(cm.exception))

    def test_a_commondir_file_or_a_borrowed_gitdir_is_refused(self):  # code review 2026-12-05
        secret = repo(os.path.join(self.root, "code", "secret"))
        with open(os.path.join(self.other, ".git", "commondir"), "w") as f:
            f.write(os.path.join(secret, ".git") + "\n")
        with self.assertRaises(ValueError) as cm:
            self.resolve(self.other)
        self.assertIn("commondir", str(cm.exception))
        os.unlink(os.path.join(self.other, ".git", "commondir"))
        wt = os.path.join(self.root, "code", "secret-wt")
        git(secret, "worktree", "add", "-q", wt)
        plain = os.path.join(self.root, "code", "plain")
        os.mkdir(plain)
        with open(os.path.join(plain, ".git"), "w") as f:  # names another worktree's admin dir
            f.write("gitdir: " + os.path.join(secret, ".git", "worktrees", "secret-wt") + "\n")
        with self.assertRaises(ValueError) as cm:
            self.resolve(plain)
        self.assertIn("does not list it", str(cm.exception))
        self.assertEqual(self.resolve(wt)["common_dir"], os.path.join(secret, ".git"))

    def test_bind_refuses_a_path_now_a_symlink(self):
        moved = os.path.join(self.root, "code", "moved")
        os.rename(self.other, moved)
        os.symlink(moved, self.other)
        with self.assertRaises(ValueError):
            readdirs.bind([(self.other, os.path.join(self.other, ".git"))], self.state, self.home)

    def test_bind_limits_the_count_and_parse_arg_splits(self):
        with self.assertRaises(ValueError):
            readdirs.bind([(self.other, None)] * 5, self.state, self.home)
        self.assertEqual(readdirs.parse_arg("/a=/a/.git"), ("/a", "/a/.git"))
        self.assertEqual(readdirs.parse_arg("/a"), ("/a", None))
        self.assertEqual(readdirs.arg({"worktree": "/a", "common_dir": "/a/.git"}), "/a=/a/.git")

    def test_the_attack_runs_own_read_dir_is_allowed_another_runs_is_not(self):
        attack = os.path.join(self.root, "attack")
        run = os.path.join(attack, "run.abc")
        os.makedirs(os.path.join(run, "state"))
        own = repo(os.path.join(run, "readrepo"))
        other_run = repo(os.path.join(attack, "run.xyz", "readrepo"))
        with mock.patch.object(sandbox, "SEAT_ATTACK_ROOT", attack):
            self.assertEqual(readdirs.check_dir(own, os.path.join(run, "state"), self.home), own)
            with self.assertRaises(ValueError):
                readdirs.check_dir(other_run, os.path.join(run, "state"), self.home)
            with self.assertRaises(ValueError):
                readdirs.check_dir(own, self.state, self.home)


class ReadGrants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(os.path.realpath(self.tmp.name))
        self.root = root
        self.project = resolve_project(repo(root / "app"), {"projects": {}, "default_profile": "d"})
        self.state = str(root / "state")
        os.mkdir(self.state)
        self.home = os.path.join(self.state, "seats", "homes", "s")
        os.makedirs(self.home)
        self.scratch = tempfile.mkdtemp(dir=grants.seat_scratch_root())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.scratch, ignore_errors=True))
        self.none = sandbox.RuntimeGrants([], [], {}, False, ())
        self.other = repo(root / "other")
        self.wt = str(root / "other-wt")
        git(self.other, "worktree", "add", "-q", self.wt)
        self.read = {"worktree": self.wt, "common_dir": os.path.join(self.other, ".git")}

    def grants(self, **kw):
        return grants.seat_grants(self.project, self.home, self.none, self.state, self.scratch, **kw)

    def test_a_read_dir_and_its_common_dir_are_reads_and_never_writes(self):
        g = self.grants(reads=[self.read])
        for p in (self.wt, os.path.join(self.other, ".git")):
            self.assertIn(p, g.read)
            self.assertFalse([r for r in g.rules if r[0] == "allow" and (p == r[2] or p.startswith(r[2] + "/")
                                                                          or r[2].startswith(p + "/"))], p)
        for backend in ("sandbox-exec", "nono"):
            with self.subTest(backend):
                full, cleanup = sandbox.wrap(["true"], g, backend, self.home, self.scratch, {}, [], allow_cwd=False)
                cleanup()

    def test_a_read_dir_overlapping_the_state_home_or_scratch_is_refused(self):
        for p in (self.state, self.home, self.scratch, os.path.dirname(self.state)):
            with self.subTest(p):
                with self.assertRaises(ValueError):
                    self.grants(reads=[{"worktree": p, "common_dir": p}])

    def test_a_read_dir_that_is_not_its_real_path_is_refused(self):
        link = str(self.root / "wt-link")
        os.symlink(self.wt, link)
        with self.assertRaises(ValueError):
            self.grants(reads=[{"worktree": link, "common_dir": self.read["common_dir"]}])


if __name__ == "__main__":
    unittest.main()

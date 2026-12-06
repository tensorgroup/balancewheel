"""panel.reads: the user's list of repos panel seats may read, and the checks (2026-12-05). Synthetic."""
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lead import handoff
from lead.projects import resolve_project
from panel import cli, reads

GITENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@t"}


def repo(where):
    os.makedirs(where, exist_ok=True)
    for a in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "i"]):
        subprocess.run(["git", "-C", where, *a], check=True, capture_output=True, env=GITENV)
    return where


class Reads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.home = os.path.join(self.root, "home")
        os.makedirs(os.path.join(self.home, ".ssh"))
        self.state = os.path.join(self.root, "state")
        os.mkdir(self.state)
        self.app = repo(os.path.join(self.root, "code", "app"))
        self.other = repo(os.path.join(self.root, "code", "other"))
        self.project = resolve_project(self.app, {"projects": {}, "default_profile": "d"})
        self.calls = []
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def git(self, wt, *args):
        self.calls.append((wt, args))
        return handoff._git_rc(wt, *args)

    def check(self, paths, from_lead=True):
        return reads.check(self.state, self.project, paths, from_lead, self.home, git=self.git)

    def test_add_list_rm_round_trip_and_the_file_is_0600(self):
        old = os.umask(0o022)
        try:
            self.assertEqual(reads.add(self.state, self.other), self.other)
        finally:
            os.umask(old)
        self.assertEqual(reads.load(self.state),
                         [{"worktree": self.other, "common_dir": os.path.join(self.other, ".git")}])
        self.assertEqual(stat.S_IMODE(os.stat(reads.path(self.state)).st_mode), 0o600)
        reads.add(self.state, self.other)  # twice: listed once
        self.assertEqual(reads.worktrees(self.state), [self.other])
        self.assertEqual(os.listdir(os.path.join(self.state, reads.STAGE)), [])  # no temp copy left
        self.assertTrue(reads.remove(self.state, self.other))
        self.assertFalse(reads.remove(self.state, self.other))
        self.assertEqual(reads.load(self.state), [])

    def test_add_refuses_what_check_refuses(self):
        for p in (os.path.join(self.home, ".ssh"), self.state, os.path.join(self.root, "nope")):
            with self.subTest(p):
                with self.assertRaises(ValueError):
                    reads.add(self.state, p)
        self.assertEqual(reads.load(self.state), [])

    def test_a_listed_dir_is_granted_to_a_lead_request(self):
        reads.add(self.state, self.other)
        self.assertEqual(self.check([self.other]),
                         [{"worktree": self.other, "common_dir": os.path.join(self.other, ".git")}])

    def test_an_unlisted_dir_is_refused_with_a_quoted_hint_and_no_git(self):
        odd = repo(os.path.join(self.root, "code", "it's here"))
        with self.assertRaises(ValueError) as cm:
            self.check([odd])
        self.assertIn("is not on the panel reads list", str(cm.exception))
        self.assertIn("bw panel reads add '", str(cm.exception))
        self.assertEqual(self.calls, [])

    def test_refusals_before_any_git_call(self):
        reads.add(self.state, self.other)
        self.calls.clear()
        os.makedirs(os.path.join(self.app, "sub"))
        cases = [("inside the worktree", [os.path.join(self.app, "sub")], False, "already granted"),
                 ("the worktree", [self.app], False, "already granted"),
                 ("the state dir", [self.state], False, "must not overlap"),
                 ("relative", ["code/other"], True, "absolute"),
                 ("five", [self.other] * 5, True, "at most 4")]
        for name, paths, from_lead, why in cases:
            with self.subTest(name):
                with self.assertRaises(ValueError) as cm:
                    self.check(paths, from_lead=from_lead)
                self.assertIn(why, str(cm.exception))
        self.assertEqual(self.calls, [])

    def test_the_copy_is_staged_in_the_panels_dir(self):  # code panel: a contained lead cannot write there
        seen = []
        real = reads.tempfile.mkstemp

        def spy(**kw):
            seen.append(kw["dir"])
            return real(**kw)
        with mock.patch.object(reads.tempfile, "mkstemp", spy):
            reads.add(self.state, self.other)
        self.assertEqual(seen, [os.path.join(self.state, "panels")])

    def test_a_listed_dir_that_moved_to_another_repository_is_refused(self):  # code panel
        def git(prefix, wt):
            subprocess.run(["git", "-C", prefix, "worktree", "add", "-q", wt], check=True, capture_output=True,
                           env=GITENV)
        wt = os.path.join(self.root, "code", "other-wt")
        git(self.other, wt)
        reads.add(self.state, wt)
        third = repo(os.path.join(self.root, "code", "third"))
        git(third, os.path.join(self.root, "code", "third-wt"))
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: " + os.path.join(third, ".git", "worktrees", "third-wt") + "\n")
        with open(os.path.join(third, ".git", "worktrees", "third-wt", "gitdir"), "w") as f:  # names it back
            f.write(os.path.join(wt, ".git") + "\n")
        with self.assertRaises(ValueError) as cm:
            self.check([wt])
        self.assertIn("another git repository", str(cm.exception))

    def test_another_worktree_of_the_leads_own_repo_may_be_read(self):  # code panel
        wt = os.path.join(self.root, "code", "app-other")
        subprocess.run(["git", "-C", self.app, "worktree", "add", "-q", wt], check=True, capture_output=True,
                       env=GITENV)
        self.assertEqual(self.check([wt], from_lead=False),
                         [{"worktree": wt, "common_dir": os.path.join(self.app, ".git")}])
        with self.assertRaises(ValueError):  # the parent of the lead's worktree holds it
            self.check([os.path.join(self.root, "code")], from_lead=False)

    def test_an_empty_or_odd_path_is_refused(self):  # code panel
        for p in ("", "  "):
            with self.subTest(p=p):
                with self.assertRaises(ValueError):
                    reads.add(self.state, p)
                with self.assertRaises(ValueError):
                    reads.remove(self.state, p)
        for name in ("a=b", 'a"b', "a\\b"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    reads.add(self.state, repo(os.path.join(self.root, "odd", name)))
        with self.assertRaises(ValueError):
            self.check("not a list", from_lead=False)

    def test_not_a_top_level_is_refused_after_git(self):
        sub = os.path.join(self.other, "sub")
        os.mkdir(sub)
        with self.assertRaises(ValueError) as cm:
            self.check([sub], from_lead=False)
        self.assertIn("top level", str(cm.exception))

    def test_the_users_own_read_needs_no_list_and_expands_a_path(self):
        link = os.path.join(self.root, "other-link")
        os.symlink(self.other, link)
        self.assertEqual([r["worktree"] for r in self.check([link], from_lead=False)], [self.other])

    def test_recheck(self):
        reads.add(self.state, self.other)
        panel = {"reads": self.check([self.other]), "reads_from_lead": True}
        self.assertIsNone(reads.recheck(self.state, panel, self.home))
        reads.remove(self.state, self.other)
        self.assertIn("no longer on the panel reads list", reads.recheck(self.state, panel, self.home))
        self.assertIsNone(reads.recheck(self.state, dict(panel, reads_from_lead=False), self.home))
        moved = os.path.join(self.root, "code", "moved")
        os.rename(self.other, moved)
        os.symlink(moved, self.other)
        self.assertIsNotNone(reads.recheck(self.state, dict(panel, reads_from_lead=False), self.home))
        self.assertEqual(reads.recheck(self.state, {"reads": [{"worktree": 3}]}, self.home),
                         "a stored read dir is malformed")
        self.assertEqual(reads.recheck(self.state, {"reads": 5}, self.home), "a stored read dir is malformed")

    def test_a_malformed_or_linked_list_is_an_error(self):
        Path(reads.path(self.state)).write_text(json.dumps({"v": 1, "dirs": ["/old/shape"]}))
        with self.assertRaises(ValueError):
            reads.load(self.state)
        Path(reads.path(self.state)).write_text("[1]")
        with self.assertRaises(ValueError):
            reads.load(self.state)
        os.unlink(reads.path(self.state))
        target = os.path.join(self.root, "elsewhere.json")
        Path(target).write_text(json.dumps({"dirs": []}))
        os.symlink(target, reads.path(self.state))
        with self.assertRaises(ValueError):
            reads.load(self.state)

    def test_shown_puts_the_home_as_tilde_and_escapes(self):
        self.assertEqual(reads.shown([{"worktree": os.path.join(self.home, "x\x1b")}, {"worktree": "/srv/y"}, "z"]),
                         ["~/x\\x1b", "/srv/y"])

    def test_cli_reads_needs_no_repo(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(os, "getcwd", return_value=self.root):
            self.assertEqual(cli.main(["reads"], {}, self.state, out, err), 0)
            self.assertIn("no repo is on the panel reads list", out.getvalue())
            self.assertEqual(cli.main(["reads", "add", self.other], {}, self.state, out, err), 0)
            self.assertEqual(cli.main(["reads"], {}, self.state, out, err), 0)
            self.assertIn(self.other, out.getvalue())
            self.assertEqual(cli.main(["reads", "rm", self.other], {}, self.state, out, err), 0)
            self.assertEqual(cli.main(["reads", "rm", self.other], {}, self.state, out, err), 2)
            self.assertEqual(cli.main(["reads", "list", "x", "y"], {}, self.state, out, err), 2)


if __name__ == "__main__":
    unittest.main()

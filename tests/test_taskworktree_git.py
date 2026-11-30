"""Tests for the git half of lead/taskworktree.py that makes task worktrees and lists idle ones.
Real git repos under a temp dir: a bare `origin` with a commit on `main` and `HEAD` set, and a
clone of it as the main worktree. All synthetic."""
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead import proc, taskworktree as tw  # noqa: E402
from lead.projects import Project, worktree_key  # noqa: E402

NOW = time.mktime((2026, 11, 29, 14, 47, 0, 0, 0, -1))
STAMP = "261129-1447"


def git_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return env


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True, text=True, env=git_env())
    return r.stdout.strip()


def commit(cwd, name, text="x\n"):
    Path(cwd, name).write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-qm", name)
    return git(cwd, "rev-parse", "HEAD")


class GitCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.state = os.path.join(self.root, "state")
        origin = os.path.join(self.root, "origin.git")
        seed = os.path.join(self.root, "seed")
        os.makedirs(seed)
        git(self.root, "init", "-q", "--bare", "-b", "main", origin)
        git(seed, "init", "-q", "-b", "main")
        self.main_sha = commit(seed, "f")
        git(seed, "push", "-q", origin, "main")
        self.main = os.path.join(self.root, "library")
        git(self.root, "clone", "-q", origin, self.main)
        git(self.main, "remote", "set-head", "origin", "-a")
        self.common = os.path.join(self.main, ".git")
        self.project = Project(self.main, worktree_key(self.main), self.common, self.main, "d")
        self.config = {"metrics_log": os.path.join(self.root, "metrics.jsonl")}

    def make(self, now=NOW):
        return tw.make(self.state, self.project, proc.run, now, self.config)


class MakeTest(GitCase):
    def test_make_creates_worktree_branch_marker_entry(self):
        e = self.make()
        tid = e["id"]
        self.assertRegex(tid, r"\A" + STAMP + r"-[0-9a-f]{4}\Z")
        folder = os.path.join(self.root, "library.bw", tid)
        self.assertEqual(e["path"], folder)
        self.assertTrue(os.path.isdir(folder))
        self.assertEqual(e["branch"], "bw/" + tid)
        self.assertEqual(git(folder, "symbolic-ref", "HEAD"), "refs/heads/bw/" + tid)
        self.assertEqual(e["base"], self.main_sha)
        self.assertEqual(e["base"], git(self.main, "rev-parse", "refs/remotes/origin/main"))
        self.assertEqual(git(folder, "rev-parse", "HEAD"), self.main_sha)
        admin = os.path.realpath(git(folder, "rev-parse", "--absolute-git-dir"))
        self.assertEqual(e["admin"], admin)
        with open(os.path.join(admin, "bw-task")) as f:
            self.assertEqual(json.load(f), {"id": tid, "base": self.main_sha})
        self.assertEqual(e["phase"], "active")
        self.assertEqual(e["created"], NOW)
        self.assertEqual(set(e), set(tw.ENTRY_KEYS))
        self.assertEqual(tw.read_entries(self.state, self.common), [e])

    def test_make_bases_on_default_not_head(self):
        git(self.main, "checkout", "-q", "-b", "feature")
        feature_sha = commit(self.main, "g")
        e = self.make()
        self.assertEqual(e["base"], self.main_sha)
        self.assertNotEqual(e["base"], feature_sha)
        self.assertFalse(os.path.exists(os.path.join(e["path"], "g")))

    def test_make_without_default_branch_fails_with_fix(self):
        git(self.main, "remote", "set-head", "origin", "-d")
        self.assertIsNone(tw.default_ref(self.main, proc.run))
        with self.assertRaises(tw.TaskWorktreeError) as cm:
            self.make()
        self.assertEqual(str(cm.exception), "no default branch; run git remote set-head origin -a")
        self.assertFalse(os.path.exists(os.path.join(self.root, "library.bw")))
        self.assertEqual(tw.read_entries(self.state, self.common), [])

    def test_make_without_local_default_fails_with_fix(self):
        git(self.main, "checkout", "-q", "-b", "feature")
        git(self.main, "branch", "-q", "-D", "main")
        self.assertEqual(tw.default_ref(self.main, proc.run), "refs/remotes/origin/main")
        self.assertIsNone(tw.default_local(self.main, proc.run))
        with self.assertRaises(tw.TaskWorktreeError) as cm:
            self.make()
        self.assertEqual(str(cm.exception), "no local main branch; run git branch main origin/main")

    def test_default_local_names_the_branch(self):
        self.assertEqual(tw.default_local(self.main, proc.run), "refs/heads/main")

    def test_two_makes_same_minute(self):
        a, b = self.make(), self.make()
        self.assertNotEqual(a["id"], b["id"])
        self.assertTrue(a["id"].startswith(STAMP) and b["id"].startswith(STAMP))
        self.assertEqual([x["id"] for x in tw.read_entries(self.state, self.common)], [a["id"], b["id"]])

    def test_make_skips_ids_taken_by_remote_branch_or_state(self):
        draws = iter(["aaaa", "bbbb", "cccc"])
        orig = tw._rand_hex
        tw._rand_hex = lambda: next(draws)
        self.addCleanup(setattr, tw, "_rand_hex", orig)
        git(self.main, "update-ref", f"refs/remotes/origin/bw/{STAMP}-aaaa", self.main_sha)
        os.makedirs(os.path.join(self.state, "handoffs",
                                 worktree_key(os.path.join(self.root, "library.bw", f"{STAMP}-bbbb"))))
        self.assertEqual(self.make()["id"], f"{STAMP}-cccc")

    def test_make_fs_error_is_a_task_worktree_error(self):
        Path(self.root, "library.bw").write_text("not a folder\n")
        with self.assertRaises(tw.TaskWorktreeError):
            self.make()
        self.assertEqual(tw.read_entries(self.state, self.common), [])

    def test_make_does_not_retry_a_timed_out_add(self):
        adds = []

        def run(argv, timeout, cwd=None, env=None):
            if "worktree" in argv and "add" in argv:
                adds.append(argv)
                os.makedirs(argv[-2])  # a killed add can leave its folder behind
                return proc.Result(124, "", "", True)
            return proc.run(argv, timeout, cwd=cwd, env=env)

        with self.assertRaises(tw.TaskWorktreeError) as cm:
            tw.make(self.state, self.project, run, NOW, self.config)
        self.assertIn("timed out", str(cm.exception))
        self.assertEqual(len(adds), 1)

    def test_make_runs_no_hooks(self):
        hook = Path(self.common, "hooks", "post-checkout")
        marker = Path(self.root, "hook-ran")
        hook.write_text(f"#!/bin/sh\necho ran > '{marker}'\n")
        hook.chmod(0o755)
        # Control: plain git runs the hook, so the check below is meaningful.
        git(self.main, "worktree", "add", "-q", "-b", "control", os.path.join(self.root, "control"), self.main_sha)
        self.assertTrue(marker.exists())
        marker.unlink()
        self.make()
        self.assertFalse(marker.exists())


class IdleTest(GitCase):
    def hold(self, entry):
        path = os.path.join(self.state, "locks", worktree_key(entry["path"]) + ".lock")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, fd)

    def test_idle_lists_free_newest_first(self):
        old = self.make(NOW)
        mid = self.make(NOW + 60)
        new = self.make(NOW + 120)
        held = self.make(NOW + 180)
        foreign = self.make(NOW + 240)
        gone = self.make(NOW + 300)
        commit(mid["path"], "a")
        commit(mid["path"], "b")
        self.hold(held)
        with open(os.path.join(foreign["admin"], "bw-task"), "w") as f:
            json.dump({"id": foreign["id"], "base": "0" * 40}, f)
        git(self.main, "worktree", "remove", gone["path"])
        got = tw.idle(self.state, self.project, proc.run)
        self.assertEqual([e["id"] for e in got], [new["id"], mid["id"], old["id"]])
        self.assertEqual([e["commits"] for e in got], [0, 2, 0])
        self.assertNotIn("commits", tw.read_entries(self.state, self.common)[0])  # copies, record untouched

    def test_idle_caps_at_resume_max(self):
        made = [self.make(NOW + 60 * i) for i in range(tw.RESUME_MAX + 1)]
        got = tw.idle(self.state, self.project, proc.run)
        self.assertEqual([e["id"] for e in got], [e["id"] for e in reversed(made)][:tw.RESUME_MAX])

    def test_idle_with_no_state_creates_nothing(self):
        self.assertEqual(tw.idle(self.state, self.project, proc.run), [])
        self.assertFalse(os.path.exists(self.state))


class LockFreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(os.path.realpath(self.tmp.name), "state")

    def test_lock_free_never_creates(self):
        self.assertTrue(tw.lock_free(self.state, "abc"))
        self.assertFalse(os.path.exists(self.state))

    def test_lock_free_held_and_released(self):
        path = os.path.join(self.state, "locks", "abc.lock")
        os.makedirs(os.path.dirname(path))
        fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o600)
        try:
            self.assertTrue(tw.lock_free(self.state, "abc"))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertFalse(tw.lock_free(self.state, "abc"))
            fcntl.flock(fd, fcntl.LOCK_UN)
            self.assertTrue(tw.lock_free(self.state, "abc"))
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the probe released its own lock
        finally:
            os.close(fd)


class LogEventTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.old_env = os.environ.pop("BALANCEWHEEL_METRICS_LOG", None)
        self.addCleanup(self._restore)

    def _restore(self):
        if self.old_env is not None:
            os.environ["BALANCEWHEEL_METRICS_LOG"] = self.old_env

    def test_log_event_appends(self):
        log = os.path.join(self.root, "m.jsonl")
        tw.log_event({"metrics_log": log}, {"phase": "made", "id": "261129-1447-c2e0"})
        with open(log) as f:
            rec = json.loads(f.read())
        self.assertEqual(rec["type"], "task_worktree")
        self.assertEqual(rec["phase"], "made")
        self.assertEqual(rec["id"], "261129-1447-c2e0")
        self.assertRegex(rec["ts"], r"\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z")

    def test_log_event_swallows_errors(self):
        tw.log_event({"metrics_log": self.root}, {"phase": "made", "id": "x"})  # a directory: append fails


if __name__ == "__main__":
    unittest.main()

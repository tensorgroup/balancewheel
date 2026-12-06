"""Tests for the git half of lead/taskworktree.py that makes task worktrees and lists idle ones.
Real git repos under a temp dir: a bare `origin` with a commit on `main` and `HEAD` set, and a
clone of it as the main worktree. All synthetic."""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead import proc, runner, taskworktree as tw  # noqa: E402
from lead.projects import Project, worktree_key  # noqa: E402
from panel import state as pstate  # noqa: E402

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


class LocalDefault(GitCase):
    """A repository with no `origin` remote: the main checkout's own branch is the default (2026-12-05)."""

    def setUp(self):
        super().setUp()
        git(self.main, "remote", "remove", "origin")
        git(self.main, "checkout", "-q", "-b", "trunk")
        self.trunk_sha = git(self.main, "rev-parse", "HEAD")

    def sweep(self, run=None, now=NOW + 60):
        return tw.sweep(self.state, self.project, run or FakeRun(remote=None), now, self.config, set())

    def test_make_bases_on_the_main_checkouts_branch_and_records_it(self):
        commit(self.main, "t")
        trunk = git(self.main, "rev-parse", "HEAD")
        e = self.make()
        self.assertEqual(e["base"], trunk)
        self.assertEqual(e["base_ref"], "refs/heads/trunk")
        self.assertEqual(git(e["path"], "rev-parse", "HEAD"), trunk)
        self.assertTrue(tw.usable(e))
        self.assertEqual(tw._short("refs/heads/trunk"), "trunk")
        self.assertEqual(tw._short("refs/remotes/origin/main"), "main")

    def test_a_task_merged_into_the_branch_is_removed_and_gh_is_never_asked(self):
        e = self.make()
        commit(e["path"], "a")
        git(self.main, "merge", "-q", "--ff-only", e["branch"])
        run = FakeRun(remote=None)
        self.assertEqual(self.sweep(run=run), [f"removed task worktree {e['path']} ({e['branch']} merged)"])
        self.assertEqual(run.gh_calls(), [])

    def test_an_unmerged_task_is_kept_and_gh_is_never_asked(self):
        e = self.make()
        commit(e["path"], "a")
        run = FakeRun(remote=None)
        self.sweep(run=run)
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertEqual(run.gh_calls(), [])

    def test_the_sweep_judges_against_the_recorded_base_not_the_current_branch(self):
        e = self.make()
        tip = commit(e["path"], "a")
        git(self.main, "checkout", "-q", "-b", "release", tip)  # holds the task tip; trunk does not
        self.sweep()
        self.assertTrue(os.path.isdir(e["path"]))
        f = tw.facts(self.state, e, self.project, FakeRun(remote=None), NOW + 60, True)
        self.assertEqual(f.default_ref, "refs/heads/trunk")

    def test_refusals_name_the_reason(self):
        cases = (("detached", lambda: git(self.main, "checkout", "-q", "--detach"), tw.NO_DEFAULT_DETACHED),
                 ("task", lambda: git(self.main, "checkout", "-q", "-b", "bw/261129-1447-abcd"), tw.NO_DEFAULT_TASK),
                 ("unborn", lambda: git(self.main, "checkout", "-q", "--orphan", "fresh"), tw.NO_DEFAULT_UNBORN))
        for name, setup, why in cases:
            with self.subTest(name):
                git(self.main, "checkout", "-q", "-f", "trunk")
                setup()
                with self.assertRaises(tw.TaskWorktreeError) as cm:
                    self.make()
                self.assertEqual(str(cm.exception), why)
                self.assertEqual(tw._default(self.main, proc.run), (None, why))

    def test_a_failed_remote_list_is_could_not_check_never_the_fallback(self):
        run = FakeRun(remote=None, hook=lambda a: proc.Result(128, "", "boom", False)
                      if a[0] == "git" and a[-1] == "remote" else None)
        self.assertEqual(tw._default(self.main, run), (None, tw.COULD_NOT_CHECK_DEFAULT))

    def test_an_origin_with_no_head_keeps_todays_advice(self):
        git(self.main, "remote", "add", "origin", os.path.join(self.root, "origin.git"))
        with self.assertRaises(tw.TaskWorktreeError) as cm:
            self.make()
        self.assertEqual(str(cm.exception), tw.NO_DEFAULT)

    def test_an_origin_added_later_never_lets_gh_remove_a_local_task(self):
        e = self.make()
        commit(e["path"], "a")
        git(self.main, "remote", "add", "origin", os.path.join(self.root, "origin.git"))
        merged = proc.Result(0, json.dumps([{"state": "MERGED", "headRefOid": git(e["path"], "rev-parse", "HEAD"),
                                             "baseRefName": "trunk"}]), "", False)
        run = FakeRun(gh=merged)  # an origin URL that gh could answer for
        self.sweep(run=run)
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertEqual(run.gh_calls(), [])

    def test_an_entry_made_from_origin_head_never_falls_back_to_the_local_branch(self):
        git(self.main, "checkout", "-q", "main")
        git(self.main, "remote", "add", "origin", os.path.join(self.root, "origin.git"))
        git(self.main, "fetch", "-q", "origin")
        git(self.main, "remote", "set-head", "origin", "-a")
        e = self.make()
        self.assertNotIn("base_ref", e)
        tip = commit(e["path"], "a")
        git(self.main, "remote", "remove", "origin")
        git(self.main, "checkout", "-q", "-b", "release", tip)  # holds the task tip; main does not
        self.sweep()
        self.assertTrue(os.path.isdir(e["path"]))
        f = tw.facts(self.state, e, self.project, FakeRun(remote=None), NOW + 60, True)
        self.assertEqual(f.reason if hasattr(f, "reason") else tw.decide(f, ())[1], tw.NO_DEFAULT)

    def test_a_stale_origin_head_is_ignored_with_no_origin_remote(self):
        git(self.main, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.assertEqual(tw._default(self.main, proc.run), ("refs/heads/trunk", None))

    def test_make_records_the_branch_that_gave_the_commit(self):
        moved = {"done": False}

        def hook(a):  # the main checkout moves to another branch after the first read
            if a[0] == "git" and a[-3:] == ["symbolic-ref", "-q", "HEAD"] and not moved["done"]:
                moved["done"] = True
                r = proc.run(a, 10, cwd=None)
                git(self.main, "checkout", "-q", "-b", "other")
                commit(self.main, "o")
                return r
            return None
        e = tw.make(self.state, self.project, FakeRun(remote=None, hook=hook), NOW, self.config)
        self.assertEqual(e["base_ref"], "refs/heads/trunk")
        self.assertEqual(e["base"], self.trunk_sha)

    def merged_task(self):
        e = self.make()
        commit(e["path"], "a")
        git(self.main, "merge", "-q", "--ff-only", e["branch"])
        return e

    def undo_merge(self):
        git(self.main, "reset", "-q", "--hard", self.trunk_sha)

    def test_an_undone_merge_before_the_removal_keeps_the_task(self):
        e = self.merged_task()
        seen = []

        def hook(a):  # the facts' ancestry check passes; the user undoes the merge before the next one
            if a[0] == "git" and "--is-ancestor" in a:
                seen.append(a)
                if len(seen) == 2:
                    self.undo_merge()
            return None
        self.sweep(run=FakeRun(remote=None, hook=hook))
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertTrue(git(self.main, "rev-parse", "-q", "--verify", "refs/heads/" + e["branch"]))

    def test_an_undone_merge_during_the_removal_keeps_the_branch(self):
        e = self.merged_task()

        def hook(a):  # the user undoes the merge while git removes the folder
            if a[0] == "git" and "worktree" in a and "remove" in a:
                self.undo_merge()
            return None
        self.sweep(run=FakeRun(remote=None, hook=hook))
        self.assertFalse(os.path.isdir(e["path"]))
        self.assertTrue(git(self.main, "rev-parse", "-q", "--verify", "refs/heads/" + e["branch"]))
        self.sweep()  # a later sweep still keeps the branch while trunk lacks its tip
        self.assertTrue(git(self.main, "rev-parse", "-q", "--verify", "refs/heads/" + e["branch"]))

    def test_a_base_ref_must_be_a_local_branch_that_is_not_a_task(self):
        e = self.make()
        for bad in ("refs/remotes/origin/x", "refs/heads/bw/261129-1447-abcd", 3, ""):
            self.assertFalse(tw.usable(dict(e, base_ref=bad)), bad)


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


REMOTE = "https://git.example/acme/library.git"
SLUG = "git.example/acme/library"


class FakeRun:
    """proc.run with `gh` faked (the real one never runs), `git remote get-url origin` answered with
    `remote` (the test origin is a local path), and an optional `hook(argv)` that may return a Result
    in place of the call, or act and return None to let the call run."""

    def __init__(self, gh=None, hook=None, remote=REMOTE):
        self.gh = gh or proc.Result(1, "", "no pull requests found for branch", False)
        self.hook = hook
        self.remote = remote
        self.calls = []
        self.envs = []
        self.timeouts = []

    def __call__(self, argv, timeout, cwd=None, env=None, **kw):
        self.calls.append((list(argv), cwd))
        self.envs.append(env)
        self.timeouts.append(timeout)
        if self.hook is not None:
            r = self.hook(list(argv))
            if r is not None:
                return r
        if argv[0] == "gh":
            return self.gh
        if has(argv, "remote", "get-url", "origin") and self.remote is not None:
            return proc.Result(0, self.remote + "\n", "", False)
        return proc.run(argv, timeout, cwd=cwd, env=env, **kw)

    def gh_calls(self):
        return [(a, cwd) for a, cwd in self.calls if a[0] == "gh"]

    def git_calls(self, *words):
        return [a for a, _ in self.calls if a[0] == "git" and has(a, *words)]


def has(argv, *words):
    return all(w in argv for w in words)


class RemoveCase(GitCase):
    def merge(self, e, name="a"):
        """A commit on the task branch, pushed to origin main and fetched: merged by ancestry."""
        commit(e["path"], name)
        git(e["path"], "pull", "-q", "--rebase", "origin", "main")  # an earlier test step may have moved main
        git(e["path"], "push", "-q", "origin", "HEAD:main")
        git(self.main, "fetch", "-q")
        return git(e["path"], "rev-parse", "HEAD")

    def ignore(self, e, pattern):
        Path(e["path"], ".gitignore").write_text(pattern + "\n")
        git(e["path"], "add", ".gitignore")
        git(e["path"], "commit", "-qm", "ignore")
        git(e["path"], "push", "-q", "origin", "HEAD:main")
        git(self.main, "fetch", "-q")

    def sweep(self, now=NOW + 60, run=None, skip=()):
        return tw.sweep(self.state, self.project, run or FakeRun(), now, self.config, set(skip))

    def entries(self):
        return tw.read_entries(self.state, self.common)

    def branch_sha(self, branch):
        r = subprocess.run(["git", "-C", self.main, "rev-parse", "-q", "--verify", "refs/heads/" + branch],
                           capture_output=True, text=True, env=git_env())
        return r.stdout.strip() if r.returncode == 0 else None

    def removed(self, e, reason):
        return f"removed task worktree {e['path']} ({reason})"

    def kept(self, e, reason):
        return f"kept task worktree {e['path']} ({reason})"

    def hold(self, entry):
        path = os.path.join(self.state, "locks", worktree_key(entry["path"]) + ".lock")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, fd)

    def assert_kept(self, e):
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertIsNotNone(self.branch_sha(e["branch"]))
        self.assertEqual([x["id"] for x in self.entries()], [e["id"]])

    def assert_gone(self, e):
        self.assertFalse(os.path.lexists(e["path"]))
        self.assertIsNone(self.branch_sha(e["branch"]))
        self.assertEqual(self.entries(), [])

    def set_phase(self, e, **changes):
        with tw.Record(self.state, self.common) as rec:
            for x in rec.entries:
                if x["id"] == e["id"]:
                    x.update(changes)
            rec.save()

    def task_project(self, e):
        return Project(e["path"], worktree_key(e["path"]), self.common, self.main, "d")


class RemoveTest(RemoveCase):
    def test_remove_after_ancestry_merge(self):
        e = self.make()
        key = worktree_key(e["path"])
        runner.write_pin(self.state, key, {"name": "x"})
        self.merge(e)
        self.assertEqual(self.sweep(), [self.removed(e, e["branch"] + " merged")])
        self.assert_gone(e)
        self.assertIsNone(runner.read_pin(self.state, key))
        with open(self.config["metrics_log"]) as f:
            recs = [json.loads(line) for line in f]
        self.assertEqual([(r["phase"], r["id"]) for r in recs if r["type"] == "task_worktree"],
                         [("removed", e["id"])])
        self.assertNotIn(self.root, json.dumps(recs))  # never a path in the metrics log

    def test_remove_after_squash_via_gh(self):
        e = self.make()
        tip = commit(e["path"], "a")
        run = FakeRun(gh=proc.Result(0, json.dumps({"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}),
                                     "", False))
        self.assertEqual(self.sweep(run=run), [self.removed(e, e["branch"] + " merged")])
        self.assert_gone(e)
        self.assertEqual(run.gh_calls(),
                         [(["gh", "pr", "view", e["branch"], "--repo", SLUG, "--json", "state,headRefOid,baseRefName"],
                           self.main)])

    def gh_says(self, e, **pr):
        tip = commit(e["path"], "a")
        data = {"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}
        data.update(pr)
        return FakeRun(gh=proc.Result(0, json.dumps(data), "", False))

    def test_keep_gh_wrong_base(self):
        e = self.make()
        self.assertEqual(self.sweep(run=self.gh_says(e, baseRefName="dev")), [])
        self.assert_kept(e)

    def test_keep_gh_oid_mismatch(self):
        e = self.make()
        self.assertEqual(self.sweep(run=self.gh_says(e, headRefOid="c" * 40)), [])
        self.assert_kept(e)

    def test_keep_gh_not_merged_state(self):
        e = self.make()
        self.assertEqual(self.sweep(run=self.gh_says(e, state="OPEN")), [])
        self.assert_kept(e)

    def test_gh_error_falls_back_to_ancestry(self):
        for i, gh in enumerate((proc.Result(1, "", "no pull requests", False), proc.Result(124, "", "", True))):
            with self.subTest(gh=gh):
                e = self.make(NOW + i * 60)
                self.merge(e, f"a{i}")
                run = FakeRun(gh=gh)
                self.assertEqual(self.sweep(run=run), [self.removed(e, e["branch"] + " merged")])
                self.assert_gone(e)
                self.assertEqual(run.gh_calls(), [])  # ancestry proved it: gh's error never mattered

    def test_gh_no_answer_is_unknown(self):
        e = self.make()
        commit(e["path"], "a")
        answers = (proc.Result(1, "", "no pull requests", False), proc.Result(124, "", "", True),
                   proc.Result(0, "{not json", "", False), proc.Result(0, "[1]", "", False),
                   proc.Result(127, "", "gh: not found", False))
        for gh in answers:
            with self.subTest(gh=gh):
                run = FakeRun(gh=gh)
                f = tw.facts(self.state, dict(e), self.project, run, NOW + 60, True)  # a copy: a gh call stamps gh_at
                self.assertEqual(f.gh, "unknown")
                self.assertFalse(f.ancestor)
                self.assertEqual(len(run.gh_calls()), 1)
                self.assertEqual(tw.decide(f, tw.TASK_WORKTREE_DISPOSABLE), ("keep", "not merged"))

    def test_keep_detached_head(self):
        e = self.make()
        self.merge(e)
        git(e["path"], "checkout", "-q", "--detach")
        self.assertEqual(self.sweep(), [self.kept(e, "HEAD is not on " + e["branch"])])
        self.assert_kept(e)

    def test_keep_other_branch(self):
        e = self.make()
        self.merge(e)
        git(e["path"], "checkout", "-q", "-b", "other")
        self.assertEqual(self.sweep(), [self.kept(e, "HEAD is not on " + e["branch"])])
        self.assert_kept(e)

    def test_keep_dirty(self):
        e = self.make()
        self.merge(e)
        Path(e["path"], "f").write_text("changed\n")
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)
        self.assertEqual(Path(e["path"], "f").read_text(), "changed\n")

    def test_keep_untracked(self):
        e = self.make()
        self.merge(e)
        Path(e["path"], "notes.txt").write_text("mine\n")
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)

    def test_keep_ignored_env(self):
        e = self.make()
        self.ignore(e, ".env")
        Path(e["path"], ".env").write_text("SECRET=1\n")
        self.assertEqual(self.sweep(), [self.kept(e, "ignored file .env")])
        self.assert_kept(e)
        self.assertTrue(os.path.exists(os.path.join(e["path"], ".env")))

    def test_remove_with_node_modules_only(self):
        e = self.make()
        self.ignore(e, "node_modules/")
        os.makedirs(os.path.join(e["path"], "node_modules", "pkg"))
        Path(e["path"], "node_modules", "pkg", "index.js").write_text("x\n")
        self.assertEqual(self.sweep(), [self.removed(e, e["branch"] + " merged")])
        self.assert_gone(e)

    def test_keep_when_lead_lock_held(self):
        e = self.make()
        self.merge(e)
        self.hold(e)
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)

    def test_held_lock_keeps_even_a_gone_folder(self):
        e = self.make()
        self.hold(e)
        shutil.rmtree(e["path"])
        self.assertEqual(self.sweep(), [])
        self.assertEqual([x["id"] for x in self.entries()], [e["id"]])
        self.assertTrue(os.path.isdir(e["admin"]))
        self.assertIsNotNone(self.branch_sha(e["branch"]))

    def test_held_lock_keeps_a_pending_entry(self):
        e = self.make()
        tip = self.merge(e)
        git(self.main, "worktree", "remove", e["path"])
        self.set_phase(e, phase="branch-pending", tip=tip)
        self.hold(e)
        self.assertEqual(self.sweep(), [])
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"]), ("branch-pending", tip))
        self.assertEqual(self.branch_sha(e["branch"]), tip)

    def test_keep_when_panel_open(self):
        e = self.make()
        self.merge(e)
        pstate.create(self.state, worktree_key(e["path"]), {})
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)

    def test_panel_ready_keeps(self):
        e = self.make()
        self.merge(e)
        key = worktree_key(e["path"])
        p = pstate.create(self.state, key, {})
        pstate.update(self.state, key, p["id"], lambda q: q.update(state="ready"))
        self.assertEqual([q["state"] for q in pstate.open_panels(self.state, key)], ["ready"])
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)

    def test_keep_when_panel_dir_cannot_be_listed(self):
        e = self.make()
        self.merge(e)
        root = pstate._work_root(self.state, worktree_key(e["path"]))
        os.makedirs(os.path.dirname(root))
        Path(root).write_text("not a dir\n")
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)

    def test_keep_no_default_branch(self):
        e = self.make()
        self.merge(e)
        git(self.main, "remote", "set-head", "origin", "-d")
        self.assertEqual(self.sweep(), [self.kept(e, "no default branch; run git remote set-head origin -a")])
        self.assert_kept(e)

    def test_keep_failed_ignored_scan(self):
        e = self.make()
        self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False)
                      if has(a, "status", "--ignored=matching") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: ignored files")])
        self.assert_kept(e)

    def test_keep_op_in_progress(self):
        e = self.make()
        self.merge(e)
        tip = git(e["path"], "rev-parse", "HEAD")
        git(e["path"], "checkout", "-q", "-b", "other", e["base"])
        commit(e["path"], "a", "other\n")
        git(e["path"], "checkout", "-q", e["branch"])
        r = subprocess.run(["git", "-C", e["path"], "merge", "-q", "other"], capture_output=True, env=git_env())
        self.assertNotEqual(r.returncode, 0)  # a real conflict
        git(e["path"], "checkout", "--ours", "a")
        git(e["path"], "add", "a")
        self.assertEqual(git(e["path"], "status", "--porcelain"), "")  # resolved to HEAD: only MERGE_HEAD is left
        f = tw.facts(self.state, e, self.project, FakeRun(), NOW + 60, True)
        self.assertTrue(f.op_in_progress)
        self.assertEqual(tw.decide(f, tw.TASK_WORKTREE_DISPOSABLE), ("keep", "a git operation is in progress"))
        self.assertEqual(self.sweep(), [])
        self.assert_kept(e)
        self.assertEqual(git(e["path"], "rev-parse", "HEAD"), tip)

    def test_keep_submodule(self):
        sub = os.path.join(self.root, "sub")
        os.makedirs(sub)
        git(sub, "init", "-q", "-b", "main")
        commit(sub, "s")
        e = self.make()
        git(e["path"], "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "sm")
        git(e["path"], "commit", "-qm", "sm")
        git(e["path"], "push", "-q", "origin", "HEAD:main")
        git(self.main, "fetch", "-q")
        run = FakeRun()
        self.assertEqual(self.sweep(run=run), [self.kept(e, "has submodules")])
        self.assertEqual(run.git_calls("worktree", "remove"), [])  # bw's own check, not git's refusal
        statuses = run.git_calls("status")
        self.assertEqual(len(statuses), 2)
        for a in statuses:
            self.assertIn("--ignore-submodules=all", a)
            self.assertNotIn("--ignore-submodules=none", a)
        self.assert_kept(e)
        self.assertEqual(self.entries()[0]["phase"], "active")
        self.assertIsNone(self.entries()[0]["tip"])

    def test_empty_removed_after_24h_kept_before(self):
        e = self.make(NOW)
        self.assertEqual(self.sweep(now=NOW + 3600), [])
        self.assert_kept(e)
        self.assertEqual(self.sweep(now=NOW + tw.EMPTY_MAX_S), [self.removed(e, "empty for 24 hours")])
        self.assert_gone(e)

    def test_branch_moved_after_check_not_deleted(self):
        e = self.make()
        tip = self.merge(e)
        moved = []

        def hook(argv):
            if has(argv, "update-ref", "-d") and not moved:
                new = git(self.main, "commit-tree", tip + "^{tree}", "-p", tip, "-m", "late")
                git(self.main, "update-ref", "refs/heads/" + e["branch"], new)
                moved.append(new)
            return None

        self.sweep(run=FakeRun(hook=hook))
        self.assertFalse(os.path.lexists(e["path"]))
        self.assertEqual(self.branch_sha(e["branch"]), moved[0])
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"]), ("branch-pending", tip))
        self.assertEqual(self.sweep(now=NOW + 120), [])  # a later sweep keeps it, quietly
        self.assertEqual(self.branch_sha(e["branch"]), moved[0])
        self.assertEqual(len(self.entries()), 1)

    def test_crash_after_folder_removed_recovers(self):
        e = self.make()
        tip = self.merge(e)

        def hook(argv):
            if has(argv, "worktree", "remove"):
                proc.run(argv, 30, env=None)
                raise RuntimeError("killed")
            return None

        self.assertEqual(self.sweep(run=FakeRun(hook=hook)), [])
        self.assertFalse(os.path.lexists(e["path"]))
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"]), ("removing", tip))
        self.assertEqual(self.branch_sha(e["branch"]), tip)
        self.sweep(now=NOW + 120)
        self.assert_gone(e)

    def test_timed_out_remove_is_kept_as_partly_removed(self):
        e = self.make()
        tip = self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(124, "", "", True) if has(a, "worktree", "remove") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, f"git worktree remove timed out after {tw.GIT_LONG_TIMEOUT} s")])
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"], x.get("partial")), ("removing", tip, True))
        partly = self.kept(e, f"partly removed; copy what you need from {e['path']}, then delete the folder")
        self.assertEqual(self.sweep(now=NOW + 120), [partly])
        self.assertEqual(self.sweep(now=NOW + 180), [])  # throttled like the other actionable reasons
        self.assertEqual(self.sweep(now=NOW + 120 + 25 * 3600), [partly])
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertEqual(self.branch_sha(e["branch"]), tip)
        shutil.rmtree(e["path"])  # the user copies what they need and deletes the folder
        git(self.main, "worktree", "prune")  # the hook kept git from removing the admin dir; a real partial remove does
        self.sweep(now=NOW + 200000)
        self.assert_gone(e)

    def test_missing_parent_folder_with_main_there_forgets_the_entry(self):
        e = self.make()
        tip = self.merge(e)
        shutil.rmtree(os.path.dirname(e["path"]))  # all of <main>.bw/ is gone, and <main> is there
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.entries(), [])
        self.assertTrue(os.path.isdir(e["admin"]))  # only forgotten: the admin dir and the branch stay
        self.assertEqual(self.branch_sha(e["branch"]), tip)

    def test_missing_parent_folder_keeps_a_pending_branch(self):
        e = self.make()
        tip = self.merge(e)
        git(self.main, "worktree", "remove", e["path"])
        self.set_phase(e, phase="branch-pending", tip=tip)
        shutil.rmtree(os.path.dirname(e["path"]))
        self.sweep(now=NOW + 120)
        self.assertEqual(self.branch_sha(e["branch"]), tip)  # no branch delete without the strict proof
        self.assertEqual(self.entries(), [])  # only forgotten

    def test_hand_deleted_folder_keeps_admin_and_branch_until_git_prunes(self):
        e = self.make()
        tip = self.merge(e)

        def hook(argv):
            if has(argv, "worktree", "remove"):
                raise RuntimeError("killed before git ran")
            return None

        self.sweep(run=FakeRun(hook=hook))
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"]), ("removing", tip))
        shutil.rmtree(e["path"])  # the user deletes the folder by hand
        self.assertEqual(self.sweep(now=NOW + 120), [])
        self.assertTrue(os.path.isdir(e["admin"]))  # its index and HEAD reflog stay for git worktree repair
        self.assertEqual(self.branch_sha(e["branch"]), tip)  # git still lists a worktree on the branch
        self.assertEqual(len(self.entries()), 1)
        git(self.main, "worktree", "prune")  # git's own cleanup
        self.sweep(now=NOW + 180)
        self.assert_gone(e)

    def test_removing_entry_with_folder_is_judged_again(self):
        e = self.make()
        self.merge(e)
        self.set_phase(e, phase="removing", tip="c" * 40)
        self.assertEqual(self.sweep(), [self.removed(e, e["branch"] + " merged")])
        self.assert_gone(e)

    def test_pending_entry_with_branch_gone_is_dropped(self):
        e = self.make()
        tip = self.merge(e)
        git(self.main, "worktree", "remove", e["path"])
        git(self.main, "branch", "-q", "-D", e["branch"])
        self.set_phase(e, phase="branch-pending", tip=tip)
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.entries(), [])

    def test_gh_only_called_when_needed(self):
        e = self.make()
        self.merge(e)
        Path(e["path"], "f").write_text("dirty\n")
        run = FakeRun()
        self.sweep(run=run)
        self.assertEqual(run.gh_calls(), [])
        git(e["path"], "checkout", "-q", "--", "f")
        run = FakeRun()
        self.sweep(run=run)
        self.assertEqual(run.gh_calls(), [])
        self.assert_gone(e)
        e2 = self.make(NOW + 60)
        commit(e2["path"], "b")  # clean, not merged: only gh can still prove it
        run = FakeRun()
        self.sweep(now=NOW + 120, run=run)
        self.assertEqual(len(run.gh_calls()), 1)

    def test_gh_asked_at_most_once_per_30_minutes(self):
        e = self.make()
        commit(e["path"], "b")  # clean, not merged by ancestry: only gh can prove it
        run = FakeRun()
        self.sweep(now=NOW + 60, run=run)
        self.assertEqual(self.entries()[0]["gh_at"], NOW + 60)
        self.sweep(now=NOW + 60 + 600, run=run)
        self.assertEqual(len(run.gh_calls()), 1)  # 10 minutes later: gh is "unknown", not asked again
        self.sweep(now=NOW + 60 + tw.GH_EVERY_S - 1, run=run)
        self.assertEqual(len(run.gh_calls()), 1)  # one second short of the limit: still not asked
        self.sweep(now=NOW + 60 + tw.GH_EVERY_S, run=run)
        self.assertEqual(len(run.gh_calls()), 2)
        self.assertEqual(self.entries()[0]["gh_at"], NOW + 60 + tw.GH_EVERY_S)
        self.sweep(now=NOW + 60 + tw.GH_EVERY_S + 31 * 60, run=run)
        self.assertEqual(len(run.gh_calls()), 3)
        self.assert_kept(e)

    def test_bad_or_future_gh_at_asks_gh(self):
        e = self.make()
        commit(e["path"], "b")
        for bad in ("x", True, NOW + 3600):
            with self.subTest(gh_at=bad):
                self.set_phase(e, gh_at=bad)
                run = FakeRun()
                self.sweep(now=NOW + 60, run=run)
                self.assertEqual(len(run.gh_calls()), 1)

    def test_keep_notice_once_a_day(self):
        e = self.make()
        self.ignore(e, ".env")
        Path(e["path"], ".env").write_text("SECRET=1\n")
        line = self.kept(e, "ignored file .env")
        self.assertEqual(self.sweep(now=NOW + 60), [line])
        self.assertEqual(self.sweep(now=NOW + 60 + 3600), [])
        self.assertEqual(self.sweep(now=NOW + 60 + 25 * 3600), [line])

    def test_drop_entry_for_missing_folder_leaves_user_worktrees(self):
        e = self.make()
        user = os.path.join(self.root, "userwt")
        git(self.main, "worktree", "add", "-q", "-b", "u", user)
        shutil.rmtree(e["path"])
        shutil.rmtree(user)
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.entries(), [])
        self.assertTrue(os.path.isdir(e["admin"]))  # a drop only forgets the entry; git's prune owns the admin dir
        listed = git(self.main, "worktree", "list", "--porcelain")
        self.assertIn("worktree " + user, listed)
        self.assertIn("worktree " + e["path"], listed)  # git lists it as prunable until its own prune
        self.assertIsNotNone(self.branch_sha(e["branch"]))  # the branch keeps the work

    def test_drop_keeps_admin_dir_that_is_not_ours(self):
        e = self.make()
        shutil.rmtree(e["path"])
        with open(os.path.join(e["admin"], "bw-task"), "w") as f:
            json.dump({"id": "261129-1447-ffff", "base": e["base"]}, f)
        self.sweep()
        self.assertEqual(self.entries(), [])
        self.assertTrue(os.path.isdir(e["admin"]))

    def test_marker_mismatch_never_removed(self):
        e = self.make()
        self.merge(e)
        with open(os.path.join(e["admin"], "bw-task"), "w") as f:
            json.dump({"id": "261129-1447-ffff", "base": e["base"]}, f)
        self.assertEqual(self.sweep(), [])
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertIsNotNone(self.branch_sha(e["branch"]))
        self.assertEqual(self.entries(), [])

    def test_sweep_skips_target_and_cwd(self):
        a, b, c = self.make(NOW), self.make(NOW), self.make(NOW)
        link = os.path.join(self.root, "link-to-b")
        os.symlink(b["path"], link)
        lines = self.sweep(now=NOW + tw.EMPTY_MAX_S, skip={a["path"], link})
        self.assertEqual(lines, [self.removed(c, "empty for 24 hours")])
        self.assertTrue(os.path.isdir(a["path"]) and os.path.isdir(b["path"]))
        self.assertEqual(sorted(x["id"] for x in self.entries()), sorted([a["id"], b["id"]]))

    def test_sweep_skips_a_worktree_that_holds_a_skip_path(self):
        a = self.make(NOW)
        inner = os.path.join(a["path"], "src")
        os.makedirs(inner)
        self.assertEqual(self.sweep(now=NOW + tw.EMPTY_MAX_S, skip={inner}), [])
        self.assertTrue(os.path.isdir(a["path"]))

    def test_never_raises(self):
        e = self.make()
        self.merge(e)

        def hook(argv):
            raise RuntimeError("boom")

        self.assertIsNone(tw.remove_if_done(self.state, e, self.project, FakeRun(hook=hook), NOW + 60, self.config))
        self.assert_kept(e)
        self.assertEqual(self.entries()[0]["phase"], "active")


class ProbeFailureTest(RemoveCase):
    """A failed probe is never read as a proven absence: the entry is kept, never dropped."""

    def test_failed_worktree_list_keeps(self):
        for fail in (proc.Result(1, "", "boom", False), proc.Result(124, "", "", True)):
            with self.subTest(fail=fail):
                e = self.make()
                self.merge(e, "a" + str(fail.rc))
                run = FakeRun(hook=lambda a: fail if has(a, "worktree", "list") else None)
                f = tw.facts(self.state, e, self.project, run, NOW + 60, True)
                self.assertTrue(f.exists and f.listed and f.marker_ok)
                self.assertEqual(f.probe_failed, "worktree list")
                self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: worktree list")])
                self.assert_kept(e)
                git(self.main, "worktree", "remove", e["path"])
                git(self.main, "branch", "-q", "-D", e["branch"])
                self.sweep()

    def test_unreadable_marker_keeps(self):
        e = self.make()
        self.merge(e)
        marker = os.path.join(e["admin"], "bw-task")
        os.unlink(marker)
        os.mkdir(marker)  # open() fails, but not with "the file does not exist"
        f = tw.facts(self.state, e, self.project, FakeRun(), NOW + 60, True)
        self.assertTrue(f.marker_ok)
        self.assertEqual(f.probe_failed, "marker")
        self.assertEqual(self.sweep(), [self.kept(e, "could not check: marker")])
        self.assert_kept(e)

    def test_bad_json_marker_keeps(self):
        e = self.make()
        self.merge(e)
        Path(e["admin"], "bw-task").write_text("{half")
        self.assertEqual(self.sweep(), [self.kept(e, "could not check: marker")])
        self.assert_kept(e)

    def test_missing_marker_drops(self):
        e = self.make()
        self.merge(e)
        os.unlink(os.path.join(e["admin"], "bw-task"))
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.entries(), [])
        self.assertTrue(os.path.isdir(e["path"]))

    def test_unreadable_folder_keeps(self):
        e = self.make()
        self.merge(e)
        parent = os.path.dirname(e["path"])
        os.chmod(parent, 0)
        self.addCleanup(os.chmod, parent, 0o755)
        f = tw.facts(self.state, e, self.project, FakeRun(), NOW + 60, True)
        self.assertTrue(f.exists)
        self.assertEqual(f.probe_failed, "folder")
        self.sweep()
        os.chmod(parent, 0o755)
        self.assert_kept(e)

    def test_failed_head_probe_is_could_not_check(self):
        e = self.make()
        self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "symbolic-ref", "HEAD") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: HEAD")])
        self.assert_kept(e)

    def test_failed_ancestry_probe_is_could_not_check(self):
        e = self.make()
        self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "--is-ancestor") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: ancestry")])
        self.assert_kept(e)
        self.assertEqual(run.gh_calls(), [])


class TaskInfoTest(RemoveCase):
    def test_is_task(self):
        e = self.make()
        got = tw.is_task(self.state, self.task_project(e), FakeRun())
        self.assertEqual(got["id"], e["id"])
        self.assertIsNone(tw.is_task(self.state, self.project, FakeRun()))
        with open(os.path.join(e["admin"], "bw-task"), "w") as f:
            json.dump({"id": "261129-1447-ffff", "base": e["base"]}, f)
        self.assertIsNone(tw.is_task(self.state, self.task_project(e), FakeRun()))

    def test_on_exit_says_when_removed(self):
        e = self.make()
        self.merge(e)
        said = []
        tw.on_exit(self.state, self.task_project(e), FakeRun(), self.config, said.append, now=NOW + 60)
        self.assertEqual(said, [f"bw: task worktree removed ({e['branch']} merged). "
                                f"If a shell is in {e['path']}, cd elsewhere."])
        self.assert_gone(e)

    def test_on_exit_quiet_when_kept(self):
        e = self.make()
        self.ignore(e, ".env")
        Path(e["path"], ".env").write_text("x\n")
        said = []
        tw.on_exit(self.state, self.task_project(e), FakeRun(), self.config, said.append, now=NOW + 60)
        self.assertEqual(said, [])
        self.assert_kept(e)
        self.assertIsNone(self.entries()[0]["shown"])  # the daily notice is left for bw start
        tw.on_exit(self.state, self.project, FakeRun(), self.config, said.append, now=NOW + 60)
        self.assertEqual(said, [])

    def test_idle_lists_only_active(self):
        a, b = self.make(NOW), self.make(NOW + 60)
        self.set_phase(b, phase="branch-pending", tip=b["base"])
        self.assertEqual([x["id"] for x in tw.idle(self.state, self.project, proc.run)], [a["id"]])

    def test_tilde(self):
        old = os.environ.get("HOME")
        self.addCleanup(lambda: os.environ.__setitem__("HOME", old) if old is not None else None)
        os.environ["HOME"] = "/srv/h"
        self.assertEqual(tw.tilde("/srv/h/code/x.bw/1"), "~/code/x.bw/1")
        self.assertEqual(tw.tilde("/srv/h2/x"), "/srv/h2/x")
        self.assertEqual(tw.tilde("/elsewhere"), "/elsewhere")


class FinalFixTest(RemoveCase):
    """The final review's safety and behavior fixes: each keeps the worktree when it cannot prove it is safe."""

    FLAGGED = "files marked assume-unchanged or skip-worktree"

    def test_assume_unchanged_edit_keeps(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                e = self.make(NOW + (60 if flag == "--skip-worktree" else 0))
                self.merge(e, "a" + flag)
                git(e["path"], "update-index", flag, "f")
                Path(e["path"], "f").write_text("my edit\n")
                self.assertEqual(git(e["path"], "status", "--porcelain"), "")  # git hides the edit
                run = FakeRun()
                self.assertEqual(self.sweep(run=run), [self.kept(e, self.FLAGGED)])
                self.assertEqual(run.git_calls("worktree", "remove"), [])
                self.assertEqual(Path(e["path"], "f").read_text(), "my edit\n")
                self.assertIn(e["id"], [x["id"] for x in self.entries()])

    def test_failed_flag_scan_keeps(self):
        e = self.make()
        self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "ls-files", "-v") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: file flags")])
        self.assert_kept(e)

    def test_failed_submodule_scan_keeps(self):
        e = self.make()
        self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "ls-files", "-s") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: submodules")])
        self.assert_kept(e)

    def test_empty_gitlink_dir_is_a_submodule_keep(self):
        e = self.make()
        sha = self.merge(e)
        git(e["path"], "update-index", "--add", "--cacheinfo", f"160000,{sha},sm")
        git(e["path"], "commit", "-qm", "gitlink")
        os.makedirs(os.path.join(e["path"], "sm"))  # an empty, uninitialized submodule dir
        git(e["path"], "push", "-q", "origin", "HEAD:main")
        git(self.main, "fetch", "-q")
        f = tw.facts(self.state, e, self.project, FakeRun(), NOW + 60, True)
        self.assertTrue(f.submodules)
        run = FakeRun()
        self.assertEqual(self.sweep(run=run), [self.kept(e, "has submodules")])
        self.assertEqual(run.git_calls("worktree", "remove"), [])  # git would refuse it: never reached
        self.assert_kept(e)

    def test_new_ignored_file_before_the_remove_keeps(self):
        e = self.make()
        self.ignore(e, ".env")
        scans = []

        def hook(argv):
            if has(argv, "status", "--ignored=matching"):
                scans.append(1)
                if len(scans) == 2:  # the re-scan right before git worktree remove
                    Path(e["path"], ".env").write_text("SECRET=1\n")
            return None

        run = FakeRun(hook=hook)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "ignored file .env")])
        self.assertEqual(len(scans), 2)
        self.assertEqual(run.git_calls("worktree", "remove"), [])
        self.assert_kept(e)
        self.assertEqual(Path(e["path"], ".env").read_text(), "SECRET=1\n")
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"]), ("active", None))

    def test_changed_identity_before_the_remove_keeps(self):
        e = self.make()
        self.merge(e)
        dirs = []

        def hook(argv):
            if has(argv, "rev-parse", "--absolute-git-dir"):
                dirs.append(1)
                if len(dirs) == 2:
                    return proc.Result(0, os.path.join(self.common, "worktrees", "other") + "\n", "", False)
            return None

        run = FakeRun(hook=hook)
        self.assertEqual(self.sweep(run=run), [])
        self.assertEqual(run.git_calls("worktree", "remove"), [])
        self.assert_kept(e)

    def test_changed_marker_before_the_remove_keeps(self):
        e = self.make()
        self.merge(e)
        scans = []

        def hook(argv):
            if has(argv, "status", "--ignored=matching"):
                scans.append(1)
                if len(scans) == 2:
                    Path(e["admin"], "bw-task").write_text(json.dumps({"id": "261129-1447-ffff", "base": e["base"]}))
            return None

        run = FakeRun(hook=hook)
        self.sweep(run=run)
        self.assertEqual(run.git_calls("worktree", "remove"), [])
        self.assertTrue(os.path.isdir(e["path"]))
        self.assertIsNotNone(self.branch_sha(e["branch"]))

    def test_empty_whose_base_left_the_default_branch_is_kept(self):
        e = self.make(NOW)
        orphan = git(self.main, "commit-tree", git(self.main, "rev-parse", "HEAD^{tree}"), "-m", "rewritten")
        git(self.main, "push", "-q", "--force", "origin", orphan + ":refs/heads/main")
        git(self.main, "fetch", "-q")
        self.assertEqual(self.sweep(now=NOW + tw.EMPTY_MAX_S), [])
        self.assert_kept(e)

    def test_failed_ancestry_on_an_old_empty_one_keeps(self):
        e = self.make(NOW)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "--is-ancestor") else None)
        self.assertEqual(self.sweep(now=NOW + tw.EMPTY_MAX_S, run=run), [self.kept(e, "could not check: ancestry")])
        self.assert_kept(e)

    def test_gh_gets_repo_and_no_gh_repo_env(self):
        e = self.make()
        commit(e["path"], "b")
        run = FakeRun()
        with mock.patch.dict(os.environ, {"GH_REPO": "other/repo", "GH_HOST": "other.example.com"}):
            self.sweep(run=run)
        [(argv, cwd)] = run.gh_calls()
        self.assertEqual(argv[argv.index("--repo") + 1], SLUG)
        env = run.envs[[a for a, _ in run.calls].index(argv)]
        self.assertNotIn("GH_REPO", env)
        self.assertNotIn("GH_HOST", env)

    def test_gh_skipped_when_origin_url_cannot_be_parsed(self):
        e = self.make()
        commit(e["path"], "b")
        for remote in (None, "/srv/origin.git"):  # None: the real local-path origin of the test repo
            with self.subTest(remote=remote):
                run = FakeRun(remote=remote)
                f = tw.facts(self.state, dict(e), self.project, run, NOW + 60, True)
                self.assertEqual(run.gh_calls(), [])
                self.assertEqual(f.gh, "unknown")

    def test_crash_recovery_keeps_a_branch_checked_out_elsewhere(self):
        e = self.make()
        tip = self.merge(e)
        git(self.main, "worktree", "remove", e["path"])
        self.set_phase(e, phase="removing", tip=tip)
        other = os.path.join(self.root, "other")
        git(self.main, "worktree", "add", "-q", other, e["branch"])
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.branch_sha(e["branch"]), tip)
        self.assertEqual(len(self.entries()), 1)

    def test_failed_worktree_list_before_branch_delete_keeps(self):
        e = self.make()
        tip = self.merge(e)
        git(self.main, "worktree", "remove", e["path"])
        self.set_phase(e, phase="branch-pending", tip=tip)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "boom", False) if has(a, "worktree", "list") else None)
        self.assertEqual(self.sweep(run=run), [])
        self.assertEqual(run.git_calls("update-ref", "-d"), [])
        self.assertEqual(self.branch_sha(e["branch"]), tip)

    def test_refused_remove_goes_back_to_active(self):
        e = self.make()
        tip = self.merge(e)
        run = FakeRun(hook=lambda a: proc.Result(128, "", "fatal: refused\nmore", False)
                      if has(a, "worktree", "remove") else None)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "fatal: refused")])
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"], x.get("partial")), ("active", None, None))
        self.assertEqual(self.branch_sha(e["branch"]), tip)
        self.assertEqual(self.sweep(now=NOW + 60 + 25 * 3600), [self.removed(e, e["branch"] + " merged")])
        self.assert_gone(e)  # the next sweep judged it again

    def test_partly_removed_by_real_git_is_kept_with_a_copy_hint(self):
        if os.geteuid() == 0:
            self.skipTest("root can delete in a read-only folder")
        e = self.make()
        Path(e["path"], "d").mkdir()
        Path(e["path"], "d", "x").write_text("x\n")
        git(e["path"], "add", "d/x")
        git(e["path"], "commit", "-qm", "d")
        tip = self.merge(e)
        locked = os.path.join(e["path"], "d")
        os.chmod(locked, 0o500)  # git cannot delete d/x: a true partial remove
        self.addCleanup(lambda: os.path.isdir(locked) and os.chmod(locked, 0o700))
        lines = self.sweep()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"kept task worktree {e['path']} ("), lines[0])
        self.assertFalse(os.path.isdir(e["admin"]))  # git removed the admin dir
        [x] = self.entries()
        self.assertEqual((x["phase"], x["tip"], x.get("partial")), ("removing", tip, True))
        partly = self.kept(e, f"partly removed; copy what you need from {e['path']}, then delete the folder")
        self.assertEqual(self.sweep(now=NOW + 60 + 25 * 3600), [partly])
        self.assertNotIn("--force", partly)
        self.assertEqual(self.branch_sha(e["branch"]), tip)
        os.chmod(locked, 0o700)
        shutil.rmtree(e["path"])  # the user copies what they need and deletes the folder
        self.sweep(now=NOW + 60 + 50 * 3600)
        self.assert_gone(e)

    def during_rescan(self, e, act):
        """A FakeRun that runs `act()` at the second ignored-file scan: the re-check right before the remove."""
        scans = []

        def hook(argv):
            if has(argv, "status", "--ignored=matching"):
                scans.append(1)
                if len(scans) == 2:
                    act()
            return None
        return FakeRun(hook=hook)

    def test_head_changes_before_the_remove_keep(self):
        cases = {
            "switched": lambda e: git(e["path"], "checkout", "-q", "-b", "side"),
            "new commit": lambda e: git(e["path"], "commit", "-q", "--allow-empty", "-m", "late"),
            "operation": lambda e: Path(e["admin"], "MERGE_HEAD").write_text(e["base"] + "\n"),
        }
        for i, (name, act) in enumerate(cases.items()):
            with self.subTest(change=name):
                e = self.make(NOW + i * 60)
                self.merge(e, "m" + str(i))
                run = self.during_rescan(e, lambda e=e, act=act: act(e))
                self.sweep(now=NOW + 60 + i * 2 * tw.NOTICE_S, run=run)
                self.assertEqual(run.git_calls("worktree", "remove"), [], name)
                self.assertTrue(os.path.isdir(e["path"]), name)
                self.assertIsNotNone(self.branch_sha(e["branch"]), name)
                x = next(x for x in self.entries() if x["id"] == e["id"])
                self.assertEqual((x["phase"], x["tip"]), ("active", None), name)

    def test_failed_head_read_before_the_remove_keeps(self):
        e = self.make()
        self.merge(e)
        reads = []

        def hook(argv):
            if has(argv, "rev-parse", "-q", "--verify", "HEAD"):
                reads.append(1)
                return proc.Result(128, "", "boom", False)
            return None

        run = FakeRun(hook=hook)
        self.assertEqual(self.sweep(run=run), [self.kept(e, "could not check: HEAD")])
        self.assertEqual(len(reads), 1)
        self.assertEqual(run.git_calls("worktree", "remove"), [])
        self.assert_kept(e)

    def test_unlisted_folder_is_kept_with_the_repair_hint(self):
        e = self.make()
        self.merge(e)
        aside = os.path.join(self.root, "admin-aside")
        shutil.move(e["admin"], aside)  # git no longer lists the folder
        self.assertNotIn(e["path"], git(self.main, "worktree", "list", "--porcelain"))
        self.assertEqual(self.sweep(), [self.kept(e, f"git does not list it; run git worktree repair {e['path']}")])
        self.assert_kept(e)

    def test_unreadable_panel_json_keeps(self):
        e = self.make()
        self.merge(e)
        key = worktree_key(e["path"])
        p = pstate.create(self.state, key, {})
        Path(pstate.work_dir(self.state, key, p["id"]), "panel.json").write_text("{half")
        self.assertEqual(self.sweep(), [self.kept(e, "could not check: panels")])
        self.assert_kept(e)

    def test_logged_panel_is_not_read(self):
        e = self.make()
        self.merge(e)
        key = worktree_key(e["path"])
        p = pstate.create(self.state, key, {})
        d = pstate.work_dir(self.state, key, p["id"])
        Path(d, "panel.json").write_text("{half")
        Path(d, pstate.LOGGED_MARK).write_text("")
        self.assertEqual(self.sweep(), [self.removed(e, e["branch"] + " merged")])

    def test_panel_ids(self):
        key = "k1"
        self.assertEqual(pstate.panel_ids(self.state, key), [])
        p = pstate.create(self.state, key, {})
        q = pstate.create(self.state, key, {})
        Path(pstate.work_dir(self.state, key, q["id"]), pstate.LOGGED_MARK).write_text("")
        os.makedirs(os.path.join(os.path.dirname(pstate.work_dir(self.state, key, p["id"])), "not-a-panel"))
        self.assertEqual(pstate.panel_ids(self.state, key), [p["id"]])
        root = os.path.dirname(pstate.work_dir(self.state, key, p["id"]))
        shutil.rmtree(root)
        Path(root).write_text("x")
        self.assertIsNone(pstate.panel_ids(self.state, key))

    def moved(self, e):
        """`e` moved with git worktree move, and a user worktree made at its old path."""
        git(self.main, "worktree", "move", e["path"], os.path.join(self.root, "moved"))
        git(self.main, "worktree", "add", "-q", "-b", "u", e["path"])
        self.assertTrue(tw.marker_matches(e))  # the marker moved with its admin dir: not enough on its own

    def test_idle_skips_a_folder_whose_git_dir_is_not_the_entry(self):
        e = self.make()
        self.moved(e)
        self.assertEqual(tw.idle(self.state, self.project, proc.run), [])

    def test_is_task_checks_identity_and_head(self):
        e = self.make()
        self.assertIsNotNone(tw.is_task(self.state, self.task_project(e), FakeRun()))
        git(e["path"], "checkout", "-q", "-b", "side")
        self.assertIsNone(tw.is_task(self.state, self.task_project(e), FakeRun()))
        git(e["path"], "checkout", "-q", e["branch"])
        self.moved(e)
        self.assertIsNone(tw.is_task(self.state, self.task_project(e), FakeRun()))

    def test_long_git_steps_get_the_long_timeout(self):
        e = self.make()
        self.merge(e)
        run = FakeRun()
        self.sweep(run=run)
        timeouts = dict(zip([tuple(a) for a, _ in run.calls], run.timeouts))
        [remove] = run.git_calls("worktree", "remove")
        self.assertEqual(timeouts[tuple(remove)], tw.GIT_LONG_TIMEOUT)
        run = FakeRun()
        tw.make(self.state, self.project, run, NOW, self.config)
        [add] = run.git_calls("worktree", "add")
        self.assertEqual(dict(zip([tuple(a) for a, _ in run.calls], run.timeouts))[tuple(add)], tw.GIT_LONG_TIMEOUT)

    def assert_no_debris(self):
        self.assertEqual(self.entries(), [])
        bw_dir = os.path.join(self.root, "library.bw")
        self.assertEqual(os.listdir(bw_dir) if os.path.isdir(bw_dir) else [], [])
        self.assertEqual(git(self.main, "for-each-ref", "refs/heads/bw/"), "")
        self.assertEqual(git(self.main, "worktree", "list", "--porcelain").count("worktree "), 1)

    def test_make_cleans_up_when_the_git_dir_probe_fails(self):
        def hook(argv):
            if has(argv, "rev-parse", "--absolute-git-dir"):
                return proc.Result(128, "", "boom", False)
            return None

        with self.assertRaises(tw.TaskWorktreeError):
            tw.make(self.state, self.project, FakeRun(hook=hook), NOW, self.config)
        self.assert_no_debris()

    def test_make_cleans_up_when_the_marker_write_fails(self):
        real = tw.write_json_atomic

        def failing(path, data):
            if path.endswith(tw.MARKER):
                raise OSError(28, "No space left on device")
            return real(path, data)

        with mock.patch.object(tw, "write_json_atomic", failing):
            with self.assertRaises(tw.TaskWorktreeError) as cm:
                self.make()
        self.assertIn("No space left on device", str(cm.exception))
        self.assert_no_debris()

    def test_make_cleans_up_when_the_record_save_fails(self):
        with mock.patch.object(tw.Record, "save", side_effect=OSError(13, "Permission denied")):
            with self.assertRaises(tw.TaskWorktreeError):
                self.make()
        self.assert_no_debris()

    def test_failed_default_branch_probe_is_could_not_check(self):
        e = self.make()
        self.merge(e)
        for n, fail in enumerate((proc.Result(128, "", "boom", False), proc.Result(124, "", "", True))):
            with self.subTest(fail=fail):
                run = FakeRun(hook=lambda a: fail if has(a, "symbolic-ref", tw.REMOTE_HEAD) else None)
                self.assertEqual(self.sweep(now=NOW + 60 + n * 2 * tw.NOTICE_S, run=run),
                                 [self.kept(e, "could not check: default branch")])
                self.assert_kept(e)

    def test_missing_bw_folder_with_main_forgets_entries(self):
        a, b = self.make(NOW), self.make(NOW + 60)
        shutil.rmtree(os.path.join(self.root, "library.bw"))
        self.assertEqual(self.sweep(), [])
        self.assertEqual(self.entries(), [])
        self.assertTrue(os.path.isdir(a["admin"]) and os.path.isdir(b["admin"]))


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

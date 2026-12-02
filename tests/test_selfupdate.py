import os, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import selfupdate  # noqa: E402

GITENV = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=GITENV).stdout.strip()


def commit(repo, name, text="x\n"):
    (Path(repo) / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)


def make_install(root):
    """A bare origin, a writer clone that pushes to it, and the install clone bw runs from."""
    origin, writer, install = root / "origin.git", root / "writer", root / "install"
    git(root, "init", "-q", "--bare", "-b", "main", str(origin))
    git(root, "clone", "-q", str(origin), str(writer))
    git(writer, "checkout", "-q", "-b", "main")
    commit(writer, "a")
    git(writer, "push", "-q", "origin", "main")
    git(root, "clone", "-q", str(origin), str(install))
    return writer, install


def fetch_now(root, environ=None):
    """The detached fetch, run at once: the next update sees what it brought."""
    selfupdate.fetch(root, environ=environ)


def update(root, environ=None):
    """A start after a fetch: what a second `bw start` after a push does."""
    selfupdate.fetch(root, environ=environ)
    return selfupdate.update(root, environ=environ, spawn=lambda *a: None)


class SelfUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))
        self.writer, self.install = make_install(self.root)

    def test_a_push_runs_from_the_start_after_the_fetch(self):
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        spawned = []
        r = selfupdate.update(str(self.install), spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(r.state, "current")  # no network in front: the fetch has not run yet
        self.assertEqual(spawned, [str(self.install)])
        self.assertFalse((self.install / "b").exists())
        r = selfupdate.update(str(self.install), spawn=fetch_now)
        self.assertEqual(r.state, "current")
        self.assertEqual(selfupdate.update(str(self.install), spawn=fetch_now).state, "updated")
        self.assertTrue((self.install / "b").exists())

    def test_a_skipped_checkout_spawns_no_fetch(self):
        (self.install / "a").write_text("edited\n")
        spawned = []
        selfupdate.update(str(self.install), spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(spawned, [])

    def test_a_failed_spawn_does_not_stop_the_update_and_records_the_error(self):
        def boom(root, environ):
            raise OSError("no fork")
        r = selfupdate.update(str(self.install), spawn=boom)
        self.assertEqual(r.state, "current")
        self.assertEqual(r.spawn_error, "no fork")

    def test_a_fetch_skips_while_another_holds_the_lock(self):
        import fcntl
        fd = os.open(selfupdate._lock_path(str(self.install)), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertIsNone(selfupdate.fetch(str(self.install)))
        finally:
            os.close(fd)
        self.assertEqual(selfupdate.fetch(str(self.install)).rc, 0)

    def test_fetch_does_not_overwrite_fetch_head(self):
        fetch_head = self.install / ".git" / "FETCH_HEAD"
        fetch_head.write_text("sentinel-fetch-head\n")
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        self.assertEqual(selfupdate.fetch(str(self.install)).rc, 0)
        self.assertEqual(fetch_head.read_text(), "sentinel-fetch-head\n")
        self.assertEqual(git(self.install, "rev-parse", "@{u}"), git(self.writer, "rev-parse", "HEAD"))

    def test_a_failed_fetch_is_reported_until_a_fetch_passes(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run

        def failing_fetch(argv, timeout, **kw):
            if "fetch" in argv:
                return Result(128, "", "fatal: Could not read from remote repository.", False)
            return real_run(argv, timeout, **kw)

        r = selfupdate.fetch(str(self.install), run=failing_fetch)
        self.assertEqual(r.rc, 128)
        u = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(u.state, "current")
        self.assertEqual(u.fetch_error, "fatal: Could not read from remote repository.")
        # A passing fetch clears the recorded error.
        self.assertEqual(selfupdate.fetch(str(self.install)).rc, 0)
        u2 = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(u2.fetch_error, "")

    def test_merge_timeout_after_head_moved_cleanly_still_reports_updated(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        selfupdate.fetch(str(self.install))

        def slow_post_merge(argv, timeout, **kw):
            r = real_run(argv, timeout, **kw)
            if "merge" in argv:
                return Result(124, r.out, r.err, True)  # simulates a post-merge hook timing out after HEAD moved
            return r

        r = selfupdate.update(str(self.install), run=slow_post_merge, spawn=lambda *a: None)
        self.assertEqual(r.state, "updated")
        self.assertNotEqual(r.before, r.after)
        self.assertIn("gave no result", r.detail)
        self.assertTrue((self.install / "b").exists())

    def test_merge_timeout_leaving_dirty_worktree_returns_incomplete_and_spawns_no_fetch(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run
        spawned = []

        def interrupted_merge(argv, timeout, **kw):
            if "merge" in argv:
                (self.install / "a").write_text("half-written\n")
                return Result(124, "", "", True)
            return real_run(argv, timeout, **kw)

        r = selfupdate.update(str(self.install), run=interrupted_merge,
                              spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(r.state, "incomplete")
        self.assertIn("partly updated", r.detail)
        self.assertEqual(spawned, [])
        # A retry before repair stays incomplete instead of treating the broken files as local edits.
        r2 = selfupdate.update(str(self.install), spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(r2.state, "incomplete")
        self.assertEqual(spawned, [])
        # Once repaired, the incomplete marker clears and startup resumes normally.
        git(self.install, "checkout", "--", "a")
        r3 = selfupdate.update(str(self.install), spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(r3.state, "current")
        self.assertEqual(spawned, [str(self.install)])

    def test_merge_timeout_with_unchanged_head_and_surviving_lock_returns_incomplete(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run
        spawned = []
        lock = self.install / ".git" / "index.lock"

        def interrupted_before_head(argv, timeout, **kw):
            if "merge" in argv:
                (self.install / "new-untracked").write_text("half\n")
                lock.write_text("")
                return Result(124, "", "", True)
            return real_run(argv, timeout, **kw)

        r = selfupdate.update(str(self.install), run=interrupted_before_head,
                              spawn=lambda root, environ: spawned.append(root))
        self.assertEqual(r.state, "incomplete")
        self.assertIn("index.lock", r.detail)
        self.assertEqual(spawned, [])
        # Retry while index.lock survives stays incomplete.
        self.assertEqual(selfupdate.update(str(self.install), spawn=lambda *a: None).state, "incomplete")
        # Removing only index.lock while the untracked file remains still stays incomplete.
        lock.unlink()
        self.assertEqual(selfupdate.update(str(self.install), spawn=lambda *a: None).state, "incomplete")
        (self.install / "new-untracked").unlink()
        self.assertEqual(selfupdate.update(str(self.install), spawn=lambda *a: None).state, "current")

    def test_ctrl_c_mid_merge_leaves_incomplete_marker_that_blocks_retry(self):
        real_run = selfupdate.proc.run

        def interrupted_by_sigint(argv, timeout, **kw):
            if "merge" in argv:
                (self.install / "a").write_text("half-written\n")
                raise KeyboardInterrupt()
            return real_run(argv, timeout, **kw)

        with self.assertRaises(KeyboardInterrupt):
            selfupdate.update(str(self.install), run=interrupted_by_sigint, spawn=lambda *a: None)
        r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")

    def test_unreadable_head_with_incomplete_marker_returns_incomplete(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run
        (self.install / ".git" / selfupdate.MERGE_INCOMPLETE).write_text("interrupted\n")

        def bad_head(argv, timeout, **kw):
            if "HEAD" in argv:
                return Result(128, "", "fatal: bad object HEAD", False)
            return real_run(argv, timeout, **kw)

        r = selfupdate.update(str(self.install), run=bad_head, spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")

    def test_skipped_checkout_still_reports_recorded_fetch_error(self):
        (self.install / ".git" / selfupdate.FETCH_ERR).write_text("fatal: auth expired\n")
        (self.install / "a").write_text("edited\n")
        r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "skipped")
        self.assertEqual(r.fetch_error, "fatal: auth expired")

    def test_failed_merge_leaving_new_untracked_file_without_lock_returns_incomplete(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run

        def fail_after_creating_file(argv, timeout, **kw):
            if "merge" in argv:
                (self.install / "stray-new-file").write_text("partial\n")
                return Result(1, "", "error: failed mid-merge", False)
            return real_run(argv, timeout, **kw)

        r = selfupdate.update(str(self.install), run=fail_after_creating_file, spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")
        self.assertTrue((self.install / ".git" / selfupdate.MERGE_INCOMPLETE).exists())

    def test_incomplete_marker_ignores_status_show_untracked_files_no(self):
        git(self.install, "config", "status.showUntrackedFiles", "no")
        (self.install / ".git" / selfupdate.MERGE_INCOMPLETE).write_text("interrupted\n")
        (self.install / "stray").write_text("partial\n")
        r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")
        self.assertTrue((self.install / ".git" / selfupdate.MERGE_INCOMPLETE).exists())

    def test_concurrent_update_waits_for_merge_lock_and_keeps_live_marker(self):
        import threading
        real_run = selfupdate.proc.run
        entered = threading.Event()
        release = threading.Event()
        marker = self.install / ".git" / selfupdate.MERGE_INCOMPLETE

        def slow_merge(argv, timeout, **kw):
            if "merge" in argv:
                entered.set()
                release.wait(timeout=5)
                self.assertTrue(marker.exists())  # second start must not have erased our live marker
            return real_run(argv, timeout, **kw)

        results = []
        t1 = threading.Thread(target=lambda: results.append(
            ("t1", selfupdate.update(str(self.install), run=slow_merge, spawn=lambda *a: None))))
        t1.start()
        self.assertTrue(entered.wait(timeout=5))
        t2 = threading.Thread(target=lambda: results.append(
            ("t2", selfupdate.update(str(self.install), spawn=lambda *a: None))))
        t2.start()
        t2.join(timeout=0.15)
        self.assertTrue(t2.is_alive())  # blocked on bw-merge.lock while t1 holds the live marker
        release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual({k: v.state for k, v in results}, {"t1": "current", "t2": "current"})

    def test_merge_lock_error_returns_incomplete_instead_of_bypassing_recovery(self):
        from unittest import mock
        real_open = os.open

        def deny_merge_lock(path, *args, **kw):
            if str(path).endswith(selfupdate.MERGE_LOCK):
                raise PermissionError(13, "denied")
            return real_open(path, *args, **kw)

        with mock.patch("os.open", side_effect=deny_merge_lock):
            r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")
        self.assertIn("could not open merge lock", r.detail)

    def test_waiting_start_restarts_when_first_start_fast_forwards_head(self):
        import threading
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        selfupdate.fetch(str(self.install))
        real_run = selfupdate.proc.run
        t1_in_merge = threading.Event()
        t2_read_head = threading.Event()
        t1_release = threading.Event()

        def t1_run(argv, timeout, **kw):
            if "merge" in argv:
                t1_in_merge.set()
                t1_release.wait(timeout=5)
            return real_run(argv, timeout, **kw)

        def t2_run(argv, timeout, **kw):
            r = real_run(argv, timeout, **kw)
            if "HEAD" in argv:
                t2_read_head.set()
            return r

        results = {}
        t1 = threading.Thread(target=lambda: results.__setitem__(
            "t1", selfupdate.update(str(self.install), run=t1_run, spawn=lambda *a: None)))
        t1.start()
        self.assertTrue(t1_in_merge.wait(timeout=5))
        t2 = threading.Thread(target=lambda: results.__setitem__(
            "t2", selfupdate.update(str(self.install), run=t2_run, spawn=lambda *a: None)))
        t2.start()
        self.assertTrue(t2_read_head.wait(timeout=5))
        t1_release.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(results["t1"].state, "updated")
        self.assertEqual(results["t2"].state, "updated")
        self.assertNotEqual(results["t2"].before, results["t2"].after)

    def test_untracked_unicode_line_separator_with_quote_path_false_is_not_tracked(self):
        git(self.install, "config", "core.quotePath", "false")
        (self.install / "a\u2028b.txt").write_text("x\n")
        r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "current")

    def test_proc_run_inherits_merge_lock_fd_in_child(self):
        import fcntl
        lock_file = self.root / "child.lock"
        fd = os.open(str(lock_file), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # Child checks that the inherited fd is open and holds the same lock descriptor.
            code = f"import os; os.fstat({fd})"
            r = selfupdate.proc.run([sys.executable, "-c", code], 10, pass_fds=(fd,))
            self.assertEqual(r.rc, 0, r.err)
        finally:
            os.close(fd)

    def test_marker_unlink_error_after_merge_returns_incomplete(self):
        from unittest import mock
        real_unlink = os.unlink

        def deny_marker_unlink(path, *args, **kw):
            if str(path).endswith(selfupdate.MERGE_INCOMPLETE):
                raise PermissionError(13, "denied")
            return real_unlink(path, *args, **kw)

        with mock.patch("os.unlink", side_effect=deny_marker_unlink):
            r = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertEqual(r.state, "incomplete")
        self.assertIn("could not remove", r.detail)

    def test_lock_open_error_is_recorded_in_fetch_error(self):
        from unittest import mock
        real_open = os.open

        def deny_lock(path, *args, **kw):
            if str(path).endswith(selfupdate.FETCH_LOCK):
                raise PermissionError(13, "denied")
            return real_open(path, *args, **kw)

        with mock.patch("os.open", side_effect=deny_lock):
            self.assertIsNone(selfupdate.fetch(str(self.install)))
        u = selfupdate.update(str(self.install), spawn=lambda *a: None)
        self.assertIn("could not open fetch lock", u.fetch_error)

    def test_linked_worktrees_keep_separate_fetch_errors(self):
        from lead.proc import Result
        real_run = selfupdate.proc.run
        wt_a = self.root / "wt-a"
        wt_b = self.root / "wt-b"
        git(self.install, "worktree", "add", "-q", "-b", "branch-a", str(wt_a), "origin/main")
        git(wt_a, "branch", "-q", "--set-upstream-to=origin/main")
        git(self.install, "worktree", "add", "-q", "-b", "branch-b", str(wt_b), "origin/main")
        git(wt_b, "branch", "-q", "--set-upstream-to=origin/main")

        def fail_fetch(argv, timeout, **kw):
            if "fetch" in argv:
                return Result(128, "", "fatal: remote-a down", False)
            return real_run(argv, timeout, **kw)

        selfupdate.fetch(str(wt_a), run=fail_fetch)
        self.assertEqual(selfupdate.fetch(str(wt_b)).rc, 0)
        self.assertEqual(selfupdate.update(str(wt_a), spawn=lambda *a: None).fetch_error, "fatal: remote-a down")
        self.assertEqual(selfupdate.update(str(wt_b), spawn=lambda *a: None).fetch_error, "")

    def test_a_linked_worktree_clone_fetches_too(self):
        linked = self.root / "linked"
        git(self.install, "worktree", "add", "-q", "-b", "other", str(linked), "origin/main")
        git(linked, "branch", "-q", "--set-upstream-to=origin/main")
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        self.assertEqual(selfupdate.fetch(str(linked)).rc, 0)
        self.assertEqual(git(linked, "rev-parse", "@{u}"), git(self.writer, "rev-parse", "HEAD"))

    def test_the_detached_fetch_runs_and_brings_the_push(self):
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        p = selfupdate.spawn_fetch(str(self.install))
        p.wait(timeout=10)
        self.assertEqual(git(self.install, "rev-parse", "@{u}"), git(self.writer, "rev-parse", "HEAD"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_current_when_nothing_new(self):
        r = update(str(self.install))
        self.assertEqual((r.state, r.before), ("current", r.after))

    def test_pulls_a_pushed_commit(self):
        before = git(self.install, "rev-parse", "--short", "HEAD")
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        r = update(str(self.install))
        self.assertEqual(r.state, "updated")
        self.assertEqual(r.before, before)
        self.assertEqual(r.after, git(self.install, "rev-parse", "--short", "HEAD"))
        self.assertTrue((self.install / "b").exists())

    def test_local_changes_are_never_touched(self):
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        (self.install / "a").write_text("edited\n")
        r = update(str(self.install))
        self.assertEqual(r.state, "skipped")
        self.assertIn("local changes", r.detail)
        self.assertEqual((self.install / "a").read_text(), "edited\n")
        self.assertFalse((self.install / "b").exists())

    def test_untracked_files_do_not_block(self):
        (self.install / "scratch.txt").write_text("x")
        self.assertEqual(update(str(self.install)).state, "current")

    def test_no_upstream_is_skipped(self):
        git(self.install, "checkout", "-q", "-b", "local-only")
        r = update(str(self.install))
        self.assertEqual(r.state, "skipped")
        self.assertIn("no upstream", r.detail)

    def test_diverged_history_fails_and_changes_nothing(self):
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        commit(self.install, "c")
        head = git(self.install, "rev-parse", "HEAD")
        r = update(str(self.install))
        self.assertEqual(r.state, "failed")
        self.assertEqual(git(self.install, "rev-parse", "HEAD"), head)

    def test_diverged_says_gits_error_not_its_hint(self):
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        commit(self.install, "c")
        r = update(str(self.install))
        self.assertTrue(r.detail.startswith("fatal:"), r.detail)

    def test_detached_head_says_so(self):
        git(self.install, "checkout", "-q", "--detach")
        r = update(str(self.install))
        self.assertEqual(r.state, "skipped")
        self.assertIn("detached HEAD", r.detail)

    def test_git_variables_from_the_shell_never_reach_git(self):
        other = self.root / "other"
        git(self.root, "init", "-q", str(other))
        commit(other, "o")
        commit(self.writer, "b")
        git(self.writer, "push", "-q", "origin", "main")
        environ = {**os.environ, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
        r = update(str(self.install), environ=environ)
        self.assertEqual(r.state, "updated")
        self.assertTrue((self.install / "b").exists())
        env = selfupdate.git_env(environ)
        self.assertNotIn("GIT_DIR", env)
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_an_index_lock_says_how_to_clear_it(self):
        from lead.proc import Result
        r = selfupdate._reason(Result(128, "", "hint: x\nfatal: Unable to create '/i/.git/index.lock': File exists.", False))
        self.assertTrue(r.startswith("fatal: Unable to create"))
        self.assertIn("delete that file", r)

    def test_not_a_checkout(self):
        plain = self.root / "plain"; plain.mkdir()
        self.assertEqual(selfupdate.update(str(plain), spawn=lambda *a: None).state, "skipped")


if __name__ == "__main__":
    unittest.main()

import os, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lead.projects import NotARepository, refuse_inside, resolve_project  # noqa: E402


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def make_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    (path / "f").write_text("x\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "init")
    return path


def cfg(projects, default="d"):
    return {"projects": projects, "default_profile": default}


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_component_match_not_prefix(self):
        make_repo(self.root / "app"); other = make_repo(self.root / "app-other")
        p = resolve_project(str(other), cfg({str(self.root / "app"): "a"}))
        self.assertEqual(p.profile, "d")

    def test_longest_match_wins(self):
        repo = make_repo(self.root / "code" / "app")
        c = cfg({str(self.root / "code"): "outer", str(repo): "inner"})
        self.assertEqual(resolve_project(str(repo), c).profile, "inner")

    def test_subdirectory_resolves_to_repo(self):
        repo = make_repo(self.root / "app"); (repo / "sub").mkdir()
        p = resolve_project(str(repo / "sub"), cfg({str(repo): "a"}))
        self.assertEqual(p.profile, "a")
        self.assertEqual(p.worktree, str(repo))

    def test_linked_worktree_gets_repo_profile_and_own_key(self):
        repo = make_repo(self.root / "app")
        wt = self.root / "wt"
        git(repo, "worktree", "add", "-q", str(wt))
        c = cfg({str(repo): "a"})
        main, linked = resolve_project(str(repo), c), resolve_project(str(wt), c)
        self.assertEqual(linked.profile, "a")
        self.assertEqual(linked.main_worktree, str(repo))
        self.assertEqual(linked.common_dir, main.common_dir)
        self.assertNotEqual(linked.worktree_key, main.worktree_key)

    def test_symlinked_cwd_resolves(self):
        repo = make_repo(self.root / "app")
        link = self.root / "link"; link.symlink_to(repo)
        p = resolve_project(str(link), cfg({str(repo): "a"}))
        self.assertEqual(p.worktree, str(repo))
        self.assertEqual(p.profile, "a")

    def test_main_worktree_common_dir_absolute(self):
        repo = make_repo(self.root / "app")
        p = resolve_project(str(repo), cfg({}))
        self.assertTrue(os.path.isabs(p.common_dir))
        self.assertEqual(p.common_dir, str(repo / ".git"))

    def test_unmatched_gets_default(self):
        repo = make_repo(self.root / "app")
        self.assertEqual(resolve_project(str(repo), cfg({}, "zzz")).profile, "zzz")

    def test_not_a_repo_raises(self):
        d = self.root / "plain"; d.mkdir()
        with self.assertRaises(ValueError) as e:
            resolve_project(str(d), cfg({}))
        self.assertIn("not a git repository", str(e.exception))

    def test_bare_repo_layout_rejected(self):
        bare = self.root / "bare.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        with self.assertRaises(ValueError) as e:
            resolve_project(str(bare), cfg({}))
        self.assertIn("bare", str(e.exception))

    def test_resolve_project_uses_the_given_run_and_spawns_nothing(self):
        from unittest import mock
        from lead.proc import Result
        calls = []
        answers = {"--is-bare-repository": "false\n",
                   "--show-toplevel": "/synthetic/wt\n/synthetic/main/.git\n",
                   "list": "worktree /synthetic/main\nHEAD 0\n\nworktree /synthetic/wt\n"}

        def run(argv, timeout, **kw):
            calls.append(list(argv))
            return Result(0, next(v for k, v in answers.items() if k in argv), "", False)

        with mock.patch("subprocess.Popen", side_effect=AssertionError("spawned a process")):
            p = resolve_project("/synthetic/wt", cfg({"/synthetic/main": "a"}), run=run)
        self.assertEqual(calls, [
            ["git", "-C", "/synthetic/wt", "rev-parse", "--is-bare-repository"],
            ["git", "-C", "/synthetic/wt", "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
            ["git", "-C", "/synthetic/wt", "worktree", "list", "--porcelain"]])
        self.assertEqual((p.worktree, p.main_worktree, p.profile), ("/synthetic/wt", "/synthetic/main", "a"))

    def test_other_git_failure_keeps_gits_reason_and_is_not_called_not_a_repository(self):
        from lead.proc import Result
        d = self.root / "plain"; d.mkdir()
        with self.assertRaises(ValueError) as e:
            resolve_project(str(d), cfg({}), run=lambda a, t, **k: Result(128, "", "fatal: detected dubious ownership", False))
        self.assertNotIsInstance(e.exception, NotARepository)
        self.assertEqual(str(e.exception), f"git failed in {d}: fatal: detected dubious ownership")

    def test_a_file_is_not_a_directory(self):
        f = self.root / "file"; f.write_text("x")
        with self.assertRaises(ValueError) as e:
            resolve_project(str(f), cfg({}))
        self.assertEqual(str(e.exception), f"not a directory: {f}")

    def test_gits_own_not_a_repository_line_is_not_repeated(self):
        d = self.root / "plain"; d.mkdir()
        with self.assertRaises(NotARepository) as e:
            resolve_project(str(d), cfg({}))
        self.assertEqual(str(e.exception), f"not a git repository: {os.path.realpath(d)}")

    def test_missing_directory_says_so(self):
        with self.assertRaises(ValueError) as e:
            resolve_project(str(self.root / "nope"), cfg({}))
        self.assertIn("no such directory", str(e.exception))

    def test_not_a_repository_lists_child_repositories_newest_first(self):
        parent = self.root / "code"; parent.mkdir()
        old, new = make_repo(parent / "old"), make_repo(parent / "new")
        (parent / "notes").mkdir()
        os.utime(old / ".git", (1, 1))
        with self.assertRaises(NotARepository) as e:
            resolve_project(str(parent), cfg({}))
        real = os.path.realpath(parent)
        self.assertEqual(e.exception.repos, [os.path.join(real, "new"), os.path.join(real, "old")])

    def test_refuse_inside_rejects_linked_worktree_sharing_bw_common_dir(self):
        install = make_repo(self.root / "install")
        linked = self.root / "linked"
        git(install, "worktree", "add", "-q", str(linked))
        project = resolve_project(str(linked), cfg({}))
        refusal = refuse_inside(project, str(install / "bin" / "bw"))
        self.assertIsNotNone(refusal)
        self.assertIn("shares git directory", refusal)

    def test_refuse_inside_rejects_sibling_worktrees_when_bw_is_linked(self):
        main = make_repo(self.root / "main")
        bw_wt = self.root / "bw-wt"
        other_wt = self.root / "other-wt"
        git(main, "worktree", "add", "-q", str(bw_wt))
        git(main, "worktree", "add", "-q", str(other_wt))
        for target in (main, other_wt):
            project = resolve_project(str(target), cfg({}))
            refusal = refuse_inside(project, str(bw_wt / "bin" / "bw"))
            self.assertIsNotNone(refusal, target)
            self.assertIn("shares git directory", refusal)

    def test_refuse_inside_allows_separate_clone(self):
        install = make_repo(self.root / "install")
        other = make_repo(self.root / "other")
        project = resolve_project(str(other), cfg({}))
        self.assertIsNone(refuse_inside(project, str(install / "bin" / "bw")))

    def test_refuse_inside_checks_commondir_in_directory_form_dot_git(self):
        target = make_repo(self.root / "target")
        fake_bw = self.root / "fake-bw"
        (fake_bw / ".git").mkdir(parents=True)
        (fake_bw / ".git" / "commondir").write_text(str(target / ".git") + "\n")
        project = resolve_project(str(target), cfg({}))
        refusal = refuse_inside(project, str(fake_bw / "bin" / "bw"))
        self.assertIsNotNone(refusal)
        self.assertIn("shares git directory", refusal)

    def test_refuse_inside_fails_closed_on_malformed_git_metadata(self):
        target = make_repo(self.root / "target")
        broken_bw = self.root / "broken-bw"
        broken_bw.mkdir()
        (broken_bw / ".git").write_text("not-a-gitdir-line\n")
        project = resolve_project(str(target), cfg({}))
        refusal = refuse_inside(project, str(broken_bw / "bin" / "bw"))
        self.assertIsNotNone(refusal)
        self.assertIn("unreadable git metadata", refusal)

    def test_refuse_inside_fails_closed_on_missing_gitdir_and_fifo_metadata(self):
        target = make_repo(self.root / "target")
        project = resolve_project(str(target), cfg({}))
        missing_bw = self.root / "missing-bw"
        missing_bw.mkdir()
        (missing_bw / ".git").write_text("gitdir: ./does-not-exist\n")
        refusal = refuse_inside(project, str(missing_bw / "bin" / "bw"))
        self.assertIsNotNone(refusal)
        self.assertIn("not an accessible directory", refusal)
        fifo_bw = self.root / "fifo-bw"
        fifo_bw.mkdir()
        os.mkfifo(str(fifo_bw / ".git"))
        refusal2 = refuse_inside(project, str(fifo_bw / "bin" / "bw"))
        self.assertIsNotNone(refusal2)
        self.assertIn("not a regular file", refusal2)
        bad_utf8_bw = self.root / "bad-utf8-bw"
        bad_utf8_bw.mkdir()
        (bad_utf8_bw / ".git").write_bytes(b"\xff\xfeinvalid\n")
        refusal3 = refuse_inside(project, str(bad_utf8_bw / "bin" / "bw"))
        self.assertIsNotNone(refusal3)
        self.assertIn("unreadable git metadata", refusal3)

    def test_inside_uses_filesystem_identity_when_string_spelling_differs(self):
        from unittest import mock
        from lead.projects import _inside
        target = make_repo(self.root / "target")
        alias = self.root / "Target"
        if alias.exists() and os.path.samefile(alias, target):
            self.assertTrue(_inside(str(alias / "bin" / "bw"), str(target)))
        else:
            other = self.root / "alias-dir"
            other.mkdir()
            with mock.patch("os.path.samefile", side_effect=lambda a, b: a == str(other) and b == str(target)):
                self.assertTrue(_inside(str(other / "bin" / "bw"), str(target)))


if __name__ == "__main__":
    unittest.main()

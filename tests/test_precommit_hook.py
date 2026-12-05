"""tests/hooks/pre-commit, its installer, and `privacy_check.py --index`, against throwaway git repos."""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "hooks"))
import install  # noqa: E402

# Built from parts so this file does not hold a home path itself.
HOME_LINE = "see /" + "Users/zed/notes\n"
FAILED = "pre-commit: the privacy check failed"
# The user's own git config must not reach these repos (a global core.hooksPath or template hook).
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(repo, *args, check=True, env=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    e.update(ISOLATED, **(env or {}))
    return subprocess.run(["git", *args], cwd=repo, env=e, check=check, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class Repo(unittest.TestCase):
    def setUp(self):
        self.repo = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, True)
        self._env = {k: os.environ.get(k) for k in ISOLATED}
        os.environ.update(ISOLATED)  # install.main runs git in this process
        self.addCleanup(self._restore)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "commit.gpgsign", "false")
        os.makedirs(os.path.join(self.repo, "tests", "hooks"))
        for rel in ("tests/privacy_check.py", "tests/hooks/pre-commit", "tests/hooks/install.py"):
            shutil.copy2(os.path.join(ROOT, rel), os.path.join(self.repo, rel))
        self.write("tests/privacy_terms.sha256", "")
        self.write("tests/privacy_allow.txt", "")
        self.write("README.md", "hello\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "init")

    def _restore(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write(self, rel, text, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def install(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = install.main(list(argv), cwd=self.repo)
        return code, out.getvalue() + err.getvalue()

    def hooks(self, name=""):
        return os.path.join(self.repo, ".git", "hooks", name)

    def commit(self, *args, repo=None):
        r = git(repo or self.repo, "commit", "-q", "-m", "c", *args, check=False)
        return r.returncode, r.stdout + r.stderr


class HookTest(Repo):
    def setUp(self):
        super().setUp()
        code, out = self.install()
        self.assertEqual(code, 0, out)

    def assertBlocked(self, result):
        code, out = result
        self.assertNotEqual(code, 0, out)
        self.assertIn(FAILED, out)
        self.assertIn("home-path", out)

    def assertPassed(self, result):
        code, out = result
        self.assertEqual(code, 0, out)

    def test_clean_commit_passes(self):
        self.write("a.txt", "plain text\n")
        git(self.repo, "add", "a.txt")
        self.assertPassed(self.commit())

    def test_staged_home_path_blocks(self):
        self.write("a.txt", HOME_LINE)
        git(self.repo, "add", "a.txt")
        self.assertBlocked(self.commit())

    def test_checks_the_index_not_the_working_tree(self):
        self.write("a.txt", HOME_LINE)
        git(self.repo, "add", "a.txt")
        self.write("a.txt", "clean now\n")
        self.assertBlocked(self.commit())
        git(self.repo, "add", "a.txt")
        self.write("a.txt", HOME_LINE)  # a private, unstaged edit does not block a clean commit
        self.assertPassed(self.commit())

    def test_commit_all_uses_the_temporary_index(self):
        self.write("README.md", "still clean\n")
        self.assertPassed(self.commit("-a"))
        self.write("README.md", HOME_LINE)
        self.assertBlocked(self.commit("-a"))

    def test_commit_paths_from_a_subdirectory(self):
        self.write("sub/a.txt", "clean\n")
        git(self.repo, "add", "sub/a.txt")
        self.assertPassed(self.commit())
        self.write("sub/a.txt", HOME_LINE)
        r = git(os.path.join(self.repo, "sub"), "commit", "-q", "-m", "c", "a.txt", check=False)
        self.assertBlocked((r.returncode, r.stdout + r.stderr))

    def test_linked_worktree_uses_the_hook(self):
        wt = self.repo + "-wt"
        self.addCleanup(shutil.rmtree, wt, True)
        git(self.repo, "worktree", "add", "-q", wt, "-b", "side")
        self.write("a.txt", "clean\n", base=wt)
        git(wt, "add", "a.txt")
        self.assertPassed(self.commit(repo=wt))
        self.write("b.txt", HOME_LINE, base=wt)
        git(wt, "add", "b.txt")
        self.assertBlocked(self.commit(repo=wt))

    def test_working_tree_encoding_does_not_hide_a_hit(self):
        # A checkout of this file is UTF-16; the blob git commits is UTF-8 with the home path.
        self.write(".gitattributes", "a.txt working-tree-encoding=UTF-16LE\n")
        git(self.repo, "add", ".gitattributes")
        with open(os.path.join(self.repo, "a.txt"), "wb") as f:
            f.write(HOME_LINE.encode("utf-16-le"))  # git stores this as UTF-8
        git(self.repo, "add", "a.txt")
        self.assertIn("Users/zed", git(self.repo, "cat-file", "blob", ":a.txt").stdout)
        self.assertBlocked(self.commit())

    def test_a_utf16_file_is_read_as_text(self):
        with open(os.path.join(self.repo, "a.txt"), "wb") as f:
            f.write(HOME_LINE.encode("utf-16"))
        git(self.repo, "add", "a.txt")
        self.assertBlocked(self.commit())

    def test_skip_worktree_entries_are_scanned(self):
        self.write("b.txt", HOME_LINE)
        git(self.repo, "add", "b.txt")
        git(self.repo, "update-index", "--skip-worktree", "b.txt")
        os.remove(os.path.join(self.repo, "b.txt"))
        self.assertBlocked(self.commit())

    def test_a_staged_checker_is_not_run(self):
        # A lead could stage a checker that passes everything. The hook runs the installed copy.
        self.write("tests/privacy_check.py", "import sys\nsys.exit(0)\n")
        self.write("a.txt", HOME_LINE)
        git(self.repo, "add", "-A")
        code, out = self.commit()
        self.assertNotEqual(code, 0, out)
        self.assertIn("differs from the installed copy", out)
        self.assertIn("home-path", out)

    def test_a_missing_installed_checker_refuses(self):
        os.remove(self.hooks("bw-privacy-check.py"))
        self.write("a.txt", "clean\n")
        git(self.repo, "add", "a.txt")
        code, out = self.commit()
        self.assertNotEqual(code, 0)
        self.assertIn("is missing", out)

    def test_a_missing_terms_file_refuses(self):
        git(self.repo, "rm", "-q", "tests/privacy_terms.sha256")
        code, out = self.commit()
        self.assertNotEqual(code, 0)
        self.assertIn("privacy_terms.sha256 is not in the index", out)

    def test_dropping_a_term_does_not_switch_it_off_in_the_same_commit(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import privacy_check
        self.write("tests/privacy_terms.sha256", privacy_check.sha256("zorblax") + "\n")
        git(self.repo, "add", "-A")
        self.assertPassed(self.commit())
        self.write("tests/privacy_terms.sha256", "")
        self.write("a.txt", "the zorblax project\n")
        git(self.repo, "add", "-A")
        code, out = self.commit()
        self.assertNotEqual(code, 0, out)
        self.assertIn("private-term", out)

    def test_a_changed_allow_list_is_named(self):
        self.write("tests/privacy_allow.txt", "a.txt  email  " + "0" * 64 + "\n")
        self.write("a.txt", "x\n")
        git(self.repo, "add", "-A")
        code, out = self.commit()
        self.assertIn("changes tests/privacy_allow.txt", out)

    def test_a_merge_commit_is_checked(self):
        git(self.repo, "checkout", "-q", "-b", "side")
        self.write("b.txt", HOME_LINE)
        git(self.repo, "add", "b.txt")
        self.assertBlocked(self.commit())
        self.assertPassed(self.commit("--no-verify"))
        git(self.repo, "checkout", "-q", "-")
        self.write("c.txt", "clean\n")
        git(self.repo, "add", "c.txt")
        self.assertPassed(self.commit())
        r = git(self.repo, "merge", "--no-ff", "-q", "-m", "m", "side", check=False)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(FAILED, r.stdout + r.stderr)


class InstallTest(Repo):
    def test_install_is_idempotent(self):
        self.assertEqual(self.install()[0], 0)
        code, out = self.install()
        self.assertEqual(code, 0)
        self.assertIn("ok ", out)
        for name in ("pre-commit", "pre-merge-commit"):
            self.assertTrue(os.access(self.hooks(name), os.X_OK), name)
        with open(self.hooks("bw-privacy-check.py"), "rb") as f, \
                open(os.path.join(ROOT, "tests", "privacy_check.py"), "rb") as t:
            self.assertEqual(f.read(), t.read())

    def test_a_hook_that_lost_its_exec_bit_is_reinstalled(self):
        self.install()
        os.chmod(self.hooks("pre-commit"), 0o644)
        code, out = self.install()
        self.assertEqual(code, 0, out)
        self.assertIn("installed", out)
        self.assertTrue(os.access(self.hooks("pre-commit"), os.X_OK))

    def test_a_different_hook_is_kept_without_force(self):
        os.makedirs(self.hooks(), exist_ok=True)
        with open(self.hooks("pre-commit"), "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("--force", out)
        self.assertFalse(os.path.exists(self.hooks("bw-privacy-check.py")))  # nothing written at all
        with open(self.hooks("pre-commit")) as f:
            self.assertEqual(f.read(), "#!/bin/sh\nexit 0\n")
        self.assertEqual(self.install("--force")[0], 0)

    def test_a_symlinked_hook_is_refused(self):
        os.makedirs(self.hooks(), exist_ok=True)
        os.symlink(os.path.join(self.repo, "README.md"), self.hooks("pre-commit"))
        code, out = self.install("--force")
        self.assertEqual(code, 1)
        self.assertIn("symlink", out)

    def test_hooks_path_installs_nothing_even_when_empty(self):
        for value in ("elsewhere", ""):
            git(self.repo, "config", "core.hooksPath", value)
            code, out = self.install()
            self.assertEqual(code, 1, value)
            self.assertIn("core.hooksPath", out)
            self.assertFalse(os.path.exists(self.hooks("pre-commit")))


if __name__ == "__main__":
    unittest.main()

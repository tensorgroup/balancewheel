"""tests/hooks/pre-commit and its installer, against throwaway git repos."""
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


def git(repo, *args, env=None, check=True):
    e = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
             GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com", **(env or {}))
    e.pop("GIT_DIR", None)
    e.pop("GIT_INDEX_FILE", None)
    return subprocess.run(["git", *args], cwd=repo, env=e, check=check, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class Repo(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, True)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "commit.gpgsign", "false")
        os.makedirs(os.path.join(self.repo, "tests", "hooks"))
        for rel in ("tests/privacy_check.py", "tests/hooks/pre-commit", "tests/hooks/install.py"):
            shutil.copy2(os.path.join(ROOT, rel), os.path.join(self.repo, rel))
        self.write("tests/privacy_terms.sha256", "")
        self.write("tests/privacy_allow.txt", "")
        self.write("README.md", "hello\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "init")

    def write(self, rel, text):
        with open(os.path.join(self.repo, rel), "w") as f:
            f.write(text)

    def install(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = install.main(list(argv), cwd=self.repo)
        return code, out.getvalue() + err.getvalue()

    def hook_path(self):
        return os.path.join(self.repo, ".git", "hooks", "pre-commit")


class HookTest(Repo):
    def setUp(self):
        super().setUp()
        code, out = self.install()
        self.assertEqual(code, 0, out)

    def test_clean_commit_passes(self):
        self.write("a.txt", "plain text\n")
        git(self.repo, "add", "a.txt")
        r = git(self.repo, "commit", "-q", "-m", "a", check=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_staged_home_path_blocks(self):
        self.write("a.txt", HOME_LINE)
        git(self.repo, "add", "a.txt")
        r = git(self.repo, "commit", "-q", "-m", "a", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("home-path", r.stdout + r.stderr)
        self.assertIn("pre-commit: the privacy check failed", r.stderr)

    def test_checks_the_index_not_the_working_tree(self):
        # Staged text is private; the working tree was cleaned after staging. The commit would hold
        # the staged text, so it must fail.
        self.write("a.txt", HOME_LINE)
        git(self.repo, "add", "a.txt")
        self.write("a.txt", "clean now\n")
        r = git(self.repo, "commit", "-q", "-m", "a", check=False)
        self.assertNotEqual(r.returncode, 0)
        # And the reverse: a private, unstaged edit does not block a clean staged commit.
        git(self.repo, "add", "a.txt")
        self.write("a.txt", HOME_LINE)
        r = git(self.repo, "commit", "-q", "-m", "a", check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_commit_all_uses_the_temporary_index(self):
        self.write("README.md", HOME_LINE)
        r = git(self.repo, "commit", "-q", "-a", "-m", "a", check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_linked_worktree_uses_the_hook(self):
        wt = os.path.join(self.repo + "-wt")
        self.addCleanup(shutil.rmtree, wt, True)
        git(self.repo, "worktree", "add", "-q", wt, "-b", "side")
        with open(os.path.join(wt, "a.txt"), "w") as f:
            f.write(HOME_LINE)
        git(wt, "add", "a.txt")
        r = git(wt, "commit", "-q", "-m", "a", check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_without_the_checker_the_hook_passes(self):
        git(self.repo, "rm", "-q", "tests/privacy_check.py")
        r = git(self.repo, "commit", "-q", "-m", "drop", check=False)
        self.assertEqual(r.returncode, 0, r.stderr)


class InstallTest(Repo):
    def test_install_is_idempotent(self):
        self.assertEqual(self.install()[0], 0)
        code, out = self.install()
        self.assertEqual(code, 0)
        self.assertIn("ok ", out)
        self.assertTrue(os.access(self.hook_path(), os.X_OK))

    def test_a_different_hook_is_kept_without_force(self):
        os.makedirs(os.path.dirname(self.hook_path()), exist_ok=True)
        with open(self.hook_path(), "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("--force", out)
        with open(self.hook_path()) as f:
            self.assertEqual(f.read(), "#!/bin/sh\nexit 0\n")
        self.assertEqual(self.install("--force")[0], 0)
        with open(self.hook_path(), "rb") as f, open(os.path.join(ROOT, "tests/hooks/pre-commit"), "rb") as t:
            self.assertEqual(f.read(), t.read())

    def test_a_symlinked_hook_is_refused(self):
        os.makedirs(os.path.dirname(self.hook_path()), exist_ok=True)
        os.symlink(os.path.join(self.repo, "README.md"), self.hook_path())
        code, out = self.install("--force")
        self.assertEqual(code, 1)
        self.assertIn("symlink", out)

    def test_hooks_path_installs_nothing(self):
        git(self.repo, "config", "core.hooksPath", "elsewhere")
        code, out = self.install()
        self.assertEqual(code, 1)
        self.assertIn("core.hooksPath", out)
        self.assertFalse(os.path.exists(self.hook_path()))


if __name__ == "__main__":
    unittest.main()

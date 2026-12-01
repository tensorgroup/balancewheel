"""The private Codex home of a bypass lead: bw's config at each start, the user's AGENTS.md, the login check."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import codepaths, codexhome  # noqa: E402


class CodexHome(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.user = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.user, ignore_errors=True)

    def test_home_and_login_hint(self):
        self.assertEqual(codexhome.home(self.state), os.path.join(self.state, "homes", "codex-lead"))
        self.assertIn("codex login", codexhome.login_hint(self.state))
        self.assertIn("CODEX_HOME=", codexhome.login_hint(self.state))

    def test_config_turns_every_outside_feature_off_and_trusts_the_worktree(self):
        codexhome.seed(self.state, self.user, "/w/t")
        text = Path(codexhome.home(self.state), "config.toml").read_text()
        for f in codepaths.CODEX_OUTSIDE_FEATURES:
            self.assertIn(f"{f} = false", text)
        for word in ("mcp_servers", "notify", "hooks"):
            self.assertNotIn(word, text)
        self.assertIn('[projects."/w/t"]', text)
        self.assertEqual(oct(os.stat(codexhome.home(self.state)).st_mode & 0o777), "0o700")

    def test_agents_md_copied_when_a_regular_file(self):
        Path(self.user, "AGENTS.md").write_text("be kind")
        codexhome.seed(self.state, self.user, "/w")
        self.assertEqual(Path(codexhome.home(self.state), "AGENTS.md").read_text(), "be kind")

    def test_a_linked_agents_md_is_not_copied(self):
        Path(self.user, "real.md").write_text("x")
        os.symlink(Path(self.user, "real.md"), Path(self.user, "AGENTS.md"))
        codexhome.seed(self.state, self.user, "/w")
        self.assertFalse(Path(codexhome.home(self.state), "AGENTS.md").exists())

    def test_a_planted_config_is_replaced_not_followed(self):
        codexhome.seed(self.state, self.user, "/w")
        cfg = Path(codexhome.home(self.state), "config.toml")
        target = Path(self.user, "victim.toml"); target.write_text("keep")
        cfg.unlink(); os.symlink(target, cfg)
        codexhome.seed(self.state, self.user, "/w")  # the link is removed, never written through
        self.assertEqual(target.read_text(), "keep")
        self.assertFalse(cfg.is_symlink())
        self.assertIn("[features]", cfg.read_text())

    def test_planted_code_and_a_stale_agents_md_are_removed(self):
        Path(self.user, "AGENTS.md").write_text("old")
        codexhome.seed(self.state, self.user, "/w")
        h = Path(codexhome.home(self.state))
        (h / "hooks.json").write_text("{}"); (h / "skills").mkdir(); (h / "skills" / "x.md").write_text("x")
        (h / "sessions").mkdir(); (h / "auth.json").write_text("{}")
        Path(self.user, "AGENTS.md").unlink()
        codexhome.seed(self.state, self.user, "/w")
        self.assertFalse((h / "hooks.json").exists())
        self.assertFalse((h / "skills").exists())
        self.assertFalse((h / "AGENTS.md").exists())
        self.assertTrue((h / "sessions").is_dir())  # state stays
        self.assertTrue((h / "auth.json").exists())

    def test_has_login(self):
        self.assertFalse(codexhome.has_login(self.state))
        codexhome.seed(self.state, self.user, "/w")
        Path(codexhome.home(self.state), "auth.json").write_text("{}")
        self.assertTrue(codexhome.has_login(self.state))

    def test_worktree_with_a_quote_is_escaped(self):
        codexhome.seed(self.state, self.user, '/w/a"b')
        self.assertIn('[projects."/w/a\\"b"]', Path(codexhome.home(self.state), "config.toml").read_text())


if __name__ == "__main__":
    unittest.main()

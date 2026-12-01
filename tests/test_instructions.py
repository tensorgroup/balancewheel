"""`bw setup instructions`: the user's source file, copied as a marked block into each lead runtime's file."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead import instructions as ins  # noqa: E402

NOW = 1_800_000_000


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(os.path.realpath(self.tmp.name))
        self.env = {"HOME": str(self.home)}
        self.state = str(self.home / "state")
        (self.home / ".claude").mkdir()
        self.src = self.home / ".claude" / "CLAUDE.md"
        self.src.write_text("# Rules\n- Work in a worktree.\n")
        self.config = {"leads": {"claude": {"runtime": "claude-code"}, "astra": {"runtime": "codex"},
                                 "kimi": {"runtime": "kimi"}}}
        self.said = []

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, **kw):
        kw.setdefault("env", self.env)
        return ins.sync(self.config, self.state, now=NOW, say=self.said.append, **kw)


class Plan(Base):
    def test_default_targets_are_the_lead_runtimes_minus_the_source(self):
        src, targets = ins.plan(self.config, self.env)
        self.assertEqual(src, str(self.src))
        self.assertEqual(targets, [("codex", str(self.home / ".codex/AGENTS.md")),
                                   ("kimi", str(self.home / ".kimi-code/AGENTS.md"))])

    def test_a_runtime_home_env_moves_its_target(self):
        _, targets = ins.plan(self.config, {**self.env, "CODEX_HOME": str(self.home / "cx")})
        self.assertIn(("codex", str(self.home / "cx/AGENTS.md")), targets)

    def test_configured_targets_and_false(self):
        self.config["instructions"] = {"targets": {"codex": False, "agy": None, "pi": "~/my/pi.md"}}
        _, targets = ins.plan(self.config, self.env)
        self.assertEqual(targets, [("agy", str(self.home / ".gemini/GEMINI.md")), ("pi", str(self.home / "my/pi.md"))])


class Sync(Base):
    def codex(self):
        return self.home / ".codex" / "AGENTS.md"

    def test_adds_the_block_first_and_keeps_the_users_text(self):
        self.codex().parent.mkdir()
        self.codex().write_text("Codex-only notes.\n")
        self.assertEqual(self.sync(), 0)
        text = self.codex().read_text()
        self.assertTrue(text.startswith("<!-- bw:instructions begin sha256="))
        self.assertIn("- Work in a worktree.\n<!-- bw:instructions end -->\n\nCodex-only notes.\n", text)
        backups = list((Path(self.state) / "backups" / "instructions").iterdir())
        self.assertEqual([b.read_text() for b in backups], ["Codex-only notes.\n"])
        self.assertTrue((self.home / ".kimi-code" / "AGENTS.md").exists())  # a missing file is made

    def test_check_reports_drift_and_writes_nothing(self):
        self.assertEqual(self.sync(check=True), 1)
        self.assertFalse(self.codex().exists())

    def test_refresh_after_the_source_changes_and_is_quiet_without_setup(self):
        self.assertEqual(ins.refresh(self.config, self.state, env=self.env, now=NOW), [])  # nothing set up
        self.assertFalse(self.codex().exists())
        self.sync()
        self.codex().write_text(self.codex().read_text() + "mine\n")
        self.src.write_text("# Rules\n- Changed.\n")
        lines = ins.refresh(self.config, self.state, env=self.env, now=NOW)
        self.assertIn("- Changed.", self.codex().read_text())
        self.assertTrue(self.codex().read_text().endswith("mine\n"))
        self.assertTrue(all(s == "ok" for s, _ in lines), lines)
        self.assertTrue(any("refreshed in" in t for _, t in lines), lines)

    def test_current_is_left_alone(self):
        self.sync()
        before = self.codex().stat().st_mtime_ns
        self.said.clear()
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.codex().stat().st_mtime_ns, before)
        self.assertTrue(any("is current" in s for s in self.said))

    def test_a_hand_edit_is_refused_until_force_and_then_backed_up(self):
        self.sync()
        self.codex().write_text(self.codex().read_text().replace("Work in a worktree", "Work anywhere"))
        self.assertEqual(self.sync(), 1)
        self.assertIn("Work anywhere", self.codex().read_text())
        self.assertTrue(any("edited by hand" in s for s in self.said))
        self.assertEqual(self.sync(force=True), 0)
        self.assertNotIn("Work anywhere", self.codex().read_text())
        backups = [b.read_text() for b in (Path(self.state) / "backups" / "instructions").iterdir()]
        self.assertTrue(any("Work anywhere" in b for b in backups))

    def test_broken_markers_are_never_written_even_with_force(self):
        self.codex().parent.mkdir()
        self.codex().write_text("<!-- bw:instructions begin sha256=" + "0" * 64 + " -->\nno end\n")
        self.assertEqual(self.sync(force=True), 1)
        self.assertIn("no end", self.codex().read_text())
        self.assertTrue(any("marker" in s for s in self.said))

    def test_an_override_file_is_named(self):
        self.codex().parent.mkdir()
        (self.codex().parent / "AGENTS.override.md").write_text("x")
        self.sync()
        self.assertTrue(any("AGENTS.override.md" in s for s in self.said))

    def test_a_symlinked_target_is_written_through_and_keeps_its_mode(self):
        real = self.home / "dotfiles" / "AGENTS.md"
        real.parent.mkdir()
        real.write_text("x\n")
        os.chmod(real, 0o600)
        self.codex().parent.mkdir()
        self.codex().symlink_to(real)
        self.sync()
        self.assertTrue(self.codex().is_symlink())
        self.assertIn("bw:instructions", real.read_text())
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)

    def test_a_target_that_is_the_source_is_skipped(self):
        self.config["instructions"] = {"source": "~/.codex/AGENTS.md"}
        self.codex().parent.mkdir()
        self.codex().write_text("codex is primary\n")
        self.sync()
        self.assertEqual(self.codex().read_text(), "codex is primary\n")
        self.assertIn("codex is primary", (self.home / ".claude" / "CLAUDE.md").read_text())  # claude is a target

    def test_a_missing_source(self):
        self.src.unlink()
        self.assertEqual(self.sync(), 1)
        self.assertTrue(any("does not exist" in s for s in self.said))


if __name__ == "__main__":
    unittest.main()

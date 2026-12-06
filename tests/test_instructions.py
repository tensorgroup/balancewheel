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

    def test_configured_targets_merge_over_the_defaults(self):
        self.config["instructions"] = {"targets": {"codex": False, "pi": "~/my/pi.md"}}
        _, targets = ins.plan(self.config, self.env)
        self.assertEqual(targets, [("kimi", str(self.home / ".kimi-code/AGENTS.md")), ("pi", str(self.home / "my/pi.md"))])

    def test_kimi_ignores_its_env_home(self):  # bw's Kimi lead always runs with ~/.kimi-code
        _, targets = ins.plan(self.config, {**self.env, "KIMI_CODE_HOME": "/elsewhere"})
        self.assertIn(("kimi", str(self.home / ".kimi-code/AGENTS.md")), targets)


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

    def test_markers_out_of_shape_are_malformed(self):
        good = ins.block("x\n", "s")
        begin, end = good.splitlines()[0], "<!-- bw:instructions end -->"
        for text in (end + "\n" + begin + "\n",                       # end before begin
                     begin.replace("sha256=", "sha256=zz") + "\nx\n" + end + "\n",  # a bad begin line
                     good + good):                                     # two blocks
            self.assertEqual(ins.status(text, good), "malformed", text)

    def test_an_end_line_at_eof_without_a_newline_is_one_block(self):
        self.sync()
        self.codex().write_text(self.codex().read_text().rstrip("\n"))
        self.src.write_text("# Rules\n- Changed.\n")
        self.assertEqual(self.sync(), 0)
        text = self.codex().read_text()
        self.assertEqual(text.count("bw:instructions begin"), 1)
        self.assertIn("- Changed.", text)

    def test_crlf_outside_the_block_is_kept(self):
        self.codex().parent.mkdir()
        self.codex().write_bytes(b"mine\r\nmore\r\n")
        self.sync()
        self.assertTrue(self.codex().read_bytes().endswith(b"\nmine\r\nmore\r\n"))
        backup = next((Path(self.state) / "backups" / "instructions").iterdir())
        self.assertEqual(backup.read_bytes(), b"mine\r\nmore\r\n")

    def test_a_source_with_a_block_is_refused(self):
        self.sync()
        self.config["instructions"] = {"source": "~/.codex/AGENTS.md"}
        before = self.src.read_text()
        self.assertEqual(self.sync(), 1)
        self.assertEqual(self.src.read_text(), before)  # ~/.claude/CLAUDE.md, now a target, is untouched
        self.assertTrue(any("holds a bw:instructions marker" in s for s in self.said))

    def test_refresh_says_nothing_before_setup_even_with_an_override_and_a_big_source(self):
        self.codex().parent.mkdir()
        (self.codex().parent / "AGENTS.override.md").write_text("x")
        self.src.write_text("x" * (40 * 1024))
        self.assertEqual(ins.refresh(self.config, self.state, env=self.env, now=NOW), [])

    def test_a_long_source_is_named_at_setup_and_not_at_start(self):
        self.src.write_text("- a rule\n" * 201)
        self.assertEqual(self.sync(), 0)
        self.assertEqual(sum("201 lines" in s for s in self.said), 1, self.said)  # once, not per target
        self.said.clear()
        self.src.write_text("- a rule\n" * 202)
        self.assertEqual(self.sync(add=False), 0)  # bw start refreshes quietly
        self.assertFalse(any("lines;" in s for s in self.said), self.said)
        self.said.clear()
        self.src.write_text("- a rule\n" * 200)
        self.sync()
        self.assertFalse(any("lines;" in s for s in self.said), self.said)
        self.said.clear()
        self.src.write_text("- a rule\n" * 200 + "- no final newline")  # 201 lines
        self.sync()
        self.assertTrue(any("201 lines" in s for s in self.said), self.said)

    def test_a_big_long_source_gets_both_warnings(self):
        self.src.write_text(("x" * 200 + "\n") * 201)
        self.sync()
        self.assertTrue(any("32 KiB" in s for s in self.said), self.said)
        self.assertTrue(any("201 lines" in s for s in self.said), self.said)

    def test_a_target_that_cannot_be_read_is_one_line(self):
        self.codex().mkdir(parents=True)  # a directory where the file should be
        self.assertEqual(self.sync(), 1)
        self.assertTrue(any("could not read" in s for s in self.said))
        self.assertTrue((self.home / ".kimi-code" / "AGENTS.md").exists())  # the others still run

    def test_backups_are_private_and_never_overwritten(self):
        self.codex().parent.mkdir()
        self.codex().write_text("one\n")
        os.chmod(self.codex(), 0o644)
        self.sync()
        self.codex().write_text(self.codex().read_text().replace("Work in a worktree", "edited"))
        self.sync(force=True)  # the same second (NOW)
        backups = sorted((Path(self.state) / "backups" / "instructions").iterdir())
        self.assertEqual(len(backups), 2)
        self.assertTrue(all(b.stat().st_mode & 0o777 == 0o600 for b in backups))
        self.assertEqual(backups[0].parent.stat().st_mode & 0o777, 0o700)

    def test_a_change_during_the_write_is_kept(self):
        self.sync()
        self.src.write_text("# Rules\n- Changed.\n")
        real_read = ins._read
        calls = []

        def read(path):
            calls.append(path)
            text = real_read(path)
            if path.endswith("AGENTS.md") and ".codex" in path and len(calls) > 2:
                return (text or "") + "typed meanwhile\n"  # what the user saved between bw's read and write
            return text
        ins._read = read
        try:
            self.sync()
        finally:
            ins._read = real_read
        self.assertNotIn("- Changed.", self.codex().read_text())
        self.assertTrue(any("changed while bw was writing" in s for s in self.said))
        self.assertEqual([p for p in os.listdir(self.codex().parent) if p.endswith(".tmp")], [])

    def test_a_missing_source(self):
        self.src.unlink()
        self.assertEqual(self.sync(), 1)
        self.assertTrue(any("does not exist" in s for s in self.said))


if __name__ == "__main__":
    unittest.main()

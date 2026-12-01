"""`bw start <lead>`: lead names from the config, the words of `bw start`, and `bw lead --once`."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from lead import runner  # noqa: E402
from test_bw_default import Case  # noqa: E402

LEADS = {"claude": {"runtime": "claude-code"}, "astra": {"runtime": "codex"},
         "agy-neon": {"runtime": "agy"}, "agy-claude": {"runtime": "agy"}, "pi-flash": {"runtime": "pi"}}


class ResolveLead(unittest.TestCase):
    def test_exact_name_first(self):
        self.assertEqual(runner.resolve_lead(LEADS, "claude"), "claude")  # not ambiguous with agy-claude

    def test_a_name_part(self):
        self.assertEqual(runner.resolve_lead(LEADS, "neon"), "agy-neon")
        self.assertEqual(runner.resolve_lead(LEADS, "flash"), "pi-flash")

    def test_a_runtime(self):
        self.assertEqual(runner.resolve_lead(LEADS, "codex"), "astra")

    def test_a_name_part_and_a_runtime_together_are_ambiguous(self):
        leads = {"agy-neon": {"runtime": "agy"}, "gem": {"runtime": "agy"}}
        with self.assertRaisesRegex(runner.LeadNameError, r"several leads \(agy-neon, gem\)"):
            runner.resolve_lead(leads, "agy")

    def test_ambiguous_names_the_matches(self):
        with self.assertRaisesRegex(runner.LeadNameError, r"several leads \(agy-claude, agy-neon\)"):
            runner.resolve_lead(LEADS, "agy")

    def test_unknown_lists_the_leads(self):
        with self.assertRaisesRegex(runner.LeadNameError, "no lead named 'kimi'; leads: agy-claude, agy-neon, astra"):
            runner.resolve_lead(LEADS, "kimi")


class StartWords(Case):
    def target(self, words, use=None, dirs=(), files=()):
        return self.bw.start_target(LEADS, words, use, isdir=lambda w: w in dirs,
                                    exists=lambda w: w in dirs or w in files)

    def test_no_words(self):
        self.assertEqual(self.target([]), (None, None))

    def test_a_lead(self):
        self.assertEqual(self.target(["neon"]), ("agy-neon", None))

    def test_a_path(self):
        self.assertEqual(self.target(["../app"]), (None, "../app"))
        self.assertEqual(self.target(["."]), (None, "."))
        self.assertEqual(self.target(["myrepo"], dirs=("myrepo",)), (None, "myrepo"))

    def test_a_lead_and_a_path(self):
        self.assertEqual(self.target(["astra", "x"]), ("astra", "x"))

    def test_use_with_a_path(self):
        self.assertEqual(self.target(["x"], use="codex"), ("astra", "x"))

    def test_a_lead_that_is_also_a_folder_is_refused(self):
        with self.assertRaisesRegex(runner.LeadNameError, r"write \./astra"):
            self.target(["astra"], dirs=("astra",))

    def test_an_ambiguous_name_is_never_a_folder(self):
        with self.assertRaisesRegex(runner.LeadNameError, "several leads"):
            self.target(["agy"], dirs=("agy",))

    def test_an_unknown_word_names_the_leads(self):
        with self.assertRaisesRegex(runner.LeadNameError, "no lead named 'nope'"):
            self.target(["nope"])

    def test_too_many_words(self):
        with self.assertRaises(runner.LeadNameError):
            self.target(["astra", "a", "b"])

    def test_bw_start_passes_the_lead_and_fails_fast(self):
        with mock.patch.object(self.bw.start, "start", return_value=0) as st:
            code, _, _ = self.main(["start", "la", "--dry-run"], self.repo)
        self.assertEqual(code, 0)
        self.assertEqual(st.call_args.kwargs["use"], "la")
        self.assertIsNone(st.call_args.args[2])
        with mock.patch.object(self.bw.start, "start", return_value=0) as st:
            code, _, err = self.main(["start", "zz"], self.repo)
        self.assertEqual(code, 2)
        st.assert_not_called()
        self.assertIn("bw start: no lead named 'zz'; leads: la", err)


class StartArgs(Case):
    def test_a_path_after_a_flag(self):
        with mock.patch.object(self.bw.start, "start", return_value=0) as st:
            code, _, _ = self.main(["start", "la", "--dry-run", str(self.repo)], self.repo)
        self.assertEqual(code, 0)
        self.assertEqual((st.call_args.kwargs["use"], st.call_args.args[2]), ("la", str(self.repo)))

    def test_an_empty_use_is_refused(self):
        with mock.patch.object(self.bw.start, "start", return_value=0) as st:
            code, _, err = self.main(["start", "--use="], self.repo)
        self.assertEqual(code, 2)
        st.assert_not_called()
        self.assertIn("no lead named ''", err)

    def test_other_commands_still_refuse_extra_words(self):
        with self.assertRaises(SystemExit):
            self.main(["status", "extra"], self.repo)


class LeadOnce(Case):
    def test_once_resolves_and_passes_through(self):
        with mock.patch.object(self.bw.runner, "run", return_value=0) as run:
            code, _, _ = self.main(["lead", "--use", "codex", "--once"], self.repo)
        self.assertEqual(code, 0)
        self.assertEqual((run.call_args.kwargs["use"], run.call_args.kwargs["once"]), ("la", True))

    def test_once_needs_use(self):
        code, _, err = self.main(["lead", "--once"], self.repo)
        self.assertEqual(code, 2)
        self.assertIn("--once needs --use", err)


if __name__ == "__main__":
    unittest.main()

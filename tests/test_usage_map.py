"""Tests for docs/usage-map/generate.py. All data here is synthetic."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_generator():
    spec = importlib.util.spec_from_file_location("usage_map_gen", ROOT / "docs" / "usage-map" / "generate.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    return gen


class HomePaths(unittest.TestCase):
    def test_a_wrapped_comment_is_joined_into_one_description(self):
        gen = load_generator()
        text = ("# header line one\n# header line two\n\n# first part of a note\n# and its second line\n~/.a\n~/.b\n"
                "#\n# a new note\n~/.c\n")
        got = {i["title"]: i["desc"] for i in gen.home_paths(text)}
        self.assertEqual(got, {"~/.a": "first part of a note and its second line",
                               "~/.b": "first part of a note and its second line", "~/.c": "a new note"})

    def test_the_real_list_keeps_each_whole_comment(self):
        got = {i["title"]: i["desc"] for i in load_generator().home_paths()}
        state = got["~/.local/state/balancewheel/leads.json"]
        self.assertTrue(state.startswith("bw (leads and rotation), default state_dir."), state)
        self.assertIn("paths.local.txt", state)


if __name__ == "__main__":
    unittest.main()

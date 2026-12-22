import sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lead import turns  # noqa: E402

NOW = 1_800_000_000.0


class Turns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = tmp.name

    def test_record_and_read(self):
        self.assertEqual(turns.read(self.state, ["a", "b"]), {})
        self.assertTrue(turns.record(self.state, "a", NOW))
        self.assertTrue(turns.record(self.state, "../b", NOW + 1))  # a lead name is free text
        self.assertEqual(turns.read(self.state, ["a", "../b", "c"], NOW + 1), {"a": NOW, "../b": NOW + 1})
        self.assertEqual([p.name for p in Path(self.state).iterdir()], ["turns"])

    def test_a_damaged_turn_counts_as_never_started(self):
        turns.record(self.state, "a", NOW)
        (path,) = Path(self.state, "turns").iterdir()
        for bad in ("", "[]", '{"lead": "a", "at": "x"}', '{"lead": "b", "at": 1}', '{"lead": "a", "at": true}',
                    '{"lead": "a", "at": NaN}', '{"lead": "a", "at": 1' + "0" * 400 + "}", "[" * 100000):
            path.write_text(bad)
            self.assertEqual(turns.read(self.state, ["a"], NOW), {}, bad[:60])

    def test_a_turn_from_the_future_does_not_count(self):
        turns.record(self.state, "a", NOW + 60)
        self.assertEqual(turns.read(self.state, ["a"], NOW), {})

    def test_a_state_dir_that_cannot_be_written_is_false_not_an_error(self):
        Path(self.state, "turns").write_text("a file")
        self.assertFalse(turns.record(self.state, "a", NOW))
        self.assertFalse(turns.reserve(self.state, "w", "a", NOW))
        self.assertIsNone(turns.take(self.state, "w", NOW))
        self.assertEqual(turns.read(self.state, ["a"]), {})

    def test_a_reservation_is_per_worktree_used_once_and_short(self):
        turns.reserve(self.state, "w1", "a", NOW)
        self.assertIsNone(turns.take(self.state, "w2", NOW))
        self.assertEqual(turns.take(self.state, "w1", NOW + 5), "a")
        self.assertIsNone(turns.take(self.state, "w1", NOW + 5))
        for late in (turns.RESERVED_FOR_S + 1, -1):
            turns.reserve(self.state, "w1", "a", NOW)
            self.assertIsNone(turns.take(self.state, "w1", NOW + late))


if __name__ == "__main__":
    unittest.main()

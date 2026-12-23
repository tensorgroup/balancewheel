"""tests/run_parallel.py: no test gets lost, and a part that ran too few tests is a failure."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests import run_parallel  # noqa: E402


def suite_of(module, name, tests):
    cls = type(name, (unittest.TestCase,), {t: lambda self: None for t in tests})
    cls.__module__, cls.__qualname__ = module, name
    return unittest.TestSuite(cls(t) for t in tests)


class RunParallel(unittest.TestCase):
    def test_every_test_is_in_one_part(self):
        suite = unittest.TestSuite([suite_of("test_a", "A", ["test_1", "test_2"]), suite_of("test_a", "B", ["test_1"]),
                                    suite_of("test_big", "A", ["test_1"]), suite_of("test_big", "B", ["test_1", "test_2"])])
        self.assertEqual(dict(run_parallel.count_parts(suite, split=("test_big",))),
                         {"tests.test_a": 3, "tests.test_big.A": 1, "tests.test_big.B": 2})

    def test_a_file_that_does_not_import_stops_the_run(self):
        suite = unittest.TestLoader().loadTestsFromName("tests.no_such_file")
        with self.assertRaises(SystemExit):
            run_parallel.count_parts(suite)

    def test_slow_files_start_first(self):
        parts = {"tests.test_a": 9, "tests.test_b": 1, "tests.test_runner.X": 1}
        self.assertEqual(run_parallel.order(parts), ["tests.test_runner.X", "tests.test_a", "tests.test_b"])

    def test_problem(self):
        self.assertEqual(run_parallel.problem(3, 0, "...\nRan 3 tests in 0.1s\n\nOK\n"), "")
        self.assertEqual(run_parallel.problem(1, 0, "Ran 1 test in 0.1s\n\nOK (skipped=1)\n"), "")
        self.assertIn("expected 3", run_parallel.problem(3, 0, "Ran 2 tests in 0.1s\n\nOK\n"))
        self.assertIn("ran no tests", run_parallel.problem(3, 0, ""))
        self.assertIn("exit code 1", run_parallel.problem(3, 1, "Ran 3 tests in 0.1s\n\nFAILED (failures=1)\n"))

    def test_split_and_first_name_real_files(self):
        for module in run_parallel.FIRST:
            self.assertTrue((run_parallel.ROOT / "tests" / f"{module}.py").is_file(), module)


if __name__ == "__main__":
    unittest.main()

"""Tests for the randomized-test harness in tests/fuzzing.py. All data is generated."""
import io
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fuzzing  # noqa: E402


def run_case(cls):
    """Run every test of a FuzzCase subclass built inside a test, so discovery never sees it."""
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    return [msg for _, msg in result.failures + result.errors]


class HarnessTests(unittest.TestCase):
    def test_a_generator_that_raises_fails_with_the_seed(self):
        def gen(rng):
            raise RuntimeError("generator broke")

        class Case(fuzzing.FuzzCase):
            def test_it(self):
                self.each(gen, lambda value: None)

        msgs = run_case(Case)
        self.assertEqual(len(msgs), 1, msgs)
        self.assertIn(f"seed={fuzzing.seed()}", msgs[0])
        self.assertIn("generator broke", msgs[0])

    def test_an_infrastructure_error_outside_each_fails_with_the_seed(self):
        class Case(fuzzing.FuzzCase):
            def test_timeout(self):
                raise subprocess.TimeoutExpired(["x"], 1)

            def test_plain_assert(self):
                self.assertEqual(1, 2)

        msgs = run_case(Case)
        self.assertEqual(len(msgs), 2, msgs)
        for m in msgs:
            self.assertIn(f"seed={fuzzing.seed()}", m)
        self.assertTrue(any("TimeoutExpired" in m for m in msgs), msgs)

    def test_each_takes_a_run_count(self):
        seen = []

        class Case(fuzzing.FuzzCase):
            def test_it(self):
                self.each(lambda rng: rng.random(), seen.append, runs=3)

        self.assertEqual(run_case(Case), [])
        self.assertEqual(len(seen), 3)

    def test_a_skip_is_still_a_skip(self):
        class Case(fuzzing.FuzzCase):
            def test_it(self):
                self.skipTest("not here")

        result = unittest.TextTestRunner(stream=io.StringIO()).run(unittest.defaultTestLoader.loadTestsFromTestCase(Case))
        self.assertEqual((len(result.skipped), len(result.failures), len(result.errors)), (1, 0, 0))


if __name__ == "__main__":
    unittest.main()

"""tests/run_parallel.py: no test gets lost, and a part that ran too few tests is a failure."""
import contextlib
import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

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

        self.assertIn("no OK line", run_parallel.problem(3, 0, "Ran 3 tests in 0.1s\n\nFAILED (failures=1)\n"))
        self.assertIn("stopped after", run_parallel.problem(3, None, ""))

    def main_with(self, *results):
        """main()'s exit code and output, when the parts of a two-test suite end with `results`."""
        suite = unittest.TestSuite([suite_of("test_a", "A", ["test_1"]), suite_of("test_b", "B", ["test_1"])])
        out = io.StringIO()
        cwd, path = os.getcwd(), list(sys.path)
        try:
            with mock.patch.object(unittest.TestLoader, "discover", return_value=suite), \
                    mock.patch.object(run_parallel, "run_part", side_effect=results), contextlib.redirect_stdout(out):
                return run_parallel.main(["-j", "1"]), out.getvalue()
        finally:
            os.chdir(cwd)
            sys.path[:] = path

    def test_the_exit_code_of_main(self):
        good = (0, "Ran 1 test in 0.1s\n\nOK\n", 0.1)
        self.assertEqual(self.main_with(good, good)[0], 0)
        for bad in ((1, "Ran 1 test in 0.1s\n\nFAILED (failures=1)\n", 0.1), (0, "Ran 0 tests in 0.1s\n\nOK\n", 0.1),
                    (None, "test_1 ... ", 9.0)):
            code, out = self.main_with(good, bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("FAILED: tests.test_b", out)
            self.assertIn(bad[1], out)

    def test_the_files_that_check_time_limits_run_last_and_alone(self):
        names = ["test_proc", "test_a", "test_b", "test_inbox"]
        suite = unittest.TestSuite(suite_of(n, "T", ["test_1"]) for n in names)
        lock, now, seen = threading.Lock(), set(), []

        def part(name, live, stopping=None):
            with lock:
                now.add(name)
                seen.append((name, len(now)))
            time.sleep(0.05)
            with lock:
                now.discard(name)
            return 0, "Ran 1 test in 0.1s\n\nOK\n", 0.05
        cwd, path = os.getcwd(), list(sys.path)
        try:
            with mock.patch.object(unittest.TestLoader, "discover", return_value=suite), \
                    mock.patch.object(run_parallel, "run_part", part), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_parallel.main(["-j", "4"]), 0)
        finally:
            os.chdir(cwd)
            sys.path[:] = path
        self.assertEqual({n for n, _ in seen[:2]}, {"tests.test_a", "tests.test_b"})
        self.assertEqual(sorted(seen[2:]), [("tests.test_inbox", 1), ("tests.test_proc", 1)])

    def test_ctrl_c_stops_the_running_parts_and_starts_no_more(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "slow_part.py").write_text(
                "import os, time, unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                f"        open(os.path.join({d!r}, str(os.getpid())), 'w').close()\n        time.sleep(60)\n")
            script = ("import collections, signal, sys\nfrom unittest import mock\nfrom tests import run_parallel as r\n"
                      "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
                      "with mock.patch.object(r, 'count_parts', return_value={'slow_part': 1}), "
                      "mock.patch.object(r, 'order', return_value=['slow_part.T'] * 5):\n    sys.exit(r.main(['-j', '2']))\n")
            p = subprocess.Popen([sys.executable, "-c", script], cwd=run_parallel.ROOT, stderr=subprocess.PIPE, text=True,
                                 env=dict(os.environ, PYTHONPATH=d))
            pids = lambda: [int(n) for n in os.listdir(d) if n.isdigit()]  # noqa: E731
            end = time.monotonic() + 60
            while len(pids()) < 2 and time.monotonic() < end:
                time.sleep(0.05)
            p.send_signal(signal.SIGINT)
            _, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 130, err)
            self.assertEqual(len(pids()), 2)
            for pid in pids():
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)

    def test_no_tests_at_all_is_no_pass(self):
        with mock.patch.object(unittest.TestLoader, "discover", return_value=unittest.TestSuite()):
            with self.assertRaises(SystemExit) as e:
                run_parallel.main([])
        self.assertIn("no tests", str(e.exception))

    def test_a_stuck_part_is_stopped_with_its_children_and_keeps_its_output(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "stuck_part.py").write_text(
                "import subprocess, sys, time, unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "        print('child', p.pid, flush=True)\n        time.sleep(60)\n")
            with mock.patch.dict(os.environ, {"PYTHONPATH": d}):
                code, output, took = run_parallel.run_part("stuck_part", set(), limit=15)
        self.assertIsNone(code)
        self.assertLess(took, 30)
        child = int(re.search(r"child (\d+)", output).group(1))
        for _ in range(100):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail("the child of the stuck part still runs")

    def test_skip_reasons_are_found(self):
        out = ("test_a (t.A.test_a) ... skipped 'needs nono'\ntest_b (t.A.test_b)\nWhat it does. ... skipped \"it's off\"\n"
               "test_c (t.A.test_c) ... ok\n")
        self.assertEqual(run_parallel.skipped(out + "OK (skipped=2)\n"), ["needs nono", "it's off"])
        more = run_parallel.skipped(out + "FAILED (failures=1, skipped=3)\n")  # one has no line of its own
        self.assertEqual((len(more), more[:2]), (3, ["needs nono", "it's off"]))
        self.assertEqual(run_parallel.skipped("Ran 3 tests in 0.1s\n\nOK\n"), [])

    def test_a_part_that_starts_during_ctrl_c_is_stopped(self):
        stopping = threading.Event()
        stopping.set()
        code, _, _ = run_parallel.run_part("tests.test_run_parallel", set(), limit=60, stopping=stopping)
        self.assertEqual(code, -signal.SIGKILL)

    def test_split_and_first_name_real_files(self):
        for module in run_parallel.FIRST + run_parallel.ALONE:
            self.assertTrue((run_parallel.ROOT / "tests" / f"{module}.py").is_file(), module)


if __name__ == "__main__":
    unittest.main()

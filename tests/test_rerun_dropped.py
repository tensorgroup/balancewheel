"""`.github/scripts/rerun_dropped.py`: CI runs a job again only when GitHub dropped it."""
import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest import mock

PATH = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "rerun_dropped.py"
spec = importlib.util.spec_from_file_location("rerun_dropped", PATH)
rerun = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rerun)

NO_MACHINE = "The job was not acquired by Runner of type hosted even after multiple attempts"
TIMEOUT = "The job has exceeded the maximum execution time of 20m0s"
LOST = "The hosted runner lost communication with the server. Anything in your workflow ..."


class RerunDropped(unittest.TestCase):
    def run_main(self, jobs, attempt=1, log=(1, b"", "gh: HTTP 404"), flags=(), now=None):
        """jobs: {name: (conclusion, [annotations], and True when a step failed)}. -> (exit code, output, whether it asked for a re-run)"""
        posts = []

        def gh(*args):
            path = next(a for a in args if a.startswith("repos/"))
            if "-X" in args:
                posts.append(path)
                return 0, b"", ""
            if path.endswith("/logs"):
                return log
            if "/annotations" in path:
                messages = list(jobs.values())[int(path.split("/")[-2])][1]
                return 0, "\n".join(map(json.dumps, messages)).encode(), ""
            if path.endswith("/runs/7"):
                return 0, json.dumps(now or {"run_attempt": attempt, "status": "completed"}).encode(), ""
            rows = [{"id": i, "name": n, "conclusion": j[0], "step_failed": len(j) > 2} for i, (n, j) in enumerate(jobs.items())]
            return 0, "\n".join(map(json.dumps, rows)).encode(), ""
        out = io.StringIO()
        with mock.patch.object(rerun, "gh", gh), mock.patch.object(rerun, "LOG_WAIT_S", 0), \
                contextlib.redirect_stdout(out):
            code = rerun.main(["o/r", "7", str(attempt), *flags])
        self.assertLessEqual(len(posts), 1)
        self.assertTrue(all(p == "repos/o/r/actions/runs/7/rerun-failed-jobs" for p in posts), posts)
        return code, out.getvalue(), bool(posts)

    def test_dropped_jobs_run_again(self):
        for message in (NO_MACHINE, LOST, TIMEOUT):
            with self.subTest(message):
                jobs = {"mac": ("cancelled", [message]), "linux": ("success", []), "weekly": ("skipped", [])}
                self.assertEqual(self.run_main(jobs)[::2], (0, True))

    def test_a_real_failure_stays(self):
        for bad in (("failure", ["Process completed with exit code 1."]), ("cancelled", ["The run was canceled by @someone."]),
                    ("failure", [])):
            with self.subTest(bad):
                self.assertFalse(self.run_main({"mac": bad})[2])
                self.assertFalse(self.run_main({"mac": bad, "other": ("cancelled", [LOST])})[2])

    def test_a_failed_step_wins_over_a_lost_machine(self):
        exit_1 = "Process completed with exit code 1."
        self.assertFalse(self.run_main({"mac": ("failure", [exit_1, LOST])})[2])
        self.assertFalse(self.run_main({"mac": ("failure", [LOST], True)})[2])  # the step printed the message itself

    def test_a_newer_attempt_is_left_alone(self):
        for now in ({"run_attempt": 2, "status": "completed"}, {"run_attempt": 1, "status": "in_progress"}):
            with self.subTest(now):
                self.assertFalse(self.run_main({"mac": ("cancelled", [LOST])}, now=now)[2])

    def test_a_log_that_comes_late_counts(self):
        answers = [(1, b"", "gh: HTTP 404"), (0, b"the log", "")]
        with mock.patch.object(rerun, "gh", lambda *a: answers.pop(0)), mock.patch.object(rerun, "LOG_WAIT_S", 0):
            self.assertFalse(rerun.log_missing("o/r", 1))

    def test_a_hung_test_with_a_log_stays(self):
        self.assertFalse(self.run_main({"mac": ("cancelled", [TIMEOUT])}, log=(0, b"the log", ""))[2])

    def test_an_unreadable_log_is_no_evidence(self):
        self.assertFalse(self.run_main({"mac": ("cancelled", [TIMEOUT])}, log=(1, b"", "gh: HTTP 502"))[2])

    def test_it_stops_after_the_last_attempt(self):
        jobs = {"mac": ("cancelled", [LOST])}
        self.assertTrue(self.run_main(jobs, attempt=rerun.MAX_ATTEMPTS - 1)[2])
        self.assertFalse(self.run_main(jobs, attempt=rerun.MAX_ATTEMPTS)[2])

    def test_a_dry_run_and_a_green_run_change_nothing(self):
        self.assertFalse(self.run_main({"mac": ("cancelled", [LOST])}, flags=["--dry-run"])[2])
        self.assertFalse(self.run_main({"mac": ("success", [])})[2])


if __name__ == "__main__":
    unittest.main()

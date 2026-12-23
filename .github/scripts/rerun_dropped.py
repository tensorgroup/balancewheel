#!/usr/bin/env python3
"""Run a CI run's failed jobs again when GitHub dropped them, and only then.

    python3 .github/scripts/rerun_dropped.py OWNER/REPO RUN_ID ATTEMPT [--dry-run]

GitHub's Intel Macs drop some jobs: the machine vanishes in the middle of a job, or a job never gets one.
That usually says nothing about the code. (A test that uses up the machine's memory can look the same, so look
when one job keeps coming back.) A job with a failed step, or one that hung with its machine alive, is a real
failure, and one such job is enough to leave the whole run as it is. Needs `gh` with `actions: write` and
`checks: read`.
"""
import argparse
import json
import subprocess
import sys
import time

MAX_ATTEMPTS = 3
NO_MACHINE = "was not acquired by Runner"
LOST = "lost communication with the server"
TIMED_OUT = "exceeded the maximum execution time"
STEP_FAILED = "Process completed with exit code"
LOG_WAIT_S = 30  # the log of a job that has just ended may come late


def dropped(messages, step_failed, log_missing) -> str:
    """Why this job says nothing about the code, or "". A failed step wins over any message: the machine can
    vanish after a test failed, and a step can print a message of its own. A machine that is alive at the time
    limit uploads its log, so a timeout counts only without one: a test that hangs stays a failure."""
    text = "\n".join(messages)
    if step_failed or STEP_FAILED in text:
        return ""
    if NO_MACHINE in text:
        return "it never got a machine"
    if LOST in text:
        return "its machine was lost"
    if TIMED_OUT in text and log_missing():
        return "it ran out of time and its machine left no log"
    return ""


def gh(*args):
    r = subprocess.run(["gh", "api", *args], capture_output=True)
    return r.returncode, r.stdout, r.stderr.decode(errors="replace")


def lines(*args):
    code, out, err = gh("--paginate", *args)
    if code != 0:
        raise SystemExit(f"rerun_dropped: gh api {args[0]} failed: {err.strip()}")
    return [json.loads(line) for line in out.decode().splitlines()]


def log_missing(repo, job) -> bool:
    """Only a 404 counts, twice: any other error is no evidence."""
    for wait in (0, LOG_WAIT_S):
        time.sleep(wait)
        code, _, err = gh(f"repos/{repo}/actions/jobs/{job}/logs")
        if code == 0 or "HTTP 404" not in err:
            return False
    return True


def still_current(repo, run, attempt) -> bool:
    """The re-run request names a run, not an attempt: someone may have started the next one by hand."""
    (now,) = lines(f"repos/{repo}/actions/runs/{run}", "-q", "{run_attempt, status}")
    return now == {"run_attempt": attempt, "status": "completed"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the jobs again that GitHub dropped.")
    ap.add_argument("repo")
    ap.add_argument("run", type=int)
    ap.add_argument("attempt", type=int)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    jobs = lines(f"repos/{a.repo}/actions/runs/{a.run}/attempts/{a.attempt}/jobs?per_page=100",
                 "-q", ".jobs[] | {id, name, conclusion, step_failed: any(.steps[]?; .conclusion == \"failure\")}")
    bad = [j for j in jobs if j["conclusion"] not in ("success", "skipped", "neutral")]
    keep = not bad
    for j in bad:
        messages = lines(f"repos/{a.repo}/check-runs/{j['id']}/annotations", "-q", ".[].message | tojson")
        why = dropped(messages, j["step_failed"], lambda: log_missing(a.repo, j["id"]))
        keep = keep or not why
        print(f"- {j['name']}: {why or 'a real ' + str(j['conclusion'])}")
    if keep or a.attempt >= MAX_ATTEMPTS:
        print("not run again: " + ("no job failed" if not bad else "a job needs a look" if keep
                                   else f"this was attempt {a.attempt} of {MAX_ATTEMPTS}"))
        return 0
    if a.dry_run:
        print("would run the failed jobs again")
        return 0
    if not still_current(a.repo, a.run, a.attempt):
        print("not run again: a newer attempt exists")
        return 0
    code, _, err = gh("-X", "POST", f"repos/{a.repo}/actions/runs/{a.run}/rerun-failed-jobs")
    print("running the failed jobs again" if code == 0 else f"rerun_dropped: {err.strip()}")
    return 0 if code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

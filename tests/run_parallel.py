#!/usr/bin/env python3
"""Run the whole test suite in several processes, and check that no test got lost.

    python3 tests/run_parallel.py [-j N]     (default: one more than the number of CPUs)

Each test file runs in its own `python3 -m unittest` process. The files in SPLIT run one process per
class, because each takes far longer than the rest. The parts share one queue, slowest first. The files in
ALONE follow one at a time. A failed
part prints its whole output. The exit code is 0 only when every part passed and the parts together ran
as many tests as the plain `python3 -m unittest discover -s tests` would. It compares the number of tests,
not their names. A skipped test is no failure: the end of the output lists the reasons.
"""
import argparse
import collections
import concurrent.futures
import contextlib
import itertools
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

ROOT = Path(__file__).resolve().parent.parent
SPLIT = ("test_runner", "test_start", "test_taskworktree_git", "test_cockpit_server", "test_setup_scripts",
         "test_panel_service")
FIRST = SPLIT + ("test_skills", "test_sandbox", "test_panel_run", "test_guard_hooks")
# These check time limits of a second or less, so they run one at a time after all the others.
ALONE = ("test_guard_broker", "test_inbox", "test_proc", "test_updates")
RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
PASSED = re.compile(r"^OK(?: \(.*\))?\s*$", re.M)
SKIPPED = re.compile(r" \.\.\. (?:.*\s)?skipped ['\"](.*)['\"]$", re.M)
SKIP_COUNT = re.compile(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", re.M)
PART_LIMIT_S = 600  # the slowest part takes about 2 minutes on GitHub's Macs


def count_parts(suite, split=SPLIT) -> collections.Counter:
    """{the name to give to `python3 -m unittest`: its number of tests} for a loaded suite."""
    parts = collections.Counter()
    todo = [suite]
    while todo:
        for item in todo.pop():
            if isinstance(item, unittest.TestSuite):
                todo.append(item)
                continue
            cls = type(item)
            if cls.__module__ == "unittest.loader":  # a file that does not import
                raise SystemExit(f"run_parallel: cannot load {item.id()}\n{getattr(item, '_exception', '')}")
            parts[f"tests.{cls.__module__}" + (f".{cls.__qualname__}" if cls.__module__ in split else "")] += 1
    return parts


def order(parts) -> list:
    """The slow files first, so no long part starts last; then the parts with the most tests."""
    def key(name):
        module = name.split(".")[1]
        return (FIRST.index(module) if module in FIRST else len(FIRST), -parts[name], name)
    return sorted(parts, key=key)


def problem(expected, code, output) -> str:
    """Why this part is no pass, or ""."""
    ran = RAN.findall(output)
    if code is None:
        return f"stopped after {PART_LIMIT_S} s"
    if code != 0:
        return f"exit code {code}"
    if not ran or int(ran[-1]) != expected:
        return f"ran {ran[-1] if ran else 'no'} tests, expected {expected}"
    if not PASSED.search(output):
        return "no OK line at the end"
    return ""


def _stop(proc):
    with contextlib.suppress(OSError):  # its whole group: a test may have children of its own
        os.killpg(proc.pid, signal.SIGKILL)


def skipped(output) -> list:
    """One reason for each skipped test. unittest's own count decides; a reason that the regex missed says so."""
    count = sum(int(n) for n in SKIP_COUNT.findall(output)[-1:])
    reasons = SKIPPED.findall(output)[:count]
    return reasons + ["(reason not found in the output)"] * (count - len(reasons))


def run_part(name, live, limit=None, stopping=None):
    """(exit code, or None when it took too long; its output; seconds). `live` holds the running processes."""
    start = time.monotonic()
    env = {k: v for k, v in os.environ.items() if k != "FORCE_COLOR"}  # colours would hide the summary lines
    # The output goes to a file, not a pipe: a child that a test left behind would hold a pipe open.
    with tempfile.NamedTemporaryFile() as out:
        proc = subprocess.Popen([sys.executable, "-m", "unittest", "-v", name], cwd=ROOT, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        live.add(proc)
        if stopping is not None and stopping.is_set():  # Ctrl-C came while this one started
            _stop(proc)
        try:
            code = proc.wait(PART_LIMIT_S if limit is None else limit)
        except subprocess.TimeoutExpired:
            _stop(proc)
            proc.wait()
            code = None
        finally:
            live.discard(proc)
        # Opened again: a child that is left behind writes at its own offset, not at this one.
        text = Path(out.name).read_text(encoding="utf-8", errors="replace")
        return code, text, time.monotonic() - start


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the test suite in several processes.")
    ap.add_argument("-j", "--jobs", type=int, default=(os.cpu_count() or 2) + 1)
    jobs = max(1, ap.parse_args(argv).jobs)
    start = time.monotonic()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))  # `python3 -m unittest` has the current directory there
    parts = count_parts(unittest.TestLoader().discover("tests"))
    if not parts:
        raise SystemExit("run_parallel: found no tests")
    failed, times, skips, live = [], [], collections.Counter(), set()
    stopping = threading.Event()
    pool = concurrent.futures.ThreadPoolExecutor(jobs)

    def finished(names):
        running = {pool.submit(run_part, name, live, stopping=stopping): name for name in names}
        for future in concurrent.futures.as_completed(running):
            yield running[future], future.result()

    names = order(parts)
    alone = [name for name in names if name.split(".")[1] in ALONE]
    batches = [[name for name in names if name not in alone]] + [[name] for name in alone]
    try:
        for name, (code, output, took) in itertools.chain.from_iterable(map(finished, batches)):
            why = problem(parts[name], code, output)
            times.append((took, name))
            reasons = skipped(output)
            skips.update(reasons)
            note = f" ({len(reasons)} skipped)" if reasons else ""
            print(f"{'FAIL' if why else 'ok  '} {took:6.1f}s {parts[name]:5} {name}{note}", flush=True)
            if why:
                failed.append(name)
                print(f"---- {name}: {why}\n{output}\n----", flush=True)
    except KeyboardInterrupt:
        stopping.set()
        pool.shutdown(wait=False, cancel_futures=True)
        for proc in list(live):
            _stop(proc)
        print("run_parallel: interrupted", file=sys.stderr)
        return 130
    pool.shutdown()
    slow = ", ".join(f"{name} {took:.0f}s" for took, name in sorted(times, reverse=True)[:5])
    print(f"\n{sum(parts.values())} tests in {len(parts)} parts, {jobs} at a time, "
          f"{time.monotonic() - start:.0f}s\nslowest: {slow}\nskipped: {sum(skips.values())}")
    for reason, n in skips.most_common():
        print(f"  {n:4} {reason}")
    print("FAILED: " + ", ".join(failed) if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

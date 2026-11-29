"""bgchecks.py — the lead checks that `bw start` does not wait for.

`bw start` checks the chosen lead's own runtime in front, because no lead may start on a key that
nobody attacked. It sends every other lead runtime here: one detached child

    python3 -m lead.bgchecks --worktree-key K --runtime pi [--runtime kimi ...]

re-verifies each (`lead.verify.reverify`, skipping a key whose model declined the attack twice in the
last hours), runs the guard eval where one is due, writes the results to the lead's `start.md`
(`lead.startview`), and sends a desktop notification when a check failed. One child runs at a time
(`state_dir/start/bgchecks.lock`), whatever the worktree: two children would attack the same key.
"""
import argparse
import contextlib
import fcntl
import os
import subprocess
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from lead import desktop, startview, verify  # noqa: E402
from lead.paths import ROOT  # noqa: E402

LOG_MAX = 256 * 1024


def _dir(state):
    d = os.path.join(state, "start")
    os.makedirs(d, exist_ok=True)
    return d


def log_path(state):
    return os.path.join(_dir(state), "bgchecks-log.txt")


@contextlib.contextmanager
def hold_lock(state):
    """Yields True with the lock held, or False at once when another process holds it."""
    fd = os.open(os.path.join(_dir(state), "bgchecks.lock"), os.O_RDONLY | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def spawn(state, worktree_key, runtimes, env, popen=subprocess.Popen) -> bool:
    """Start the child and return at once; False, and no child, when one already runs. `env`: names to
    pass over os.environ (`bw start` passes BALANCEWHEEL_CONFIG). The race between this check and the
    child's own lock is the seat check's: a second child exits at once on the lock."""
    with hold_lock(state) as free:
        if not free:
            return False
    argv = [sys.executable, "-m", "lead.bgchecks", "--worktree-key", worktree_key]
    argv += [a for rt in runtimes for a in ("--runtime", rt)]
    p = log_path(state)
    try:
        if os.path.getsize(p) > LOG_MAX:
            os.replace(p, p + ".1")
    except OSError:
        pass
    with open(p, "ab") as log:
        popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
              env={**os.environ, **(env or {}), "BW_STATE_DIR": state})
    return True


def not_run(state, worktree_key, runtimes, why):
    """start.md says these checks did not run, and why (bw's words), so it never waits for them."""
    startview.write_background(state, worktree_key, [f"{rt} checks: not run: {why}" for rt in runtimes], done=True)


def run(config, state, worktree_key, runtimes, notify=None, guard=None, now=None):
    """Check each runtime; write the lines to start.md as they come; notify once when any failed.
    `guard(config, state, runtimes)` -> [(runtime, status)] runs the guard evals (default: bw start's)."""
    notify = notify or (lambda title, text: desktop.notify(title, text))
    if guard is None:
        from lead import start as startmod
        guard = startmod.guard_eval_results
    lines, failed = [], []
    startview.write_background(state, worktree_key, [f"{rt} checks: running" for rt in runtimes], done=False)
    for rt in runtimes:
        try:
            items = verify.reverify(config, state, rt, time.time() if now is None else now, skip_declined=True)
        except Exception as e:  # one runtime's failure is its line, never the text
            items = []
            lines.append(f"{rt} checks: failed to run ({type(e).__name__})")
            failed.append(lines[-1])
        for item in items:
            lines.append(startview.item_text(item))
            if item.state == "failed":
                failed.append(lines[-1])
        startview.write_background(state, worktree_key, lines + [f"{r} checks: running" for r in
                                                                 runtimes[runtimes.index(rt) + 1:]], done=False)
    try:
        for rt, status in guard(config, state, runtimes):
            lines.append(f"{rt} guard eval: {status}")
            if status == "fail":
                failed.append(lines[-1])
    except Exception as e:
        lines.append(f"guard evals: failed to run ({type(e).__name__})")
        failed.append(lines[-1])
    startview.write_background(state, worktree_key, lines, done=True)
    if failed:
        notify("bw: a background check failed", "; ".join(failed))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m lead.bgchecks")
    ap.add_argument("--worktree-key", required=True)
    ap.add_argument("--runtime", action="append", required=True)
    a = ap.parse_args(argv)
    from lead.paths import load_config, state_dir
    config = load_config()
    state = state_dir(config)
    with hold_lock(state) as free:
        if not free:
            print("bw bgchecks: another background check runs; exiting", file=sys.stderr)
            not_run(state, a.worktree_key, a.runtime, "another background check was running")
            return 75
        print(f"bw bgchecks {time.strftime('%Y-%m-%d %H:%M:%S')}: {' '.join(a.runtime)}", flush=True)
        for line in run(config, state, a.worktree_key, a.runtime):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

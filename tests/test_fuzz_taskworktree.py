"""Seeded randomized tests for lead/taskworktree.py's removal rule. All data is generated."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from lead import taskworktree as tw  # noqa: E402
import fuzzing  # noqa: E402

PATTERNS = list(tw.TASK_WORKTREE_DISPOSABLE)
IGNORED = ("node_modules/", "web/node_modules/", "x.pyc", "build/", "build", ".env", "data.sqlite", "notes/",
           ".DS_Store", "a/__pycache__/", "dist")
SHAS = ("a" * 40, "b" * 40, "c" * 40)


def gen(rng):
    branch = "bw/" + rng.choice(("261129-1447-c2e0", "261130-0001-ffff"))
    flag = lambda p=0.85: rng.random() < p  # noqa: E731  (mostly passing, so later rules are reached)
    created = rng.uniform(0, 1e9)
    return tw.Facts(
        exists=flag(), listed=flag(), marker_ok=flag(), lead_free=flag(), panels_open=not flag(),
        branch=branch,
        head_ref=rng.choice(("refs/heads/" + branch, "refs/heads/" + branch, "refs/heads/main", None,
                             "refs/heads/bw/other")),
        branch_tip=rng.choice(SHAS), base=rng.choice(SHAS), dirty=not flag(), op_in_progress=not flag(),
        ignored=tuple(rng.choice(IGNORED) for _ in range(rng.choice((0, 0, 1, 2, 4)))),
        probe_failed=None if flag() else rng.choice(("status", "worktree list", "rev-parse", "filters", "")),
        default_ref=None if not flag() else "refs/remotes/origin/main",
        gh=rng.choice(("merged", "no", "unknown")), ancestor=rng.random() < 0.5, created=created,
        now=created + rng.choice((0, 1, tw.EMPTY_MAX_S - 1, tw.EMPTY_MAX_S, tw.EMPTY_MAX_S + 5, -10)),
        submodules=not flag(), flagged=not flag(), path=rng.choice(("", "/w/x.bw/261129-1447-c2e0")))


def may_remove(f):
    return (f.exists and f.listed and f.marker_ok and f.lead_free and not f.panels_open
            and f.head_ref == "refs/heads/" + f.branch and not f.dirty and not f.op_in_progress
            and not f.submodules and not f.flagged
            and f.probe_failed is None and all(tw.disposable(p, PATTERNS) for p in f.ignored)
            and f.default_ref is not None
            and ((f.gh == "merged" or f.ancestor) and f.branch_tip != f.base
                 or f.branch_tip == f.base and f.now - f.created >= tw.EMPTY_MAX_S and f.ancestor))


class FuzzTaskWorktree(fuzzing.FuzzCase):
    def check(self, f):
        verdict, reason = tw.decide(f, PATTERNS)
        r = repr(f)
        if verdict not in ("drop", "keep", "remove") or not isinstance(reason, str) or not reason:
            self.fail_with(r, f"bad result {(verdict, reason)!r}")
        if (verdict == "remove") != may_remove(f):
            self.fail_with(r, f"decide said {verdict} ({reason}); the rule says remove={may_remove(f)}")
        # A folder that is there but unlisted is kept (git worktree repair can fix it), never dropped.
        if (verdict == "drop") != (not f.exists or f.listed and not f.marker_ok):
            self.fail_with(r, f"decide said {verdict} ({reason}); drop is only for a path that is not bw's")

    def test_decide_removes_only_when_every_rule_holds(self):
        self.each(gen, self.check)


if __name__ == "__main__":
    unittest.main()

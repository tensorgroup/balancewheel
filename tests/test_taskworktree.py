"""Tests for the pure half of lead/taskworktree.py: IDs, names, the removal rule, and the record."""
import json
import multiprocessing
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lead import taskworktree as tw  # noqa: E402

PATTERNS = list(tw.TASK_WORKTREE_DISPOSABLE)
BRANCH = "bw/261129-1447-c2e0"


def passing(**changes):
    """Facts that pass rules 1-6 and are merged by ancestry; one field changed per test."""
    base = dict(exists=True, listed=True, marker_ok=True, lead_free=True, panels_open=False, branch=BRANCH,
                head_ref="refs/heads/" + BRANCH, branch_tip="b" * 40, base="a" * 40, dirty=False,
                op_in_progress=False, ignored=(), probe_failed=None, default_ref="refs/remotes/origin/main",
                gh="unknown", ancestor=True, created=1000.0, now=2000.0)
    base.update(changes)
    return tw.Facts(**base)


def _add_one(state, common_dir, tid):
    sys.path.insert(0, str(ROOT))
    from lead import taskworktree
    with taskworktree.Record(state, common_dir) as rec:
        time.sleep(0.3)  # widen the read-modify-write window: without the lock one add is lost
        rec.entries.append({"id": tid})
        rec.save()


class NamesTest(unittest.TestCase):
    def test_new_id_format(self):
        tid = tw.new_id(time.time(), lambda _: False)
        self.assertRegex(tid, r"\A\d{6}-\d{4}-[0-9a-f]{4}\Z")
        draws = iter(["aaaa", "bbbb", "cccc"])
        seen = []

        def taken(t):
            seen.append(t)
            return len(seen) <= 2

        tid = tw.new_id(0.0, taken, rand=lambda: next(draws))
        self.assertTrue(tid.endswith("-cccc"))
        self.assertEqual(len(seen), 3)

    def test_new_id_local_time(self):
        now = time.mktime((2026, 11, 29, 14, 47, 0, 0, 0, -1))
        self.assertEqual(tw.new_id(now, lambda _: False, rand=lambda: "c2e0"), "261129-1447-c2e0")

    def test_new_id_gives_up(self):
        calls = []
        with self.assertRaises(RuntimeError):
            tw.new_id(0.0, lambda t: calls.append(t) or True, rand=lambda: "0000")
        self.assertEqual(len(calls), 20)

    def test_repo_key_and_folder(self):
        with tempfile.TemporaryDirectory() as d:
            key = tw.repo_key(d)
            self.assertRegex(key, r"\A[0-9a-f]{12}\Z")
            self.assertEqual(key, tw.repo_key(os.path.join(d, ".")))
        self.assertEqual(tw.task_folder("/w/code/library", "261129-1447-c2e0"),
                         "/w/code/library.bw/261129-1447-c2e0")

    def test_disposable(self):
        cases = {"node_modules/": True, "web/node_modules/": True, "x.pyc": True, "src/x.pyc": True,
                 "build/": True, "build": False, ".env": False, "data.sqlite": False, "notes/": False,
                 "a/.DS_Store": True, "node_modules": False, "my_node_modules/": False}
        for path, want in cases.items():
            self.assertEqual(tw.disposable(path, PATTERNS), want, path)

    def test_constants(self):
        self.assertEqual(tw.EMPTY_MAX_S, 86400)
        self.assertEqual(tw.RESUME_MAX, 5)
        self.assertEqual(tw.GIT_LONG_TIMEOUT, 300)
        self.assertEqual(set(tw.ENTRY_KEYS),
                         {"id", "path", "admin", "branch", "base", "created", "phase", "tip", "shown"})


class DecideTest(unittest.TestCase):
    def check(self, facts, want):
        self.assertEqual(tw.decide(facts, PATTERNS), want)

    def test_decide_order(self):
        rows = [
            (passing(exists=False), ("drop", "folder is gone")),
            (passing(listed=False, path="/w/x.bw/1"),
             ("keep", "git does not list it; run git worktree repair /w/x.bw/1")),
            (passing(marker_ok=False), ("drop", "marker does not match")),
            (passing(lead_free=False), ("keep", "a lead runs")),
            (passing(panels_open=True), ("keep", "a panel is open")),
            (passing(head_ref=None), ("keep", f"HEAD is not on {BRANCH}")),
            (passing(head_ref="refs/heads/main"), ("keep", f"HEAD is not on {BRANCH}")),
            (passing(dirty=True), ("keep", "uncommitted changes")),
            (passing(submodules=True), ("keep", "has submodules")),
            (passing(flagged=True), ("keep", "files marked assume-unchanged or skip-worktree")),
            (passing(op_in_progress=True), ("keep", "a git operation is in progress")),
            (passing(probe_failed="status"), ("keep", "could not check: status")),
            (passing(probe_failed=""), ("keep", "could not check: ")),
            (passing(ignored=("node_modules/", ".env", "x.sqlite")), ("keep", "ignored file .env")),
            (passing(default_ref=None), ("keep", "no default branch; run git remote set-head origin -a")),
            (passing(branch_tip="a" * 40), ("keep", "no commits yet")),
            (passing(branch_tip="a" * 40, now=1000.0 + tw.EMPTY_MAX_S), ("remove", "empty for 24 hours")),
            (passing(branch_tip="a" * 40, now=1000.0 + tw.EMPTY_MAX_S, ancestor=False), ("keep", "no commits yet")),
            (passing(ancestor=False, gh="merged"), ("remove", f"{BRANCH} merged")),
            (passing(), ("remove", f"{BRANCH} merged")),
            (passing(ancestor=False, gh="no"), ("keep", "not merged")),
            (passing(ancestor=False, gh="unknown"), ("keep", "not merged")),
            (passing(ignored=("node_modules/", "a/b.pyc")), ("remove", f"{BRANCH} merged")),
        ]
        for facts, want in rows:
            with self.subTest(facts=facts):
                self.check(facts, want)

    def test_new_keep_reasons_are_actionable(self):
        for reason in ("has submodules", "files marked assume-unchanged or skip-worktree",
                       "git does not list it; run git worktree repair /w/x.bw/1"):
            self.assertTrue(tw._actionable(reason), reason)

    def test_earlier_rule_wins(self):
        self.check(passing(lead_free=False, dirty=True, default_ref=None), ("keep", "a lead runs"))
        self.check(passing(marker_ok=False, lead_free=False), ("drop", "marker does not match"))
        self.check(passing(dirty=True, probe_failed="status"), ("keep", "uncommitted changes"))


class RepoSlugTest(unittest.TestCase):
    def test_repo_slug_parses_https_and_ssh(self):
        good = {
            "https://git.example/acme/library.git": "git.example/acme/library",
            "https://git.example/acme/library": "git.example/acme/library",
            "https://git.example/acme/library/": "git.example/acme/library",
            "https://user:tok@git.example/acme/library.git": "git.example/acme/library",
            "http://git.example:8080/acme/library.git": "git.example/acme/library",
            "ssh://git@git.example/acme/library.git": "git.example/acme/library",
            "ssh://git@git.example:22/acme/library.git": "git.example/acme/library",
            "git@git.example:acme/library.git": "git.example/acme/library",
            "git.example:acme/my-lib.v2": "git.example/acme/my-lib.v2",
        }
        for url, want in good.items():
            with self.subTest(url=url):
                self.assertEqual(tw.repo_slug(url), want)

    def test_repo_slug_rejects_what_it_cannot_parse(self):
        bad = ("", "/srv/origin.git", "../origin.git", "file:///srv/origin.git", "https://git.example/acme",
               "https://git.example/a/b/c", "git@git.example:acme", "https://git.example/acme/lib --x",
               "git@-oProxyCommand=x:acme/lib", "https://git.example/acme/lib\n", "ext::sh -c x")
        for url in bad:
            with self.subTest(url=url):
                self.assertIsNone(tw.repo_slug(url))


class GoneTest(unittest.TestCase):
    def test_gone_needs_the_parent_or_the_main_worktree(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            main = os.path.join(d, "library")
            folder = os.path.join(d, "library.bw", "261129-1447-c2e0")
            # neither <main>.bw nor <main>: an unmounted volume looks the same
            self.assertFalse(tw._gone(folder) or tw._gone_or_parent(folder))
            os.makedirs(main)
            self.assertFalse(tw._gone(folder))  # strict: the parent is missing
            self.assertTrue(tw._gone_or_parent(folder))  # <main> is there, <main>.bw is not: gone
            os.makedirs(os.path.dirname(folder))
            self.assertTrue(tw._gone(folder) and tw._gone_or_parent(folder))
            os.makedirs(folder)
            self.assertFalse(tw._gone(folder) or tw._gone_or_parent(folder))


class StatusRecordsTest(unittest.TestCase):
    def test_status_records_parse_nul_separated(self):
        self.assertEqual(tw._status_records(""), (False, []))
        self.assertEqual(tw._status_records("!! .env\0!! node_modules/\0"), (False, [".env", "node_modules/"]))
        # A rename carries its original path as the next record; a newline in a name stays whole.
        out = "R  new\0!! old\0!! a\nb\0?? notes\0"
        self.assertEqual(tw._status_records(out), (True, ["a\nb"]))


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state")
        self.common = os.path.join(self.tmp.name, "repo", ".git")
        os.makedirs(self.common)
        self.file = os.path.join(self.state, "worktrees", tw.repo_key(self.common) + ".json")

    def entry(self, tid):
        return {"id": tid, "path": "/w/x.bw/" + tid, "admin": "/w/x/.git/worktrees/" + tid, "branch": "bw/" + tid,
                "base": "a" * 40, "created": 1.0, "phase": "active", "tip": None, "shown": None}

    def test_record_roundtrip_and_malformed(self):
        with tw.Record(self.state, self.common) as rec:
            self.assertEqual(rec.entries, [])
            rec.entries.append(self.entry("261129-1447-c2e0"))
            rec.save()
        self.assertTrue(os.path.isdir(os.path.join(self.state, "worktrees.lock.d")))
        with tw.Record(self.state, self.common) as rec:
            self.assertEqual(rec.entries, [self.entry("261129-1447-c2e0")])

        bads = (b"{not json", b"[1, 2]", b'{"entries": 3}', b'{"entries": [1]}', b"\xff\xfe", b"[" * 100000)
        for bad in bads:
            with self.subTest(bad=bad[:20]):
                with open(self.file, "wb") as f:
                    f.write(bad)
                with tw.Record(self.state, self.common) as rec:
                    self.assertEqual(rec.entries, [])
                self.assertFalse(os.path.exists(self.file))  # never silently overwritten in place
        # Each one kept aside as <name>.<unix-time>.bad; an older .bad copy is never replaced,
        # even when two land in the same second.
        folder = os.path.dirname(self.file)
        kept = sorted(n for n in os.listdir(folder) if n.endswith(".bad"))
        self.assertEqual(len(kept), len(bads))
        name = os.path.basename(self.file)
        for n in kept:
            self.assertRegex(n, r"\A" + re.escape(name) + r"\.\d+(-\d+)?\.bad\Z")
        contents = set()
        for n in kept:
            with open(os.path.join(folder, n), "rb") as f:
                contents.add(f.read())
        self.assertEqual(contents, set(bads))

    def test_record_keeps_malformed_entries_readers_skip_them(self):
        good = self.entry("261129-1447-c2e0")
        missing = {k: v for k, v in self.entry("261129-1448-aaaa").items() if k != "shown"}
        bad_phase = dict(self.entry("261129-1449-bbbb"), phase="bogus")
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "w") as f:
            json.dump({"entries": [good, missing, bad_phase]}, f)
        with tw.Record(self.state, self.common) as rec:
            self.assertEqual(rec.entries, [good, missing, bad_phase])  # kept, untouched
            rec.save()
        with open(self.file) as f:
            self.assertEqual(json.load(f)["entries"], [good, missing, bad_phase])
        self.assertEqual(tw.read_entries(self.state, self.common), [good])
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.file)) if n.endswith(".bad")], [])
        self.assertTrue(tw.usable(good))
        self.assertFalse(tw.usable(missing))
        self.assertFalse(tw.usable(bad_phase))

    def test_usable_checks_ids_and_shas(self):
        good = self.entry("261129-1447-c2e0")
        self.assertTrue(tw.usable(good))
        self.assertTrue(tw.usable(dict(good, base="a" * 64, tip="b" * 40)))
        bad = [dict(good, id="\u0662\u0666\u0661\u0661\u0662\u0669-1447-c2e0"), dict(good, id="x"), dict(good, id="261129-1447-c2e0\n"), dict(good, id="261129-1447-C2E0"),
               dict(good, base="A" * 40), dict(good, base="a" * 39), dict(good, base="a" * 40 + "\n"),
               dict(good, tip="g" * 40), dict(good, tip=""), dict(good, tip=5),
               dict(good, branch="main"), dict(good, branch="bw/261129-1447-ffff")]
        for e in bad:
            with self.subTest(e={k: e[k] for k in ("id", "base", "tip", "branch")}):
                self.assertFalse(tw.usable(e))

    def test_record_lock_is_per_repository(self):
        other = os.path.join(self.tmp.name, "other", ".git")
        with tw.Record(self.state, self.common):
            self.assertTrue(os.path.isdir(os.path.join(self.state, "worktrees.lock.d", tw.repo_key(self.common))))
            done = []
            with tw.Record(self.state, other):  # a second repo's record never waits on this one
                done.append(1)
            self.assertEqual(done, [1])

    def test_read_entries_creates_nothing_and_renames_nothing(self):
        self.assertEqual(tw.read_entries(self.state, self.common), [])
        self.assertFalse(os.path.exists(self.state))
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "wb") as f:
            f.write(b"{not json")
        self.assertEqual(tw.read_entries(self.state, self.common), [])
        self.assertTrue(os.path.exists(self.file))
        self.assertFalse(os.path.exists(os.path.join(self.state, "worktrees.lock.d")))

    def test_record_concurrent_adds_keep_both(self):
        ctx = multiprocessing.get_context("spawn")
        procs = [ctx.Process(target=_add_one, args=(self.state, self.common, tid)) for tid in ("one", "two")]
        for p in procs:
            p.start()
        for p in procs:
            p.join(30)
            self.assertEqual(p.exitcode, 0)
        with open(self.file) as f:
            ids = sorted(e["id"] for e in json.load(f)["entries"])
        self.assertEqual(ids, ["one", "two"])


if __name__ == "__main__":
    unittest.main()

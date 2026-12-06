"""panel.progress: the open panels of every worktree for `bw status` and the cockpit. All synthetic."""
import json
import os
import shutil
import tempfile
import unittest

from lead import status
from panel import progress
from panel import state as pstate

NOW = 1_800_000_000.0
KEY = "wt-abc123"
TASK_KEY = "task-def456"


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state)

    def panel(self, key=KEY, state="running", seats=None, asks=None, checkpoint="code", created=NOW - 75,
              worktree="/w/app"):
        p = pstate.create(self.state, key, {"checkpoint": checkpoint, "target": "t", "worktree": worktree,
                                            "created": created,
                                            "seats": seats if seats is not None else {"astra": {"status": "pending"}}})

        def fn(d):
            d["state"] = state
            if asks is not None:
                d["asks"] = asks
        return pstate.update(self.state, key, p["id"], fn)

    def test_open_panels_with_each_seat_state(self):
        p = self.panel(seats={"astra": {"status": "running"}, "opus": {"status": "ok"},
                              "kimi": {"status": "absent", "reason": "usage cap"}, "flash": {"status": "pending"},
                              "neon": {"status": "ok"}},
                       asks=[{"id": "a1", "seat": "neon", "state": "running"}])
        (r,) = progress.rows(self.state, NOW)
        self.assertEqual((r["id"], r["state"], r["checkpoint"], r["elapsed_s"]), (p["id"], "running", "code", 75))
        self.assertEqual(dict(r["seats"]), {"astra": "running", "opus": "done", "kimi": "absent (usage cap)",
                                            "flash": "pending", "neon": "answering"})
        (line,) = progress.lines([r])
        self.assertEqual(line, f"  {p['id']} code running 1m15s in /w/app · astra: running, opus: done, "
                               "kimi: absent (usage cap), flash: pending, neon: answering")

    def test_queued_and_ready_show_and_failed_and_logged_do_not(self):
        q, r = self.panel(state="queued"), self.panel(state="ready")
        self.panel(state="failed")
        shown = {x["id"]: x["state"] for x in progress.rows(self.state, NOW)}
        self.assertEqual(shown, {q["id"]: "queued", r["id"]: "ready"})

    def test_a_task_worktrees_panel_shows_with_no_lead_or_registry(self):
        p = self.panel(key=TASK_KEY, worktree="/w/app.bw/261205-1200-abcd")
        (r,) = progress.rows(self.state, NOW)
        self.assertEqual((r["key"], r["id"]), (TASK_KEY, p["id"]))

    def test_an_unreadable_panel_is_a_row_not_an_error(self):
        p = self.panel()
        with open(os.path.join(pstate.work_dir(self.state, KEY, p["id"]), "panel.json"), "w") as f:
            f.write("{not json")
        (r,) = progress.rows(self.state, NOW)
        self.assertEqual((r["id"], r["state"]), (p["id"], "unreadable"))
        self.assertEqual(progress.lines([r]), [f"  panel {p['id']} of worktree {KEY}: unreadable"])

    def test_a_linked_worktree_dir_is_unreadable_and_not_followed(self):
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other)
        os.makedirs(os.path.join(self.state, "panels"))
        os.symlink(other, os.path.join(self.state, "panels", KEY))
        self.assertEqual(progress.rows(self.state, NOW), [{"key": KEY, "id": None, "state": "unreadable"}])

    def test_lead_text_is_escaped(self):
        self.panel(checkpoint="code\x1b[2J", seats={"as\x1btra": {"status": "absent", "reason": "x\x1b[31m"}},
                   worktree="/w/a\x1bpp")
        (line,) = progress.lines(progress.rows(self.state, NOW))
        self.assertNotIn("\x1b", line)

    def test_odd_field_types_do_not_raise(self):
        p = self.panel()
        f = os.path.join(pstate.work_dir(self.state, KEY, p["id"]), "panel.json")
        with open(f) as fh:
            d = json.load(fh)
        d.update({"seats": ["x"], "asks": "y", "created": "z", "checkpoint": 3, "worktree": None})
        with open(f, "w") as fh:
            json.dump(d, fh)
        (r,) = progress.rows(self.state, NOW)
        self.assertEqual((r["seats"], r["elapsed_s"], r["checkpoint"]), ([], None, None))
        self.assertTrue(progress.lines([r])[0].endswith("· no seats"))

    def test_no_panels_dir_is_no_rows(self):
        self.assertEqual(progress.rows(self.state, NOW), [])

    def test_bw_status_has_a_panels_section_only_with_rows(self):
        f = {"plans": [], "worktrees": [], "leads": [], "inbox": {}, "guard": [], "checks": {}, "last_start": None,
             "panels": []}
        self.assertNotIn("panels:", status.render(f))
        p = self.panel()
        f["panels"] = progress.rows(self.state, NOW)
        out = status.render(f)
        i = out.index("panels:")
        self.assertTrue(out[i + 1].startswith(f"  {p['id']} code running"))


if __name__ == "__main__":
    unittest.main()

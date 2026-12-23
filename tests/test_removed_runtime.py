"""Rows that an older bw logged for a runtime it no longer supports still load and render."""
import json
import unittest

from metrics import dashboard, store, summary
from metrics.config import REMOVED_RUNTIMES, RUNTIMES
from tests import test_cockpit_views as tcv
from tests.test_cockpit_views import NOW, iso

RT = "kimi"


def rows():
    counts = {"total": 1, "confirmed": 1, "refuted": 0, "partial": 0, "unique": 1}
    out = [
        {"type": "panel", "id": "p-old", "target": "old target", "kind": "review",
         "seats": ["alpha", RT], "findings": {"alpha": dict(counts, unique=0), RT: counts},
         "findings_detail": [{"seat": RT, "group": "g1", "severity": "major", "verdict": "confirmed", "claim": "old claim"}],
         "disputes": []},
        {"type": "panel", "id": "p-absent", "target": "t2", "kind": "review", "seats": ["alpha"],
         "absent": {RT: "usage cap"}, "findings": {"alpha": counts}, "findings_detail": [], "disputes": []},
        {"type": "usage", "seat": RT, "runtime": RT, "model": "vendor/old", "ok": True, "secs": 60},
        {"type": "session", "phase": "start", "session_id": "s-old", "project": "k", "lead": "old-lead",
         "runtime": RT, "model": "vendor/old", "resolved": True, "plan": "old-plan"},
        {"type": "session", "phase": "end", "session_id": "s-old", "reason": "exit"},
        {"type": "guard", "session_id": "s-old", "project": "k", "profile": "p", "lead": "old-lead",
         "runtime": RT, "mode": "shadow", "guard_version": "g", "rules_version": "r", "calls": 1,
         "decisions": {"allow": 1, "ask": 0, "block": 0}, "gray": 0, "unreachable": 0,
         "latency_ms": {"p50": 1.0, "p95": 2.0}},
    ]
    return [dict(r, ts=iso(NOW - 900 + 100 * i)) for i, r in enumerate(out)]


class OldRows(unittest.TestCase):
    tearDown, built, all_json = tcv.ViewsCase.tearDown, tcv.ViewsCase.built, tcv.ViewsCase.all_json

    def setUp(self):
        tcv.ViewsCase.setUp(self)
        self.log.write_text("".join(json.dumps(r) + "\n" for r in rows()))
        self.data = store.load(str(self.log))

    def test_the_runtime_is_removed_and_not_in_the_config(self):
        self.assertIn(RT, REMOVED_RUNTIMES)
        self.assertNotIn(RT, RUNTIMES)
        self.assertNotIn(RT, self.config["seats"])

    def test_every_row_loads(self):
        self.assertEqual([p["id"] for p in self.data["panels"]], ["p-old", "p-absent"])
        self.assertEqual(self.data["panels"][0]["findings"][RT]["confirmed"], 1)
        self.assertEqual(self.data["panels"][1]["absent"], {RT: "usage cap"})
        self.assertEqual([u["seat"] for u in self.data["usage"]], [RT])
        self.assertEqual([(s["runtime"], s["lead"]) for s in self.data["sessions"]], [(RT, "old-lead")])
        self.assertEqual([g["runtime"] for g in self.data["guards"]], [RT])

    def test_the_dashboard_and_the_summary_show_the_seat(self):
        self.assertIn(RT, summary.seat_names(self.config, self.data))
        self.assertIn(RT, json.dumps(summary.seat_rows(self.data, self.config)))
        html = dashboard.render(self.data, self.config, None)
        self.assertIn(RT, html)
        self.assertIn("old claim", html)

    def test_the_cockpit_shows_the_old_lead(self):
        out = self.all_json(self.built())  # every view serialises
        self.assertEqual([(m["runtime"], m["leads"]) for m in out["models"]["leads"]], [(RT, ["old-lead"])])
        self.assertIn(RT, json.dumps(out["history"]))


if __name__ == "__main__":
    unittest.main()

import copy, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lead import paths  # noqa: E402,F401
import config as cfg  # noqa: E402
import store  # noqa: E402
from packs import export  # noqa: E402

BASE = {
    "schema_version": 3,
    "plans": {"p1": {"vendor": "v1", "billing": "plan", "quota": "statusline"},
              "p2": {"vendor": "v2", "billing": "plan", "quota": "statusline"}},
    "leads": {"l1": {"runtime": "claude-code", "model": "m-lead", "plan": "p1"}},
    "seats": {
        "alpha": {"runtime": "codex", "model": "model-a", "roles": ["plan", "review"], "policy": "Alpha policy."},
        "beta": {"runtime": "claude-code", "model": "model-b", "roles": ["review"], "policy": "Beta policy."},
        "gamma": {"runtime": "claude-code", "model": "model-g", "roles": ["debug"], "tier": "reserved",
                  "policy": "Gamma policy."},
        "eps": {"runtime": "pi", "model": "openrouter/vendor/model-e", "roles": ["review"], "policy": "Eps policy."},
        "off": {"runtime": "pi", "model": "openrouter/vendor/model-o", "roles": ["review"], "enabled": False, "policy": ""},
        "idle": {"runtime": "pi", "model": "openrouter/vendor/model-i", "roles": ["review"], "policy": "Idle policy."},
    },
    "profiles": {"d": {"lead_order": ["l1"], "checkpoints": {"review": {"seats": ["alpha", "beta", "eps"]}}}},
    "default_profile": "d",
}


class Base(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("BALANCEWHEEL_METRICS_LOG", None)
        os.environ.pop("BW_STATE_DIR", None)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        self.n = 0

    def make_config(self, top=None, **seat_overrides):
        obj = copy.deepcopy(BASE)
        obj.update(top or {})
        for seat, over in seat_overrides.items():
            obj["seats"][seat].update(over)
        self.n += 1
        path = os.path.join(self.tmp, f"c{self.n}.json")
        with open(path, "w") as f:
            json.dump(obj, f)
        return cfg.load_config(path)

    def load(self, events):
        """Events go through `store.append`, which writes them as given (metrics/log.py would recompute counts)."""
        self.n += 1
        path = os.path.join(self.tmp, f"m{self.n}.jsonl")
        for e in events:
            store.append(path, e)
        return store.load(path)


def panel(pid, ts, seats, counts=None, disputes=(), **over):
    """A panel event; `findings` has an entry for every seat, with the given counts (confirmed, partial, refuted, unique)."""
    counts = counts or {}
    findings = {}
    for s in seats:
        c, p, r, u = counts.get(s, (0, 0, 0, 0))
        findings[s] = {"confirmed": c, "partial": p, "refuted": r, "unique": u, "total": c + p + r}
    e = {"type": "panel", "id": pid, "ts": ts, "target": "t", "seats": dict(seats), "findings": findings,
         "disputes": list(disputes)}
    e.update(over)
    return e


class Entries(Base):
    def test_exported_seats_are_enabled_and_reachable(self):
        self.assertEqual(export.exported_seats(self.make_config()), ["alpha", "beta", "gamma", "eps"])

    def test_fallback_only_seat_is_exported(self):
        c = self.make_config(alpha={"fallback": "idle"})
        self.assertEqual(export.exported_seats(c), ["alpha", "beta", "gamma", "eps", "idle"])

    def test_exported_seats_is_seat_items(self):
        c = self.make_config(alpha={"fallback": "idle"})
        with mock.patch("seats.verify.seat_items", return_value=["beta"]) as si:
            self.assertEqual(export.exported_seats(c), ["beta"])
        si.assert_called_once_with(c)

    def test_role_names(self):
        c = self.make_config()
        self.assertEqual([export.seat_role(c, s) for s in ("alpha", "gamma", "beta", "eps")],
                         ["Planning seat", "Reserved escalation seat", "Blind same-vendor seat", "Peer seat"])

    def test_title_overrides_role(self):
        c = self.make_config(eps={"title": "Fast metered seat"})
        self.assertEqual(export.seat_role(c, "eps"), "Fast metered seat")

    def test_numbers_use_every_panel_under_the_current_model(self):
        data = self.load([
            panel("p1", "2026-09-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (9, 0, 0, 1)}),
            panel("p2", "2026-10-01T00:00:00Z", {"alpha": "old-a"}, {"alpha": (7, 0, 0, 1)}),
            panel("p3", "2026-11-02T00:00:00Z", {"alpha": "model-a"}, {"alpha": (2, 1, 0, 1)}),
            panel("p4", "2026-11-09T00:00:00Z", {"alpha": "model-a"}, {"alpha": (3, 0, 1, 0)})])
        e = export.seat_entry(self.make_config(), data, "alpha")
        self.assertEqual(e["name"], "Planning seat (reference roster, 2026-09, model-a via codex)")
        self.assertIn("to 2026-11-09: 3 panels, 14 confirmed, 1 partial, 1 refuted; 2 unique in the last 3 panels",
                      e["notes"])

    def test_legacy_panel_without_model_not_counted(self):
        legacy = panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"})
        legacy["seats"] = ["alpha"]
        e = export.seat_entry(self.make_config(), self.load([legacy]), "alpha")
        self.assertTrue(e["notes"].endswith("No panels under this model yet."))
        self.assertIn("not yet run", e["name"])

    def test_month_is_stable_from_usage_to_first_panel(self):
        use = {"type": "usage", "seat": "alpha", "model": "model-a", "ok": True, "ts": "2026-10-20T00:00:00Z"}
        before = export.seat_entry(self.make_config(), self.load([use]), "alpha")["name"]
        after = export.seat_entry(
            self.make_config(), self.load([use, panel("p1", "2026-11-02T00:00:00Z", {"alpha": "model-a"})]),
            "alpha")["name"]
        self.assertEqual(before, after)
        self.assertIn("2026-10", after)

    def test_unparsed_ts_does_not_crash(self):
        data = self.load([panel("p1", "garbage", {"alpha": "model-a"})])
        e = export.seat_entry(self.make_config(), data, "alpha")
        self.assertIn("not yet run", e["name"])

    def test_record_date_is_last_counted_panel(self):
        data = self.load([panel("p1", "2026-11-03T10:00:00Z", {"alpha": "model-a"})])
        self.assertIn("to 2026-11-03: 1 panels,", export.seat_entry(self.make_config(), data, "alpha")["notes"])

    def test_status_rules(self):
        both = {"alpha": (1, 0, 0, 1), "beta": (1, 0, 0, 1)}
        five = [panel(f"p{i}", f"2026-11-0{i}T00:00:00Z", {"alpha": "model-a", "beta": "model-b"}, both)
                for i in range(1, 6)]
        c = self.make_config()
        self.assertEqual(export.seat_entry(c, self.load(five), "alpha")["status"], "preferred")
        self.assertEqual(export.seat_entry(c, self.load(five[:4]), "alpha")["status"], "review-required")
        self.assertEqual(export.seat_entry(c, self.load(five), "gamma")["status"], "reserved")
        w = {"type": "watch", "id": "w1", "kind": "redundant-seat", "target": "alpha", "status": "open"}
        self.assertEqual(export.seat_entry(c, self.load(five + [w]), "alpha")["status"], "review-required")

    def test_disputes_counted_under_current_model(self):
        d = {"summary": "s", "challenger": "beta", "proposals": {"alpha": "x", "beta": "y"}, "winner": "alpha"}
        data = self.load([panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a", "beta": "model-b"}, disputes=[d])])
        notes = export.seat_entry(self.make_config(), data, "alpha")["notes"]
        self.assertIn(": 1 panels,", notes)
        self.assertIn("1 of 1 disputes won", notes)

    def test_empty_policy_refused(self):
        with self.assertRaises(export.PackError) as e:
            export.entries(self.make_config(eps={"policy": ""}), self.load([]), self.state)
        self.assertIn("eps", str(e.exception))

    def test_placeholder_policy_refused(self):
        for text in ("<why this seat holds its duties>", "TODO: write this"):
            with self.subTest(text), self.assertRaises(export.PackError) as e:
                export.entries(self.make_config(eps={"policy": text}), self.load([]), self.state)
            self.assertIn("placeholder", str(e.exception))

    def test_a_real_policy_with_angle_brackets_passes(self):   # plan 9 final review
        for real in ("Escalate when a run takes < 5 min or > 30 min; a->b is fine.", "Ask when x<y and z>w.",
                     "Escalate when cost<budget and latency>2s.", "Reviews List<String> code."):
            c = self.make_config(eps={"policy": real})
            self.assertTrue(export.entries(c, self.load([]), self.state), real)
        for text in ("<seat policy>", "Holds <why> duties.", "TODO", "<role>", "<policy here>"):
            with self.subTest(text), self.assertRaises(export.PackError):
                export.entries(self.make_config(eps={"policy": text}), self.load([]), self.state)

    def test_colliding_names_get_a_distinguisher(self):
        c = self.make_config(eps={"runtime": "codex", "model": "model-a", "roles": ["plan"], "effort": "high"},
                             alpha={"effort": "low"})
        names = [e["name"] for e in export.entries(c, self.load([]), self.state)]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(any(", effort high)" in n for n in names))

    def test_collision_that_remains_is_refused(self):
        c = self.make_config(eps={"runtime": "codex", "model": "model-a", "roles": ["plan"]})
        with self.assertRaises(export.PackError) as e:
            export.entries(c, self.load([]), self.state)
        self.assertIn("title", str(e.exception))

    def test_collision_message_stays_one_line(self):
        name = "model-a\nforged line"
        c = self.make_config(alpha={"model": name}, eps={"runtime": "codex", "model": name, "roles": ["plan"]})
        with self.assertRaises(export.PackError) as e:
            export.entries(c, self.load([]), self.state)
        self.assertEqual(len(str(e.exception).splitlines()), 1, str(e.exception))
        # the name is quoted with repr, so the line break shows as a backslash and an n
        self.assertIn("would be named 'Planning seat (reference roster, not yet run, model-a\\nforged line via codex)'",
                      str(e.exception))

    def test_no_seats_is_refused_even_with_leads(self):   # final P1: leads alone are no model-seats export
        with mock.patch("seats.verify.seat_items", return_value=[]):
            with self.assertRaises(export.PackError) as e:
                export.entries(self.make_config(), self.load([]), self.state)
        self.assertEqual(str(e.exception),
                         "no enabled seats in a profile checkpoint or the reserved tier; nothing written")

    def test_entries_are_seats_then_leads(self):
        names = [e["name"] for e in export.entries(self.make_config(), self.load([]), self.state)]
        self.assertEqual(len(names), 5)
        self.assertTrue(names[-1].startswith("Lead ("))


class Leads(Base):
    def test_lead_entry(self):
        s = {"type": "session", "phase": "start", "session_id": "s1", "lead": "l1", "runtime": "claude-code",
             "model": "m-lead", "ts": "2026-11-05T09:00:00Z", "project": "secret-project"}
        leads = export.lead_entries(self.make_config(), self.load([s]), self.state)
        self.assertEqual(leads, [{"name": "Lead (reference roster, 2026-11, m-lead via claude-code)",
                                  "status": "review-required", "notes": leads[0]["notes"]}])
        self.assertIn("to 2026-11-05: 1 sessions", leads[0]["notes"])
        self.assertNotIn("secret-project", leads[0]["notes"])

    def test_lead_without_sessions(self):
        (lead,) = export.lead_entries(self.make_config(), self.load([]), self.state)
        self.assertIn("not yet run", lead["name"])
        self.assertTrue(lead["notes"].endswith("No sessions under this model yet."))

    def test_lead_alias_resolves_to_logged_model(self):
        os.makedirs(os.path.join(self.state, "models"))
        with open(os.path.join(self.state, "models", "p1.json"), "w") as f:
            json.dump({"model": "model-opus-9"}, f)
        s = {"type": "session", "phase": "start", "session_id": "s1", "lead": "l1", "runtime": "claude-code",
             "model": "model-opus-9", "ts": "2026-11-05T09:00:00Z"}
        c = self.make_config(top={"leads": {"l1": {"runtime": "claude-code", "model": "opus", "plan": "p1"}}})
        (lead,) = export.lead_entries(c, self.load([s]), self.state)
        self.assertIn("model-opus-9 via claude-code", lead["name"])
        self.assertIn("1 sessions", lead["notes"])

    def test_two_leads_on_one_model_named_by_plan(self):
        top = {"leads": {"l1": {"runtime": "claude-code", "model": "m-lead", "plan": "p1"},
                         "l2": {"runtime": "claude-code", "model": "m-lead", "plan": "p2"}},
               "profiles": {"d": {"lead_order": ["l1", "l2"],
                                  "checkpoints": {"review": {"seats": ["alpha", "beta", "eps"]}}}}}
        c = self.make_config(top=top)
        names = [e["name"] for e in export.entries(c, self.load([]), self.state)][-2:]
        self.assertEqual(names, ["Lead (reference roster, not yet run, m-lead via claude-code, p1 plan)",
                                 "Lead (reference roster, not yet run, m-lead via claude-code, p2 plan)"])


FX = HERE / "fixtures" / "packs" / "model-seats" / "pack.json"
FX_DIR = FX.parent
T = FX.read_text(encoding="utf-8")
E1 = {"name": "Planning seat (reference roster, 2026-11, model-a via codex)", "status": "preferred", "notes": "P. Record ..."}
STALE = {"name": "Peer seat (reference roster, 2026-09, old-model via pi)", "category": "model-seat",
         "status": "preferred", "notes": "x"}


class PackTextTests(unittest.TestCase):
    def test_splice_keeps_every_other_byte(self):
        for label, text in {"as written": T, "crlf": T.replace("\n", "\r\n"), "no final newline": T.rstrip("\n"),
                            "four spaces": json.dumps(json.loads(T), indent=4),
                            "one line": json.dumps(json.loads(T), separators=(",", ":"))}.items():
            with self.subTest(label):
                s = export.scan(text)
                new, _, new_v, _ = export.rewrite(text, [E1])
                n = export.scan(new)
                # the owned run is item 1; outside it and the version, bytes match
                self.assertEqual(text[:s.version[0]], new[:n.version[0]])
                self.assertEqual(text[s.version[1]:s.items[1][0]], new[n.version[1]:n.items[1][0]])
                self.assertEqual(text[s.items[1][1]:], new[n.items[1][1]:])
                self.assertEqual(json.loads(new[n.items[1][0]:n.items[1][1]]), export.entry_object(E1))
                if label == "crlf":
                    self.assertNotIn("\n", new.replace("\r\n", ""))
        self.assertIn('"timeout": 1.5', T)
        self.assertIn('"retries": 1e3', export.rewrite(T, [E1])[0])
        self.assertIn('"offset": -0', export.rewrite(T, [E1])[0])

    def test_crlf_after_the_catalog_bracket_gives_a_crlf_run(self):   # review: count the whole file
        doc = json.loads(T)
        rest = json.dumps({k: v for k, v in doc.items() if k != "catalog"}, indent=2)[1:]
        hand = [c for c in doc["catalog"] if "owner" not in c]
        for label, catalog in {"empty": [], "hand entries": hand}.items():
            with self.subTest(label):
                body = json.dumps(catalog, indent=2)[1:-1] if catalog else ""
                text = ('{"catalog": [' + body + '],' + rest).replace("\n", "\r\n")
                self.assertNotIn("\r\n", text[:export.scan(text).catalog[0]])
                new, *_ = export.rewrite(text, [E1])
                self.assertNotIn("\n", new.replace("\r\n", ""))
                self.assertEqual(json.loads(new)["catalog"][-1], export.entry_object(E1))

    def test_second_rewrite_is_byte_identical(self):
        once, *_ = export.rewrite(T, [E1])
        again, _, new_v, _ = export.rewrite(once, [E1])
        self.assertIsNone(new_v)
        self.assertIs(again, once)

    def test_scan_spans(self):
        doc = json.loads(T)
        s = export.scan(T)
        self.assertEqual(T[s.version[0]:s.version[1]], '"0.1.0"')
        self.assertEqual(json.loads(T[s.catalog[0]:s.catalog[1]]), doc["catalog"])
        self.assertEqual([json.loads(T[a:b]) for a, b in s.items], doc["catalog"])

    def test_scan_is_not_fooled(self):
        tricky = ('{"catalog": [{"name": "a ] } \\" \\\\", "category": "c", "status": "banned", "notes": "\\"version\\": \\"9.9.9\\""}],'
                  ' "mcp": {"servers": {"x": {"version": "8.8.8"}}}, "name": "model-seats", "version": "0.1.0", "schema": 2}')
        s = export.scan(tricky)
        self.assertEqual(tricky[s.version[0]:s.version[1]], '"0.1.0"')
        self.assertEqual(len(s.items), 1)

    def test_scan_reads_an_escaped_top_level_key(self):   # final P7
        text = T.replace('"version": "0.1.0"', '"\\u0076ersion": "0.1.0"').replace('"catalog":', '"c\\u0061talog":')
        self.assertIn("\\u0076ersion", text)
        s = export.scan(text)
        self.assertEqual(text[s.version[0]:s.version[1]], '"0.1.0"')
        self.assertEqual(json.loads(text[s.catalog[0]:s.catalog[1]]), json.loads(T)["catalog"])
        new, _, new_v, _ = export.rewrite(text, [E1])
        self.assertEqual((json.loads(new)["version"], new_v), ("0.2.0", "0.2.0"))
        self.assertIn("\\u0076ersion", new, "the key is kept as written")

    def test_scan_skips_a_catalog_key_inside_another_object(self):   # final P7
        decoy = '"constraints": {"catalog": [{"name": "decoy", "owner": "bw"}], "version": "9.9.9"},\n  "catalog":'
        text = T.replace('"catalog":', decoy, 1)
        s = export.scan(text)
        self.assertEqual(len(s.items), 3)
        self.assertEqual(json.loads(text[s.catalog[0]:s.catalog[1]]), json.loads(T)["catalog"])
        new, *_ = export.rewrite(text, [E1])
        doc = json.loads(new)
        self.assertEqual(doc["constraints"], {"catalog": [{"name": "decoy", "owner": "bw"}], "version": "9.9.9"})
        self.assertEqual(doc["catalog"][1], export.entry_object(E1))

    def test_mixed_line_endings_give_a_crlf_run_that_loads(self):   # final P7: the rule of 06f9214
        lines = T.split("\n")
        for label, text in {"crlf first half": "\r\n".join(lines[:10]) + "\r\n" + "\n".join(lines[10:]),
                            "one crlf at the end": T.rstrip("\n") + "\r\n",
                            "lf only": T}.items():
            with self.subTest(label):
                new, *_ = export.rewrite(text, [E1])
                self.assertEqual(json.loads(new)["catalog"][1], export.entry_object(E1))
                s, n = export.scan(text), export.scan(new)
                run = new[n.items[1][0]:n.items[1][1]]
                if label == "lf only":
                    self.assertNotIn("\r", run)
                else:
                    self.assertNotIn("\n", run.replace("\r\n", ""))
                self.assertEqual(text[s.items[1][1]:], new[n.items[1][1]:])

    def test_an_owned_entry_with_no_category_is_not_current(self):   # final P4
        once, *_ = export.rewrite(T, [E1])
        edited = once.replace('"category": "model-seat",\n      "status": "preferred"', '"status": "preferred"')
        self.assertNotIn('"model-seat"', edited.split('"Moderator seat')[1].split('"A synthetic banned')[0])
        new, _, new_v, old = export.rewrite(edited, [E1])
        self.assertEqual(new_v, "0.3.0")
        self.assertEqual(json.loads(new)["catalog"][1], export.entry_object(E1))
        self.assertTrue(export.bullet("0.2.0", new_v, old, [E1], "2026-11-28").endswith(
            f'"{E1["name"]}": category set to model-seat'))

    def test_bullet_names_a_category_change(self):   # final P2
        b = export.bullet("0.2.0", "0.3.0", [dict(E1, category="lead")], [E1], "2026-11-28")
        self.assertTrue(b.endswith(f'was 0.2.0): "{E1["name"]}": category lead to model-seat'), b)
        self.assertNotIn("reordered", b)
        b = export.bullet("0.2.0", "0.3.0", [dict(E1, category="lead", status="reserved")], [E1], "2026-11-28")
        self.assertIn("category lead to model-seat", b)
        self.assertIn("reserved to preferred", b)

    def test_pack_names_in_messages_stay_one_line(self):   # final P3
        bad = "Peer seat (reference roster, 2026-09,\nforged line\u2028x\x85y)"
        warn = export.stale_warning(bad)
        self.assertEqual(len(warn.splitlines()), 1, warn)
        self.assertIn(repr(bad), warn)
        doc = json.loads(T)
        for label, entry in {"no owner": {"name": bad, "category": "seat-role", "status": "preferred", "notes": "x"},
                             "other owner": {"name": bad, "category": "seat-role", "status": "preferred", "notes": "x",
                                             "owner": "other\ntool"}}.items():
            with self.subTest(label), self.assertRaises(export.PackError) as e:
                export.rewrite(json.dumps(dict(doc, catalog=doc["catalog"] + [entry]), indent=2), [dict(E1, name=bad)])
            self.assertEqual(len(str(e.exception).splitlines()), 1, str(e.exception))
            self.assertIn(repr(bad), str(e.exception))
        foreign = export.foreign_warning(bad, "other\ntool")
        self.assertEqual(len(foreign.splitlines()), 1, foreign)

    def test_an_owner_that_is_not_bw_warns_on_a_roster_name(self):   # final P6: the esc docs once said owner balancewheel
        doc = json.loads(T)
        doc["catalog"] = [c for c in doc["catalog"] if "owner" not in c] + [dict(STALE, owner="balancewheel"),
                                                                             dict(STALE, name="Hand entry", owner="me")]
        self.assertEqual(export.stale_warnings(doc),
                         [export.foreign_warning(STALE["name"], "balancewheel")])
        self.assertIn("owner 'balancewheel' is not bw; bw does not own this entry", export.stale_warnings(doc)[0])
        doc["catalog"].append(dict(STALE, name=STALE["name"].replace("09", "08")))
        self.assertEqual(export.stale_warnings(doc)[1], export.stale_warning(STALE["name"].replace("09", "08")))

    def test_first_export_appends_the_run(self):   # P1: migration from the empty YAML markers
        doc = json.loads(T)
        doc["catalog"] = [c for c in doc["catalog"] if "owner" not in c]
        hand = json.dumps(doc, indent=2) + "\n"
        new, _, new_v, old = export.rewrite(hand, [E1])
        self.assertEqual((new_v, old), ("0.2.0", []))
        self.assertEqual(json.loads(new)["catalog"][-1], export.entry_object(E1))
        self.assertTrue(new.startswith(hand[:export.scan(hand).items[-1][1]].replace('"0.1.0"', '"0.2.0"')))
        empty = json.dumps(dict(doc, catalog=[]), indent=2) + "\n"
        self.assertEqual(json.loads(export.rewrite(empty, [E1])[0])["catalog"], [export.entry_object(E1)])

    def test_no_catalog_key_is_refused(self):
        doc = {k: v for k, v in json.loads(T).items() if k != "catalog"}
        with self.assertRaises(export.PackError) as e:
            export.rewrite(json.dumps(doc), [E1])
        self.assertIn('"catalog": []', str(e.exception))

    def test_an_empty_export_is_refused(self):   # P1
        with self.assertRaises(export.PackError) as e:
            export.rewrite(T, [])
        self.assertEqual(str(e.exception), "no seats or leads to export; nothing written")

    def test_json_str_escapes_like_go(self):
        hostile = 'q " b \\ nl\n tab\t ls\u2028 ps\u2029 del\x7f c1\x85 bell\x07 bs\x08 ff\x0c caf\u00e9 \U0001F600 <&>'
        self.assertEqual(export._json_str(hostile),
                         '"q \\" b \\\\ nl\\n tab\\t ls\\u2028 ps\\u2029 del\x7f c1\x85 bell\\u0007 bs\\b ff\\f café \U0001F600 <&>"')

    def test_duplicate_keys_refused_at_every_depth(self):
        for label, text in {"top": T.replace('"version": "0.1.0",', '"version": "0.1.0",\n  "version": "0.1.0",'),
                            "deep": T.replace('"timeout": 1.5', '"timeout": 1.5, "timeout": 2')}.items():
            with self.subTest(label), self.assertRaises(export.PackError) as e:
                export.load_pack(text)
            self.assertIn("twice", str(e.exception))

    def test_key_sets_are_esc_s(self):   # P4
        cases = {"Version": T.replace('"version": "0.1.0",', '"version": "0.1.0",\n  "Version": "9.9.9",'),
                 "Schema": T.replace('"schema": 2', '"Schema": 2'),
                 "Owner": T.replace('"owner": "bw"', '"Owner": "bw"'),
                 "hand source": T.replace('"notes": "A synthetic hand entry."', '"notes": "x", "source": "y"', 1),
                 "top unknown": T.replace('"schema": 2', '"schema": 2, "extra": 1'),
                 "version in an entry": T.replace('"owner": "bw"', '"owner": "bw", "version": "1.0.0"')}
        for label, bad in cases.items():
            with self.subTest(label), self.assertRaises(export.PackError) as e:
                export.rewrite(bad, [E1])
            if label in ("Version", "Schema", "Owner"):
                self.assertIn("a case variant of", str(e.exception))
        free = T.replace('"command": "true"', '"command": "true", "AnyKey": 1, "anykey": 2')
        self.assertEqual(export.rewrite(free, [E1])[2], "0.2.0")   # keys inside mcp.servers are free

    def test_bad_text_is_a_one_line_refusal(self):   # P3
        cases = {"surrogate in file": T.replace("A synthetic bw entry.", "\\ud800"),
                 "long int": T.replace('"retries": 1e3', '"retries": ' + "9" * 5000),
                 "nan": T.replace('"timeout": 1.5', '"timeout": NaN')}
        for label, bad in cases.items():
            with self.subTest(label), self.assertRaises(export.PackError) as e:
                export.rewrite(bad, [E1])
            self.assertNotIn("\n", str(e.exception))
            if label == "long int":
                self.assertIn("more than 4300 digits", str(e.exception))
        with self.assertRaises(export.PackError):
            export.rewrite(T, [dict(E1, notes="bad \ud800")])

    def test_deep_nesting_is_a_one_line_refusal_or_handled(self):   # P3
        deep = T.replace('"args": []', '"args": ' + "[" * 100000 + "]" * 100000)
        try:
            export.rewrite(deep, [E1])
        except export.PackError as e:   # python before 3.15: the parser gives up with RecursionError
            self.assertNotIn("\n", str(e))
        # any other exception, a RecursionError most of all, fails the test: the explicit stacks in
        # `_check_surrogates` and `scan` must hold at any depth the parser accepts

    def test_parser_recursion_error_is_a_one_line_refusal(self):   # P3, whatever the Python version
        with mock.patch.object(export.json, "loads", side_effect=RecursionError), \
                self.assertRaises(export.PackError) as e:
            export.rewrite(T, [E1])
        self.assertEqual(str(e.exception), "pack.json is nested too deep")

    def test_bad_version_refused(self):   # P6
        doc = json.loads(T)
        for label, v in {"not semver": "0.1", "a number": 1, "prerelease": "0.1.0-rc1",
                         "full-width": "１.２.３", "trailing newline": "0.1.0\n"}.items():
            with self.subTest(label), self.assertRaises(export.PackError):
                export.find_version(dict(doc, version=v))
        with self.assertRaises(export.PackError):
            export.find_version({k: v for k, v in doc.items() if k != "version"})

    def test_owned_run_refusals(self):
        doc = json.loads(T)
        hand, owned, hand2 = doc["catalog"]
        for label, catalog in {"split": [owned, hand, dict(owned, name="B")], "not a list": {},
                               "item not object": [owned, "x"], "owned value not a string": [dict(owned, notes=1)]}.items():
            with self.subTest(label), self.assertRaises(export.PackError):
                d = dict(doc, catalog=catalog)
                export.owned_entries(d, export.find_owned(d))

    def test_an_owned_run_with_one_name_twice_is_refused(self):   # C1
        doc = json.loads(T)
        hand, owned, hand2 = doc["catalog"]
        for name in (owned["name"], "two\nlines"):
            with self.subTest(name=name):
                d = dict(doc, catalog=[hand, dict(owned, name=name), dict(owned, name=name, notes="other"), hand2])
                with self.assertRaises(export.PackError) as cm:
                    export.owned_entries(d, export.find_owned(d))
                msg = str(cm.exception)
                self.assertEqual(msg, f'the catalog entries with "owner": "bw" hold the name {name!r} twice; '
                                      "delete one and run bw pack export again")
                self.assertNotIn("\n", msg)
        text = json.dumps(dict(doc, catalog=[hand, owned, dict(owned), hand2]), indent=2) + "\n"
        with self.assertRaises(export.PackError):
            export.rewrite(text, [E1])

    def test_an_owned_entry_bw_drops_is_removed_and_named(self):
        new, _, _, old = export.rewrite(T, [E1])
        self.assertNotIn("Placeholder (synthetic)", new)
        self.assertIn('removed "Placeholder (synthetic)"', export.bullet("0.1.0", "0.2.0", old, [E1], "2026-11-28"))

    def test_a_changed_owned_category_is_not_current(self):   # P5
        once, *_ = export.rewrite(T, [E1])
        edited = once.replace('"category": "model-seat",\n      "status": "preferred"', '"category": "lead",\n      "status": "preferred"')
        self.assertEqual(export.rewrite(edited, [E1])[2], "0.3.0")

    def test_a_hand_entry_with_a_bw_name_is_refused(self):   # P5: two messages
        clash = dict(E1, name="Moderator seat (synthetic)")
        with self.assertRaises(export.PackError) as e:
            export.rewrite(T, [clash])
        self.assertIn('mark it "owner": "bw"', str(e.exception))
        other = T.replace('"notes": "A synthetic hand entry."', '"notes": "x", "owner": "other-tool"', 1)
        with self.assertRaises(export.PackError) as e:
            export.rewrite(other, [clash])
        self.assertIn("owned by 'other-tool'", str(e.exception))
        self.assertNotIn("mark it", str(e.exception))

    def test_a_stale_bw_looking_entry_warns(self):   # P7
        doc = json.loads(T)
        doc["catalog"].append(dict(STALE))
        self.assertEqual(export.stale_names(doc), [STALE["name"]])
        self.assertEqual(export.stale_names(json.loads(T)), [])

    def test_astral_characters_are_raw_utf8_and_round_trip(self):
        e = dict(E1, notes="emoji \U0001F600 and café")
        new, *_ = export.rewrite(T, [e])
        self.assertIn("\U0001F600", new)
        self.assertEqual(json.loads(new)["catalog"][1]["notes"], e["notes"])

    def test_bump_rule(self):
        num = dict(E1, notes="P. Record ... 3 panels")
        self.assertIsNone(export.bump_kind([E1], [E1]))
        self.assertEqual(export.bump_kind([E1], [num]), "patch")
        self.assertEqual(export.bump_kind([E1], [dict(E1, status="review-required")]), "minor")
        self.assertEqual(export.bump_kind([E1], [dict(E1, name=E1["name"].replace("model-a", "model-a2"))]), "minor")
        self.assertEqual(export.bump_kind([E1], []), "minor")
        self.assertEqual(export.bump_kind([dict(E1, category="lead")], [E1]), "minor")
        self.assertEqual([export.next_version((0, 5, 3), k) for k in ("minor", "patch")], ["0.6.0", "0.5.4"])

    def test_no_change_keeps_text_and_version(self):
        once, *_ = export.rewrite(T, [E1])
        again, old_v, new_v, _ = export.rewrite(once, [E1])
        self.assertEqual((again, new_v), (once, None))

    def test_bullet_names_changes(self):
        b = export.bullet("0.1.0", "0.2.0", [], [E1], "2026-11-22")
        self.assertTrue(b.startswith("- `model-seats` 0.2.0 (2026-11-22,"))
        self.assertIn("added", b)
        self.assertIn(E1["name"], b)

    def test_bullet_says_reordered_when_only_order_changed(self):
        a, b = dict(E1, name="A"), dict(E1, name="B")
        self.assertEqual(export.bump_kind([a, b], [b, a]), "patch")
        self.assertTrue(export.bullet("0.1.0", "0.1.1", [a, b], [b, a], "2026-11-22").endswith("was 0.1.0): entries reordered"))


BW = str(HERE.parent / "bin" / "bw")
GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def commit_all(repo):
    subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
    subprocess.run(["git", "-C", repo, *GIT_ID, "commit", "-qm", "init"], check=True)


def pack_repo(path, text=None, add=True):
    shutil.copytree(FX_DIR, path)
    if text is not None:
        Path(path, "pack.json").write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    if add:
        commit_all(str(path))
    return str(path)


def without_owned(extra=()):
    """The fixture with no owned run: a pack as it reads right after the move from YAML."""
    doc = json.loads(T)
    doc["catalog"] = [c for c in doc["catalog"] if "owner" not in c] + list(extra)
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


class ExportRun(Base):
    def setUp(self):
        super().setUp()
        self.repo = pack_repo(Path(self.tmp) / "esc")
        self.log = os.path.join(self.tmp, "m.jsonl")
        self.cfg = self.make_config(top={"state_dir": self.state, "metrics_log": self.log})
        self.data = self.load([panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)})])

    def pack(self):
        return Path(self.repo, "pack.json")

    def test_export_writes_block_version_bullet_and_event(self):
        r = export.export(self.cfg, self.data, self.repo, self.state, today="2026-11-22")
        text = self.pack().read_text(encoding="utf-8")
        self.assertTrue(r["changed"])
        self.assertEqual(json.loads(text)["version"], "0.2.0")
        self.assertEqual(r["path"], os.path.join(self.repo, "pack.json"))
        self.assertEqual(r["warnings"], [])
        self.assertTrue(Path(self.state, "packs", "model-seats-0.2.0.md").read_text().startswith("- `model-seats` 0.2.0"))
        self.assertEqual([e["type"] for e in store.load(self.log)["events"]][-1], "pack_export")

    def test_dry_run_writes_nothing(self):
        before = self.pack().read_bytes()
        r = export.export(self.cfg, self.data, self.repo, self.state, dry_run=True)
        self.assertTrue(r["diff"])
        self.assertTrue(r["bullet"])
        self.assertEqual(self.pack().read_bytes(), before)
        self.assertFalse(Path(self.state, "packs").exists())
        self.assertFalse(Path(self.log).exists())

    def test_second_export_is_a_no_op(self):
        export.export(self.cfg, self.data, self.repo, self.state)
        commit_all(self.repo)
        r = export.export(self.cfg, self.data, self.repo, self.state)
        self.assertFalse(r["changed"])
        self.assertIsNone(r["new_version"])
        self.assertEqual(r["warnings"], [])

    def refused(self, repo, part, **kw):
        with self.assertRaises(export.PackError) as e:
            export.export(self.cfg, self.data, repo, self.state, **kw)
        self.assertIn(part, str(e.exception))
        return str(e.exception)

    def test_wrong_name_refused(self):
        doc = json.loads(T)
        doc["name"] = "other-pack"
        repo = pack_repo(Path(self.tmp) / "o", json.dumps(doc, indent=2))
        self.refused(repo, "not model-seats")

    def test_wrong_name_message_stays_one_line(self):
        doc = json.loads(T)
        doc["name"] = "other\nforged line"
        repo = pack_repo(Path(self.tmp) / "o2", json.dumps(doc, indent=2))
        msg = self.refused(repo, "name is ")
        self.assertEqual(len(msg.splitlines()), 1, msg)
        self.assertIn(repr("other\nforged line"), msg)

    def test_dirty_file_refused(self):
        self.pack().write_text(T.replace("A synthetic hand entry.", "Edited.", 1), encoding="utf-8")
        self.refused(self.repo, "uncommitted changes")

    def test_untracked_file_refused(self):
        self.refused(pack_repo(Path(self.tmp) / "u", add=False), "not tracked by git")

    def test_ignored_untracked_file_refused(self):
        repo = pack_repo(Path(self.tmp) / "i", add=False)
        Path(repo, ".gitignore").write_text("pack.json\n")
        self.refused(repo, "not tracked by git")

    def test_git_timeout_reported(self):
        self.refused(self.repo, "git timed out", git_rc=lambda d, *a: (124, "", "x"))

    def test_git_config_unreadable_reported(self):
        self.refused(self.repo, "could not be read", git_rc=lambda d, *a: (125, "", "x"))

    def test_not_a_git_checkout_refused(self):
        d = Path(self.tmp) / "plain"
        shutil.copytree(FX_DIR, d)
        self.refused(str(d), "not a git checkout")

    def test_missing_file_refused(self):
        d = Path(self.tmp) / "empty"
        d.mkdir()
        self.refused(str(d), "pack.json")

    def test_symlink_refused(self):
        d = Path(self.tmp) / "sl"
        d.mkdir()
        (d / "real.json").write_text(T, encoding="utf-8")
        os.symlink("real.json", d / "pack.json")
        self.refused(str(d), "symlink")

    def test_bullet_write_failure_leaves_pack_unchanged(self):
        Path(self.state, "packs").write_text("a file")
        before = self.pack().read_bytes()
        with self.assertRaises(OSError):
            export.export(self.cfg, self.data, self.repo, self.state)
        self.assertEqual(self.pack().read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.repo)), [".git", "pack.json", "rules"])

    def test_changed_during_export_refused(self):
        def git_rc(d, *a):
            Path(d, "pack.json").write_text("changed\n")
            return 0, "", ""
        self.refused(self.repo, "changed during the export", git_rc=git_rc)

    def test_a_refusal_after_the_bullet_deletes_it(self):   # plan 9 final review
        def vcs(d, *a):
            Path(d, "pack.json").write_text("changed\n")
            return 0, "", ""
        self.refused(self.repo, "changed during the export", git_rc=vcs)
        self.assertEqual(list(Path(self.state, "packs").glob("*.md")), [])

    def test_a_bom_is_refused(self):
        self.refused(pack_repo(Path(self.tmp) / "bom", "\ufeff" + T), "byte order mark")

    def test_an_old_pack_yaml_is_refused_and_names_esc_0_2_0(self):
        for label, keep_json in {"alone": False, "beside pack.json": True}.items():
            with self.subTest(label):
                repo = pack_repo(Path(self.tmp) / f"old-{keep_json}", add=False)
                if not keep_json:
                    os.unlink(Path(repo, "pack.json"))
                Path(repo, "pack.yaml").write_text("name: model-seats\n")
                commit_all(repo)
                msg = self.refused(repo, "pack.yaml is the old esc manifest")
                self.assertIn("esc 0.2.0", msg)
                self.assertIn("Converting from YAML", msg)

    def test_a_pack_yaml_symlink_is_refused_too(self):
        repo = pack_repo(Path(self.tmp) / "oldlink", add=False)
        os.symlink("pack.json", Path(repo, "pack.yaml"))
        commit_all(repo)
        self.refused(repo, "old esc manifest")

    def test_export_then_export_is_byte_identical_on_disk(self):
        export.export(self.cfg, self.data, self.repo, self.state, today="2026-11-28")
        commit_all(self.repo)
        before = self.pack().read_bytes()
        self.assertFalse(export.export(self.cfg, self.data, self.repo, self.state, today="2026-11-28")["changed"])
        self.assertEqual(self.pack().read_bytes(), before)

    def test_remove_all_then_restore(self):   # P1
        export.export(self.cfg, self.data, self.repo, self.state)
        commit_all(self.repo)
        before = self.pack().read_bytes()
        with mock.patch.object(export, "entries", return_value=[]):
            self.refused(self.repo, "no seats or leads to export")
        self.assertEqual(self.pack().read_bytes(), before)
        self.assertFalse(Path(self.state, "packs", "model-seats-0.3.0.md").exists())
        r = export.export(self.cfg, self.data, self.repo, self.state)   # the run is still there
        self.assertFalse(r["changed"])

    def test_a_bad_file_is_refused_before_any_write(self):   # P3: disk state
        repo = pack_repo(Path(self.tmp) / "sur", T.replace("A synthetic bw entry.", "\\ud800"))
        before = Path(repo, "pack.json").read_bytes()
        self.refused(repo, "lone surrogate", dry_run=True)
        self.assertEqual(Path(repo, "pack.json").read_bytes(), before)
        self.assertFalse(Path(self.state, "packs").exists())

    def test_a_stale_entry_warns_on_the_first_export_only(self):   # P7 and the controller ruling
        repo = pack_repo(Path(self.tmp) / "stale", without_owned([STALE]))
        r = export.export(self.cfg, self.data, repo, self.state, dry_run=True)
        self.assertEqual(len(r["warnings"]), 1)
        self.assertIn(f'catalog entry {STALE["name"]!r} has no "owner": "bw"', r["warnings"][0])

    def test_an_entry_owned_by_another_name_warns_on_the_first_export(self):   # final P6
        repo = pack_repo(Path(self.tmp) / "foreign", without_owned([dict(STALE, owner="balancewheel")]))
        r = export.export(self.cfg, self.data, repo, self.state, dry_run=True)
        self.assertEqual(r["warnings"], [export.foreign_warning(STALE["name"], "balancewheel")])

    def test_mixed_int_and_str_panel_ts_export(self):   # final P5: the same ts rule as bin/bw
        data = self.load([panel("p1", "2026-11-03T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)}),
                          dict(panel("p2", "x", {"alpha": "model-a"}, {"alpha": (2, 0, 0, 0)}), ts=1793491200),
                          panel("p3", None, {"alpha": "model-a"})])
        self.assertEqual([p["id"] for p in export.model_panels(data["panels"], "alpha", "model-a")], ["p3", "p2", "p1"])
        r = export.export(self.cfg, data, self.repo, self.state, dry_run=True)
        self.assertTrue(r["changed"])

    def test_a_hand_roster_entry_beside_an_owned_run_gets_no_warning(self):   # controller ruling
        doc = json.loads(T)
        doc["catalog"].append(dict(STALE))
        repo = pack_repo(Path(self.tmp) / "hand", json.dumps(doc, indent=2) + "\n")
        r = export.export(self.cfg, self.data, repo, self.state)
        self.assertTrue(r["changed"])
        self.assertEqual(r["warnings"], [])
        commit_all(repo)
        r = export.export(self.cfg, self.data, repo, self.state)
        self.assertFalse(r["changed"])
        self.assertEqual(r["warnings"], [])

    def test_a_stale_temp_file_never_blocks_an_export(self):   # g21
        Path(self.repo, f".pack.json.{os.getpid()}.tmp").write_text("stale")
        r = export.export(self.cfg, self.data, self.repo, self.state, git_rc=lambda d, *a: (0, "", ""))
        self.assertTrue(r["changed"])

    def test_mode_is_kept(self):
        os.chmod(self.pack(), 0o600)
        export.export(self.cfg, self.data, self.repo, self.state, git_rc=lambda d, *a: (0, "", ""))
        self.assertEqual(self.pack().stat().st_mode & 0o7777, 0o600)

    def test_event_failure_does_not_undo_the_write(self):
        with mock.patch("store.append", side_effect=OSError("disk")):
            r = export.export(self.cfg, self.data, self.repo, self.state)
        self.assertTrue(r["changed"])
        self.assertEqual(r["event_error"], "OSError")
        self.assertEqual(json.loads(self.pack().read_text(encoding="utf-8"))["version"], "0.2.0")


    def test_privacy_no_target_title_path_or_project_leaks(self):
        canary = "CANARY-7f3a"
        dispute = {"summary": f"{canary}-dsummary", "challenger": "alpha", "winner": "alpha",
                   "proposals": {"alpha": f"{canary}-proposal"}, "reason": f"{canary}-dreason"}
        events = [panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)},
                        target=f"{canary}-target", notes=f"{canary}-note", disputes=[dispute],
                        absent={"beta": f"{canary}-absent"},
                        findings_detail=[{"seat": "alpha", "title": f"{canary}-title", "where": f"/{canary}/x.py:1",
                                          "claim": f"{canary}-claim", "evidence": f"{canary}-evidence",
                                          "ref": f"{canary}-ref", "notes": f"{canary}-fnote",
                                          "verdict": "confirmed", "severity": "major"}]),
                  {"type": "watch", "id": "w1", "kind": "redundant-seat", "target": "alpha", "status": "open",
                   "detail": f"{canary}-wdetail"},
                  {"type": "session", "phase": "start", "session_id": "s1", "lead": "l1", "runtime": "claude-code",
                   "model": "m-lead", "project": f"{canary}-project", "worktree": f"/{canary}",
                   "ts": "2026-11-01T00:00:00Z"},
                  {"type": "usage", "seat": "alpha", "model": "model-a", "dir": f"/{canary}/repo", "ok": True}]
        r = export.export(self.cfg, self.load(events), self.repo, self.state, today="2026-11-22")
        for out in (r["diff"], r["bullet"], self.pack().read_text(), Path(r["bullet_path"]).read_text(),
                    Path(self.log).read_text().splitlines()[-1]):
            self.assertNotIn(canary, out)


class Cli(Base):
    def setUp(self):
        super().setUp()
        self.repo = pack_repo(Path(self.tmp) / "esc")
        self.log = os.path.join(self.tmp, "m.jsonl")
        self.log2 = os.path.join(self.tmp, "m2.jsonl")
        obj = copy.deepcopy(BASE)
        obj.update({"state_dir": self.state, "metrics_log": self.log, "improve": {"panel_logs": [self.log2]}})
        self.config = os.path.join(self.tmp, "cli.json")
        Path(self.config).write_text(json.dumps(obj))
        self.env = {k: v for k, v in os.environ.items() if k != "BALANCEWHEEL_METRICS_LOG"}
        self.env.update(BALANCEWHEEL_CONFIG=self.config, BW_STATE_DIR=self.state)

    def bw(self, *args):
        return subprocess.run([sys.executable, BW, "pack", "export", "--to", self.repo, *args],
                              capture_output=True, text=True, env=self.env)

    def test_cli_dry_run(self):
        before = Path(self.repo, "pack.json").read_bytes()
        r = self.bw("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bw: dry run; nothing written", r.stdout)
        self.assertEqual(Path(self.repo, "pack.json").read_bytes(), before)

    def test_cli_refusal(self):
        Path(self.repo, "pack.json").write_text(T.replace("A synthetic hand entry.", "Edited.", 1), encoding="utf-8")
        r = self.bw()
        self.assertEqual(r.returncode, 1)
        self.assertIn("bw: pack export:", r.stderr)
        self.assertIn("uncommitted changes", r.stderr)

    def test_cli_bad_text_is_one_stderr_line(self):
        Path(self.repo, "pack.json").write_text(T.replace("A synthetic bw entry.", "\\ud800"), encoding="utf-8")
        commit_all(self.repo)
        r = self.bw()
        self.assertEqual(r.returncode, 1)
        lines = r.stderr.splitlines()
        self.assertEqual(len(lines), 1, r.stderr)
        self.assertTrue(lines[0].startswith("bw: pack export:"), r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_cli_warns_on_a_stale_entry(self):
        Path(self.repo, "pack.json").write_text(without_owned([STALE]), encoding="utf-8")
        commit_all(self.repo)
        r = self.bw("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bw: warning: catalog entry 'Peer seat (reference roster, ", r.stderr)

    def test_cli_success_says_paste_commit_and_tag(self):   # final D1 and D3
        store.append(self.log, panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)}))
        r = self.bw()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("re-sign", r.stdout)
        out = r.stdout
        steps = [out.index(s) for s in ("run esc render --stdout", "paste the bullet", "commit both in the esc repo",
                                         "make a new signed tag")]
        self.assertEqual(steps, sorted(steps), "the next steps print in the order to do them")
        readme = (HERE.parent / "README.md").read_text(encoding="utf-8")
        at = readme.index("After an export, do four steps")
        para = " ".join(readme[at:readme.index("\n\n", at)].split())
        found = [para.index(s) for s in ("Run `esc render --stdout`", "Paste the changelog bullet",
                                         "Commit `pack.json` and `CHANGELOG.md`", "Make a new signed tag")]
        self.assertEqual(found, sorted(found), "the README gives the steps in the CLI's order")
        self.assertNotIn("Re-sign", readme)

    def test_cli_success_says_check_with_esc(self):
        r = self.bw()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bw: wrote", r.stdout)
        self.assertIn("run esc render --stdout", r.stdout)

    def test_cli_unchanged(self):
        self.assertEqual(self.bw().returncode, 0)
        commit_all(self.repo)
        r = self.bw()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pack is current at", r.stdout)

    def test_cli_reads_every_log(self):
        store.append(self.log, panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)}))
        for e in (panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)}),
                  panel("p2", "2026-11-05T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 0)}),
                  {"type": "usage", "seat": "beta", "model": "model-b", "ts": "2026-10-07T00:00:00Z", "ok": True},
                  {"type": "watch", "id": "w1", "kind": "redundant-seat", "target": "alpha", "status": "open"}):
            store.append(self.log2, e)
        r = self.bw()
        self.assertEqual(r.returncode, 0, r.stderr)
        text = Path(self.repo, "pack.json").read_text(encoding="utf-8")
        self.assertIn("2 panels", text)  # p2 comes from the second log only; p1 is in both and counts once
        self.assertNotIn("3 panels", text)
        self.assertIn("2026-10", text)  # beta's only usage row is in the second log
        alpha = next(c for c in json.loads(text)["catalog"] if "model-a" in c["name"])
        self.assertEqual(alpha["status"], "review-required")  # the open watch on alpha is in the second log only

    def test_watches_from_two_logs_keep_one_copy_the_latest_change_wins(self):   # plan 9 final review
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("bw_cli_pack", BW)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
        w = {"type": "watch", "id": "w1", "ts": "2026-11-01T00:00:00Z", "kind": "redundant-seat", "target": "alpha",
             "status": "open"}
        store.append(self.log, w)
        store.append(self.log2, w)
        store.append(self.log2, {"type": "watch-update", "watch_id": "w1", "status": "resolved",
                                 "ts": "2026-11-02T00:00:00Z"})
        data = mod._panel_data(cfg.load_config(self.config))
        self.assertEqual([(x["id"], x["status"]) for x in data["watches"]], [("w1", "resolved")])

    def test_a_number_ts_and_a_string_ts_compare(self):   # round 2: logs from other setups
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("bw_cli_pack_ts", BW)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(mod)
        w = {"type": "watch", "id": "w1", "kind": "redundant-seat", "target": "alpha", "status": "open"}
        store.append(self.log, dict(w, ts="2026-11-01T00:00:00Z"))
        store.append(self.log2, dict(w, ts=1793577600))  # 2026-11-02T00:00:00Z as epoch seconds
        store.append(self.log2, {"type": "watch-update", "watch_id": "w1", "status": "resolved", "ts": 1793577700})
        store.append(self.log, panel("p1", "2026-11-03T00:00:00Z", {"alpha": "model-a"}))
        store.append(self.log2, dict(panel("p2", "2026-11-01T00:00:00Z", {"alpha": "model-a"}), ts=1793491200))
        data = mod._panel_data(cfg.load_config(self.config))
        self.assertEqual([(x["id"], x["status"]) for x in data["watches"]], [("w1", "resolved")])
        self.assertEqual([p["id"] for p in data["panels"]], ["p2", "p1"])

    def test_cli_os_error_names_the_failing_path(self):   # g21
        store.append(self.log, panel("p1", "2026-11-01T00:00:00Z", {"alpha": "model-a"}, {"alpha": (1, 0, 0, 1)}))
        Path(self.state, "packs").write_text("a file where the dir goes")
        r = self.bw()
        self.assertEqual(r.returncode, 1)
        self.assertIn(os.path.join(self.state, "packs"), r.stderr)



if __name__ == "__main__":
    unittest.main()

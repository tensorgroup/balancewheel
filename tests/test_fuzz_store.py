"""Seeded randomized tests for metrics/store.py. All data is generated."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "metrics"))
import fuzzing  # noqa: E402
import store  # noqa: E402

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def stamp(i):
    return (BASE + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_records(rng, count):
    recs, panel_ids = [], []
    for i in range(count):
        kind = rng.choice(("panel", "usage", "amend"))
        if kind == "amend" and not panel_ids:
            kind = "panel"
        if kind == "panel":
            pid = f"p{i}"
            panel_ids.append(pid)
            seats = {"alpha": "model-a", "beta": "model-b"}
            recs.append({"type": "panel", "id": pid, "ts": stamp(i), "target": fuzzing.junk_text(rng, 8),
                         "kind": rng.choice(("code", "plan", "design")), "seats": seats,
                         "findings": {"alpha": {"total": rng.randint(0, 5), "confirmed": 1}},
                         "findings_detail": [{"seat": "alpha", "severity": "minor", "title": f"t{i}"}],
                         "disputes": [{"seat": "alpha", "title": f"d{i}"}], "absent": {"beta": "timeout"},
                         "tier": "standard", "rounds": 2, "immediate_agreement": True, "findings_raw": 4,
                         "findings_after_triage": 3, "notes": f"note {i}", "moderator": {"model": "m"}})
        elif kind == "usage":
            recs.append({"type": "usage", "ts": stamp(i), "seat": "alpha", "n": i})
        else:
            recs.append({"type": "panel-amend", "panel_id": rng.choice(panel_ids), "ts": stamp(i),
                         "note": f"n{i}", "findings_raw": rng.randint(0, 9)})
    return recs


def gen(rng, swap=False):
    recs = make_records(rng, rng.randint(2, 9))
    swaps = {}
    for _ in range(rng.randint(1, 2) if swap else 0):
        idx = rng.randrange(len(recs))
        swaps[idx] = fuzzing.swap_types(rng, recs[idx])
    cut = None
    if rng.random() < 0.6:
        cut = rng.randint(1, 30)  # characters kept of the last line
    junk = []
    for _ in range(rng.randint(0, 5)):
        kind = rng.choice(("text", "nul", "list", "str", "num", "null"))
        text = {"nul": "\x00", "list": "[]", "str": '"x"', "num": "123", "null": "null"}.get(kind)
        if text is None:
            text = "x" + fuzzing.junk_text(rng, rng.randint(1, 20)).replace("\n", " ")
        junk.append((rng.randrange(len(recs)), text))
    return {"records": recs, "swaps": swaps, "cut": cut, "junk": junk}


class FuzzStore(fuzzing.FuzzCase):
    def check(self, spec):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "m.jsonl")
            for r in spec["records"]:
                store.append(path, r)
            lines = Path(path).read_text(encoding="utf-8").split("\n")[:-1]
            touched = set(spec["swaps"])
            for idx, obj in spec["swaps"].items():
                lines[idx] = json.dumps(obj, ensure_ascii=False)
            out = [[l, i] for i, l in enumerate(lines)]
            for pos, text in sorted(spec["junk"], key=lambda j: -j[0]):
                out.insert(pos, [text, None])
            bad = len(spec["junk"])
            cut_line = len(spec["records"]) - 1
            body = "\n".join(l for l, _ in out)
            if spec["cut"] is not None:
                touched.add(cut_line)
                last = out[-1][0]
                body = "\n".join(l for l, _ in out[:-1])
                body += ("\n" if len(out) > 1 else "") + last[:min(spec["cut"], len(last) - 1)]
                bad += 1
            else:
                body += "\n"
            Path(path).write_bytes(body.encode("utf-8", errors="replace"))
            post = {"type": "panel", "id": "post", "ts": stamp(10_000), "target": "after", "seats": {"alpha": "m"}}
            store.append(path, post)
            try:
                data = store.load(path)
            except OSError:
                return
            ids = {p["id"] for p in data["panels"]}
            by_id = {p["id"]: p for p in data["panels"]}
            if "post" not in ids:
                self.fail_with(repr(spec), "record appended after the cut line is missing")
            if len(data["warnings"]) < bad:
                self.fail_with(repr(spec), f"{bad} bad lines but {len(data['warnings'])} warnings")
            usage = {json.dumps([u.get("ts"), u.get("n")], sort_keys=True) for u in data["usage"]}
            for i, r in enumerate(spec["records"]):
                if i in touched:
                    continue
                if r["type"] == "panel" and r["id"] not in ids:
                    self.fail_with(repr(spec), f"untouched panel {r['id']} missing")
                if r["type"] == "usage" and json.dumps([r["ts"], r["n"]], sort_keys=True) not in usage:
                    self.fail_with(repr(spec), f"untouched usage record {i} missing")
                if r["type"] == "panel-amend":
                    target = next((k for k, x in enumerate(spec["records"]) if x.get("id") == r["panel_id"]), None)
                    if target is None or target in touched:
                        continue
                    notes = [a["note"] for a in by_id[r["panel_id"]]["amendments"]]
                    if r["note"] not in notes:
                        self.fail_with(repr(spec), f"untouched amendment {r['note']} not folded into {r['panel_id']}")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_store_survives_corruption(self):
        self.each(gen, self.check)

    def test_store_survives_swapped_types(self):
        self.each(lambda rng: gen(rng, swap=True), self.check)


if __name__ == "__main__":
    unittest.main()

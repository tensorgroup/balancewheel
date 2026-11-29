"""Seeded randomized tests for the pack.json scan and splice in packs/export.py. All data is generated."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import fuzzing  # noqa: E402
from lead import paths  # noqa: E402,F401
from packs import export  # noqa: E402

FIXTURE = json.loads((HERE / "fixtures" / "packs" / "model-seats" / "pack.json").read_text(encoding="utf-8"))
E1 = {"name": "Planning seat (reference roster, 2026-11, model-a via codex)", "status": "preferred", "notes": "P. Record ..."}
SEPARATORS = ((",", ":"), (", ", ": "), (",", ": "), (", ", ":"))


def item(rng, owned):
    out = {k: "x" + fuzzing.junk_text(rng, rng.randint(0, 10)) for k in ("name", "category", "status", "notes")}
    if owned:
        out["owner"] = export.OWNER
    return out


def gen(rng):
    keys = list(FIXTURE)
    rng.shuffle(keys)
    count = rng.randint(0, 5)
    run = None
    if count and rng.random() < 0.7:
        start = rng.randrange(count)
        run = (start, rng.randint(start + 1, count))
    catalog = [item(rng, run is not None and run[0] <= i < run[1]) for i in range(count)]
    doc = {}
    for k in keys:
        if k == "mcp":
            doc[k] = {"servers": fuzzing.json_like(rng, 4)}
        elif k == "catalog":
            doc[k] = catalog
        else:
            doc[k] = FIXTURE[k]
    text = json.dumps(doc, indent=rng.choice((None, 0, 1, 2, 4, "\t")), separators=rng.choice(SEPARATORS),
                      ensure_ascii=rng.choice((True, False)))
    if rng.random() < 0.5:
        text = text.replace("\n", "\r\n")
    return {"text": text, "doc": doc, "run": run}


def outside(text, spans):
    """The text with each span cut out, as a list of the pieces between them."""
    pieces, at = [], 0
    for a, b in sorted(spans):
        pieces.append(text[at:a])
        at = b
    return pieces + [text[at:]]


class FuzzPackScan(fuzzing.FuzzCase):
    def check(self, spec):
        text, doc, run = spec["text"], spec["doc"], spec["run"]
        s = export.scan(text)
        if json.loads(text[s.version[0]:s.version[1]]) != doc["version"]:
            self.fail_with(repr(spec), "the version span does not parse to the version")
        if json.loads(text[s.catalog[0]:s.catalog[1]]) != doc["catalog"]:
            self.fail_with(repr(spec), "the catalog span does not parse to the catalog")
        if [json.loads(text[a:b]) for a, b in s.items] != doc["catalog"]:
            self.fail_with(repr(spec), "an item span does not parse to its item")
        if run is None:
            return
        names = [doc["catalog"][i].get("name", "") for i in range(*run)]
        if len(set(names)) != len(names):  # C1: an owned run with one name twice is refused, never spliced
            try:
                export.rewrite(text, [E1])
            except export.PackError as e:
                if "twice" not in str(e) or "\n" in str(e):
                    self.fail_with(repr(spec), f"a repeated owned name gave the wrong refusal: {e}")
                return
            self.fail_with(repr(spec), "an owned run with one name twice was not refused")
        new, _, new_v, _ = export.rewrite(text, [E1])
        if new_v is None:
            self.fail_with(repr(spec), "a changed run did not bump the version")
        try:
            reloaded = json.loads(new)
        except ValueError as e:
            self.fail_with(repr(spec), f"the spliced text is not JSON: {e}")
        if reloaded["catalog"][run[0]] != export.entry_object(E1) or reloaded["version"] != new_v:
            self.fail_with(repr(spec), "the spliced text does not load to the new run and version")
        n = export.scan(new)
        a, b = run
        old_run = (s.items[a][0], s.items[b - 1][1])
        new_run = n.items[a]
        if outside(text, [s.version, old_run]) != outside(new, [n.version, new_run]):
            self.fail_with(repr(spec), "a byte outside the version and the owned run changed")
        if json.loads(new[new_run[0]:new_run[1]]) != export.entry_object(E1):
            self.fail_with(repr(spec), "the new run does not parse to the entry")
        if json.loads(new[n.version[0]:n.version[1]]) != new_v:
            self.fail_with(repr(spec), "the new version span does not hold the new version")

    def test_scan_and_splice(self):
        self.each(gen, self.check)


if __name__ == "__main__":
    unittest.main()

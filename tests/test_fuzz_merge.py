"""Seeded randomized tests for panel/merge.py parsing of seat output. All data is generated."""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from panel import merge  # noqa: E402
import fuzzing  # noqa: E402
import log  # noqa: E402  (merge puts metrics/ on sys.path)

SEVERITY_WORDS = ("critical", "major", "minor", "nit", "MAJOR", "blocker", "", 3, None)


def prose(rng):
    return fuzzing.junk_text(rng, rng.randint(0, 40)).replace("`", "'")


def finding(rng):
    f = {"severity": rng.choice(SEVERITY_WORDS), "where": f"src/mod{rng.randint(0, 9)}.py:{rng.randint(1, 99)}",
         "title": "title " + fuzzing.junk_text(rng, rng.randint(1, 20)), "claim": fuzzing.junk_text(rng, rng.randint(0, 60))}
    roll = rng.random()
    if roll < 0.25:
        f = fuzzing.swap_types(rng, f)
    elif roll < 0.4:
        key = rng.choice(("title", "where", "claim"))
        f[key] = "z" + fuzzing.junk_text(rng, 40) * rng.randint(20, 100)
    return f


def gen(rng):
    count = rng.choice((0, 1, 3, 10, merge.MAX_PER_SEAT - 1, merge.MAX_PER_SEAT, merge.MAX_PER_SEAT + 1,
                        merge.MAX_PER_SEAT + rng.randint(1, 40)))
    findings = [finding(rng) for _ in range(count)]
    if rng.random() < 0.15:
        findings.insert(rng.randint(0, len(findings)), fuzzing.json_like(rng, 2))
    text = prose(rng) + "\n```json\n" + json.dumps(findings, ensure_ascii=rng.random() < 0.5) + "\n```\n" + prose(rng)
    return {"text": text, "count": len(findings)}


class FuzzMerge(fuzzing.FuzzCase):
    def check(self, case):
        entries, lost = merge.parse_detail(case["text"])
        r = repr(case)
        if entries is None:
            self.fail_with(r, "a valid fenced json list was not found")
        if len(entries) > merge.MAX_PER_SEAT:
            self.fail_with(r, f"{len(entries)} kept, over MAX_PER_SEAT")
        limits = {"title": merge.TITLE_CHARS, "where": merge.WHERE_CHARS, "claim": merge.CLAIM_CHARS}
        for e in entries:
            if e["severity"] not in log.SEVERITIES:
                self.fail_with(r, f"severity {e['severity']!r} not in SEVERITIES")
            for k, n in limits.items():
                if not isinstance(e[k], str) or len(e[k]) > n:
                    self.fail_with(r, f"field {k} is not a string within {n} chars")
        for k, v in lost.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                self.fail_with(r, f"lost[{k}] = {v!r} is not an integer >= 0")
        total = len(entries) + lost["skipped_entries"] + lost["truncated"]
        if total != case["count"]:
            self.fail_with(r, f"kept {len(entries)} + lost {lost} != input count {case['count']}")

    def test_parse_detail_bounds_and_accounts(self):
        self.each(gen, self.check)


if __name__ == "__main__":
    unittest.main()

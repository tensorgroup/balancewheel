"""record.py — the guard's decision log: one locked JSONL, written only by bw's own code.

A decision row is the broker's: `decision` is the final decision, `rule_decision` the rules' own, and
`source` says who decided (`rule`, `judge`, `judge-failed`, `judge-skipped`; a legacy row says `gray`).
A mark row is `bw guard review`'s. An outcome row is the broker's, when a client gave up before the
reply (`client-timeout`). All go through append(), which
creates the file 0600 first (store.append alone would create it at the umask). load() folds marks
and outcomes into their decisions (an outcome replaces `outcome` and keeps the first as
`outcome_first`), and reports marks or outcomes whose decision is missing instead of dropping them.
"""
import hashlib
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), "metrics"))
import store  # noqa: E402

FILE = "guard.jsonl"


def path(state_dir):
    return os.path.join(state_dir, FILE)


def append(state_dir, event):
    p = path(state_dir)
    os.makedirs(state_dir, exist_ok=True)
    os.close(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    store.append(p, event)


def append_checked(state_dir, fn, offset=0):
    """store.append_checked on the guard log, created 0600 first (as append() does)."""
    p = path(state_dir)
    os.makedirs(state_dir, exist_ok=True)
    os.close(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
    return store.append_checked(p, fn, offset)


def read_whole(state_dir):
    """(loaded, size) without a lock: the guard log up to its last newline, folded as load() folds it, and
    that byte size. A line still being written is past `size`; append_checked(..., offset=size) sees it."""
    try:
        with open(path(state_dir), "rb") as f:
            data = f.read()
    except FileNotFoundError:
        data = b""
    size = data.rfind(b"\n") + 1
    return fold_events(*store.parse_events(data[:size])), size


def load(state_dir):
    return fold_events(*store.read_events(path(state_dir)))


def fold_events(events, warnings):
    """load()'s fold of parsed events (a caller that read the log under its lock shares it). Each event
    gets `seq`, its index in file order. A decision's `mark` is its latest mark (verdict, sampled, pool,
    ts, seq), and `marks` lists every mark event for it, in order. `partial` is True when the last line
    was cut (a writer died mid-line)."""
    events = [dict(e, seq=i) for i, e in enumerate(events)]
    warnings = list(warnings)
    decisions = [e for e in events if e["type"] == "decision"]
    by_id = {d.get("id"): d for d in decisions}
    marks, orphans = [], []
    for m in (e for e in events if e["type"] == "mark"):
        marks.append(m)
        d = by_id.get(m.get("decision_id"))
        if d is None:
            orphans.append(m)
        else:
            d["mark"] = {"verdict": m.get("verdict"), "sampled": m.get("sampled"), "pool": m.get("pool"),
                         "ts": m.get("ts"), "seq": m["seq"]}
            d.setdefault("marks", []).append(m)
    orphan_outcomes = []
    for o in (e for e in events if e["type"] == "outcome"):
        d = by_id.get(o.get("decision_id"))
        if d is None:
            orphan_outcomes.append(o)
        else:
            d.setdefault("outcome_first", d.get("outcome"))
            d["outcome"] = o.get("outcome")
    errors = [e for e in events if e["type"] == "error"]
    rules = []
    for e in (e for e in events if e["type"] == "rule"):
        why = valid_rule(e)
        if why is None:
            rules.append(e)
        else:  # the id is unchecked log text: repr escapes control characters
            warnings.append("rule event %s: %s" % (repr(e.get("id"))[:40], why))
    partial = any(w.startswith("truncated final line") for w in warnings)
    return {"decisions": decisions, "marks": marks, "orphan_marks": orphans, "orphan_outcomes": orphan_outcomes,
            "errors": errors, "warnings": warnings, "rules": rules, "partial": partial}


_RULE_ID = re.compile(r"[0-9a-f]{12}")


def _strs(v, n=None):
    return isinstance(v, list) and all(isinstance(x, str) for x in v) and (n is None or len(v) == n)


def valid_rule(e):
    """None when `e` is a well-formed learned-rule event (guard learned rules, the design's "Where it
    lives"), else a one-line reason. Part 2's writers pass a numeric `ts`."""
    checks = (
        (e.get("type") == "rule", "type is not rule"),
        (type(e.get("v")) is int and e.get("v") == 1, "v is not 1"),
        (isinstance(e.get("id"), str) and bool(_RULE_ID.fullmatch(e.get("id"))), "id is not 12 hex"),
        (e.get("action") in ("accept", "reject", "forget"), "unknown action"),
        (_strs(e.get("argv")) and bool(e.get("argv")), "argv is not a non-empty list of strings"),
        (isinstance(e.get("project"), str), "project is not a string"),
        (isinstance(e.get("cwd_rel"), str), "cwd_rel is not a string"),
        (_strs(e.get("key"), 2), "key is not two strings"),
        (_strs(e.get("evidence")), "evidence is not a list of strings"),
        # an int is finite (math.isfinite overflows on a huge one); a float must not be inf or nan
        (type(e.get("ts")) is int or (type(e.get("ts")) is float and math.isfinite(e.get("ts"))),
         "ts is not a finite number"),
    )
    return next((why for ok, why in checks if not ok), None)


def policy_digest(protected_branches, deploy_commands):
    blob = json.dumps([sorted(protected_branches or []), sorted(deploy_commands or [])], separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


EVIDENCE_KEY = ("profile", "runtime", "rules_version", "policy_digest", "judge_model", "prompt_hash")


def evidence_key(decision):
    """Evidence about the guard resets when any part of this changes. The runtime version is not a part:
    an update of the lead's CLI changes no rule and no judge."""
    return tuple(decision.get(k) for k in EVIDENCE_KEY)


def is_gray(decision):
    """The rules did not decide this call. A legacy row has source "gray"; it is gray too."""
    return decision.get("source") != "rule"


def rule_decision(decision):
    """The rules' own decision. A legacy row has no rule_decision: its decision was the rules'."""
    return decision.get("rule_decision", decision.get("decision"))

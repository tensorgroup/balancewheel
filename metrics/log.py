#!/usr/bin/env python3
"""log.py — the metrics logger CLI. Every write to the log goes through here or store.append.

  log.py config [--json]              resolved config (JSON)
  log.py config --warnings            only the config's warnings, one per line (exit code unchanged)
  log.py config --get KEY             one top-level path value: state_dir, metrics_log, path, commands_dir,
                                      or bin_dir
  log.py usage --seat S --mode M --dir D --duration N --ok B [--model M] [--reason R]
             [--tokens-in N] [--tokens-out N] [--cost-usd X] [--session-id ID]
  log.py panel [--force] < record.json
  log.py check
  log.py watches
  log.py resolve <id> [--status resolved|dismissed|open] [--note …]
  log.py amend --panel-id <id> < patch.json
"""
import argparse
import io
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as cfgmod  # noqa: E402
import store  # noqa: E402
import watches as watchmod  # noqa: E402

SEVERITIES = ("critical", "major", "minor", "nit")
VERDICTS = ("confirmed", "refuted", "partial", "dropped")
DETAIL_REQUIRED = ("seat", "group", "title", "severity", "verdict")
DISPUTE_REQUIRED = ("summary", "challenger", "proposals", "winner", "reason")
REJECT = (ValueError, TypeError)  # malformed input; TypeError still covers a shape validation missed

PANEL_EPILOG = """\
required fields:
  target                what was reviewed
  kind                  one of the configured roles (see `log.py config`)
  seats                 list of seat ids that took part; each must be a seat in
                        your config, unless --force (an on-demand seat)
  immediate_agreement   true if round 1 agreed with no cross-examination
  findings              per seat: {total, confirmed, refuted, unique}
  findings_detail       one entry per finding, each with:
                          seat, group, title, severity, verdict
                        group ties the same finding across seats: a finding
                        alone in its group is that seat's unique catch.
                        severity: critical | major | minor | nit
                        verdict:  confirmed | refuted | partial | dropped

optional: rounds, disputes, findings_raw, findings_after_triage, tier, absent

`findings` is cross-checked against `findings_detail` and a disagreement is
rejected — unique counts are computed from the detail, never self-reported.
A finding alone in its group but refuted is not a unique catch.

example (seat ids are the shipped example config's; use your own):
  echo '{"target":"PR 42","kind":"review","seats":["astra","flash"],
         "immediate_agreement":false,
         "findings":{"astra":{"total":1,"confirmed":1,"refuted":0,"unique":1},
                     "flash":{"total":0,"confirmed":0,"refuted":0,"unique":0}},
         "findings_detail":[{"seat":"astra","group":"g1","title":"off-by-one",
                             "severity":"major","verdict":"confirmed"}]}' \\
    | log.py panel
"""


def compute_counts(findings_detail):
    groups = {}
    for f in findings_detail:
        groups.setdefault(f["group"], set()).add(f["seat"])
    out = {}
    for f in findings_detail:
        c = out.setdefault(f["seat"], {"total": 0, "confirmed": 0, "refuted": 0, "partial": 0, "unique": 0})
        v = f["verdict"]
        if v == "dropped":
            continue
        c["total"] += 1
        c[v] += 1
        if v == "confirmed" and len(groups[f["group"]]) == 1:
            c["unique"] += 1
    return out


def _fail(msg):
    raise ValueError(msg)


def die(msg):
    """Rejections exit 2 (bad input); unexpected crashes keep Python's exit 1."""
    print(msg, file=sys.stderr)
    sys.exit(2)


def validate_detail(fd, seats):
    """Shared by panel and amend: shape-check every findings_detail entry."""
    if not isinstance(fd, list):
        _fail("findings_detail must be a list")
    for i, f in enumerate(fd):
        if not isinstance(f, dict):
            _fail(f"findings_detail[{i}] must be an object")
        for k in DETAIL_REQUIRED:
            if k not in f:
                _fail(f"findings_detail[{i}] missing {k}")
        if f["severity"] not in SEVERITIES:
            _fail(f"findings_detail[{i}].severity must be one of {SEVERITIES}")
        if f["verdict"] not in VERDICTS:
            _fail(f"findings_detail[{i}].verdict must be one of {VERDICTS}")
        if f["seat"] not in seats:
            _fail(f"findings_detail[{i}].seat {f['seat']!r} is not in seats")


def _is_count(v):
    return isinstance(v, int) and not isinstance(v, bool)


def check_counts(given, computed, seats, force):
    """Compare hand-filled per-seat counts (incl. unique) with counts computed from findings_detail.
    Returns (findings, note): findings are the reconciled counts; note is '' or the forced mismatch text."""
    if not isinstance(given, dict):
        _fail("findings must be an object keyed by seat")
    zero = {"total": 0, "confirmed": 0, "refuted": 0, "partial": 0, "unique": 0}
    mismatches = [f"findings.{s}: seat is not in seats" for s in given if s not in seats]
    findings = {}
    for s in seats:
        g = given.get(s, {})
        if not isinstance(g, dict):
            _fail(f"findings.{s} must be an object")
        c = computed.get(s, dict(zero))
        out = {}
        for k in zero:
            if k in g and not _is_count(g[k]):
                _fail(f"findings.{s}.{k} must be an integer")
            if k in g and g[k] != c[k]:
                mismatches.append(f"{s}.{k}: record says {g[k]}, findings_detail says {c[k]}")
            out[k] = c[k]  # computed is authoritative; a disagreement is either rejected or noted
        findings[s] = out
    if mismatches and not force:
        _fail("findings counts disagree with findings_detail: " + "; ".join(mismatches))
    return findings, ("count_mismatch: " + "; ".join(mismatches)) if mismatches else ""


def merge_findings_patch(existing, given):
    """A findings-only amend on a panel with no findings_detail has nothing to reconcile against;
    merge the patch over the panel's existing normalised counts (per seat, per key) instead of
    replacing the whole per-seat map, so seats the patch doesn't mention keep their counts."""
    if not isinstance(given, dict):
        _fail("findings must be an object keyed by seat")
    merged = {s: dict(c) for s, c in existing.items()}
    for s, counts in given.items():
        if not isinstance(counts, dict):
            _fail(f"findings.{s} must be an object")
        target = dict(merged.get(s) or {k: None for k in store.COUNT_KEYS})
        for k, v in counts.items():
            if k not in store.COUNT_KEYS:
                _fail(f"findings.{s}.{k}: unknown key")
            if not _is_count(v):
                _fail(f"findings.{s}.{k} must be an integer")
            target[k] = v
        merged[s] = target
    return merged


def validate_panel(rec, config, force, panel_id=None):
    if not isinstance(rec, dict):
        _fail("panel record must be a JSON object")
    for k in ("target", "kind", "seats", "immediate_agreement", "findings", "findings_detail"):
        if k not in rec or rec[k] is None:
            _fail(f"panel record missing required field: {k}")
    if not isinstance(rec["target"], str) or not rec["target"].strip():
        _fail("target must be a non-empty string")
    if rec["kind"] not in cfgmod.ROLES:
        _fail(f"kind must be one of {sorted(cfgmod.ROLES)}, got {rec['kind']!r}")
    if not isinstance(rec["immediate_agreement"], bool):
        _fail("immediate_agreement must be true or false")
    if rec.get("rounds") is not None and not _is_count(rec["rounds"]):
        _fail("rounds must be an integer")
    for k in ("findings_raw", "findings_after_triage"):
        v = rec.get(k)
        if v is not None and not (_is_count(v) and v >= 0):
            _fail(f"{k} must be a non-negative integer")
    absent = rec.get("absent")
    if absent is not None and not (isinstance(absent, dict) and all(
            isinstance(k, str) and isinstance(v, str) and v for k, v in absent.items())):
        _fail("absent must be an object of seat -> reason")
    seats_in = rec["seats"]
    if not isinstance(seats_in, (list, dict)) or (not seats_in and not absent):
        _fail("seats must be a non-empty list or object")
    names = list(seats_in)
    if not all(isinstance(s, str) for s in names):
        _fail("seat names must be strings")
    unknown = [s for s in names if s not in config["seats"]]
    if unknown and not force:
        _fail(f"seats not in config: {unknown} (use --force to log an on-demand seat)")
    force_note = f"forced: seats not in config: {unknown}" if unknown else ""
    seats = {}
    for s in names:
        given = seats_in[s] if isinstance(seats_in, dict) else None
        if given is not None and not isinstance(given, str):
            _fail(f"seats.{s}: model must be a string or null")
        seats[s] = given or (config["seats"][s]["model"] if s in config["seats"] else None)
    fd = rec["findings_detail"]
    validate_detail(fd, seats)
    disputes = rec.get("disputes") or []
    if not isinstance(disputes, list):
        _fail("disputes must be a list")
    for i, d in enumerate(disputes):
        if not isinstance(d, dict):
            _fail(f"disputes[{i}] must be an object")
        for k in DISPUTE_REQUIRED:
            if k not in d:
                _fail(f"disputes[{i}] missing {k}")
        for k in ("summary", "challenger", "winner", "reason"):
            if not isinstance(d[k], str):
                _fail(f"disputes[{i}].{k} must be a string")
        if not isinstance(d["proposals"], dict) or not all(
                isinstance(pk, str) and isinstance(pv, str) for pk, pv in d["proposals"].items()):
            _fail(f"disputes[{i}].proposals must be an object of string seat -> string proposal")
    findings, mismatch_note = check_counts(rec["findings"], compute_counts(fd), seats, force)
    notes = rec.get("notes", "") or ""
    if not isinstance(notes, str):
        _fail("notes must be a string")
    for extra in (force_note, mismatch_note):
        if extra:
            notes = (notes + " | " if notes else "") + extra
    rd = rec.get("reads")
    if rd is not None and (not isinstance(rd, list) or not all(isinstance(p, str) for p in rd)):
        _fail("reads must be a list of paths")
    mod = rec.get("moderator")
    if mod is not None:
        if not isinstance(mod, dict) or not all(isinstance(mod.get(k), str) and mod.get(k) for k in ("lead", "runtime", "model")) \
                or not isinstance(mod.get("resolved"), bool):
            _fail("moderator must be an object with lead, runtime, model (strings) and resolved (true/false)")
    out = dict(rec)
    out.update({"type": "panel", "id": panel_id or uuid.uuid4().hex[:8], "ts": store.now_ts(), "seats": seats,
                "findings": findings, "findings_detail": fd, "disputes": disputes,
                "rounds": rec.get("rounds", 1), "notes": notes})
    return out


def _print_watches(new, out=None):
    out = out or sys.stdout
    for w in new:
        print(f"WATCH[{w['kind']}|{w['status']}] {w['detail']} (id {w['id']})", file=out)


def run_check(path, config, only_panel=None, out=None):
    """Append watches the log does not have yet. A watch that already exists but is open and is now
    computed as resolved (e.g. an amend recorded the triage) gets a watch-update instead of a duplicate."""
    new, flipped = [], []
    with store.locked(path):  # read-then-append must be atomic across concurrent `check`/`panel` runs
        data = store.load(path)
        existing = {w["id"]: w["status"] for w in data["watches"]}
        # Watches written by an OLDER logger (no panel_id — the id-formula/panel_id era postdates
        # them) carry ids from a different formula and may hold a truncated target. A panel-scoped
        # watch is the same watch if the kind matches and one target is a prefix of the other, so
        # those never get re-created. A modern watch already carries panel_id and is already keyed
        # by id, so it must NOT suppress a legitimate watch on a later panel with the same target.
        legacy = [(w["kind"], w["target"]) for w in data["watches"]
                  if w["kind"] != "redundant-seat" and w["panel_id"] is None]

        def seen_before(w):
            return any(k == w["kind"] and (t.startswith(w["target"]) or w["target"].startswith(t))
                       for k, t in legacy if t)

        candidates = watchmod.evaluate(data["panels"], config)
        if only_panel:
            candidates = [w for w in candidates if w.get("panel_id") == only_panel or w["kind"] == "redundant-seat"]
        for w in candidates:
            if w["kind"] == "redundant-seat":
                # should_refire is the gate; it already accounts for open watches and the
                # post-dismissal cooldown, so an existing exact id is the only other reason to skip.
                if not watchmod.should_refire(w, data, config):
                    continue
                if w["id"] in existing:
                    continue
                store.append(path, w)
                new.append(w)
                existing[w["id"]] = w["status"]
            elif w["id"] not in existing:
                if seen_before(w):
                    continue
                store.append(path, w)
                new.append(w)
                existing[w["id"]] = w["status"]
            elif existing[w["id"]] == "open" and w["status"] == "resolved":
                store.append(path, {"type": "watch-update", "watch_id": w["id"], "status": "resolved",
                                    "note": "re-evaluated: " + w["detail"]})
                flipped.append(w)
                existing[w["id"]] = "resolved"
    out = out or sys.stdout
    _print_watches(new, out)
    for w in flipped:
        print(f"WATCH[{w['kind']}|resolved] (was open) {w['detail']} (id {w['id']})", file=out)
    open_count = sum(1 for s in existing.values() if s == "open")
    return new, open_count


# The keys `config --get` prints: paths, never a value that can hold a secret.
GET_KEYS = ("state_dir", "metrics_log", "path", "commands_dir", "bin_dir")


def cmd_config(args, config):
    # A skill checks a config with --warnings or --get: the full output can hold a key or a token, and an
    # agent's output is a transcript.
    if args.warnings:
        warnings = config.get("warnings", [])
        print(f"config ok: {len(warnings)} warning(s)")
        for w in warnings:
            print(f"warning: {w}")
        return
    if args.get is not None:
        print(config[args.get])
        return
    print(json.dumps(config, indent=None if args.json else 2))


def _nonneg_int(s):
    v = int(s)
    if v < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return v


def _nonneg_float(s):
    v = float(s)
    if not v >= 0 or v == float("inf"):
        raise argparse.ArgumentTypeError("must be a finite number >= 0")
    return v


def cmd_usage(args, config):
    store.append(store.log_path(config), {
        "type": "usage", "seat": args.seat, "model": args.model, "mode": args.mode, "dir": args.dir,
        "duration_s": args.duration, "ok": args.ok.lower() == "true", "reason": args.reason,
        **{k: v for k, v in (("tokens_in", args.tokens_in), ("tokens_out", args.tokens_out),
                             ("cost_usd", args.cost_usd), ("session_id", args.session_id)) if v is not None},
    })


def cmd_session(args, config):
    if args.phase == "start":
        missing = [k for k in ("worktree", "lead", "runtime", "model", "resolved", "plan") if getattr(args, k) is None]
        if missing:
            die(f"session start needs --{missing[0].replace('_', '-')}")
        ev = {"type": "session", "phase": "start", "project": args.project, "session_id": args.session_id,
              "worktree": args.worktree, "lead": args.lead, "runtime": args.runtime, "model": args.model,
              "resolved": args.resolved == "true", "plan": args.plan}
    else:
        if not args.reason:
            die("session end needs --reason")
        ev = {"type": "session", "phase": "end", "project": args.project, "session_id": args.session_id,
              "reason": args.reason}
    store.append(store.log_path(config), ev)


def _json_arg(name, raw, default=None):
    if raw is None:
        return default
    try:
        v = json.loads(raw)
    except json.JSONDecodeError as e:
        die(f"{name} is not valid JSON: {e}")
    if not isinstance(v, dict):
        die(f"{name} must be a JSON object")
    return v


def cmd_lead(args, config):
    store.append(store.log_path(config), {
        "type": "lead", "project": args.project, "from": _json_arg("--from-json", args.from_json),
        "to": _json_arg("--to-json", args.to_json), "reason": args.reason,
        "quota": _json_arg("--quota-json", args.quota_json, {})})


def cmd_rating(args, config):
    store.append(store.log_path(config), {"type": "rating", "session_id": args.session_id,
                                          "value": args.value, "note": args.note})


def cmd_panel(args, config):
    try:
        rec = json.load(sys.stdin)
    except json.JSONDecodeError as e:
        die(f"panel record is not valid JSON: {e}")
    try:
        rec = validate_panel(rec, config, args.force)
    except REJECT as e:
        die(f"panel record rejected: {e}")
    path = store.log_path(config)
    store.append(path, rec)
    print(f"panel {rec['id']} logged")
    _, open_count = run_check(path, config, only_panel=rec["id"])
    if open_count:
        print(f"{open_count} open watch suggestion(s) — `log.py watches` to list, `log.py resolve <id>` to close")


def cmd_check(args, config):
    new, open_count = run_check(store.log_path(config), config)
    print(f"{len(new)} new watch(es); {open_count} open suggestion(s)")


def cmd_watches(args, config):
    for w in store.load(store.log_path(config))["watches"]:
        note = w["updates"][-1]["note"] if w["updates"] else ""
        print(f"{w['id']}  {(w['ts'] or '')[:10]}  {w['kind']:<18} {w['status']:<9} {w['target'][:48]}{('  — ' + note) if note else ''}")


def cmd_resolve(args, config):
    path = store.log_path(config)
    with store.locked(path):  # read-then-append must be atomic across concurrent resolve/check runs
        known = {w["id"] for w in store.load(path)["watches"]}
        if args.id not in known:
            die(f"unknown watch id {args.id}")
        store.append(path, {"type": "watch-update", "watch_id": args.id, "status": args.status, "note": args.note})
    print(f"watch {args.id} → {args.status}")


def amend_panel(path, config, panel_id, patch, force=False, out=None):
    """Amend one logged panel. Raises ValueError for every bad input; prints nothing itself.
    Returns what run_check returns: (new watches, open watch count)."""
    if not isinstance(patch, dict):
        raise ValueError("patch must be a JSON object")
    allowed = set(store.PANEL_AMENDABLE) | {"note"}
    bad = set(patch) - allowed
    if bad:
        raise ValueError(f"amend may only set {sorted(allowed)}; got {sorted(bad)}")
    for k in ("findings_raw", "findings_after_triage"):
        if k in patch and patch[k] is not None and not (_is_count(patch[k]) and patch[k] >= 0):
            raise ValueError(f"amend {k} must be a non-negative integer")
    with store.locked(path):  # load -> validate -> append must be atomic; run_check locks separately, after
        panels = {p["id"]: p for p in store.load(path)["panels"]}
        if panel_id not in panels:
            raise ValueError(f"unknown panel id {panel_id}")
        seats = list(panels[panel_id]["seats"])
        try:
            if "findings_detail" in patch:
                validate_detail(patch["findings_detail"], seats)
                computed = compute_counts(patch["findings_detail"])
                given = patch.get("findings", {})
                patch["findings"], note = check_counts(given, computed, seats, force)
                if note:
                    patch["notes"] = ((patch.get("notes") or panels[panel_id]["notes"] or "") + " | " + note).strip(" |")
            elif "findings" in patch and panels[panel_id]["findings_detail"]:
                computed = compute_counts(panels[panel_id]["findings_detail"])
                patch["findings"], note = check_counts(patch["findings"], computed, seats, force)
                if note:
                    patch["notes"] = ((patch.get("notes") or panels[panel_id]["notes"] or "") + " | " + note).strip(" |")
            elif "findings" in patch:
                patch["findings"] = merge_findings_patch(panels[panel_id]["findings"], patch["findings"])
        except REJECT as e:
            raise ValueError(f"amend rejected: {e}")
        store.append(path, dict(patch, type="panel-amend", panel_id=panel_id))
    return run_check(path, config, only_panel=panel_id, out=out)


def cmd_amend(args, config):
    path = store.log_path(config)
    try:
        patch = json.load(sys.stdin)
    except json.JSONDecodeError as e:
        die(f"patch is not valid JSON: {e}")
    buf = io.StringIO()  # the "amended" line comes first, then the watch lines
    try:
        amend_panel(path, config, args.panel_id, patch, force=args.force, out=buf)
    except ValueError as e:
        die(str(e))
    print(f"panel {args.panel_id} amended")
    print(buf.getvalue(), end="")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="log.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("config")
    shown = c.add_mutually_exclusive_group()
    shown.add_argument("--json", action="store_true")
    shown.add_argument("--warnings", action="store_true", help="print only the warnings, never the config")
    shown.add_argument("--get", choices=GET_KEYS, metavar="KEY",
                       help="print one path value (%(choices)s), never the rest of the config")
    u = sub.add_parser("usage")
    u.add_argument("--seat", required=True); u.add_argument("--mode", required=True, choices=["new", "resume"])
    u.add_argument("--dir", required=True); u.add_argument("--duration", type=int, required=True)
    u.add_argument("--ok", required=True, choices=["true", "false"])
    u.add_argument("--model", default=None); u.add_argument("--reason", default=None)
    u.add_argument("--tokens-in", type=_nonneg_int, default=None); u.add_argument("--tokens-out", type=_nonneg_int, default=None)
    u.add_argument("--cost-usd", type=_nonneg_float, default=None); u.add_argument("--session-id", default=None)
    # panel and amend take their record as JSON on stdin. That is invisible from a usage
    # line with no positional arguments, so the shape is spelled out here: a cold user's
    # agent runs --help, not the source.
    p = sub.add_parser(
        "panel", help="log a panel record (JSON on stdin)",
        description="Append a panel record, read as JSON on stdin.",
        epilog=PANEL_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--force", action="store_true",
                   help="log despite a findings/findings_detail disagreement")
    sub.add_parser("check"); sub.add_parser("watches")
    r = sub.add_parser("resolve"); r.add_argument("id")
    r.add_argument("--status", default="resolved", choices=list(store.WATCH_STATUSES)); r.add_argument("--note", default="")
    a = sub.add_parser(
        "amend", help="amend a logged panel (JSON patch on stdin)",
        description="Append a panel-amend record, read as a JSON object of fields to "
                    "change on stdin. The log is append-only; the amendment is folded "
                    "in on load rather than rewriting the original line.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--panel-id", required=True); a.add_argument("--force", action="store_true")
    s = sub.add_parser("session", help="a lead session started or ended")
    s.add_argument("--phase", required=True, choices=["start", "end"])
    s.add_argument("--project", required=True); s.add_argument("--session-id", required=True)
    for k in ("--worktree", "--lead", "--runtime", "--model", "--plan"):
        s.add_argument(k, default=None)
    s.add_argument("--resolved", choices=["true", "false"], default=None)
    s.add_argument("--reason", choices=["exit", "switch", "lost"], default=None)
    ld = sub.add_parser("lead", help="the lead for a project changed")
    ld.add_argument("--project", required=True); ld.add_argument("--from-json", default=None)
    ld.add_argument("--to-json", required=True); ld.add_argument("--reason", required=True)
    ld.add_argument("--quota-json", default=None)
    rt = sub.add_parser("rating", help="the user's one-keypress rating of a lead session")
    rt.add_argument("--session-id", required=True); rt.add_argument("--value", required=True, choices=["good", "bad"])
    rt.add_argument("--note", default="")
    args = ap.parse_args(argv)
    try:
        config = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        die(f"config error: {e}")
    {"config": cmd_config, "usage": cmd_usage, "panel": cmd_panel, "check": cmd_check,
     "watches": cmd_watches, "resolve": cmd_resolve, "amend": cmd_amend, "session": cmd_session,
     "lead": cmd_lead, "rating": cmd_rating}[args.cmd](args, config)


if __name__ == "__main__":
    main()

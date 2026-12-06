"""progress.py — the open panels of every worktree, for `bw status` and the cockpit (2026-12-05).

The source is bw's panel state (`state/panels/<key>/<id>/panel.json`), not the registry: a task worktree's
panel, and a panel whose lead has ended, are still shown. Read-only: nothing here takes a lock or writes.
A panel that cannot be read is a row with the state `unreadable`, never an exception. Every panel field
is lead-influenced text, so `lines` escapes it with `safe()`; the cockpit renders rows as text nodes.
"""
import math
import os
import stat

from lead.guard.review import safe
from panel import state as pstate

MAX_KEYS = 200  # worktree keys scanned per call
MAX_READS = 400  # panel.json files read per call in all (ids are random: no id order finds the open ones)
MAX_SEATS = 12  # seats shown per panel
NAME_CHARS = 64
DONE = ("ok",)


def _finite(v) -> bool:
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    except OverflowError:  # an int too large for a float
        return False


def _keys(state) -> tuple:
    """(the worktree keys to scan, whether more were cut)."""
    root = os.path.join(state, "panels")
    try:
        st = os.lstat(root)
    except OSError:
        return [], False
    if not stat.S_ISDIR(st.st_mode):
        return [], False
    try:
        names = os.listdir(root)
    except OSError:
        return [], False
    keys = sorted(n for n in names if pstate.KEY.fullmatch(n))
    return keys[:MAX_KEYS], len(keys) > MAX_KEYS


def seat_status(name, entry, asks) -> str:
    """One seat's word: `answering` while an ask for it is queued or running, else from its own status."""
    if any(isinstance(a, dict) and a.get("seat") == name and a.get("state") in pstate.ASK_OPEN for a in asks):
        return "answering"
    entry = entry if isinstance(entry, dict) else {}
    status = entry.get("status")
    if not isinstance(status, str):
        return "pending"
    if status == "running":
        return "running"
    if status in DONE:
        return "done"
    if status == "absent":
        reason = entry.get("reason")
        return f"absent ({reason[:80]})" if isinstance(reason, str) and reason else "absent"
    return "pending"


def _row(key, pid, panel, now) -> dict:
    seats = panel.get("seats") if isinstance(panel.get("seats"), dict) else {}
    if not seats and isinstance(panel.get("roster"), list):  # a queued panel: its seats are not set up yet
        seats = {n: {} for n in panel["roster"] if isinstance(n, str)}
    asks = [a for a in panel.get("asks") or [] if isinstance(a, dict)] if isinstance(panel.get("asks"), list) else []
    created = panel.get("created")
    elapsed = max(0.0, now - created) if _finite(created) and _finite(now - created) else None
    worktree = panel.get("worktree")
    return {"key": key, "id": pid, "worktree": worktree if isinstance(worktree, str) else None,
            "checkpoint": panel.get("checkpoint") if isinstance(panel.get("checkpoint"), str) else None,
            "state": panel.get("state"), "elapsed_s": elapsed,
            "seats": [[str(n)[:NAME_CHARS], seat_status(n, e, asks)] for n, e in list(seats.items())[:MAX_SEATS]]}


def rows(state, now) -> list:
    """The open panels (queued, running, ready) of every worktree, oldest key first, and a row with the state
    `unreadable` for a panel or a worktree's panel dir that cannot be read."""
    out, reads = [], 0
    keys, cut = _keys(state)
    more = {"key": None, "id": None, "state": "not all shown"}
    for key in keys:
        ids = pstate.panel_ids(state, key)
        if ids is None:
            out.append({"key": key, "id": None, "state": "unreadable"})
            continue
        for pid in ids:
            if reads >= MAX_READS:
                out.append(more)
                return out
            reads += 1
            try:
                panel = pstate.load(state, key, pid)
            except (OSError, ValueError, RecursionError):
                panel = None
            if not isinstance(panel, dict):
                out.append({"key": key, "id": pid, "state": "unreadable"})
            elif panel.get("state") in pstate.OPEN:
                out.append(_row(key, pid, panel, now))
    if cut:
        out.append(more)
    return out


def escaped(rs) -> list:
    """The rows with every text field through `safe()` (the cockpit's JSON: text, never markup)."""
    out = []
    for r in rs:
        e = {k: (safe(v) if isinstance(v, str) else v) for k, v in r.items() if k != "seats"}
        if "seats" in r:
            e["seats"] = [[safe(n), safe(s)] for n, s in r["seats"]]
        out.append(e)
    return out


def _elapsed(s) -> str:
    if s is None:
        return "?"
    s = int(s)
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


def _home(path) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def lines(rs) -> list:
    """`bw status` lines: one per row, every panel field escaped."""
    out = []
    for r in rs:
        if r["state"] == "not all shown":
            out.append("  (more panel state than bw status reads; not all shown)")
            continue
        if r["state"] == "unreadable":
            what = f"panel {safe(r['id'])}" if r.get("id") else "panels"
            out.append(f"  {what} of worktree {safe(r['key'])}: unreadable")
            continue
        seats = ", ".join(f"{safe(n)}: {safe(s)}" for n, s in r["seats"]) or "no seats"
        where = safe(_home(r["worktree"])) if r.get("worktree") else safe(r["key"])
        out.append(f"  {safe(r['id'])} {safe(r.get('checkpoint') or '?')} {safe(r['state'])} {_elapsed(r['elapsed_s'])}"
                   f" in {where} · {seats}")
    return out

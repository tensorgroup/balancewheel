"""turns.py — who led last: the facts `rotation.with_turns` orders a profile's `lead_share` by.

One small file per lead under the state dir's `turns/`, written when `bw lead` chooses that lead. It is
written before the launch, so a lead that cannot start (no binary, no verified containment) has used its
turn and does not block the leads after it. One file per lead: starts in two worktrees never overwrite
each other's turn.

`reserve` keeps the lead `bw start` announced for the `bw lead` it opens in that worktree, so a start in
another worktree between the two does not change it. It is used once, and only for a short time.

Nothing here raises: a turn that cannot be read counts as never started, and a write returns False.
"""
import hashlib
import os
import time

from .paths import read_json, write_json_atomic

RESERVED_FOR_S = 15 * 60


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _path(state, kind, name):  # hashed: a lead name is free text
    return os.path.join(state, "turns", f"{kind}-{hashlib.sha256(name.encode('utf-8', 'replace')).hexdigest()[:16]}.json")


def _write(path, obj):
    try:
        write_json_atomic(path, obj)
        return True
    except OSError:
        return False


def read(state, leads):
    """{lead: when bw last chose it} for the named leads; a lead with no readable turn is absent."""
    out = {}
    for name in leads:
        rec = read_json(_path(state, "lead", name))
        if isinstance(rec, dict) and rec.get("lead") == name and _num(rec.get("at")):
            out[name] = rec["at"]
    return out


def record(state, lead, now=None):
    return _write(_path(state, "lead", lead), {"lead": lead, "at": time.time() if now is None else now})


def reserve(state, worktree_key, lead, now=None):
    return _write(_path(state, "next", worktree_key), {"lead": lead, "at": time.time() if now is None else now})


def take(state, worktree_key, now=None):
    """The lead reserved for this worktree, or None. The reservation is gone after this call."""
    now = time.time() if now is None else now
    path = _path(state, "next", worktree_key)
    rec = read_json(path)
    try:
        os.unlink(path)
    except OSError:
        pass
    if isinstance(rec, dict) and isinstance(rec.get("lead"), str) and _num(rec.get("at")) and 0 <= now - rec["at"] <= RESERVED_FOR_S:
        return rec["lead"]
    return None

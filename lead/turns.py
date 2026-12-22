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


def _path(state, kind, name):  # hashed: a lead name is free text
    return os.path.join(state, "turns", f"{kind}-{hashlib.sha256(name.encode('utf-8', 'replace')).hexdigest()[:16]}.json")


def _write(path, obj):
    try:
        write_json_atomic(path, obj)
        return True
    except OSError:
        return False


def _read(path, now, oldest=float("-inf")):
    """(lead, at) from a turn file written between `oldest` and `now`, else (None, None). A time in the future (a
    clock that was ahead) would keep its lead last, so it does not count."""
    try:
        rec = read_json(path)
    except RecursionError:  # a damaged file nested too deep to parse
        return None, None
    if not isinstance(rec, dict) or not isinstance(rec.get("lead"), str):
        return None, None
    at = rec.get("at")
    if not isinstance(at, (int, float)) or isinstance(at, bool) or not oldest <= at <= now:  # NaN fails too
        return None, None
    return rec["lead"], at


def read(state, leads, now=None):
    """{lead: when bw last chose it} for the named leads; a lead with no readable turn is absent."""
    now = time.time() if now is None else now
    out = {}
    for name in leads:
        lead, at = _read(_path(state, "lead", name), now)
        if lead == name:
            out[name] = at
    return out


def record(state, lead, now=None):
    return _write(_path(state, "lead", lead), {"lead": lead, "at": time.time() if now is None else now})


def reserve(state, worktree_key, lead, now=None):
    return _write(_path(state, "next", worktree_key), {"lead": lead, "at": time.time() if now is None else now})


def take(state, worktree_key, now=None):
    """The lead reserved for this worktree, or None. The reservation is gone after this call."""
    now = time.time() if now is None else now
    path = _path(state, "next", worktree_key)
    lead, _ = _read(path, now, now - RESERVED_FOR_S)
    try:
        os.unlink(path)
    except OSError:
        pass
    return lead

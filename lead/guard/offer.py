"""offer.py — `bw start`'s short guard review: a few unmarked decisions, asked for at most once a day.

The offer runs on a terminal only, before the lead opens, and Enter skips it. It builds the evidence
that the gate counts: two sampled allows (at least half judge allows) before promotion, and at least
two stops after it. With no judge model there is no offer: no mark can lead to promotion.
Only bw writes `state_dir/guard-offer.json` (`{profile: {"ts"}}`), under an flock.
"""
import fcntl
import os
import random

from ..paths import guarded, read_json, write_json_atomic
from . import gate, judge_model, record, review

FILE = "guard-offer.json"
DAY_S, WEEK_S = 86400, 7 * 86400
BEFORE, AFTER = 5, 3  # decisions offered: under the gate's counts, and while acting


def path(state):
    return os.path.join(state, FILE)


def last_offer(state, profile):
    data = read_json(path(state), {})
    entry = data.get(profile) if isinstance(data, dict) else None
    ts = entry.get("ts") if isinstance(entry, dict) else None
    return ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None


def record_offer(state, profile, now):
    os.makedirs(state, exist_ok=True)
    fd = os.open(path(state) + ".lock", os.O_RDONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = read_json(path(state), {})
        data = data if isinstance(data, dict) else {}
        data[profile] = {"ts": now}
        write_json_atomic(path(state), data)
    finally:
        os.close(fd)


def _offers(config, profile, runtime):
    """False when no mark can lead to promotion: a profile pinned shadow, or no judge for the runtime."""
    return gate.pin(config, profile) != "shadow" and bool(judge_model(config, runtime))


def due(config, state, profile, summary, mode, pending, now, needs_marks=False, runtime=None):
    """How many decisions to offer now: 0 for none. `needs_marks`: an evidence demotion on this key
    still waits for its new marks, so the offer goes on after the gate's counts hold."""
    runtime = runtime or first_runtime(config, profile)
    if pending <= 0 or runtime is None or not _offers(config, profile, runtime):
        return 0
    last = last_offer(state, profile)
    if mode == "acting":
        n, gap = AFTER, WEEK_S
    elif (summary["reviewed"] < review.MIN_REVIEWED or summary["sampled_allows"] < review.MIN_SAMPLED
          or summary["judge_sampled_allows"] < gate.MIN_JUDGE_ALLOWS or needs_marks):
        n, gap = BEFORE, DAY_S
    else:
        return 0
    return n if last is None or now - last >= gap else 0


def first_runtime(config, profile):
    """The runtime of the first guarded lead in the profile's lead_order whose runtime has a judge, else None:
    marks on a runtime with no judge cannot lead to promotion."""
    for lname in ((config.get("profiles") or {}).get(profile) or {}).get("lead_order", []):
        lead = (config.get("leads") or {}).get(lname)
        if lead and guarded(lead) and judge_model(config, lead["runtime"]):
            return lead["runtime"]
    return None


def maybe_offer(config, state, profile, stdin, out, now, rng=None):
    if not (stdin.isatty() and out.isatty()):
        return
    runtime = first_runtime(config, profile)
    if runtime is None or not _offers(config, profile, runtime):  # before the log is read
        return
    rng = rng or random.SystemRandom()
    key = gate.current_key(config, profile, runtime)
    decisions = record.load(state)["decisions"]
    entry = gate.read(state, profile, runtime)
    mode = entry.get("mode") if entry else "shadow"
    acting = mode == "acting"
    dem = gate.last_evidence_demotion(entry, key)
    needs_marks = dem is not None and review.summary(decisions, key, since=dem["ts"])["marked_since"] < gate.MIN_NEW_MARKS
    # a learned rule's false allow waits for new marks too (its own cooldown), demotion or not
    needs_marks = needs_marks or any(d.get("source") == "learned" for d in review.false_allows(decisions, key, now))
    pending = len(review.offer_pick(decisions, key, AFTER if acting else BEFORE, acting, rng))
    n = due(config, state, profile, review.summary(decisions, key, now=now), mode, pending, now, needs_marks=needs_marks,
            runtime=runtime)
    if not n:
        return
    items = review.offer_pick(decisions, key, n, acting, rng)
    out.write(f"review {len(items)} guard decisions now? [y/N] ")
    out.flush()
    answer = stdin.readline().strip().lower()
    record_offer(state, profile, now)
    if answer in ("y", "yes"):
        review.run(state, stdin=stdin, out=out, rng=rng, items=items, key=key)

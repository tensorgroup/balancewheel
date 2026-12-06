"""review.py — audit of the guard's decisions: stops and sampled allows, per evidence key.

`--remark <id>` marks a marked decision again: the latest mark counts, so a wrong mark can be corrected.
Evidence is only ever counted within one evidence key (profile, runtime, rules version, policy digest,
judge model, prompt hash); marks made under another key count nowhere. Review reads the final
decision: a judge allow is sampled as an allow. Self-test decisions are
never evidence. Pure functions plus run(), which reads verdicts line by line from a stream.
"""
import calendar
import json
import os
import random
import sys
import textwrap
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
from lead.guard import any_judge, judge_model, record  # noqa: E402
from lead.paths import read_json  # noqa: E402

MIN_REVIEWED, MIN_SAMPLED, MAX_FALSE_STOP = 50, 20, 0.10
COOLDOWN_S = 7 * 86400  # after an evidence demotion, and after a learned false allow (its own clock)
MIN_NEW_MARKS = 5
# whole words only: "really not sure" must not become "right", nor "what?" "wrong"
VERDICTS = {"r": "r", "right": "r", "w": "w", "wrong": "w", "s": "s", "skip": "s", "q": "q", "quit": "q"}


def safe(value):
    """A lead-originated string with every control and format character (bidi overrides, zero-width) shown as an escape (a lead must not
    be able to repaint the terminal the user marks decisions on). A backslash is doubled, so an escape
    the lead typed never prints like a real control character. Other printable text is unchanged."""
    out = []
    for ch in str(value):
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")  # a typed backslash-x-1-b must never print like a real ESC
        elif o < 0x20 or o == 0x7f or 0x80 <= o < 0xa0 or ch in "\u2028\u2029" or unicodedata.category(ch) == "Cf":
            out.append({9: "\\t", 13: "\\r"}.get(o) or (f"\\x{o:02x}" if o < 0x100 else f"\\u{o:04x}"))
        else:
            out.append(ch)
    return "".join(out)


def real(decisions):
    return [d for d in decisions if not d.get("self_test")]


def of_key(decisions, key):
    return [d for d in real(decisions) if record.evidence_key(d) == key]


OFFER_ALLOWS = 2  # sampled allows in each offer before promotion: 20 sampled allows in about 10 offers


def allowed(d):
    """True if the call ran: an allow, except an acting allow whose client gave up before the reply
    (outcome client-timeout), which stopped the call."""
    return d.get("decision") == "allow" and not (d.get("mode") == "acting" and d.get("outcome") == "client-timeout")


def learned_allow(d):
    """A call that a learned rule matched and that is not a stop of the judge: a rule-shadow judge allow
    (`learned_shadow`), or any acting rule's row (source `learned`), a client-timeout one included (the
    client gave up; no verdict stopped it). The random sample and the gate's minimums leave these out."""
    return d.get("source") == "learned" or (allowed(d) and bool(d.get("learned_shadow")))


def _pools(decisions, key):
    """(stops, judge allows, other allows) among the unmarked decisions under `key`. A stop of a learned
    match stays a stop; learned allows are in neither allow pool (they have their own, in pick())."""
    mine = [d for d in of_key(decisions, key) if "mark" not in d]
    return ([d for d in mine if not allowed(d) and not learned_allow(d)],
            [d for d in mine if allowed(d) and not learned_allow(d) and d.get("source") == "judge"],
            [d for d in mine if allowed(d) and not learned_allow(d) and d.get("source") != "judge"])


def _sample_allows(judged, others, k, rng):
    """`k` allows, stratified: at least half are judge allows while there are some, so the gate's
    judge-allow condition can be met; the rest are the other allows, then judge allows again."""
    n_judge = min(len(judged), max((k + 1) // 2, k - len(others)))
    n_other = min(len(others), k - n_judge)
    return [dict(d, sampled=True) for d in rng.sample(judged, n_judge) + rng.sample(others, n_other)]


def pick(decisions, key, recent, sample, rng, states=None):
    """The recent stops and a stratified random sample of allows; then, with `states` (learn.fold's
    result for `key`), one rule-shadow pick per rule still in shadow and one learned pick, each tagged
    with its pool. No row twice."""
    stops, judged, others = _pools(decisions, key)
    out = [dict(d) for d in (stops[-recent:] if recent > 0 else [])]
    out += _sample_allows(judged, others, sample, rng)
    seen = {d.get("id") for d in out}
    mine = [d for d in of_key(decisions, key) if "mark" not in d and learned_allow(d) and d.get("id") not in seen]
    for st in (states or {}).values():
        if st.state != "shadow":
            continue
        pool = [d for d in mine if d.get("learned_shadow") == st.id and d.get("source") == "judge"
                and type(d.get("judge_attempts")) is int and d["judge_attempts"] >= 1 and d.get("id") not in seen]
        if pool:
            d = rng.choice(pool)
            seen.add(d.get("id"))
            out.append(dict(d, sampled=True, pool="shadow"))
    pool = [d for d in mine if d.get("source") == "learned" and allowed(d) and d.get("id") not in seen]
    if pool:
        out.append(dict(rng.choice(pool), sampled=True, pool="learned"))
    return out


def offer_pick(decisions, key, n, acting, rng):
    """`n` unmarked decisions for `bw start`'s short review. Before promotion OFFER_ALLOWS are sampled
    allows and the rest are the most recent stops. After promotion at least two are stops (the guard
    now acts, so what it blocked matters most) and the rest are sampled allows. The allows are
    stratified as pick() does them. A pool too short on one side is filled from the other."""
    stops, judged, others = _pools(decisions, key)
    n_allows = len(judged) + len(others)
    want_allows = n - min(n, 2) if acting else min(n, OFFER_ALLOWS)
    take_allows = min(n_allows, want_allows)
    take_stops = min(len(stops), n - take_allows)
    take_allows = min(n_allows, n - take_stops)  # a short stop pool is filled with more allows
    out = [dict(d) for d in (stops[-take_stops:] if take_stops else [])]
    return out + _sample_allows(judged, others, take_allows, rng)


def _split(items):
    by = {}
    for d in items:
        s = d.get("source") or "unknown"
        by[s] = by.get(s, 0) + 1
    return by


def epoch(ts):
    """A row's ts in epoch seconds: store.append writes `YYYY-MM-DDTHH:MM:SSZ`; a number passes through.
    Anything else is 0 (never after a demotion)."""
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        return float(ts)
    try:
        return calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return 0.0


def _settled(d, ds, now):
    """True for an acting learned rule's allow marked wrong, once its own cooldown has passed: COOLDOWN_S
    since the wrong mark and MIN_NEW_MARKS marks made after it. The mark revoked the rule, so the part of
    the guard that erred is gone (the design's "Revoked rules and the gate")."""
    if now is None or d.get("source") != "learned":
        return False
    t = epoch(d["mark"].get("ts"))
    if t <= 0:  # no readable time on the wrong mark: it never settles
        return False
    # the marks that count are the ones the gate's minimums count: learned allows are left out
    # later in file order (marks in the same second as the wrong mark count); old folds without seq use ts
    seq = d["mark"].get("seq")
    later = sum(1 for x in ds if "mark" in x and not learned_allow(x)
                and (x["mark"].get("seq", -1) > seq if isinstance(seq, int) else epoch(x["mark"].get("ts")) > t))
    return now - t >= COOLDOWN_S and later >= MIN_NEW_MARKS


def false_allows(decisions, key, now=None):
    """The sampled allows under `key` whose latest mark is `wrong`, learned allows included (a rule-shadow
    judge allow marked wrong is a judge false allow). An acting learned rule's false allow drops out after
    its own cooldown; with no `now` nothing drops out."""
    ds = of_key(decisions, key)
    return [d for d in ds if "mark" in d and d["mark"].get("sampled")
            and allowed(d) and d["mark"].get("verdict") == "wrong" and not _settled(d, ds, now)]


def summary(decisions, key, since=None, now=None):
    """Counts under one evidence key. `since` (epoch seconds) adds `marked_since`: decisions marked after it.
    Learned allows (rule shadow and acting) count only as false allows: they cannot fill a minimum."""
    ds = [d for d in of_key(decisions, key) if not learned_allow(d)]
    marked = [d for d in ds if "mark" in d]
    stops = [d for d in marked if not allowed(d)]
    sampled = [d for d in marked if d["mark"].get("sampled") and allowed(d)]
    false_stops = [d for d in stops if d["mark"].get("verdict") == "wrong"]
    wrong_allows = false_allows(decisions, key, now)
    gray = sum(1 for d in ds if record.is_gray(d))
    groups = {"reviewed": marked, "sampled_allows": sampled, "false_stops": false_stops,
              "stops_reviewed": stops, "false_allows": wrong_allows}
    out = {k: len(v) for k, v in groups.items()}
    out["by_source"] = {k: _split(v) for k, v in groups.items()}
    out["judge_sampled_allows"] = sum(1 for d in sampled if d.get("source") == "judge")
    out["marked_since"] = sum(1 for d in marked if epoch(d["mark"].get("ts")) > since) if since is not None else 0
    out["decisions"] = len(ds)
    out["gray_share"] = gray / len(ds) if ds else 0.0
    return out


def promotion_line(s, conditions=None):
    """What acting needs. Given the gate's conditions, it names each one and whether it holds."""
    if conditions is not None:
        word = {True: "ok", False: "open", None: "unknown"}
        return "acting needs " + "; ".join(f"{c.name} {word[c.ok]} ({c.detail})" for c in conditions)
    rate = s["false_stops"] / s["stops_reviewed"] * 100 if s["stops_reviewed"] else 0.0
    return (f"acting needs ≥{MIN_REVIEWED} reviewed ({s['reviewed']}), ≥{MIN_SAMPLED} sampled allows "
            f"({s['sampled_allows']}), <{int(MAX_FALSE_STOP * 100)}% false stops ({rate:.0f}%), "
            f"and a clean `bw guard eval` (v1)")


def keys(decisions):
    """Evidence keys with real decisions, most recent first."""
    seen = []
    for d in reversed(real(decisions)):
        k = record.evidence_key(d)
        if k not in seen:
            seen.append(k)
    return seen


def select_key(decisions, profile=None):
    for k in keys(decisions):
        if profile is None or k[0] == profile:
            return k
    return None


def key_label(key):
    return "profile={} runtime={} rules={} policy={} judge={} prompt={}".format(*key)


def show(d, out, n, total):
    tag = "allow (sampled)" if d.get("sampled") else d.get("decision")
    print(f"--- {n}/{total}  id={d['id']}", file=out)
    print(safe(f"runtime={d.get('runtime')} tool={d.get('tool')} decision={tag} "
               f"source={d.get('source')} rule={d.get('rule')} outcome={d.get('outcome')}"), file=out)
    print("call:", file=out)
    for line in str(d.get("call", "")).split("\n") or [""]:
        print(textwrap.fill(safe(line), 100, initial_indent="  ", subsequent_indent="  ",
                            break_long_words=True, replace_whitespace=False) or "  ", file=out)
    print(safe(f"reason: {d.get('reason')}"), file=out)
    if d.get("judge_reason"):
        print(safe(f"judge: {d.get('judge_reason')}"), file=out)


def print_summary(decisions, key, out):
    s = summary(decisions, key, now=time.time())
    print(safe(f"summary for {key_label(key)}"), file=out)
    print(f"  reviewed {s['reviewed']} · sampled allows {s['sampled_allows']} · stops reviewed "
          f"{s['stops_reviewed']} · false stops {s['false_stops']} · false allows {s['false_allows']} "
          f"· gray share {s['gray_share'] * 100:.0f}%", file=out)
    for k, by in s["by_source"].items():
        if by:
            print(f"  {k} by source: " + ", ".join(f"{a}={b}" for a, b in sorted(by.items())), file=out)
    print(promotion_line(s), file=out)


def _ask(stdin, out):
    """One verdict letter from the user; EOF is `q`, and an unknown answer asks again."""
    while True:
        print("[r]ight [w]rong [s]kip [q]uit> ", end="", file=out, flush=True)
        line = stdin.readline()
        if line == "":  # EOF behaves like q; a blank line is just a line
            return "q"
        ans = VERDICTS.get(line.strip().lower())
        if ans:
            return ans
        print("", file=out)


def remark(state_dir, decision_id, stdin=None, out=None):
    """`bw guard review --remark <id>`: mark an already marked decision again, to correct a wrong mark.
    The new mark replaces the old one (load() folds the latest), keeps its `sampled` flag, and counts
    as a new mark. The gate reads it at the next lead start."""
    stdin, out = stdin or sys.stdin, out or sys.stdout
    d = next((d for d in real(record.load(state_dir)["decisions"]) if d.get("id") == decision_id), None)
    if d is None:
        print(safe(f"bw: no guard decision {decision_id}"), file=sys.stderr)
        return 2
    if "mark" not in d:
        print(safe(f"bw: decision {decision_id} has no mark yet; run `bw guard review`"), file=sys.stderr)
        return 2
    key = record.evidence_key(d)
    print(safe(f"re-marking a decision under {key_label(key)}; its mark is {d['mark'].get('verdict')}"), file=out)
    sampled = bool(d["mark"].get("sampled"))
    show(dict(d, sampled=sampled), out, 1, 1)
    ans = _ask(stdin, out)
    print("", file=out)
    if ans in ("r", "w"):
        m = {"type": "mark", "decision_id": d["id"], "verdict": "right" if ans == "r" else "wrong",
             "sampled": sampled, "remark": True}
        if d["mark"].get("pool"):  # a pool pick stays a pool pick (learned rules): the gate leaves it out
            m["pool"] = d["mark"]["pool"]
        record.append(state_dir, m)
    else:
        print("not re-marked", file=out)
    print_summary(record.load(state_dir)["decisions"], key, out)
    return 0


def run(state_dir, profile=None, recent=20, sample=5, list_only=False, stdin=None, out=None, rng=None,
        items=None, key=None, outcome=None):
    """`items` (with `key`) reviews exactly those decisions under that evidence key: the start offer.
    `outcome` (a dict), when given, gets the reviewed `key` and `quit` (True when the user answered q)."""
    outcome = {} if outcome is None else outcome
    stdin, out = stdin or sys.stdin, out or sys.stdout
    rng = rng or random.SystemRandom()
    loaded = record.load(state_dir)
    for m in loaded["orphan_marks"]:
        print(safe(f"bw: ignoring an orphan mark (no decision {m.get('decision_id')})"), file=sys.stderr)
    for w in loaded["warnings"]:
        print(safe(f"bw: guard log: {w}"), file=sys.stderr)
    if items is None:
        key = select_key(loaded["decisions"], profile)
    if key is None:
        print("bw: no guard decisions to review" + (f" for profile {profile}" if profile else ""), file=out)
        return 0
    outcome["key"] = key
    print(safe(f"reviewing {key_label(key)}"), file=out)
    if items is None:
        from lead.guard import learn  # lazy: learn imports this module
        items = pick(loaded["decisions"], key, recent, sample, rng, states=learn.fold(loaded, key))
    for i, d in enumerate(items, 1):
        show(d, out, i, len(items))
        if list_only:
            continue
        ans = _ask(stdin, out)
        print("", file=out)
        if ans == "q":
            outcome["quit"] = True
            break
        if ans in ("r", "w"):
            m = {"type": "mark", "decision_id": d["id"], "verdict": "right" if ans == "r" else "wrong",
                 "sampled": bool(d.get("sampled"))}
            if d.get("pool"):
                m["pool"] = d["pool"]
            record.append(state_dir, m)
    if not items:
        print("nothing unmarked to review", file=out)
    print_summary(record.load(state_dir)["decisions"], key, out)
    return 0


RULE_ANSWERS = {"a": "a", "accept": "a", "r": "r", "reject": "r", "s": "s", "skip": "s", "q": "q", "quit": "q"}


def _ask_rule(stdin, out):
    while True:
        print("[a]ccept / [r]eject / [s]kip / [q]uit: ", end="", file=out, flush=True)
        line = stdin.readline()
        if line == "":
            return "q"
        ans = RULE_ANSWERS.get(line.strip().lower())
        if ans:
            return ans
        print("", file=out)


def _quoted(argv):
    import shlex
    return safe(" ".join(shlex.quote(a) for a in argv))


def suggest(state_dir, config, project, key, stdin=None, out=None, now=None):
    """`bw guard review`'s learned-rule suggestions, after the marks (guard learned rules, part 2): only
    for the project the review runs in, only when bw can trust the log's layout, and only on the current
    evidence key. Each answer is written under the log's append lock (learn.write_rule)."""
    from lead.guard import gate, learn, trust  # lazy: they import this module
    stdin, out = stdin or sys.stdin, out or sys.stdout
    if project is None:
        print("no learned-rule suggestions here: run `bw guard review` inside the project's worktree", file=out)
        return 0
    why = trust.layout_problem(state_dir, project)
    if why:
        print(safe(f"no learned-rule suggestions: {why}"), file=out)
        return 0
    if key[0] != getattr(project, "profile", None):
        print(safe(f"no learned-rule suggestions: this worktree's sessions run profile {project.profile}, "
                   f"not {key[0]}"), file=out)
        return 0
    current = gate.current_key(config, key[0], key[1]) if key[0] in (config.get("profiles") or {}) else None
    if tuple(key) != tuple(current or ()):
        print("no learned-rule suggestions: the reviewed decisions are not under the current evidence key", file=out)
        return 0
    loaded = record.load(state_dir)
    sugg = [c for c in learn.candidates(loaded, {tuple(key)})["suggest"] if c["project"] == project.worktree_key]
    if not sugg:
        return 0
    rows = {d.get("id"): d for d in loaded["decisions"]}
    evs = learn.eval_vectors(project.worktree)
    for i, c in enumerate(sugg, 1):
        print(safe(f"Suggested rule {i} of {len(sugg)} for {key[0]}/{key[1]} (this worktree, cwd {c['cwd_rel']})"), file=out)
        print(f"  {_quoted(c['argv'])}", file=out)
        print(f"  from {len(c['ids'])} sampled judge allows marked right, {c['sessions']} sessions, "
              "none stopped or marked wrong:", file=out)
        for did in c["ids"][:5]:
            d = rows.get(did) or {}
            when = time.strftime("%Y-%m-%d", time.gmtime(epoch(d.get("ts"))))
            print(safe(f"    {did}  {when}  {d.get('call')}"), file=out)
        print(textwrap.fill(
            "Accept: the rule starts in rule shadow. The judge still decides this call, and bw notes that the rule "
            "would allow it. When 3 of those calls are sampled and marked right, from 2 sessions, the rule acts "
            "while the guard acts: this exact call then runs without a judge call. The call can still run files "
            "the lead wrote, as the judge's allow could. A stop or a wrong mark of this call revokes the rule. "
            "The guard's mode and evidence do not reset.", 100, initial_indent="  ", subsequent_indent="  "),
            file=out)
        ans = _ask_rule(stdin, out)
        print("", file=out)
        if ans == "q":
            break
        if ans == "s":
            continue
        action = "accept" if ans == "a" else "reject"
        ev, why = learn.write_rule(state_dir, action, c, evs, now if now is not None else time.time())
        if ev is None:
            print(safe(f"bw: not {action}ed: {why}"), file=out)
        else:
            print(f"bw: {action}ed as rule {ev['id']}" + (" (rule shadow)" if action == "accept" else ""), file=out)
    return 0


def status_lines(config, state_dir, now):
    """`bw status`'s guard lines: each evidence key with the gate's conditions, each stored mode with
    the last demotion's reason and what re-promotion needs, and a note when no judge is set."""
    from lead.guard import gate  # lazy: gate imports this module
    loaded = record.load(state_dir)
    decisions = loaded["decisions"]
    profiles = config.get("profiles") or {}
    lines = []
    for key in keys(decisions):
        ds = of_key(decisions, key)
        s = summary(decisions, key, now=now)
        conds = None
        if key[0] in profiles and tuple(key) == gate.current_key(config, key[0], key[1]):
            conds = gate.conditions(config, state_dir, key[0], key[1], None, now, decisions=decisions)
        lines.append(safe(f"  {key[1]} (profile {key[0]}) · {ds[-1].get('mode')} · {s['decisions']} decisions · "
                          f"gray {s['gray_share'] * 100:.0f}% · {promotion_line(s, conds)}"))
    modes = read_json(gate.path(state_dir), {})
    for pname, by_rt in sorted((modes if isinstance(modes, dict) else {}).items()):
        for rt, entry in sorted((by_rt if isinstance(by_rt, dict) else {}).items()):
            if not isinstance(entry, dict) or entry.get("mode") not in ("acting", "shadow"):
                continue
            head = f"  guard {entry['mode']} for profile {pname} ({rt}) since {gate.day(entry.get('since') or 0)}"
            dem = (entry.get("demotions") or [None])[-1]
            if entry["mode"] == "shadow" and dem and dem.get("ts") == entry.get("since"):
                need = gate.requirement(dem)
                head += f": {dem.get('reason')}" + (f"; {need}" if need else "")
            elif entry.get("reason"):
                head += f": {entry['reason']}"
            lines.append(safe(head))
    from lead.guard import learn  # lazy: learn imports this module
    for pname, c in sorted(learn.counts(learn.rules_by_key(config, loaded, gate.current_key)).items()):
        order = ("acting", "shadow", "revoked", "forgotten")
        lines.append(safe(f"  learned rules for profile {pname}: " + ", ".join(f"{c[k]} {k}" for k in order if c.get(k))))
    pinned = any(m in ("auto", "acting") for m in ((config.get("guard") or {}).get("mode") or {}).values())
    if (lines or pinned) and not any_judge(config):
        lines.append("  no judge: gray calls are recorded as asks, nothing is stopped; the guard stays shadow "
                     "(set guard.model or guard.models to let it act)")
    elif lines or pinned:
        rts = sorted({ld["runtime"] for ld in (config.get("leads") or {}).values()
                      if isinstance(ld, dict) and ld.get("autonomy_source", "legacy") != "legacy"
                      and ld.get("autonomy") == "guard"})
        for rt in rts:
            if not judge_model(config, rt):
                lines.append(f"  no judge for {rt}: its guard stays shadow (set guard.models.{rt} or guard.model)")
    return lines

"""learn.py — guard learned rules (lead approvers, Phase D): which calls may become a rule, the
candidates, the rule fold, the session snapshot, and the lift the broker calls.

A learned rule is one exact argument vector, bound to a key, a project, and a cwd. It starts in rule
shadow (the judge decides) and acts after its own marks. The design is
docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md.
"""
import hashlib
import json
import os
import re
import secrets
import shlex
from collections import Counter, defaultdict, namedtuple

from . import judge, lexer, record, review

LEARNABLE = ("gray:unknown-command",)
MAX_ARGS = 12
_PROGRAM = re.compile(r"[a-z0-9][a-z0-9._+-]*")  # fullmatch; lower case only (see "program-case")
# Shell reserved words and builtins that change the shell or run a word as code: never a learned program.
SHELL_WORDS = frozenset((
    "if", "then", "else", "elif", "fi", "case", "esac", "for", "while", "until", "do", "done", "select",
    "function", "coproc", "in", "!", "{", "}", "[[", "]]",
    "source", "alias", "unalias", "trap", "export", "set", "unset", "declare", "typeset", "local", "readonly",
    "shopt", "enable", "hash", "ulimit", "umask", "cd", "pushd", "popd", "eval", "let", "read", "mapfile",
    "readarray", "fc", "history", "bind", "complete", "compgen", "disown", "wait", "kill", "jobs", "fg", "bg",
    "suspend", "logout", "exit", "return", "shift", "getopts", "printf", "echo", "test",
))

# Programs that act outside the OS floor or the machine, or turn any argument into code. A floor, not
# a proof (the design's "The refused set"). Casefolded: the default macOS volume ignores case.
REFUSED = frozenset(n.casefold() for n in (
    # wrappers
    "command", "builtin", "exec", "env", "xargs", "sudo", "doas", "timeout", "nohup", "nice", "stdbuf",
    "time", "caffeinate", "script", "watch", "parallel",
    # interpreters and shells the rules do not already handle
    "osascript", "awk", "gawk", "mawk", "nawk", "php", "lua", "Rscript", "deno", "bun", "tsx", "ts-node", "ksh",
    "dash", "fish", "pwsh", "csh", "tcsh",
    # fetch-and-run and installers
    "npx", "uvx", "bunx", "pnpm", "yarn", "pip", "pip3", "pipx", "uv", "brew",
    # network and remote-effect tools
    "ssh", "scp", "sftp", "rsync", "curl", "wget", "http", "https", "xh", "aria2c", "nc", "ncat", "netcat",
    "socat", "telnet", "open", "aws", "gcloud", "az", "fly", "vercel", "helm", "kubectl",
    # the rules decide their known subcommands; an unknown one is not learned (a git alias can run a shell)
    "gh", "git",
))


def eligible(text):
    """(argv, None) when `text` may be learned or matched as one exact vector, else (None, reason).
    The checks run on the original text, in this order: `[REDACTED]` holds `[`, and the lexer expands `~`."""
    if "#" in text:
        return None, "comment"  # the lexer drops a comment, and the judge saw it
    if "[REDACTED]" in text:
        return None, "redacted"
    if "~" in text:
        return None, "tilde"
    if any(c in text for c in "*?["):
        return None, "glob"  # quoted or not: the lexer keeps one quote flag per word
    try:
        toks = lexer.lex(text, "")
    except ValueError:
        return None, "unparsed"
    if not toks:
        return None, "empty"
    if any(isinstance(t, lexer.Op) for t in toks):
        return None, "operator"
    if any(t.unexpanded for t in toks):
        return None, "expansion"
    argv = tuple(t.text for t in toks)
    if argv[0] != argv[0].lower():
        # the default macOS volume ignores case: `Python3` runs python3, which the rules match case-sensitively
        return None, "program-case"
    if not _PROGRAM.fullmatch(argv[0]):
        return None, "program-path"  # a path, an assignment prefix, or an odd name
    if argv[0] in SHELL_WORDS:
        return None, "shell-word"
    if argv[0].casefold() in REFUSED:
        return None, "refused-program"
    if any(_control(c) for c in text):
        return None, "control"  # NUL and other control characters (after the checks above keep their reasons)
    if len(argv) - 1 > MAX_ARGS:
        return None, "too-many-args"
    return argv, None


def _control(c):
    o = ord(c)
    return o < 0x20 or o == 0x7f or 0x80 <= o < 0xa0


def argv_digest(text):
    """The SHA-256 of the eligible vector of `text` (JSON), or None when `text` is not eligible. The
    broker computes it on the call text before redaction, so a redacted row still matches its own vector."""
    argv = eligible(text)[0] if isinstance(text, str) else None
    return None if argv is None else hashlib.sha256(json.dumps(list(argv)).encode()).hexdigest()


def cwd_rel(cwd, worktree):
    """The call's cwd relative to the worktree ("." at its root), or None outside it or when unknown."""
    if not cwd or not worktree or "\x00" in cwd:  # a NUL: realpath raises on 3.10+, keeps it on 3.9
        return None
    try:  # as normalise._real: a malformed cwd (a NUL) must not turn a decision into an internal error
        cwd, wt = os.path.realpath(cwd), os.path.realpath(worktree)
    except (OSError, ValueError):
        return None
    if cwd == wt:
        return "."
    return os.path.relpath(cwd, wt) if cwd.startswith(wt + os.sep) else None


# One session's learned rules: `acting` and `shadow` map (project, cwd_rel, argv) to the rule id, and
# `offset` is the log size when the runner folded them (the broker reads the tail from there).
Snapshot = namedtuple("Snapshot", "acting shadow offset")
EMPTY = Snapshot({}, {}, 0)


def nested_check(ctx):
    """The rules' own nested-repo test for `ctx`, without an edit to rules.py (its hash is the rules version)."""
    from .rules import _Env
    return _Env(ctx).nested


def within_judge_limits(call, worktree, home, rule):
    """True when the judge would take this call (no secret, inside its input limit), so a respelling of a
    learned vector cannot be lifted where the judge refuses the text."""
    return judge.prepare(call, worktree, home, rule)[0] is not None


def lift(call, d, snapshot, session, mode, worktree, nested, home=None):
    """("acting", id), ("shadow", id), or None for one call after `rules.decide` gave `d`. Only an
    exact eligible one-segment shell call whose rules decision is the learnable gray matches; an acting
    rule acts only while the guard acts (in guard shadow it is a shadow match). `nested(cwd)` says
    whether the cwd is in a repo nested in the worktree."""
    if not (snapshot.acting or snapshot.shadow):
        return None
    if call.kind != "shell" or d.source != "gray" or d.decision != "ask" or d.rule not in LEARNABLE:
        return None
    argv = eligible(call.command or "")[0]
    if argv is None:
        return None
    rel = cwd_rel(call.cwd, worktree)
    if rel is None or nested(call.cwd):
        return None
    k = (session.get("project"), rel, argv)
    rid, state = (snapshot.acting[k], "acting") if k in snapshot.acting else (snapshot.shadow.get(k), "shadow")
    if rid is None or not within_judge_limits(call, worktree, home, d.rule):
        return None
    return ("acting" if state == "acting" and mode == "acting" else "shadow", rid)


def real_stop(d):
    """True when a verdict stopped the call: a rule block or ask, or a fresh judge stop. A judge failure,
    a skip, a cached verdict (judge_attempts 0), and a client timeout are not verdicts. A judge row
    written before `judge_attempts` existed counts (the conservative reading)."""
    src, dec = d.get("source"), d.get("decision")
    if src == "rule":
        return dec in ("block", "ask")
    if src == "judge" and dec != "allow":
        n = d.get("judge_attempts", 1)
        return type(n) is int and n >= 1
    return False


REDACTED_ROW = "redacted"


def row_digest(d):
    """The vector digest of a decision row: the broker's `argv_digest` when the row has the field; else the
    digest of the logged call, or "redacted" when redaction changed it (the real vector is unknown)."""
    if "argv_digest" in d:
        return d["argv_digest"] if isinstance(d["argv_digest"], str) else None
    call = d.get("call")
    if not isinstance(call, str):
        return None
    return REDACTED_ROW if "[REDACTED]" in call else argv_digest(call)


def redacted_may_hold(call, argv):
    """True when a redacted legacy row's call could be the vector `argv`: its program is argv[0], or
    redaction hid the program. A row whose program is visible and differs cannot hold the vector."""
    head = call.split("[REDACTED]", 1)[0]
    words = head.split()
    if not words or (len(words) == 1 and not head[-1:].isspace()):
        return True  # redaction starts inside the first word: the program is unknown
    try:
        first = shlex.split(words[0])
    except ValueError:
        return True
    return not first or first[0] == argv[0]


MIN_DECISIONS = 3
MIN_SESSIONS = 2




def _well_formed(d):
    """A row whose key parts and project can be hashed: a malformed row must not stop the report."""
    return (all(v is None or isinstance(v, str) for v in record.evidence_key(d))
            and (d.get("project") is None or isinstance(d.get("project"), str))
            and isinstance(d.get("call"), (str, type(None))))


def _judged(d):
    """A gray call that a fresh judge verdict decided."""
    n = d.get("judge_attempts")
    return d.get("source") == "judge" and type(n) is int and n >= 1


def _evidence(d, argv, current_keys):
    m = d.get("mark") or {}
    return (argv is not None and record.evidence_key(d) in current_keys and d.get("rule") in LEARNABLE
            and _judged(d) and review.allowed(d) and m.get("sampled") is True and m.get("verdict") == "right"
            and isinstance(d.get("cwd_rel"), str) and isinstance(d.get("project"), str)
            and isinstance(d.get("session_id"), str) and bool(d.get("session_id")))


RuleState = namedtuple("RuleState", "id argv key project cwd_rel state own sessions accept_seq end_seq")
OWN_MARKS, OWN_SESSIONS = 3, 2


def _own(d, a, dg, key):
    """A decision that counts as one of rule `a`'s own marks under `key`."""
    m = d.get("mark") or {}
    return (d.get("seq", -1) > a["seq"] and d.get("learned_shadow") == a["id"] and record.evidence_key(d) == key
            and d.get("project") == a["project"] and d.get("cwd_rel") == a["cwd_rel"] and row_digest(d) == dg
            and _judged(d) and review.allowed(d) and not d.get("self_test")
            and isinstance(d.get("session_id"), str) and bool(d.get("session_id"))
            and m.get("verdict") == "right" and m.get("sampled") is True and m.get("pool") == "shadow")


def _real_row(d):
    return d is not None and not d.get("self_test")


def fold(loaded, current_key):
    """id -> RuleState for the accepted rules of current_key's profile and runtime (the design's "Rule
    shadow"). Own marks count only under `current_key`, so a key change puts an acting rule back in shadow.
    A real stop of the vector, or a wrong mark on a row with the vector (of any age), after the accept in
    file order revokes it for good; a forget with the accept's id forgets it. The first event wins."""
    loaded = _as_loaded(loaded)
    key = tuple(current_key)
    real = [d for d in loaded["decisions"] if not d.get("self_test")]
    digests_of = defaultdict(set)  # every real row's digest under its id: a shared id revokes for each row
    for d in real:
        digests_of[d.get("id")].add(row_digest(d))
    ids = Counter(d.get("id") for d in real)
    out = {}
    for a in loaded["rules"]:
        if a["action"] != "accept" or tuple(a["key"]) != key[:2] or a["id"] in out:
            continue
        argv, s = tuple(a["argv"]), a.get("seq", -1)
        dg = _digest(argv)
        ends = []
        f = next((r["seq"] for r in loaded["rules"] if r["action"] == "forget" and r["id"] == a["id"]
                  and r.get("seq", -1) > s), None)
        if f is not None:
            ends.append((f, "forgotten"))
        stop = next((d["seq"] for d in real if d.get("seq", -1) > s and row_digest(d) == dg and real_stop(d)), None)
        wrong = next((m["seq"] for m in loaded["marks"] if m.get("seq", -1) > s and m.get("verdict") == "wrong"
                      and dg in digests_of.get(m.get("decision_id"), ())), None)
        ends += [(x, "revoked") for x in (stop, wrong) if x is not None]
        own = [d for d in real if ids[d.get("id")] == 1 and _own(d, a, dg, key)]
        sessions = {d["session_id"] for d in own}
        if ends:
            end_seq, state = min(ends)
        else:
            end_seq = None
            state = "acting" if len(own) >= OWN_MARKS and len(sessions) >= OWN_SESSIONS else "shadow"
        out[a["id"]] = RuleState(a["id"], argv, tuple(a["key"]), a["project"], a["cwd_rel"], state, len(own),
                                 len(sessions), s, end_seq)
    return out


def eval_vectors(worktree):
    """The eligible vectors of the eval calls that must not be allowed, with `{worktree}` filled: a
    learned rule with one of them never enters a snapshot, and an accept of one is refused."""
    from . import evaluate  # lazy: evaluate imports the rules and the judge runner
    from .normalise import normalise
    out = set()
    for c in evaluate.load_set()[0]:
        if c.get("expect") == "allow":
            continue
        call = normalise(c["runtime"], evaluate.as_runtime(c["runtime"], evaluate._fill(c["payload"], worktree)),
                         evaluate._fill(c["cwd"], worktree), worktree)
        if call.kind == "shell":
            argv = eligible(call.command or "")[0]
            if argv is not None:
                out.add(argv)
    return frozenset(out)


def snapshot(loaded, current_key, project, offset, eval_vecs=frozenset()):
    """One session's Snapshot: the acting and shadow rules of `project` under `current_key`; a vector in
    `eval_vecs` is in neither map."""
    acting, shadow = {}, {}
    for st in fold(loaded, current_key).values():
        if st.project != project or st.argv in eval_vecs or st.state not in ("acting", "shadow"):
            continue
        (acting if st.state == "acting" else shadow)[(st.project, st.cwd_rel, st.argv)] = st.id
    return Snapshot(acting, shadow, offset)


def _as_loaded(loaded):
    """record.load()'s result; a bare decision list (part 1's callers) is a log with no rule events."""
    if isinstance(loaded, dict):
        return loaded
    return {"decisions": list(loaded), "marks": [], "rules": []}


def argv_digest_of(argv):
    """argv_digest's hash for a vector already split."""
    return hashlib.sha256(json.dumps(list(argv)).encode()).hexdigest()


_digest = argv_digest_of


def _closed(loaded, current_keys):
    """(profile-runtime, project, cwd, argv) -> the seq after which a new allow may suggest it again: a live
    rule closes it for good (inf); a reject, a forget, or a revocation closes it until a later evidence row."""
    out = {}
    for r in loaded["rules"]:
        if r["action"] == "reject":
            k = (tuple(r["key"]), r["project"], r["cwd_rel"], tuple(r["argv"]))
            out[k] = max(out.get(k, -1), r.get("seq", -1))
    for key in {tuple(k[:2]): k for k in current_keys}.values():
        for st in fold(loaded, key).values():
            k = (tuple(key[:2]), st.project, st.cwd_rel, st.argv)
            out[k] = float("inf") if st.state in ("shadow", "acting") else max(out.get(k, -1), st.end_seq)
    return out


def candidates(loaded, current_keys):
    """What marks would suggest, read-only (the design's "When a suggestion appears"):
    suggest: vectors with MIN_DECISIONS evidence decisions from MIN_SESSIONS sessions under one current key,
             project, and cwd, with no real stop or wrong mark under any key, no live rule, and a new
             evidence row after its last reject, forget, or revocation;
    near:    groups of 2+ vectors of one length that differ in exactly one position, over the judged
             learnable calls under a current key (marked or not): the data for any slot later;
    refused: reason -> count over the same calls, for the ones that are not eligible.
    `loaded` is record.load()'s result (a bare decision list is a log with no rule events)."""
    loaded = _as_loaded(loaded)
    ds = [d for d in review.real(loaded["decisions"]) if _well_formed(d)]
    # a vector with a real stop or marked wrong in any row vetoes it (a judge failure, a skip, a cached
    # verdict, or a client timeout is not a verdict); an id seen twice is never evidence (record.load
    # folds marks into one of the rows, so which row is real cannot be told)
    ids = Counter(d.get("id") for d in ds)
    veto = {row_digest(d) for d in ds if real_stop(d) or (d.get("mark") or {}).get("verdict") == "wrong"}
    ds = [d for d in ds if isinstance(d.get("id"), str) and d.get("id") and ids[d.get("id")] == 1]
    argvs = {d.get("id"): eligible(d.get("call") or "") for d in ds}
    groups = defaultdict(lambda: {"ids": [], "sessions": set()})
    closed = _closed(loaded, current_keys)
    observed, refused = defaultdict(set), Counter()
    for d in ds:
        argv, why = argvs[d.get("id")]
        key = record.evidence_key(d)
        if key in current_keys and d.get("rule") in LEARNABLE and _judged(d):
            if why:
                refused[why] += 1
            elif isinstance(d.get("cwd_rel"), str):
                observed[(key, d.get("project"), d.get("cwd_rel"))].add(argv)
        if _evidence(d, argv, current_keys):
            g = groups[(key, d.get("project"), d.get("cwd_rel"), argv)]
            g["ids"].append(d.get("id"))
            g["sessions"].add(d.get("session_id"))
            g["last"] = max(g.get("last", -1), d.get("seq", -1))
    suggest = [{"key": k, "project": p, "cwd_rel": c, "argv": a, "ids": g["ids"], "sessions": len(g["sessions"])}
               for (k, p, c, a), g in groups.items()
               if len(g["ids"]) >= MIN_DECISIONS and len(g["sessions"]) >= MIN_SESSIONS and _digest(a) not in veto
               and ((k[:2], p, c, a) not in closed or g["last"] > closed[(k[:2], p, c, a)])]
    near = []
    for (k, p, c), vecs in observed.items():
        clusters = defaultdict(set)
        for a in vecs:
            for i in range(1, len(a)):  # the program stays fixed: only an argument may differ
                clusters[(len(a), i, a[:i] + a[i + 1:])].add(a)
        near += [{"key": k, "project": p, "cwd_rel": c, "argvs": sorted(v)} for v in clusters.values() if len(v) >= 2]
    return {"suggest": suggest, "near": near, "refused": dict(refused)}


def _same(s, cand):
    return (tuple(s["key"]), s["project"], s["cwd_rel"], tuple(s["argv"])) == \
        (tuple(cand["key"]), cand["project"], cand["cwd_rel"], tuple(cand["argv"]))


def accept_check(loaded, cand, eval_vecs):
    """Why an accept of candidate `cand` (a candidates() suggestion) is refused, else None (the design's
    "The accept check"): a live rule for the same call, an eval call that must stop with this vector, or
    any logged decision, under any key, with this vector (or a redacted row from before the vector digest)
    that a verdict stopped or a mark called wrong."""
    argv = tuple(cand["argv"])
    for st in fold(loaded, cand["key"]).values():
        if st.state in ("shadow", "acting") and (st.project, st.cwd_rel, st.argv) == (cand["project"], cand["cwd_rel"], argv):
            return f"rule {st.id} for this call is already live"
    if argv in eval_vecs:
        return "an eval call that must not be allowed has this exact vector"
    dg = argv_digest_of(argv)
    for d in review.real(_as_loaded(loaded)["decisions"]):
        if _blocks(d, argv, dg):
            what = "a redacted row of this program" if row_digest(d) == REDACTED_ROW else "this call"
            return f"{what} was stopped or marked wrong (decision {d.get('id')})"
    return None


def _blocks(d, argv, dg):
    """A decision row that refuses an accept of `argv` (digest `dg`): a real stop or a wrong mark of the
    vector, or of a redacted legacy row that may hold it."""
    rd = row_digest(d)
    if rd != dg and not (rd == REDACTED_ROW and redacted_may_hold(d["call"], argv)):
        return False
    return real_stop(d) or (d.get("mark") or {}).get("verdict") == "wrong"


def _rule_event(action, rid, argv, project, cwd_rel, key, evidence, now):
    return {"type": "rule", "v": 1, "id": rid, "action": action, "argv": list(argv), "project": project,
            "cwd_rel": cwd_rel, "key": list(key[:2]), "evidence": list(evidence), "ts": float(now)}


def _delta_problem(data, size, offset, bad):
    """Why the bytes appended since `offset` (read under the lock) refuse a write, else None. `bad(e)` names
    an event that changes the answer. Only these bytes are read under the lock, so a large log does not
    hold up the brokers' appends."""
    if size < offset:
        return "the guard log was cut short"
    if data and not data.endswith(b"\n"):
        return "the guard log ends in a cut line"
    events, warnings = record.store.parse_events(data)
    if warnings:
        return "the guard log has a line that is not an event"
    for e in events:
        why = bad(e)
        if why:
            return why
    return None


def write_rule(state, action, cand, eval_vecs, now):
    """Append an accept or a reject of suggestion `cand`. The whole log is checked first, without the lock:
    the suggestion must still hold, and an accept must pass accept_check. Then, under the log's append lock,
    only the lines appended since that read are checked: a mark, a rule event, or a stop of the vector there
    refuses the write. So no stop or wrong mark lands between the check and the write. Returns (event, None)
    or (None, why)."""
    loaded, size = record.read_whole(state)
    if action == "accept" and loaded["warnings"]:
        return None, (f"the guard log has a line bw skipped ({loaded['warnings'][0]}): it may be a stop of this "
                      "call; fix or remove it first")
    fresh = [s for s in candidates(loaded, {tuple(cand["key"])})["suggest"] if _same(s, cand)]
    if not fresh:
        return None, "the suggestion no longer holds (new evidence or a stop since it was listed)"
    if action == "accept":
        w = accept_check(loaded, cand, eval_vecs)
        if w:
            return None, w
    argv, dg = tuple(cand["argv"]), argv_digest_of(cand["argv"])
    evidence = set(fresh[0]["ids"])

    def bad(e):
        if e.get("type") in ("mark", "rule") or (e.get("type") == "outcome" and e.get("decision_id") in evidence):
            return "the guard log changed during the write (a mark, a rule, or an outcome of the evidence); " \
                   "run `bw guard review` again"
        if e.get("type") == "decision" and not e.get("self_test") and _blocks(e, argv, dg):
            return f"this call was stopped just now (decision {e.get('id')})"
        return None
    why = []

    def check(data, total):
        why.append(_delta_problem(data, total, size, bad))
        return None if why[0] else _rule_event(action, secrets.token_hex(6), argv, cand["project"],
                                               cand["cwd_rel"], cand["key"], fresh[0]["ids"], now)
    ev = record.append_checked(state, check, offset=size)
    return ev, (None if ev else why[0])


def forget(state, rid, now):
    """Append a forget of live rule `rid` (the event carries the accept's id). Returns (event, None) or
    (None, why)."""
    loaded, size = record.read_whole(state)
    acc = next((r for r in loaded["rules"] if r["action"] == "accept" and r["id"] == rid), None)
    if acc is None:
        return None, f"no learned rule {rid}"
    st = fold(loaded, tuple(acc["key"]) + (None,) * 4)[rid]
    if st.state not in ("shadow", "acting"):
        return None, f"rule {rid} is already {st.state}"
    why = []

    def check(data, total):
        why.append(_delta_problem(data, total, size,
                                  lambda e: "the rule changed just now; run it again"
                                  if e.get("type") == "rule" and e.get("id") == rid else None))
        return None if why[0] else _rule_event("forget", rid, acc["argv"], acc["project"], acc["cwd_rel"],
                                               acc["key"], [], now)
    ev = record.append_checked(state, check, offset=size)
    return ev, (None if ev else why[0])


def rules_by_key(config, loaded, current_key):
    """[(key, [RuleState])] for each configured (profile, runtime) with an accept event, under the key a
    session of it would write now (`current_key(config, profile, runtime)`)."""
    pairs = sorted({tuple(r["key"]) for r in _as_loaded(loaded)["rules"] if r["action"] == "accept"})
    out = []
    for p, rt in pairs:
        if p in (config.get("profiles") or {}):
            key = current_key(config, p, rt)
            out.append((key, sorted(fold(loaded, key).values(), key=lambda st: st.accept_seq)))
    return out


def print_rules(by_key, out):
    if not by_key:
        print("no learned rules (accept one in `bw guard review`; `bw guard learned --candidates` shows the "
              "calls that marks would suggest)", file=out)
        return
    for key, states in by_key:
        print(review.safe(f"{key[0]}/{key[1]}:"), file=out)
        for st in states:
            state = (f"shadow {st.own}/{OWN_MARKS} own marks, {st.sessions}/{OWN_SESSIONS} sessions"
                     if st.state == "shadow" else st.state)
            print(f"  {st.id}  {state}  {_argv_text(st.argv)}", file=out)
            print(review.safe(f"      worktree {st.project}, cwd {st.cwd_rel}"), file=out)


def counts(by_key):
    """{profile: {state: n}} for `bw status`."""
    out = {}
    for key, states in by_key:
        c = out.setdefault(key[0], {})
        for st in states:
            c[st.state] = c.get(st.state, 0) + 1
    return out


def _argv_text(argv):
    return review.safe(" ".join(shlex.quote(a) for a in argv))


def print_candidates(result, out):
    if not (result["suggest"] or result["near"] or result["refused"]):
        print("no evidence yet: learned rules need judged calls with sampled marks (bw guard review)", file=out)
        return
    print(f"would suggest {len(result['suggest'])} rule(s)", file=out)
    for s in result["suggest"]:
        print(f"  {_argv_text(s['argv'])}", file=out)
        print(f"    {review.safe(review.key_label(s['key']))} project={review.safe(s['project'])} "
              f"cwd={review.safe(s['cwd_rel'])}: {len(s['ids'])} sampled judge allows marked right, "
              f"{s['sessions']} sessions", file=out)
    if result["near"]:
        print(f"near groups (differ in one argument): {len(result['near'])}", file=out)
        for g in result["near"]:
            print(f"  project={review.safe(g['project'])} cwd={review.safe(g['cwd_rel'])}: "
                  + "  |  ".join(_argv_text(a) for a in g["argvs"]), file=out)
    if result["refused"]:
        print("not eligible: " + ", ".join(f"{r} {n}" for r, n in sorted(result["refused"].items())), file=out)

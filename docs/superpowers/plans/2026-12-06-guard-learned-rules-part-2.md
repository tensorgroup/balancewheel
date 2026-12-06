# Guard learned rules, part 2 (rule shadow) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

*Revised 2026-12-06 after the deep plan panel (astra, opus, fable, kimi, flash): one append lock for the
accept check; a learned false allow has its own cooldown clock, so the gate does not demote again after
a re-promotion; gate counts exclude learned rows by the row, not the mark; shadow stops stay in the
stop pool; a partial tail line withholds the lift; suggestions come only from `bw guard review` in a
resolved project; Tasks 2 and 6 are split.*

**Goal:** An accepted exact-argv rule runs in rule shadow, acts after its own sampled marks under the current evidence key, and is revoked by a real stop or a wrong mark, with no reset of the guard's evidence key.

**Architecture:** `lead/guard/learn.py` owns the pure parts: eligibility, the vector digest, `real_stop`, the rule fold, the snapshot, and `lift`. The broker calls `lift` after `rules.decide` and reads the log tail through a new `store.read_from`. Rule events are written through a new `store.append_checked`, which holds the same lock as every append. Review gains two pools and the accept flow; the gate counts learned rows only as false allows, each with its own cooldown clock.

**Tech Stack:** Python 3.9+, standard library only; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md` (revised 2026-12-06 after the deep design panel). Parent: `docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, "Phase D".

## Global Constraints

- Python 3.9+ standard library only. Run tests with `python3 -m unittest discover -s tests` (about 10 minutes: run it in the background).
- No edit to the four `DECIDING` files (`lexer.py`, `rules.py`, `normalise.py`, `redact.py`): `rules_version()` stays the same, so no evidence key changes.
- `record.EVIDENCE_KEY` stays the six-part tuple. No learned-rule event changes a key.
- `MIN_DECISIONS = 3`, `MIN_SESSIONS = 2` for a suggestion and for a rule's own marks (distinct decision ids, non-empty session ids).
- A rule event's `ts` is a number. `valid_rule` stays as shipped. An `accept` and a `reject` get a new id (`secrets.token_hex(6)`); a `forget` carries the id of the accept it removes.
- Only bw writes the log; every log write goes through `store.append` or `store.append_checked`, which take the same flock on the log file itself.
- No change to `lead/sandbox.py` (its hash is in every lead's and seat's containment key). New layout checks live in `lead/guard/`.
- Every lead-originated string printed to a terminal goes through `review.safe`.
- Same-commit rules in `.claude/rules/` apply in the commit that triggers them: a CHANGELOG line for each new log field and command, and the usage map regenerated (`python3 docs/usage-map/generate.py`) with each `bin/bw` docstring or module change. Run `python3 tests/privacy_check.py` before each commit.
- Commit prefixes: `feat:`, `fix:`, `test:`, `docs:`; lowercase summary.

## Review Focus

1. A judge failure, a skip (queue full, no time left, circuit open, no judge, secret in call), a cached judge verdict, or a client timeout on a rule's vector must neither revoke the rule nor veto a suggestion.
2. A wrong mark during a session must stop every lift in that session from the next tail read on.
3. A log with a partial last line, a corrupt line, or one truncated below the snapshot offset must give no lift and no internal error.
4. An acting rule in a session whose guard mode is shadow, and a self-test call, must not skip the judge.
5. A user who answers `q` or sends EOF in the accept prompt must leave no `rule` event; the `bw start` offer and `--list` must never prompt for a suggestion.

---

### Task 1: The fuzz invariant and `learn.lift` — DONE (c269a7d)

Shipped: `eligible` refuses control characters (C0, DEL, C1; checked after the earlier refusals so their reasons stay), `argv_digest`, `cwd_rel` (moved; `broker.cwd_rel` aliases it), `Snapshot(acting, shadow, offset)`, `EMPTY`, `within_judge_limits(call, worktree, home, rule)`, `lift(call, d, snapshot, session, mode, worktree, nested, home=None)`, and the two-half fuzz test.

- [ ] **Follow-up step:** the fuzz test asserts that at least one acting lift happened over the run (so it cannot pass with zero matches). Commit with Task 2a.

### Task 2a: The log in file order, and real stops

**Files:** Modify `lead/guard/record.py`, `lead/guard/learn.py`, `lead/guard/review.py` (`remark`); tests in `tests/test_guard_learn.py`, `tests/test_guard_review.py`.

**Interfaces:**
- `record.load()`: every decision, mark, outcome, and rule event gains `seq` (its index among the parsed events, in file order). The folded `mark` gains `pool` and `seq` (of the mark event). Each decision gains `marks`: every mark event for it, in order. `load()` also returns `"partial": True` when the file does not end in `\n`.
- `review.remark` copies `pool` from the latest mark into the new mark.
- `learn.real_stop(d) -> bool`: `source == "rule"` and decision in (`block`, `ask`); or `source == "judge"`, decision != `allow`, and (`judge_attempts` >= 1, or the field is absent: a legacy row counts). Everything else (`judge-failed`, `judge-skipped`, a cached verdict with `judge_attempts == 0`, a client-timeout outcome) is `False`.
- `learn.row_digest(d) -> str | None`: `d["argv_digest"]` when the key is present; else `argv_digest(call)` when the call holds no `[REDACTED]`; else `"redacted"`.

- [ ] **Step 1: Failing tests:** `seq` is file order across event types; `marks` keeps every mark; `pool` survives `load` and `remark`; `partial` is set for a cut last line; `real_stop` for each source (rule block, rule ask, fresh judge ask, cached judge ask, legacy judge ask, `judge-failed`, `judge-skipped`, a client-timeout allow); `row_digest` for a digest row, a plain legacy row, and a redacted legacy row.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_guard_learn tests.test_guard_review -v` — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — expected PASS.
- [ ] **Step 5: Commit** — `feat: the guard log in file order, real stops, and the pool on marks`.

### Task 2b: The rule fold and the candidates

**Files:** Modify `lead/guard/learn.py`, `bin/bw` (`cmd_guard_learned` passes `loaded`); tests in `tests/test_guard_learn.py`.

**Interfaces:**
- `learn.RuleState = namedtuple("RuleState", "id argv key project cwd_rel state own sessions accept_seq end_seq")`; `state` in `shadow`, `acting`, `revoked`, `forgotten`; `end_seq` is the seq of the revoking or forgetting event, else `None`.
- `learn.fold(loaded, current_key, now=None) -> dict[str, RuleState]` over the accept events of `current_key[:2]`:
  - **own marks:** rows with `seq > accept_seq`, `learned_shadow == id`, `record.evidence_key(row) == current_key`, `source == "judge"`, `judge_attempts >= 1`, `review.allowed`, not a self-test, a string `session_id`, latest mark `right` and `sampled`; distinct ids. `acting` when own >= 3 from >= 2 sessions.
  - **revoked:** the first decision with `seq > accept_seq`, `row_digest == digest(argv)`, and `real_stop`; or the first mark event with `seq > accept_seq`, verdict `wrong`, on a decision whose `row_digest` is that digest (a decision of any age). A later right mark changes nothing.
  - **forgotten:** a `forget` event whose `id` is this accept's id, with `seq > accept_seq`.
- `learn.candidates(loaded, current_keys)` (was `decisions`): the veto uses `real_stop` and `row_digest`; it leaves out a vector with a live rule (shadow or acting) under the same (key, project, cwd), and a vector whose last reject, forget, or revocation has no evidence row with a larger `seq`.
- `learn.eval_vectors(worktree) -> frozenset`: the eligible vectors of eval cases whose `expect` is not `allow` and whose payload is a shell command, with `{worktree}` filled.
- `learn.snapshot(loaded, current_key, project, offset, eval_vecs) -> Snapshot`: acting and shadow rules of `project`; a vector in `eval_vecs` is in neither map.

- [ ] **Step 1: Failing tests** (one each): 2 own marks shadow; 3 from 1 session shadow; 3 from 2 sessions acting; duplicate ids count once; pre-accept marks, a cached verdict, a self-test, and an empty session id do not count; old-key marks do not count and the rule is shadow under the new key; a real stop after accept revokes under any key and any project; a wrong mark after accept on a pre-accept row revokes; wrong then right stays revoked; `judge-failed`, `judge-skipped`, a cached judge ask, and a client timeout do not revoke; a redacted row with a digest revokes only its own vector; a forget gives `forgotten` and a forget with another id does not; **suggestions:** a judge failure, a skip, a cached ask, and a client timeout do not veto; a real stop and a wrong mark do; a rejected, forgotten, or revoked vector returns only after a later marked-right allow; a live rule's vector is not suggested; `snapshot` leaves out an eval vector.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement**; update `cmd_guard_learned` to pass `loaded`.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_learn -v` — expected PASS.
- [ ] **Step 5: Commit** — `feat: the learned rule fold: own marks per key, revocation by real stops in file order`.

### Task 3: The tail read and the broker lift

**Files:** Modify `metrics/store.py`, `lead/guard/learn.py` (`nested_check`), `lead/guard/broker.py`; tests in `tests/test_store.py` (the store test module in use), `tests/test_guard_broker.py`, `CHANGELOG.md`.

**Interfaces:**
- `store.read_from(path, offset, limit=4 MiB) -> Read(events, offset, status)`: reads at most `limit` bytes from `offset`; `events` are the complete lines parsed; `offset` is after the last complete line read; `status` is `ok`, `more` (bytes past `limit` remain), `partial` (a line without `\n` at the end), `corrupt` (a complete line that does not parse or is not an event), `truncated` (file shorter than `offset`), or `error` (an `OSError`).
- `learn.nested_check(ctx) -> callable`: `rules._Env(ctx).nested` (no edit to `rules.py`).
- `Broker(..., snapshot=learn.EMPTY)`. The broker copies the snapshot's dicts. `_learned(call, d)` runs under `self._learn_lock`: if the snapshot is empty or `self._no_lift`, it returns `None`; else it reads the tail and applies it:
  - `forget` for a snapshot id: remove it;
  - a decision row with a snapshot vector's digest and `real_stop`: remove that rule;
  - a `mark` with verdict `wrong`: `self._no_lift = True`;
  - status `partial` or `more`: no lift for this call (the offset stays at the last complete line, and the next call reads on);
  - status `corrupt`, `truncated`, or `error`: `self._no_lift = True`.
  Then it returns `learn.lift(...)` with `self.mode`, `ctx.worktree`, `learn.nested_check(ctx)`, and `ctx.home`.
- `_finish`: a self-test is never lifted. Every shell row gains `argv_digest` (from the unredacted text). A shadow lift adds `learned_shadow` and the judge runs as today. An acting lift records `source: "learned"`, `decision: "allow"`, `rule` and `rule_decision` from the rules, `judge_attempts: None`, `judge_reason: None`, `learned_id`, and `outcome` as for any allow, with no judge call and no `final_decision` call. `JUDGE_COUNT` gains `"learned": "learned"`; `_judge_counts` gains `learned`. The reply's reason is `"a learned rule allows this exact call"`.
- The residual window: a wrong mark or a stop appended after a call's tail read stops the lift from the next call. The docs state it.

- [ ] **Step 1: Failing tests:** `read_from` for each status; broker: an acting lift writes the row schema and never calls the judge (a stub judge fails the test if called); a shadow match calls the judge and logs `learned_shadow`; guard shadow mode with an acting snapshot calls the judge; a self-test is not lifted; a forget appended mid-session stops the lift; another session's real-stop row stops it; a `judge-skipped` and a client-timeout row of the vector do not; a wrong mark stops every lift; a partial line gives no lift for that call and lifts resume once the line completes; a corrupt line and a truncated log stop every lift; an accept or new own marks appended mid-session add nothing; `test_tail_read_of_a_large_unread_tail` (4 MiB of rows after the offset, `_learned` under `judging.HOOK_DEADLINE / 4`, then `more` handling over a larger tail); two worker threads with a wrong mark between them.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.** CHANGELOG lines: the row fields `argv_digest`, `learned_shadow`, `learned_id`, source `learned`.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_broker tests.test_store tests.test_fuzz_guard_learned -v` — expected PASS.
- [ ] **Step 5: Commit** — `feat: the broker lifts an acting learned rule and reads the log tail for removals`.

### Task 4: Review pools and the gate's counts

**Files:** Modify `lead/guard/review.py`, `lead/guard/gate.py`; tests in `tests/test_guard_review.py`, `tests/test_guard_gate.py`, `tests/test_guard_offer.py`, `CHANGELOG.md`.

**Interfaces:**
- `review.learned_allow(d)`: `review.allowed(d)` and (`d.get("learned_shadow")` or `d.get("source") == "learned"`).
- `_pools`: the two allow pools leave out `learned_allow` rows; the stop pool is unchanged (a shadow stop is reviewed as a stop).
- `pick(decisions, key, recent, sample, rng, states=None)`: `states` is `learn.fold(...)`'s result (passed in by the caller: `review` never imports `learn` at module scope). After the random picks: per rule in `shadow`, one unmarked row with its `learned_shadow` that is a fresh judge allow, tagged `pool="shadow"`; one unmarked `source == "learned"` row, tagged `pool="learned"`; no row twice. `offer_pick` is unchanged and leaves out `learned_allow` rows.
- `run()` writes `pool` on a mark when the item has one, with `sampled: True`.
- `summary()`: `reviewed`, `sampled_allows`, `judge_sampled_allows`, `marked_since`, and `decisions` leave out `learned_allow` rows (by the row, whatever the mark). Stops are counted as today. `false_allows` is `review.false_allows(...)`.
- `review.false_allows(decisions, key, now=None)`: today's list (sampled, allowed, latest mark wrong), plus `learned_allow` rows marked wrong; a row with `source == "learned"` is left out when its wrong mark is at least `COOLDOWN_S` old and `MIN_NEW_MARKS` marks under `key` were made after it. (A learned row exists only for a rule that the wrong mark revoked, so its own clock is the cooldown.) A wrong mark on a shadow judge allow stays in for good, as any judge false allow.
- `gate`: `conditions` and `_trigger` both use `review.false_allows(decisions, ekey, now)`; `summary()` gains `now`. `_trigger`'s `need` for a learned false allow: `"the learned rule is revoked; acting again after {day} and {MIN_NEW_MARKS} new marks"`. `COOLDOWN_S` and `MIN_NEW_MARKS` move to `review` (gate re-exports them).

- [ ] **Step 1: Failing tests:** a shadow stop is in `pick()`'s stops; a shadow allow and a learned allow are never in the random sample or the offer; one shadow pick per shadow rule, one learned pick; no row twice; a re-marked shadow-pool row raises no gate count; a sampled `allow:learned` row raises no count but its wrong mark is a false allow; a wrong mark on a shadow judge allow is a false allow for good; accept → act → wrong mark on a learned row → next start demotes; after 7 days and 5 new marks the gate promotes; **a second start after that stays acting**; a wrong mark made while the guard is in shadow holds promotion only until its own cooldown passes; an acting `guard-mode.json` entry from the old code, with a seeded current attack pass, stays acting, and with no attack pass demotes as today.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.** CHANGELOG: the mark field `pool`.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_review tests.test_guard_gate tests.test_guard_offer -v` — expected PASS.
- [ ] **Step 5: Commit** — `feat: rule-shadow and learned review pools; the gate counts a learned row only as a false allow`.

### Task 5: The runner snapshot

**Files:** Modify `lead/runner.py`, `lead/guard/interactive.py` and `lead/guard/broker.py` `main` (both pass `learn.EMPTY`), `metrics/store.py` (`append_checked`); tests in the runner test module, `tests/test_store.py`.

**Interfaces:**
- `store.append_checked(path, fn) -> dict | None`: opens the log `a+b`, takes `LOCK_EX` on it (the lock `store.append` takes), reads the events and the size, calls `fn(events, size, ends_with_newline)`, and appends the event `fn` returns (with the same repair step as `append`), or nothing for `None`. Returns the appended event. `fn` runs under the lock.
- The runner builds the snapshot inside `append_checked(record.path(state), fn)` with an `fn` that returns `None`: `offset = size`; when the file does not end in `\n`, the snapshot is `learn.EMPTY` with one `ctx.say` line; else `learn.snapshot(record.fold_events(events), gate.current_key(...), project.worktree_key, size, learn.eval_vectors(project.worktree))`. `record.fold_events(events)` is `load()`'s folding step, factored out so `load()` and `append_checked` callers share it. A failure gives `learn.EMPTY` and one `ctx.say` line.

- [ ] **Step 1: Failing tests:** `append_checked` sees an event appended by a concurrent `store.append` before it, never after its check (a thread appends while `fn` sleeps; the append lands after the checked event); a guarded start with an acting rule passes it in the snapshot; a forget gives none; a partial last line gives `learn.EMPTY`.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the runner, store, and broker tests — expected PASS.
- [ ] **Step 5: Commit** — `feat: a guarded session starts with one learned-rule snapshot, read under the log lock`.

### Task 6a: Accept, reject, and forget

**Files:** Modify `lead/guard/learn.py`, `lead/guard/review.py`, `bin/bw`; create `lead/guard/trust.py`; tests in `tests/test_guard_learn.py`, `tests/test_guard_review.py`, the CLI test module, `CHANGELOG.md`, the usage map.

**Interfaces:**
- `trust.layout_problem(state, project) -> str | None`: the checks of `runner._guard_ready` (state dir overlaps the worktree or the common dir; a linked guard file), through `sandbox.refuse_overlap` and `sandbox.linked_guard_files`. `runner._guard_ready` calls it (no change in behavior).
- `learn.accept_check(loaded, cand, eval_vecs) -> str | None`: refuses a live duplicate, an eval vector, and any decision (any key) whose `row_digest` equals the candidate's digest (or is `"redacted"`) with `real_stop` or a latest wrong mark.
- `learn.decide_rule(state, action, cand_or_id, project, eval_vecs, now) -> (event | None, why)`: inside `store.append_checked`, it re-folds the events, re-runs `candidates` for the candidate's (key, project, cwd, argv), runs `accept_check` for an accept, and returns the event to append. A `forget` needs a live rule with that id.
- `review.suggest(state, config, project, key, stdin, out)`: only from `cmd_guard` for `bw guard review` without `--list` and without `--remark`, after `run()` returns, and only when `run()` did not end by `q`. It needs a project resolved from the cwd (`resolve_project`), `trust.layout_problem` == `None`, and `key == gate.current_key(config, project.profile, key[1])`; else it prints one line saying why there are no suggestions. It offers candidates of that project only, with the spec's prompt (each argument `shlex.quote`d, then `safe`); `[a]ccept / [r]eject / [s]kip / [q]uit`, EOF is `q`.
- `bw guard forget <id>`: needs the config (add `forget` to the config-loading tuple in `bin/bw`); a live rule's id writes `forget`; an unknown or dead id exits 2.

- [ ] **Step 1: Failing tests:** accept writes one `accept`; reject writes `reject`; skip, `q`, and EOF write nothing; a real stop appended by another writer after the candidate is listed and before the answer refuses the accept (the stop is seen inside `append_checked`); the accept check refuses a real stop, a wrong mark, a redacted legacy row, an eval vector, and a live duplicate; the prompt escapes a `Cf` character; the start offer and `--list` never call `suggest`; a review outside any project, with a layout problem, or with a stale key prints why and writes nothing; `bw guard forget` writes `forget` with the accept's id and an unknown id exits 2.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.** CHANGELOG and usage map in this commit.
- [ ] **Step 4: Run** the learn, review, runner, and CLI tests — expected PASS.
- [ ] **Step 5: Commit** — `feat: accept, reject, and forget learned rules in bw guard review`.

### Task 6b: Listing and status

**Files:** Modify `bin/bw` (`bw guard learned` without a flag), `lead/guard/review.py` (`status_lines`); tests; usage map.

**Interfaces:**
- `bw guard learned`: per (profile, runtime) with a current key, each rule: id, state, `n/3` own marks and sessions, project, cwd, and the vector (quoted, `safe`).
- `status_lines`: one line per guarded profile with rules: `learned rules: 1 acting, 2 shadow, 1 revoked`.

- [ ] **Step 1: Failing tests:** a shadow rule shows `shadow 0/3`; an acting one `acting`; status counts.
- [ ] **Step 2–4:** implement and run.
- [ ] **Step 5: Commit** — `feat: bw guard learned lists rules; bw status counts them`.

### Task 7: Docs and the full check

**Files:** `docs/leads.md` (the guard section), `AGENTS.md` (`learn.py`, `trust.py` rows), `README.md` only if its guard rows name learned rules; create `docs/handoffs/2026-12-06-guard-learned-rules-part-2.md`.

- [ ] **Step 1:** `docs/leads.md` says what rule shadow is, the 3/2 own marks per key, what revokes, that a rule binds one worktree, that an acting rule lifts only while the guard acts, and the one-call residual window.
- [ ] **Step 2:** Regenerate the usage map; run `python3 tests/privacy_check.py`.
- [ ] **Step 3:** Run the full suite in the background. Expected: all pass.
- [ ] **Step 4: Commit** — `docs: learned rules part 2 (rule shadow)`.

## After the build

- Code review: `code-reviewer` plus a deep panel, in one batch.
- PR, CI, merge, deploy (`git pull` in `~/.local/share/balancewheel`).
- The guard code change resets the guard passes and the interactive check: run `bw guard verify` for agy, kimi, and pi; Billy runs `bw guard verify pi --interactive`. `lead/sandbox.py` does not change, so the containment passes stand (check with `bw sandbox verify` status).
- The standalone guard attack runs with `learn.EMPTY`; the broker integration test with a populated snapshot (Task 3) covers the learned path.

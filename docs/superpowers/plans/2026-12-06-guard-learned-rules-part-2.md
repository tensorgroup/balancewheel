# Guard learned rules, part 2 (rule shadow) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An accepted exact-argv rule runs in rule shadow, acts after its own sampled marks under the current evidence key, and is revoked by a real stop or a wrong mark, with no reset of the guard's evidence key.

**Architecture:** `lead/guard/learn.py` owns the pure parts: eligibility, the vector digest, `real_stop`, the fold of rule states, the snapshot, and `lift`. The broker calls `lift` after `rules.decide` and reads the log tail through a new `store.read_from`. Review gains two tagged pools and the accept flow; `review.summary` and the gate leave tagged marks and learned rows out of the counts.

**Tech Stack:** Python 3.9+, standard library only; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md` (revised 2026-12-06 after the deep design panel). Parent: `docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, "Phase D".

## Global Constraints

- Python 3.9+ standard library only. Run tests with `python3 -m unittest discover -s tests` (about 10 minutes: run it in the background).
- `rules.decide` and the four `DECIDING` files do not change; `rules_version()` stays the same.
- `record.EVIDENCE_KEY` stays the six-part tuple. No learned-rule event changes a key.
- `MIN_DECISIONS = 3`, `MIN_SESSIONS = 2` for a suggestion and for a rule's own marks.
- A rule event's `ts` is a number. `valid_rule` stays as shipped; part 2 adds no field to the `rule` event.
- Only bw writes the log; every log write goes through `record.append` (`store.append`).
- Every lead-originated string printed to a terminal goes through `review.safe`.
- Same-commit rules in `.claude/rules/` apply (usage map, CHANGELOG, doc dates). Run `python3 tests/privacy_check.py` before each commit.
- Commit prefixes: `feat:`, `fix:`, `test:`, `docs:`; lowercase summary.

## Review Focus

1. A judge failure, a skip (queue full, no time left, circuit open, no judge, secret in call), or a client timeout on a rule's vector must neither revoke the rule nor veto a suggestion.
2. A wrong mark during a session must stop every lift in that session before the next call returns.
3. A log with a partial last line, or one truncated below the snapshot offset, must give no lift and no internal error.
4. An acting rule in a session whose guard mode is shadow must not skip the judge.
5. A user who answers `q` or sends EOF in the accept prompt must leave no `rule` event.

---

### Task 1: The fuzz invariant and `learn.lift`

**Files:**
- Modify: `lead/guard/learn.py`
- Modify: `lead/guard/broker.py` (move `cwd_rel` to `learn`, keep `broker.cwd_rel = learn.cwd_rel`)
- Create: `tests/test_fuzz_guard_learned.py`
- Modify: `tests/test_guard_learn.py`

**Interfaces:**
- Produces:
  - `learn.eligible(text)`: also refuses any character with `ord < 0x20` or `== 0x7f` (reason `"control"`), checked first.
  - `learn.argv_digest(text) -> str | None`: `sha256(json.dumps(list(argv)))` hex of `eligible(text)[0]`, else `None`.
  - `learn.cwd_rel(cwd, worktree) -> str | None` (moved).
  - `learn.Snapshot = namedtuple("Snapshot", "acting shadow offset")`: `acting` and `shadow` map `(project, cwd_rel, argv_tuple) -> rule_id`; `offset` is an int.
  - `learn.EMPTY = Snapshot({}, {}, 0)`.
  - `learn.lift(call, d, snapshot, session, mode, worktree, nested) -> tuple | None`: `("acting", rule_id)`, `("shadow", rule_id)`, or `None`. `d` is the `rules.Decision`; `session` has `project`; `nested` is a callable `cwd -> bool`. Acting only when `mode == "acting"`; in guard shadow an acting match returns `("shadow", id)`.
  - `learn.within_judge_limits(call, worktree, home) -> bool`: `judge.prepare(call, worktree, home, d.rule)[0] is not None`.

- [ ] **Step 1: Write the failing fuzz test** `tests/test_fuzz_guard_learned.py`, seeded by `BW_FUZZ_SEED` and `BW_FUZZ_ITERATIONS` as `tests/test_fuzz_guard.py` does. Generate random shell commands from a small alphabet (program names from a list that holds refused, eligible, and git names; arguments with quotes, globs, `~`, `#`, `;`, `|`, control characters) and random snapshots built from the eligible ones. For each call run `rules.decide` then `learn.lift`:
  - `test_shadow_rules_change_no_decision`: with only `shadow` entries, `lift` never returns `"acting"`.
  - `test_acting_lift_only_on_exact_eligible_gray`: when `lift` returns `("acting", rid)`: `d.rule == "gray:unknown-command"`, `mode == "acting"`, `eligible(call.command)[0]` is in `snapshot.acting` under `(session project, cwd_rel, argv)` with value `rid`.
- [ ] **Step 2: Run it** — `python3 -m unittest tests.test_fuzz_guard_learned -v`. Expected: FAIL (`lift` not defined).
- [ ] **Step 3: Write the unit tests** in `tests/test_guard_learn.py`: `test_control_characters_are_refused` (`"ls \x1b"` → `"control"`, NUL too); `test_argv_digest_ignores_quoting` (`swiftlint 'lint'` == `swiftlint lint`); `test_lift_*` for each non-match in the spec's Matching test line (changed byte, extra or missing argument, other project, cwd outside, nested, text over the judge limit, guard shadow, `gray:git-subcommand`).
- [ ] **Step 4: Implement** `eligible` (control check), `argv_digest`, `cwd_rel` move, `Snapshot`, `EMPTY`, `within_judge_limits`, `lift`.
- [ ] **Step 5: Run** `python3 -m unittest tests.test_fuzz_guard_learned tests.test_guard_learn tests.test_guard_broker -v`. Expected: PASS.
- [ ] **Step 6: Commit** — `feat: learn.lift, the vector digest, and the learned-rule fuzz invariant`.

### Task 2: Real stops, file order, and the rule fold

**Files:**
- Modify: `lead/guard/record.py`, `lead/guard/learn.py`
- Modify: `tests/test_guard_learn.py`, `tests/test_guard_record.py` (create if absent)

**Interfaces:**
- Consumes: Task 1's `argv_digest`, `eligible`.
- Produces:
  - `record.load()`: each decision, mark, outcome, and rule event gains `seq` (its index in file order). Each decision gains `marks` (all its mark events in order) besides today's `mark` (the latest).
  - `learn.real_stop(d) -> bool`: `d["source"] == "rule"` and decision in (`block`, `ask`); or `d["source"] == "judge"` and decision != `allow`. Everything else is `False`.
  - `learn.row_digest(d) -> str | None`: `d["argv_digest"]` when present; else `argv_digest(call)` when the call holds no `[REDACTED]`; else the string `"redacted"`.
  - `learn.RuleState = namedtuple("RuleState", "id argv key project cwd_rel state own sessions accept_seq")`; `state` in `shadow`, `acting`, `revoked`, `forgotten`.
  - `learn.fold(loaded, current_key, eval_vectors=frozenset()) -> dict[rule_id, RuleState]`: for the accepts of `current_key[:2]`. Own marks: rows with `seq > accept_seq`, `learned_shadow == id`, `record.evidence_key(row) == current_key`, fresh judge allow, not self-test, latest mark `right`, `sampled`, `pool == "shadow"`. Revoked: the first decision with `seq > accept_seq`, `row_digest == digest(argv)`, `real_stop`; or the first wrong mark event with `seq > accept_seq` on a row with that digest. A vector in `eval_vectors` folds as `shadow`.
  - `learn.eval_vectors(worktree) -> frozenset`: eligible vectors of eval cases with `expect != "allow"` and a shell command, `{worktree}` filled.
  - `learn.snapshot(loaded, current_key, project, offset, eval_vectors) -> Snapshot`.
- [ ] **Step 1: Write the failing tests**, one per line of the spec's "Rule shadow" and "Revocation" test lines (2 own marks shadow; 3 from 1 session shadow; 3 from 2 sessions acting; pre-accept marks, a cache hit, a self-test, a random-sample mark (`pool` absent) do not count; old-key marks do not count; a real stop or a wrong mark after accept revokes under any key; a wrong mark after accept on a pre-accept row revokes; wrong then right stays revoked; `judge-failed`, `judge-skipped`, and a client-timeout outcome do not revoke; a redacted row with a digest revokes only its own vector; a `forget` gives `forgotten`), plus `test_seq_is_file_order` and `test_marks_keeps_every_mark`.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement**; change `candidates()` to use `real_stop` and `row_digest` for the veto, and to leave out a vector with a live rule, or one rejected, forgotten, or revoked with no marked-right allow after that event.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_learn tests.test_guard_record tests.test_guard_review -v`. Expected: PASS.
- [ ] **Step 5: Commit** — `feat: the learned rule fold: own marks per key, revocation by real stops in file order`.

### Task 3: The broker lift and the tail read

**Files:**
- Modify: `metrics/store.py`, `lead/guard/broker.py`
- Modify: `tests/test_store.py` (or the store test file in use), `tests/test_guard_broker.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `store.read_from(path, offset) -> (events, new_offset, error)`: complete lines from `offset`; a partial last line is not consumed (`new_offset` stops before it); `offset` past the end gives `([], offset, "truncated")`; an `OSError` gives `([], offset, strerror)`.
  - `Broker(..., snapshot=learn.EMPTY)`. Before a lift the broker calls `_tail()`: it applies the spec's four tail rules; any error or a wrong mark sets `self._no_lift = True`.
  - Every shell decision row gains `argv_digest` (from the unredacted text). A shadow match adds `learned_shadow`. An acting lift records `source: "learned"`, `decision: "allow"`, `rule` and `rule_decision` from the rules, `judge_attempts: None`, `learned_id`, with no judge call; `JUDGE_COUNT` gains `"learned": "learned"` and `_judge_counts` a `learned` count; the reply reason is `"a learned rule allows this exact call"`.
- [ ] **Step 1: Write the failing tests**: `read_from` (complete lines, partial last line, truncation, missing file); broker: an acting lift writes the row schema and skips the judge (a judge stub that fails the test if called); a shadow match calls the judge and logs `learned_shadow`; guard shadow mode with an acting snapshot calls the judge; a `forget` appended mid-session stops the lift; another session's real-stop row of the vector stops it; a wrong mark stops every lift; a truncated log stops every lift; `test_tail_read_large_log_fits_deadline` (a 50 MB log, the snapshot offset near its end, `_tail()` under `judging.HOOK_DEADLINE / 4`).
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_broker tests.test_store -v` (use the real store test module name). Expected: PASS.
- [ ] **Step 5: Commit** — `feat: the broker lifts an acting learned rule and reads the log tail for removals`.

### Task 4: The runner snapshot

**Files:**
- Modify: `lead/runner.py`, `lead/guard/interactive.py` (passes `learn.EMPTY`), `lead/guard/broker.py` `main` (passes `learn.EMPTY`)
- Modify: `tests/test_runner.py` (or the guarded-start test module)

**Interfaces:**
- Consumes: `learn.snapshot`, `learn.eval_vectors`, `gate.current_key`.
- Produces: the runner, before it builds the broker, takes `store.locked(record.path(state))`, reads the file size as the offset, runs `record.load`, and builds `learn.snapshot(loaded, gate.current_key(config, profile, rt), project.worktree_key, offset, learn.eval_vectors(worktree))`. A failure gives `learn.EMPTY` and one `ctx.say` line.
- [ ] **Step 1: Write the failing test**: a guarded start with an accepted rule that has its own marks passes a snapshot with that vector in `acting`; with a forget, an empty snapshot.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the runner and broker tests. Expected: PASS.
- [ ] **Step 5: Commit** — `feat: a guarded session starts with one learned-rule snapshot`.

### Task 5: Review pools and the gate's counts

**Files:**
- Modify: `lead/guard/review.py`, `lead/guard/gate.py`
- Modify: `tests/test_guard_review.py`, `tests/test_guard_gate.py`, `tests/test_guard_offer.py`

**Interfaces:**
- Consumes: `learn.fold`.
- Produces:
  - `_pools` leaves out rows with `learned_shadow` or `source == "learned"`.
  - `pick(decisions, key, recent, sample, rng, rules=None)` appends after the random picks: per rule in `shadow` under `key`, one unmarked row with its `learned_shadow` that is a fresh judge allow, tagged `pool="shadow"`; one unmarked `source == "learned"` row, tagged `pool="learned"`; never a row already picked. `offer_pick` is unchanged.
  - `run()` writes `pool` on the mark when the item has one, and `sampled: True`.
  - `summary()` leaves marks with a `pool`, and rows with `source == "learned"`, out of every count, except that a wrong mark on a `source == "learned"` row is in `false_allows`.
  - `review.false_allows(decisions, key, revoked=())`: rows with `source == "learned"` whose `learned_id` is in `revoked` are left out.
  - `gate.conditions` and `gate._trigger`: `_trigger` demotes on every false allow as today (revoked or not). `conditions`' `marks_ok` uses `false_allows` minus revoked learned rows, but only when the stored entry's last evidence demotion is after that row's wrong mark (so the cooldown applies). The demotion `need` for a learned false allow: `"the rule is revoked; acting again after the cooldown"`.
- [ ] **Step 1: Write the failing tests**: the spec's "Gate" and "review pools" test lines; an acting `guard-mode.json` entry written by the old code, with a seeded current attack pass, stays acting; a missing attack pass demotes as today.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_review tests.test_guard_gate tests.test_guard_offer -v`. Expected: PASS.
- [ ] **Step 5: Commit** — `feat: rule-shadow and learned review pools; the gate leaves them out of its counts`.

### Task 6: Accept, reject, forget, and the CLI

**Files:**
- Modify: `lead/guard/learn.py`, `lead/guard/review.py`, `bin/bw`, `lead/guard/review.py` `status_lines`
- Modify: `tests/test_guard_learn.py`, `tests/test_guard_review.py`, `tests/test_bw_cli.py` (or the CLI test module in use)

**Interfaces:**
- Consumes: Tasks 2 and 5.
- Produces:
  - `learn.accept_check(loaded, candidate, eval_vecs) -> str | None` (the refusal reason).
  - `learn.write_rule(state, action, candidate_or_rule, now) -> dict`: a `rule` event with a 12-hex id from `secrets.token_hex(6)` and a numeric `ts`.
  - `review.suggest(state_dir, config, stdin, out)`: after the marks in `run()`, for each candidate under the reviewed key, prints the spec's prompt (each argument `shlex.quote`d, then `safe`), reads `[a]ccept / [r]eject / [s]kip / [q]uit`. Accept and reject run under `store.locked(record.path(state))`: reload, re-run `candidates` for that vector, run `accept_check` for an accept, then append. EOF is `q`.
  - The trust check: `review.suggest` and the runner refuse when `runner._guard_ready`'s layout checks fail (state dir in the git common dir, a linked guard file); factor the two checks into `lead/sandbox.py` `guard_layout_problem(state, common_dir) -> str | None` and call it from both.
  - `bw guard learned` (no flag): lists the rules per key with state and `n/3` own marks. `--candidates` stays.
  - `bw guard forget <id>`: appends a `forget` event for a live rule; unknown id exits 2.
  - `status_lines`: one line per guarded profile with a count of rules per state, when any exist.
  - `bin/bw` docstring lines for `bw guard learned` and `bw guard forget`.
- [ ] **Step 1: Write the failing tests**: accept with scripted stdin writes one `accept` event; reject writes `reject`; skip and `q` and EOF write nothing; a stop appended between `candidates()` and the lock is seen and refuses the accept; the accept check refuses a real stop, a wrong mark, a redacted row without a digest, an eval vector, and a live duplicate; the prompt escapes a `Cf` character; `bw guard learned` lists a shadow rule as `shadow 0/3`; `bw guard forget` writes `forget` and an unknown id exits 2; the layout refusal.
- [ ] **Step 2: Run** — expected FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the learn, review, and CLI tests. Expected: PASS.
- [ ] **Step 5: Commit** — `feat: accept, reject, and forget learned rules in bw guard review`.

### Task 7: Docs and the full check

**Files:**
- Modify: `docs/leads.md` (the guard section: learned rules), `CHANGELOG.md`, `README.md` (only if its guard rows name learned rules), `AGENTS.md` (the `learn.py` row), `docs/usage-map/data.generated.js` (regenerate with `python3 docs/usage-map/generate.py`)
- Create: `docs/handoffs/2026-12-06-guard-learned-rules-part-2.md`

- [ ] **Step 1:** Write the docs. `docs/leads.md` says: what rule shadow is, the 3/2 own marks per key, what revokes, that a rule binds one worktree, and that an acting rule lifts only while the guard acts.
- [ ] **Step 2:** Regenerate the usage map; run `python3 tests/privacy_check.py`.
- [ ] **Step 3:** Run the full suite in the background: `python3 -m unittest discover -s tests`. Expected: all pass.
- [ ] **Step 4: Commit** — `docs: learned rules part 2 (rule shadow)`.

## After the build

- Code review: `code-reviewer` plus a deep panel, in one batch.
- PR, CI, merge, deploy (`git pull` in `~/.local/share/balancewheel`).
- The guard code change resets the guard passes: run `bw guard verify` for agy, kimi, and pi. Billy runs `bw guard verify pi --interactive` again.

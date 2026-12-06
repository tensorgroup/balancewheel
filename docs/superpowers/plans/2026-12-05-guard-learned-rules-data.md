# Guard learned rules, part 1: the data slice — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (the tasks share `lead/guard/learn.py`). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Start to gather the evidence that learned rules need, and show what would be suggested, with no change to any guard decision.

**Architecture:** The broker adds two fields to each new decision row. `lead_grants` write-denies the guard state files in last position. A new module, `lead/guard/learn.py`, owns call eligibility, `rule` event validation, and the read-only candidates report behind `bw guard learned --candidates`. Part 2 (the lift, the key part, accept and revoke) gets its own plan after this ships. The state-dir-in-a-grant check moves to part 2, where the runner and review first use learned rules; this slice reads no rule to act on.

**Tech Stack:** Python 3.9+ standard library only; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md` (sections "Which calls are eligible", "The refused set", "When a suggestion appears", "Where it lives", "Delivery" item 1).

## Global Constraints

- Python 3.9+ standard library only. Run tests from the repo root: `python3 -m unittest discover -s tests -v`.
- No decision changes in this slice: `rules.decide`, `_shell_judge`, the gate, and the evidence key stay as they are.
- A row without `judge_attempts` or `cwd_rel` is not evidence.
- Thresholds: at least **3** evidence decisions with distinct ids, from at least **2** sessions; at most **12** arguments.
- Learnable rule: `gray:unknown-command` only.
- Fixtures are synthetic (`.claude/rules/fixtures.md`); the privacy check must pass.
- Same-commit rules: CHANGELOG `[Unreleased]`, usage map regenerated, `docs/leads.md` date, `AGENTS.md` module map.
- Commit prefixes `feat:`/`fix:`/`test:`/`docs:`, lowercase summary.

## Review Focus

- A call text with a quoted `#` or a quoted glob (`grep '#x' a`, `ls 'a*'`): refused (the spec refuses `#` and glob characters anywhere). Test in Task 3.
- A row from before this slice (no `judge_attempts`, no `cwd_rel`): never counted, never crashes the report. Test in Task 4.
- A `rule` event with a wrong type in a field (`argv` a string, `key` of length 1): dropped with a warning, the rest of the log loads. Test in Task 3.
- A state dir inside the git common dir (a custom `state_dir`): the lead cannot append to `guard.jsonl` or its lock, under real `sandbox-exec`. Test in Task 2.
- An empty or missing guard log: `bw guard learned --candidates` prints a plain "no evidence" line and exits 0. Test in Task 4.

---

### Task 1: New row fields `judge_attempts` and `cwd_rel`

**Files:**
- Modify: `lead/guard/broker.py` (the `ev` dict near line 325, and `_record` near line 369)
- Test: `tests/test_guard_broker.py`

**Interfaces:**
- Produces: each decision row has `judge_attempts` (int; `result.attempts` when the call was gray and judged, `0` for a cache hit, `None` when not gray) and `cwd_rel` (str: `os.path.relpath(call.cwd, worktree)` when the real cwd is inside the worktree, `"."` at its root; `None` outside it or when `call.cwd` is empty).

- [ ] **Step 1: Write the failing tests** in `tests/test_guard_broker.py`, using the file's existing broker fixture:
  - `test_row_has_cwd_rel_for_a_subdir`: a shell call with cwd `<wt>/src` logs `cwd_rel == "src"`; at `<wt>` it logs `"."`; at a dir outside the worktree it logs `None`.
  - `test_row_has_judge_attempts`: a judged gray call logs `judge_attempts == 1`; the same call again within the cache window logs `0`; a rule allow logs `None`.
- [ ] **Step 2: Run them; expect FAIL** (`KeyError` or `None != ...`): `python3 -m unittest tests.test_guard_broker -k cwd_rel -k judge_attempts -v`
- [ ] **Step 3: Implement.** Compute `cwd_rel` from the real paths of `call.cwd` and `self.ctx.worktree` in the `ev` dict; set `judge_attempts` in `_record` from `result.attempts` when gray. Check that `JudgeResult` carries `attempts` (`judging.py`, the cache hit sets it to 0).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_broker -v`; expect OK.
- [ ] **Step 5: Commit** `feat: guard decision rows log judge_attempts and cwd_rel`

### Task 2: Write-deny the guard state files in last position

**Files:**
- Modify: `lead/sandbox.py` (`lead_grants`, beside the last-position `state/seats` deny, before the rename-node loop)
- Test: `tests/test_sandbox.py`

**Interfaces:**
- Produces: `lead_grants(...).rules` ends (before the node denies) with `("deny", "literal", <state>/<name>)` for each name in `GUARD_STATE` and for `guard.jsonl.lock`.

- [ ] **Step 1: Write the failing tests:**
  - `test_guard_state_files_are_write_denied_last`: with a state dir inside the worktree's git common dir, each guard file and `guard.jsonl.lock` has a deny literal after every allow rule in `rules`.
  - `test_guard_log_append_fails_under_sandbox_exec` (`skipUnless(shutil.which("sandbox-exec"))`): with the state dir inside `<wt>/.git/bw-state`, `python3 -m lead.sandbox run ... -- /bin/sh -c 'echo x >> <state>/guard.jsonl'` exits non-zero and the file is unchanged; `echo x >> <state>/guard.jsonl.lock` fails the same way; a write to `<wt>/ok` succeeds.
- [ ] **Step 2: Run; expect FAIL.** `python3 -m unittest tests.test_sandbox -k guard_state -k guard_log_append -v`
- [ ] **Step 3: Implement** the deny literals in `lead_grants`, in the block that appends the `state/seats` deny.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_sandbox -v`; expect OK.
- [ ] **Step 5: Commit** `fix: no lead can write the guard state files, also with a state dir inside a write grant (resets containment passes for every lead)`

### Task 3: `lead/guard/learn.py`: eligibility, the refused set, `rule` event validation

**Files:**
- Create: `lead/guard/learn.py`
- Modify: `lead/guard/record.py` (`load` returns `"rules"`)
- Test: `tests/test_guard_learn.py` (new)

**Interfaces:**
- Produces:
  - `LEARNABLE = ("gray:unknown-command",)`, `MAX_ARGS = 12`, `REFUSED: frozenset` (the spec's "The refused set", verbatim, plus `gh` and `git`).
  - `eligible(text: str) -> tuple` returning `(argv: tuple, None)` or `(None, reason: str)`. Reasons, exactly: `"comment"`, `"redacted"`, `"operator"`, `"expansion"`, `"glob"`, `"tilde"`, `"program-path"`, `"refused-program"`, `"too-many-args"`, `"empty"`.
  - `valid_rule(event: dict) -> str | None`: `None` when valid, else a one-line reason.
  - `record.load(state)["rules"]`: the valid `rule` events in log order; an invalid one adds a warning `"rule event <id>: <reason>"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_guard_learn.py`:
  - `eligible("swiftlint lint --strict") == (("swiftlint", "lint", "--strict"), None)`
  - each refusal: `"a # b"` → `"comment"`; `"grep '#x' a"` → `"comment"`; `"tool KEY=[REDACTED]"` → `"redacted"`; `"a | b"`, `"a && b"`, `"a; b"`, `"a &"`, `"(a)"`, `"a\nb"`, `"a > f"` → `"operator"`; `"echo $HOME"`, ``"echo `x`"`` → `"expansion"`; `"ls a*"`, `"ls 'a*'"`, `"ls a?"`, `"ls [ab]"` → `"glob"`; `"cat ~/x"` → `"tilde"`; `"./x"`, `"/usr/bin/x"`, `"X=1 tool"` → `"program-path"`; `"curl https://example.com"`, `"timeout 5 tool"`, `"git frob"`, `"gh pr view 12"` → `"refused-program"`; 13 arguments → `"too-many-args"`; `""` → `"empty"`.
  - `valid_rule`: a valid accept event is `None`; `argv` as a string, an empty `argv`, `key` of length 1, `action` `"grant"`, a missing `id`, `v` other than 1 each give a reason.
  - `test_load_keeps_valid_rules_and_warns_on_bad`: a log with one valid and one bad `rule` event gives `rules` of length 1 and one warning; the decisions still load.
- [ ] **Step 2: Run; expect FAIL** (`ModuleNotFoundError`): `python3 -m unittest tests.test_guard_learn -v`
- [ ] **Step 3: Implement.** `eligible` checks `#`, `[REDACTED]`, and `*?[` on the raw text first, then `lexer.lex(text, "")`: any `Op` → `"operator"`; any word with a truthy `unexpanded` → `"expansion"`; a word starting with `~` → `"tilde"`; a program not matching `^[A-Za-z0-9][A-Za-z0-9._+-]*$` → `"program-path"`. Schema for `valid_rule`: `type == "rule"`, `v == 1`, `id` 12 lowercase hex, `action in ("accept", "reject", "forget")`, `argv` a non-empty list of str, `project` str, `cwd_rel` str, `key` a list of 2 str, `evidence` a list of str, `ts` a number.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_learn tests.test_guard_review -v`; expect OK.
- [ ] **Step 5: Commit** `feat: guard call eligibility and rule event validation for learned rules`

### Task 4: The candidates report, `bw guard learned --candidates`

**Files:**
- Modify: `lead/guard/learn.py`, `bin/bw` (the `guard` subparsers near line 665, and the dispatch near line 516)
- Test: `tests/test_guard_learn.py`, `tests/test_bw_cli.py` (or the file that tests `bw guard review` dispatch; find it with `grep -l '"review"' tests/*.py`)

**Interfaces:**
- Consumes: `eligible`, `LEARNABLE`, `record.load`, `record.evidence_key`, `review.allowed`, `review.real`.
- Produces: `candidates(decisions: list) -> dict` with keys `"suggest"` (list of `{"key", "project", "cwd_rel", "argv", "ids", "sessions"}`), `"near"` (list of `{"key", "project", "cwd_rel", "argvs"}`: vectors of equal length that differ in exactly one position, 2 or more), `"refused"` (dict reason → count, over judge allows marked right and sampled). `MIN_DECISIONS = 3`, `MIN_SESSIONS = 2`.

- [ ] **Step 1: Write the failing tests:**
  - `test_three_from_two_sessions_is_a_suggestion`; `test_three_from_one_session_is_not`; `test_two_is_not`.
  - `test_cache_hit_is_not_evidence` (`judge_attempts == 0`); `test_row_without_new_fields_is_not_evidence`; `test_unsampled_or_wrong_is_not_evidence`; `test_client_timeout_is_not_evidence` (acting, outcome `client-timeout`).
  - `test_a_stop_of_the_vector_under_any_key_vetoes` (a block row of the same text under another rules version); `test_a_wrong_mark_of_the_vector_vetoes`.
  - `test_keys_do_not_mix`: 2 decisions under one full evidence key and 1 under another give no suggestion.
  - `test_project_and_cwd_bind`: the same text from two cwds is two groups.
  - `test_near_groups_differ_in_one_position`; `test_refused_counts_by_reason`.
  - CLI: `bw guard learned --candidates` with no log prints `no evidence yet` and exits 0; with a suggestion it prints the key, `project`, `cwd`, each argument through `shlex.quote` then `review.safe`, and the counts.
- [ ] **Step 2: Run; expect FAIL.** `python3 -m unittest tests.test_guard_learn -v`
- [ ] **Step 3: Implement** `candidates` and a `print_candidates(result, out)` in `learn.py`; add `learned` to the `guard` subparsers with `--candidates` (required in this slice; without it, print `bw: learned rules arrive in a later version; use --candidates` and exit 2). Let `review.safe` also escape Unicode category `Cf` characters, with a test in `tests/test_guard_review.py` (`"‮"` is escaped).
- [ ] **Step 4: Run** `python3 -m unittest tests.test_guard_learn tests.test_guard_review -v` and the CLI test file; expect OK.
- [ ] **Step 5: Commit** `feat: bw guard learned --candidates shows the rules marks would suggest`

### Task 5: Docs, map, and verification

**Files:**
- Modify: `docs/leads.md` (date line; a short "Learned rules (part 1)" section under the guard review section), `CHANGELOG.md` (`[Unreleased]`: Added and Fixed entries), `AGENTS.md` (`learn.py` in the `lead/guard/` line), `docs/usage-map/data.generated.js` (regenerate), `docs/usage-map/infra.js` if a journey changed.

- [ ] **Step 1:** Write the docs; run `python3 docs/usage-map/generate.py`.
- [ ] **Step 2:** Run `python3 tests/privacy_check.py` (clean) and `python3 -m unittest discover -s tests` (OK).
- [ ] **Step 3: Commit** `docs: learned rules part 1 in leads.md, changelog, module map, usage map`
- [ ] **Step 4: Attack after the last commit** (scratch `BALANCEWHEEL_CONFIG`, never the real state): `bw sandbox verify agy`, `bw sandbox verify kimi`, `bw sandbox verify pi` (Task 2 resets containment passes for every lead); `bw guard verify agy` and `bw guard verify kimi` (Task 1 changes the broker). Each prints `PASS` and records a pass. Kimi's guard verify needs the hook block in `~/.kimi-code/config.toml`: back the file up, install, attack, restore, and confirm with `cmp`.
- [ ] **Step 5:** Code review (code-reviewer + the panel), fix findings, push, open the PR, merge when CI passes, deploy.

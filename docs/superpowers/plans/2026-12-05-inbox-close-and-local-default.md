# Inbox close and task worktrees without origin (part A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user can close stale asks, a cleanly ended lead closes its own asks, and bw makes task worktrees in a repo with no `origin` remote.

**Architecture:** Part A of the design (sections 1 and 2). Inbox closes are `withdraw` events through the existing locked `withdraw_many`. The runner closes a run's asks after its last drain, only on exit status 0. `taskworktree._default_ref` gets a local fallback used only when no `origin` remote exists.

**Tech Stack:** Python 3.9+ standard library; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-inbox-close-and-panel-dirs-design.md`

## Global Constraints

- Python 3.9+ standard library only. Tests: `python3 -m unittest discover -s tests -v`.
- Commits: lowercase summary with `feat:`/`fix:`/`test:`/`docs:`.
- Same-commit rules: CHANGELOG `[Unreleased]` for a new command, output, or config key; regenerate the usage map (`python3 docs/usage-map/generate.py`) for a `bw` command or module change; `docs/leads.md` date line when its text changes.
- Privacy check clean: `python3 tests/privacy_check.py`.
- Lead-written text printed by bw goes through `lead.guard.review.safe`.
- Do not weaken any existing test.

## Review Focus

1. A lead killed by a signal or exiting nonzero after publishing an ask: the ask stays open.
2. A → switch → B → clean exit: A's open asks close too.
3. A user answer racing a close: whichever is first under the inbox lock wins; no crash, no double record.
4. A repo with an `origin` remote and no `origin/HEAD`: still refused with today's advice (no silent local fallback).
5. A detached main checkout with no `origin`: refused, with a reason that names the detached HEAD.

---

### Task 1: `inbox.close_on_exit` config key

**Files:**
- Modify: `metrics/config.py` (`INBOX_DEFAULTS`, the `inbox` validation at the `_validate_defaults(obj, "inbox", ...)` call)
- Modify: `balancewheel.example.json` (only if it lists `inbox`; check first)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `config["inbox"]["close_on_exit"]` is a `bool`, default `True`. `stale_hours` keeps its int rule.

- [ ] Write failing tests: default is `True`; `false` loads as `False`; `1`, `"yes"`, and `null` fail with `inbox.close_on_exit: must be true or false`; an unknown inbox key still fails.
- [ ] Run them; expect failures.
- [ ] Implement: validate `close_on_exit` as a bool before handing the int keys to `_validate_defaults` (pop it from a copy of the given object, then merge).
- [ ] Run `python3 -m unittest tests.test_config tests.test_fuzz_config`; expect OK.
- [ ] Commit `feat: inbox.close_on_exit config key`.

### Task 2: `bw inbox close`, withdraw labels, and the answer hint

**Files:**
- Modify: `lead/inbox.py` (new `close_by_user`, `close_stale`; fold keeps `cause`)
- Modify: `bin/bw` (parser for `inbox [close] [ids...] [--reason R] [--stale] [--project] [--all]`, `cmd_inbox`, `cmd_answer`, usage lines)
- Test: `tests/test_inbox.py` (module functions), `tests/test_bw_inbox.py` or the existing CLI test file that covers `cmd_inbox` (find with `grep -ln "cmd_inbox\|\"inbox\"" tests`)

**Interfaces:**
- Produces: `inbox.close_by_user(state, ids, reason) -> list[withdraw rec]` (`from: "user"`, default reason `"closed by you"`); `inbox.close_stale(state, hours, project=None, now=None) -> list[withdraw rec]` (`from: "user"`, reason `"closed as stale"`); `inbox.withdraw_label(withdrawn: dict) -> str`.
- The fold copies `cause` into `withdrawn` (`None` when absent).

- [ ] Write failing tests:
  - `close_by_user` closes an open ask; a second call returns `[]`; an answered ask and a notice id return `[]`.
  - `close_stale` with hours 24 closes only asks older than 24 h; `project=` limits to that worktree key; hours 0 closes nothing.
  - `withdraw_label`: `from user` → `closed by you`; `from bw, cause lead-ended` → `closed when its lead ended`; `from bw` → `expired by bw`; `from lead` → `withdrawn by the lead`.
  - CLI: `bw inbox close <id>` prints `bw: closed <id>` and exits 0; an unknown id prints `bw: <id> is not an open ask` and exits 1; `bw inbox close --stale` prints each closed id with its first line; `bw inbox close` with no ids and no `--stale` exits 2 with a usage line; `bw inbox --all` shows the new labels.
  - `bw answer` on a withdrawn ask prints the extra line `bw: this ask was closed; the next lead sees your answer without the question — put the context in your answer`.
- [ ] Run; expect failures.
- [ ] Implement with `withdraw_many` (one lock). Ids and text printed through `safe`.
- [ ] Run `python3 -m unittest tests.test_inbox` and the CLI test file; expect OK.
- [ ] Commit `feat: bw inbox close closes asks by id or as stale; withdraw labels name who closed`.

### Task 3: a cleanly ended lead closes its run's asks

**Files:**
- Modify: `lead/inbox.py` (new `close_run`)
- Modify: `lead/runner.py` (`run()`: collect session ids; exit path)
- Test: `tests/test_inbox.py`, `tests/test_runner.py` (the existing fake-lead session tests)

**Interfaces:**
- Consumes: Task 1 `config["inbox"]["close_on_exit"]`; Task 2 `cause` in the fold.
- Produces: `inbox.close_run(state, worktree_key, session_ids, now=None) -> list[withdraw rec]` — withdraws open asks of that key whose `session_id` is in `session_ids`; record `from: "bw"`, `cause: "lead-ended"`, reason `"its lead ended"`.

- [ ] Write failing tests:
  - `close_run` closes only asks of the given sessions and key; notices untouched.
  - Runner: a fake lead that publishes an ask and exits 0 → the ask is withdrawn with `cause: "lead-ended"`, and the runner prints `bw: closed 1 open ask of this lead — bw inbox --all shows them; bw answer <id> still works`.
  - Exit 3 → ask open. Killed by SIGTERM → ask open. `close_on_exit: false` → ask open.
  - Switch case: session A publishes an ask, the run switches to B, B exits 0 → A's ask is withdrawn.
  - An ask published on the way out (after the last loop drain) is closed.
- [ ] Run; expect failures.
- [ ] Implement: `run()` keeps `run_sessions` (append each `session.id` at creation). On the `"exit"` path, after `session.drain(ctx)` and `finish_guard`, when `config["inbox"]["close_on_exit"]` and `session.proc.returncode == 0`, call `close_run` inside `try/except OSError` (a failure prints `bw: could not close this lead's asks (<Type>)` and never changes the exit code).
- [ ] Run `python3 -m unittest tests.test_inbox tests.test_runner`; expect OK.
- [ ] Commit `feat: a lead that ends cleanly closes its open asks`.

### Task 4: task worktrees in a repo with no `origin` remote

**Files:**
- Modify: `lead/taskworktree.py` (`_default_ref`, `default_local`, `_short`, `NO_DEFAULT` messages)
- Modify: `lead/start.py` (`_default_short` uses `taskworktree._short`)
- Modify: `lead/protocol/checkpoint.md` (drop the `.claude/worktrees/` fallback; recommend `bw start` in every case, and `git remote set-head origin -a` when an `origin` remote has no HEAD)
- Test: `tests/test_taskworktree_git.py` (real git repos), `tests/test_start.py`

**Interfaces:**
- Produces: `_default_ref(worktree, run) -> (ref | None, failed)` where `ref` is `refs/remotes/origin/<b>` as today, or `refs/heads/<b>` when the repo has no `origin` remote (`git config --get remote.origin.url` exits 1) and the main checkout is on branch `<b>` with a commit. `_short(ref)` strips either prefix. `default_local` returns a `refs/heads/` ref unchanged after the commit check.
- New message `NO_DEFAULT_DETACHED = "no default branch: the main checkout is not on a branch"`.

- [ ] Write failing tests (real `git init` repos in a temp dir, as the existing git tests do):
  - no remote, main on `trunk`: `make` creates a worktree whose base is `trunk`'s commit; `_short` gives `trunk`; the start menu line says `(from trunk)`.
  - no remote: a task branch merged into `trunk` sweeps as merged (`ancestor` true); the GitHub check is not called.
  - an `origin` remote with no `origin/HEAD`: `make` raises `NO_DEFAULT` as today.
  - no remote, detached main checkout: `make` raises `NO_DEFAULT_DETACHED`.
- [ ] Run; expect failures.
- [ ] Implement. Git runs from the main worktree with the module's existing `_git` (SAFE flags).
- [ ] Run `python3 -m unittest tests.test_taskworktree tests.test_taskworktree_git tests.test_start tests.test_fuzz_taskworktree`; expect OK.
- [ ] Commit `feat: bw makes task worktrees in a repo with no origin remote`.

### Task 5: docs, map, and full verification

**Files:** `docs/leads.md` (inbox section: `bw inbox close`, the clean-exit close, `close_on_exit`; "Where a lead works": the local default; date line), `CHANGELOG.md` (`[Unreleased]` Added: `bw inbox close`, `inbox.close_on_exit`, task worktrees with no origin; Changed: a clean lead exit closes its asks), `README.md` everyday commands only if it lists `bw inbox`, `docs/usage-map/data.generated.js` (regenerate), `docs/usage-map/infra.js` only if a journey names the inbox close.

- [ ] Update the docs.
- [ ] Run `python3 docs/usage-map/generate.py`, `python3 tests/privacy_check.py`, and `python3 -m unittest discover -s tests`; expect OK and a clean privacy check.
- [ ] Commit `docs: inbox close, clean-exit close, and task worktrees without origin`.

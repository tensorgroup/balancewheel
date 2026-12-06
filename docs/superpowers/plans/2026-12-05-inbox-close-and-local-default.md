# Inbox close and task worktrees without origin (part A) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user can close stale asks, a cleanly ended lead closes its own asks, and bw makes task worktrees in a repo with no `origin` remote.

**Architecture:** Part A of the design (sections 1 and 2). Inbox closes are `withdraw` events through the existing locked `withdraw_many`. The runner closes a run's asks after its last drain, only on exit status 0. `taskworktree._default_ref` gets a local fallback used only when no `origin` remote exists.

**Tech Stack:** Python 3.9+ standard library; `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-inbox-close-and-panel-dirs-design.md`

## Global Constraints

- Python 3.9+ standard library only. Tests: `python3 -m unittest discover -s tests -v`.
- Commits: lowercase summary with `feat:`/`fix:`/`test:`/`docs:`.
- Same-commit rules: CHANGELOG `[Unreleased]` for a new command, output, or config key; regenerate the usage map (`python3 docs/usage-map/generate.py`) for a `bw` command or module change; `docs/leads.md` date line when its text changes. Each task commits its own CHANGELOG line, map, and doc text (Task 5 only checks and fills gaps).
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

## Revisions after the plan panel (binding; they override the task text above)

Panel: astra, opus, flash, neon (standing in for kimi, capped). Every item below was checked against the code.

**Task 1**
- Tests go in `tests/test_config_v3.py`. Its two exact-match lines at :481-482 change on purpose to include `"close_on_exit": True` (a new default, not a weaker test).
- Validate `inbox` as an object first (`inbox: must be an object` for `null`, `[]`), then the bool, then the int keys. `tests/test_fuzz_config.py` must stay green.
- Add `"close_on_exit": true` to `balancewheel.example.json`. CHANGELOG line in this commit.

**Task 2**
- `withdraw_many` and `withdraw` get `cause=None`; the record holds `cause` only when given; the fold copies `cause` into `withdrawn`.
- CLI output is looked up by `ask_id` (the withdraw record's `id` is the event's). A mixed call (one open id, one unknown) closes the open one, prints a line for each, and exits 0. `--stale` with `stale_hours` 0 prints `bw: stale_hours is 0: no ask counts as stale` and exits 0. The stale hours come from `config["inbox"]["stale_hours"]`.
- `bw inbox close` does not run the global `expire()` before it closes.
- The hint in `cmd_answer` checks `item.get("withdrawn")` (the status is already `answered` when it looks).
- Race tests, both orders, deterministic: withdraw then answer gives status `answered`, the view holds the answer, and the hint prints; answer then close gives `[]` and the answer stands.
- Usage map: add `"inbox"` to the subcommand parents in `docs/usage-map/generate.py`, give `bw inbox close` its own usage line with a description, update the `inbox` node's `usage` text in `docs/usage-map/infra.js`, and regenerate. README's everyday commands get `bw inbox close`. CHANGELOG line.

**Task 3**
- The close runs after the fallible exit steps (session end log, `lock.write({})`, `refresh()`, the rotation read), while bw still holds the worktree lock: just before `os.close(lock.fd)`. Wrap it in `except Exception` (as `taskworktree.on_exit`): a failure prints `bw: could not close this lead's asks (<Type>)` and changes nothing else.
- Read the key as `(config.get("inbox") or {}).get("close_on_exit", True)`.
- Print only when at least one ask closed: `bw: closed N open ask(s) of this lead — bw inbox --all shows them; bw answer <id> still works` with `ask`/`asks` by count and the literal `<id>`.
- `tests/fixtures/fake_lead.py` gets an optional exit-status env var (`FAKE_EXIT_<n>`, default 0). The signal test uses `sleep` mode plus an ask file published by the test (as `tests/test_runner.py:864-872`), then kills the lead with SIGTERM's default action. Also test: a failure in the step before the close (patched) leaves the ask open; an ask already answered is not touched.
- `docs/leads.md` says the close relies on the runtime exiting nonzero when it is killed. CHANGELOG line.

**Task 4**
- One reason channel: a new internal `_default(worktree, run) -> (ref | None, why | None)` where `why` is one of `COULD_NOT_CHECK` (git failed or timed out), `NO_DEFAULT` (an `origin` remote with no `origin/HEAD`), `NO_DEFAULT_DETACHED` ("no default branch: the main checkout has a detached HEAD"), `NO_DEFAULT_UNBORN` ("no default branch: the main checkout's branch has no commit"), `NO_DEFAULT_TASK` ("no default branch: the main checkout is on a bw task branch"). `_default_ref` keeps its `(ref, failed)` shape for existing callers. `make`, `start._default_short`, the sweep's `decide`, and `_actionable` use the reason.
- "No `origin` remote" means `git remote` (via `_git`) succeeded and its lines do not include `origin`. A failed `git remote` is `COULD_NOT_CHECK`, never the fallback.
- The local default must not be under `refs/heads/bw/` (`NO_DEFAULT_TASK`). Parse git's output by removing the final newline only (not `.strip()`).
- `make` stores the local default ref in the entry as `base_ref` (optional key; validation accepts it only as a `refs/heads/` string). For an entry with `base_ref`, the sweep's merge target is that ref, not the main checkout's current branch. Test: make from `trunk`, switch the main checkout to `release` holding the task tip, sweep keeps the task.
- `bw start`: with a local default, a **free** main checkout keeps today's flow (no question, the lead starts there). Only the held-lock menu offers `[Enter] start a second task in a new worktree (from <branch>)`. Every existing `StartCase` test stays as it is.
- `no_local` gets a local-ref message: `no commit on <branch>`.
- The GitHub-skip test uses an unmerged task branch and asserts `_origin_slug`/`_gh` are not called.
- `docs/leads.md` "Where a lead works" and the start-menu reference change in this commit. CHANGELOG line.

**Task 2, more (neon)**
- `tests/test_bw_default.py:163` calls `cmd_inbox` with a bare `mock.Mock(all=False, project=False)`. The list path reads new attributes only as `getattr(a, "what", None) == "close"`, so that test stays as it is.
- The close path runs before `expire()`.
- Refuse with exit 2: `--stale`, `--reason` without `close`; `close --all`; `close` with both ids and `--stale`; `close` with neither. Ids come before the options (`bw inbox close a b --reason "done"`); a test pins that form.

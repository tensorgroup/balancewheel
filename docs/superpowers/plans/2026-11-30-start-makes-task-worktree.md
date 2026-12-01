# `bw start` makes the task worktree — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An interactive `bw start` on a free main checkout asks once (option B), so a lead starts in a task worktree; the lead protocol drops `.claude/worktrees`.

**Architecture:** Extend `_second_task` in `lead/start.py`: today it returns "free" at once when the lock is free; now, for an offerable start whose target is the main worktree, it asks a second menu (`_choose_free`). "here" continues as "free". The make, resume, pin copy, and swap code is reused.

**Tech Stack:** Python 3.9+ standard library; `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-30-start-makes-task-worktree-design.md`

## Global Constraints

- Every git call uses `handoff.SAFE` and `handoff._env()`, through `run=`, with `taskworktree.GIT_TIMEOUT`.
- End of input and any unknown answer run the checks only, with no lead. Input typed before the menu is flushed.
- No question for: a linked-worktree target, a non-offerable start (`_offerable`), or a main checkout with no usable default branch and no idle task worktree (builder's call, below).
- Tests use synthetic repos under a temp dir (privacy firewall).

## Review Focus

1. Main checkout with no `origin` (local-only repo): no question, the lead starts here as before (`test_free_main_without_default_branch_asks_nothing`).
2. Main checkout on a detached `HEAD`: Enter works here (`test_free_main_detached_enter_works_here`).
3. A linked worktree the user made (not bw's): no question when free (`test_free_linked_worktree_asks_nothing`).
4. `bw start <lead>` on a free main checkout: the question, and the named lead starts in the new worktree (`test_free_main_named_lead_starts_in_task_worktree`).
5. `--dry-run` on a free main checkout makes nothing and opens no lock file (`test_dry_run_free_main_offers_and_creates_nothing`).

**Builder's call (recorded in the spec):** with no usable default branch and no idle task worktree, bw asks nothing; a question with only "here" and "checks" is one more step for a local-only repo.

---

### Task 1: the question on a free main checkout

**Files:**
- Modify: `lead/start.py` (docstring step 1a, `_second_task`, new `_main_branch`, new `_choose_free`, `_dry_offer`, `_dry_run`)
- Test: `tests/test_start.py` (`TaskWorktreeStartTest`)

**Interfaces:**
- `_main_branch(project, run) -> Optional[str]`: the short branch name of the main worktree's `HEAD` (`git symbolic-ref -q --short HEAD`), None when detached or unreadable.
- `_choose_free(rep, project, idle, short, why, branch, stdin) -> (mode, entry)`: mode in `"new"`, `"here"`, `"resume"`, `"checks"`. Enter = `"new"` when `short` and `branch == short`, else `"here"`. `h` = here (only listed when Enter = new); `n` = new (only listed when Enter = here and `short`).
- `_second_task(...)` returns mode `"free"` for "here" (unchanged contract for callers).

- [ ] **Step 1: Write the failing tests** in `TaskWorktreeStartTest`:
  - `test_free_main_on_default_branch_enter_makes_task_worktree`: no hold; `"\n"` → menu has `~/app is on main`, `[Enter] start a new task in a new worktree (from main)`, `[h]     work here (a quick, small fix)`; one entry made; `chdir == [e["path"]]`.
  - `test_free_main_h_works_here`: `"h\n"` → `chdir == [str(self.repo)]`, no entries.
  - `test_free_main_on_other_branch_enter_works_here`: `tgit(repo, "checkout", "-qb", "feat/x")`; `"\n"` → `[Enter] work here (on feat/x)`, `[n]     start a new task in a new worktree (from main)`, chdir repo; then `"n\n"` → one entry, chdir entry path.
  - `test_free_main_detached_enter_works_here`: `checkout -q --detach` → `is on a detached HEAD`, `[Enter] work here`, chdir repo.
  - `test_free_main_eof_and_junk_run_the_checks`: `""`, `"zz\n"`, `"c\n"` → no execve, no entries, `not opening another` absent (the lock is free; the line is `just running the checks`).
  - `test_free_main_without_default_branch_asks_nothing`: `remote set-head origin -d` → no `[Enter]`, chdir repo.
  - `test_free_main_resume_number`: `self.make()`, `"2\n"` → chdir entry path.
  - `test_free_linked_worktree_asks_nothing`: `tgit(repo, "worktree", "add", "-qb", "u", str(root/"u"))`; start with `path`/`cwd` = that folder → no `[Enter]`.
  - `test_free_main_named_lead_starts_in_task_worktree`: `use="lk"`, `"\n"` → execve argv contains `--use=lk`, chdir entry path.
  - `test_dry_run_free_main_offers_and_creates_nothing`: `dry_run=True` → `would offer a new task: git worktree add -b bw/`; no `app.bw`, no state dir; on `feat/x` → `would ask; Enter works here (on feat/x)`.
  - Update `test_dry_run_with_a_free_lock_offers_nothing` to a linked or no-default case (its premise changes).

- [ ] **Step 2: Run** `python3 -m unittest tests.test_start -v 2>&1 | tail -30` — Expected: the new tests FAIL.

- [ ] **Step 3: Implement** `_main_branch`, `_choose_free`, the free branch of `_second_task`, and the dry-run lines. The checks-only line for a free checkout is `just running the checks` (`_prompt_line`), and `_workspace(open_lead=False)` as today.

- [ ] **Step 4: Run** `python3 -m unittest discover -s tests 2>&1 | tail -5` — Expected: `OK`.

- [ ] **Step 5: Commit** `feat: bw start asks on a free main checkout and makes the task worktree before the lead starts`.

### Task 2: protocol, docs, and the usage map

**Files:**
- Modify: `lead/protocol/checkpoint.md` ("Where to work" line), `docs/leads.md` ("Second tasks and task worktrees", "Where a lead works", preamble date), `CHANGELOG.md` (`[Unreleased]`), `docs/usage-map/data.generated.js` (regenerate), `docs/start/` and `README.md` only if their copied output shows this prompt.
- Test: any test that pins the protocol text (`grep -rn "claude/worktrees" tests`).

- [ ] **Step 1:** Replace the protocol line with: "Where to work: in a linked worktree (`git rev-parse --path-format=absolute --git-dir --git-common-dir` prints two different paths), work here on its branch. In the main checkout, make only a quick, small fix (a typo, a one-line change) on the checked-out branch, and do not create or switch branches. For any other change, publish an ask whose Recommendation is that the user run `bw start` and press Enter for a new task worktree."
- [ ] **Step 2:** Update the docs and the CHANGELOG; run `python3 docs/usage-map/generate.py`.
- [ ] **Step 3: Run** the full suite and `python3 tests/privacy_check.py` — Expected: `OK` and no hits.
- [ ] **Step 4: Commit** `docs: the lead protocol drops .claude/worktrees; bw start's question on a free main checkout`.

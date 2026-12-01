# `bw start` makes the task worktree before the lead starts

Written 2026-11-30. Short design (a small change). The maintainer chose option B for Enter in
conversation and asked the lead to finish, commit, and push without further questions.

## Intent

Leads on other runtimes (Codex in particular) start in the main checkout. The 2026-11-30 rule
(`lead/protocol/checkpoint.md`) has a lead make its own worktree under `.claude/worktrees/`, because
Codex's sandbox cannot write the sibling `<repo>.bw/` folder. Then bw's lock, panels, and handoffs name
the main checkout, not the folder with the edits (panel finding g17 on PR #9). The maintainer:
"we should be able to manage codex from the start". bw already makes task worktrees in `<repo>.bw/<ID>`
(design 2026-11-29). So bw makes the worktree before any lead starts, and every runtime begins in it.

## Goals

1. On an interactive `bw start` whose target is the main checkout, bw asks once, before the slow steps,
   also when no lead holds the checkout. Enter follows option B (below).
2. The lead protocol drops `.claude/worktrees`. A lead in the main checkout makes only a quick, small
   fix; for other work it asks the user for a task worktree.

## Non-goals

- No change for a target that is already a linked worktree (a task worktree or one the user made):
  no question unless a lead holds it (today's menu).
- No change for scripts, pipes, background jobs, or leads (`BW_SESSION`): no question, as today.
- A lead cannot make a bw task worktree itself (no `bw task` command). The user runs `bw start`.
- No migration of worktrees that leads made under `.claude/worktrees/`. They stay the user's.

## Approaches

- **Extend the existing question (chosen).** `_second_task` (`lead/start.py`) already asks, makes or
  resumes a task worktree, copies the pin, and swaps the project. The change is when it asks and what
  Enter means. Everything after the swap (here or canvas, the sweep, `start.md`) already works.
- **A config key that turns the question on.** Rejected: one more step for the user, and the default
  would be off, so Codex would still start in the main checkout.
- **Make the worktree without a question.** Rejected in the 2026-11-29 design: a routine re-run must
  not open a lead the user did not ask for, and a quick fix needs no new worktree.

## Design

### The question on a free main checkout

When the target's lock is free, the target is the main worktree (`project.worktree ==
project.main_worktree`), and the start is offerable (today's `_offerable`), bw prints the branch line
and a menu. The default branch is found as today (`_default_short`).

- **Option B.** When the main checkout's `HEAD` is the symbolic ref `refs/heads/<default>`:
  ```
  · ~/code/library is on main
    [Enter] start a new task in a new worktree (from main)
    [h]     work here (a quick, small fix)
    [2]     resume 261130-0930-a3f1 (3 commits, no lead)
    [c]     just run the checks
  ```
  On another branch, or on a detached `HEAD`, Enter works here:
  ```
  · ~/code/library is on feat/x
    [Enter] work here (on feat/x)
    [n]     start a new task in a new worktree (from main)
    [c]     just run the checks
  ```
  A detached `HEAD` reads `is on a detached HEAD` and `[Enter] work here`.
- **No usable default branch.** With no idle task worktree, bw asks nothing and the lead starts here, as
  today (lead's call: a question with only "here" and "checks" is one more step in every local-only
  repo). With idle task worktrees, Enter works here and the line says why: `[Enter] work here (no new
  task worktree: <why>)`. There is no `n`.
- **Answers.** Enter and `h`/`n` as shown. A number resumes. `c`, any other answer, and end of input
  run the checks only, with no lead (as today). "Here" goes on exactly as a free start does today.
- **Held checkout.** Today's menu, unchanged.

The worktree is made from the local default branch, the pin is copied, and every later step runs on the
new worktree, as in the 2026-11-29 design. `bw start <lead>` asks the same question.

`--dry-run` on a free main checkout prints what Enter would do: `would offer a new task: git worktree
add …` (on the default branch) or `would ask; Enter works here (on <branch>)`, then the resume lines.

### The lead protocol

The "Where to work" line becomes: in a linked worktree (the git-dir test), work here on its branch. In
the main checkout, make only a quick, small fix on the checked-out branch, and do not create or switch
branches. For any other change, publish an ask: the user runs `bw start` and presses Enter for a new
task worktree. `docs/leads.md` "Where a lead works" and the CHANGELOG follow.

## Left to the builder

The exact line wording follows `startout.py` and the 2026-11-29 lines. Tests extend
`tests/test_start.py` (the prompt with fake stdin and a temp repo). Docs: `docs/leads.md`, `docs/start/`
if its output changes, the usage map, and `CHANGELOG.md`.

## Review

Code review (2026-11-30, `code-reviewer` and panel pa2e1571: astra, opus, kimi; flash timed out). Fixed: a
named lead that cannot start is checked from disk before the question, so no task worktree is made for it,
and `c` never ends in that refusal; the branch is read as a full ref (a tag named `main` made `--short` print
`heads/main`), and a git failure reads as "a branch bw could not read", not a detached HEAD; a failed
default-branch read still asks (only a missing `origin/HEAD` skips the question); spaces alone are not Enter;
`h` works here in both free menus. The protocol now lets a lead work on a non-default branch the user chose,
asks before a commit on a detached HEAD, and gives a route when there is no `origin/HEAD`.

Left: whether a Codex lead (workspace-write) can commit in a linked worktree, whose git admin dir is under the
main checkout's `.git/worktrees/` (outside its writable roots); verify on a real Codex run and grant the admin
dir if needed. The `--tab --dry-run` preview shows the launch file for the original checkout (as for a held
checkout before this change).

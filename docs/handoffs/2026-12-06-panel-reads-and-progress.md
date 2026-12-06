# 2026-12-06 — inbox close, panel progress, and seats that read other repos

A session record. The owning docs (`docs/leads.md`, `CHANGELOG.md`) win where they differ.

## What shipped

- **PR #19 (part A):**
  - `bw inbox close`, and a lead that ends cleanly closes its open asks.
  - Task worktrees in a repo with no origin remote.
  - Two `bw improve` notes are closed: stale inbox asks, and seats that ran in the wrong checkout.
- **PR #20 (part B):**
  - Panel progress in `bw status` and the cockpit.
  - `bw seat --read`, `bw panel reads [add|rm]`, and `bw panel --read`.
  - The `"reads"` field of a panel request.
  - Contained leads cannot write `state_dir/panels`, the list, or its lock.
  - Two more notes are closed: panel progress, and sibling repos.

## Review

- Each part had a plan panel and a code panel. Every record is logged.
- The part B code panel ran at the deep tier: astra, opus, fable, flash, and neon for kimi (usage cap). It found 47 raw findings, triaged to 28 groups.
- `code-reviewer` reproduced two security findings. Neither seat found them:
  - A `commondir` file, or a `.git` file that borrows another worktree's admin dir, moved the read grant to an unlisted repository. bw now requires the common dir to be `<dir>/.git` for a main checkout. For a linked worktree, the repository must name the worktree back. The list stores the approved pair.
  - A hand-written `refs/remotes/origin/HEAD` put an option into `git diff`, which runs outside any sandbox. bw now accepts only a `refs/remotes/` name, passes `--end-of-options`, and gives `diff` two SHAs.
- One dispute: the severity of the doc claim that "a lead cannot add a dir". The ruling went to opus: minor, a doc fix. The list binds contained leads only, and the docs now say so.

## Issues that cost time

- The full suite takes about 10 minutes. A run in the foreground hits the tool limit, so run it in the background.
- A recheck at each launch is easy to leave untested. A test that changes the dir before round 1 passes on the check before the brief alone. The new test counts the recheck calls, and it fails when the check at each launch is removed.

## Left alone on purpose

- The window between the last recheck and a seat's start (a removal during it does not stop that seat). The docs state it.
- The plain-shell read probe tests the OS grant, not each runtime's own file tool.
- The guard has no rule for `bw panel --read` from an uncontained lead. Such a lead can read the repo itself.

## Pick up here

- Re-verification after the deploy (2026-12-06, about 00:00):
  - Seats: astra, opus, fable, flash, and neon pass. The kimi seat failed in its CLI before the model ran; Kimi's plan was capped until 03:27.
  - Leads: `bw sandbox verify` passes for agy, codex, and pi. Kimi was inconclusive (zero OS denials, "the model declined twice"), during the same cap.
  - Guard: `bw guard verify` passes for agy and pi.
  - The three kimi checks (sandbox, guard, seat) are queued to run after the cap resets. If one still fails, run it again by hand: `bw sandbox verify kimi`, `bw guard verify kimi`, `bw seat verify kimi`.
- Ask `4f53c726` (tensorgroup-site) still waits for Billy. Do not run `bw inbox close --stale` until xe answers it.
- The Phase D part 2 decision (rule shadow, reset, or scoped) still waits for Billy.

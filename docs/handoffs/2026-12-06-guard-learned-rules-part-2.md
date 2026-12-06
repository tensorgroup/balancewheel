# 2026-12-06 — guard learned rules, part 2 (rule shadow)

A session record. The owning docs (`docs/leads.md`, `CHANGELOG.md`, the design spec) win where they differ.

## What shipped

- Billy chose "rule shadow" for Phase D part 2 (2026-12-06).
- An accepted exact-argv rule first runs in rule shadow. The judge still decides, and the row gets
  `learned_shadow`.
- The rule acts after 3 own marks from the rule-shadow pool, from 2 sessions, under the current
  evidence key. It acts only while the guard acts.
- A real stop, or a wrong mark of the vector after the accept, revokes the rule for good. No
  learned-rule event changes the evidence key.
- New commands: `bw guard review` suggests rules after the marks, `bw guard learned` lists them, and
  `bw guard forget <id>` removes one.
- `bw status` counts the rules. The `guard` metrics event gains `learned`.
- The deciding files (lexer, rules, normalise, redact) and `lead/sandbox.py` are unchanged. So
  `rules_version` and the containment keys did not change.

## Review

- Design and plan: deep panels, both logged.
- Code: a deep panel (astra, opus, fable, flash; neon for kimi, capped) and `code-reviewer`. There
  were 45 raw findings, triaged to 33 groups. The record is logged.
- Fixed:
  - One old redacted stop row blocked every accept for good (opus, fable). Now it blocks only its
    own program.
  - The accept and the session snapshot held the log lock while they parsed the whole log
    (`code-reviewer` timed 8 s at 100k rows). Now the whole-log check runs first, and only the new
    lines are read under the lock.
  - A skipped log line (a repaired cut write) could hide a revoking stop (astra). Now lifts and
    accepts are off while such a line is there.
  - A shared decision id could move a wrong mark (astra). A late outcome event was not checked
    under the lock (astra).
  - The learned cooldown counted learned marks and compared by second (opus, fable, neon, astra).
  - The fuzz invariant failed on correct code for seed 11 (astra).
- Kept on purpose, and the spec says so:
  - A wrong mark on a stop also revokes.
  - A revoked vector is vetoed for good.
  - A late start's demotion cooldown starts at the demotion.
  - A rule binds the worktree path.

## Issues that cost time

- `store.append` and `store.locked` take different locks. The plan named the wrong one;
  `store.append_checked` uses the lock that `append` takes.
- `store.append` repairs a cut last line, so a cut line becomes a corrupt line. The broker tail
  treats it as corrupt (no lifts), and a new session now does too.
- A full-suite run started with `&` in a foreground call dies. Use `run_in_background`.

## Left alone on purpose

- `load()["partial"]` has no reader (a nit).
- A guarded start still reads the log twice (once in the gate, once for the snapshot).
- No test pins the judge-budget change directly.

## Pick up here

- After deploy, the guard code changed, so run `bw guard verify` for agy, kimi, and pi. Billy runs
  `bw guard verify pi --interactive` at a terminal.
- Ask `4f53c726` (tensorgroup-site) still waits for Billy. Do not run `bw inbox close --stale`.

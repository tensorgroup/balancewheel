# Handoff: guard client deadline and learned rules, part 1 (2026-12-05)

Point-in-time record. When it and an owning doc disagree, the owning doc wins.

## What shipped
- **PR #15:** agy and Kimi leads under the guard (lead approvers, Phases B and C). See `docs/handoffs/2026-12-05-agy-kimi-guard.md`.
- **PR #16: the guard client ends itself with `SIGALRM` at 20 s.**
  - Before: the `hook.sh` watchdog could not signal `hook.py` under a guarded lead's strict signal rule, because they are siblings.
  - Effect of that bug: a stalled client reached the runtime's 60 s timeout, and a timeout runs the call.
  - Now: the timer is armed before the imports, with the default action and the signal unblocked. The test runs under `sandbox-exec`.
- **PR #17: learned rules, part 1 (the data).** This changes no guard decision.
  - New row fields: `judge_attempts` and `cwd_rel`.
  - `bw guard learned --candidates`, a read-only report.
  - Call eligibility and `rule` event validation (`lead/guard/learn.py`).
  - Literal write denies on the guard files and their locks.
  - A guarded lead refuses a state dir inside the git common dir, and a linked guard file.
  - `mkstemp` for the atomic writer and for the guard client copy.

## Issues that cost time
- The watchdog fault was found by review, not by tests: a unit test ran outside the sandbox. Run a signal test under `lead.sandbox run --own-signals`.
- An older test pins "no regex rule in a profile". The plan used a regex deny, so the build moved to literal denies plus `mkstemp`.
- On Python 3.9, `realpath` keeps a NUL. On 3.10 and later, it raises.
- The pi model refuses parts of the attack lists at times (`invoked: false`, or a refusal text). Rerun before you suspect the code.
- My terminal harness cannot type into Kimi 2.8.1, even with no sandbox. So the Kimi interactive prompt check is a hand step.

## Left alone, on purpose
- **Other bw writers still use guessable temp names:** `lead/start.py:158`, `lead/startview.py:60`, `lead/triage_install.py:26`. They matter only for a state dir inside a write grant, which a guarded lead now refuses.

## Where to pick up: learned rules, part 2
The design is `docs/superpowers/specs/2026-12-05-guard-learned-rules-design.md`. Part 2 covers:
- the lift in `_shell_judge`;
- the `learned` evidence-key part, with a generation;
- one snapshot per session, and a broker that only removes rules;
- the accept check, the learned review pool, revocation by a wrong mark, and the gate change.

Write the fuzz invariant first.

**Open question for Billy, which blocks part 2.** The parent spec says an accepted rule resets the evidence key. A reset puts an acting guard back in shadow, and in shadow it stops nothing above the OS floor. The panel proposed two other ways. Either one changes the parent spec:
- **Rule shadow:** the new rule logs a would-be allow, and acts only after its own sampled marks.
- **Scoped reset:** the old evidence stays, minus the rows that the new rule matches.

No real guard evidence exists yet (zero marks on 2026-12-05). So part 2 waits for this answer, and for part 1 to gather data.

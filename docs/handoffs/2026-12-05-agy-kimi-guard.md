# Handoff 2026-12-05 — agy and Kimi leads under the guard (lead approvers, Phases B and C)

Point-in-time record. `docs/leads.md` ("Kimi under the guard", "agy under the guard", "When the hook
itself fails") and the CHANGELOG own the facts.

## What changed

- The 16 old-behaviour tests were updated to agy's measured hook answers, not weakened: no output
  allows, `{}` and `{"decision": "deny"}` deny, and an ask is a deny for an unattended lead.
- A deep panel (astra, opus, fable, kimi; flash absent) gave 51 raw findings, 24 after triage. Every
  group was fixed or documented (record `bw-agy-guard-bc-2026-12-05`). The large ones:
  - **The hook failed open.** Measured: agy runs the call when its hook exits 1 or 2, is killed, or
    times out; Kimi does the same, except that exit 2 blocks. `lead/guard/hook.sh` now answers a deny
    in acting mode when `hook.py` fails. Guarded agy and Kimi leads run on `sandbox-exec` with a
    signal rule, so a lead's commands cannot kill the hook. nono cannot enforce that rule.
  - **The start self-test refused every guarded agy and Kimi lead.** It now runs the real chain.
  - **The agy dir.** One dir per worktree, rebuilt at each start, unreadable to other leads, with its
    `antigravity-cli` node fixed and no `args` for the lead.
  - **Kimi.** A safe config write, one fixed config path, and write denies on the worktree's
    `.kimi-code/` and `.agents/` (Kimi loads MCP servers and skills from them).
- The real checks on the final code found two faults that the unit tests did not:
  1. The read deny on the dir of agy homes stopped agy's SQLite from opening its conversations
     (SQLite lstats each parent dir). `-c` then started a new conversation. The new resume check in
     the guard attack caught it. Fix: metadata-only allows on those parent dirs.
  2. A rebuilt agy dir showed agy's first-run screens (a color-scheme picker, then a trust prompt), and
     an interactive lead waited on them. Fix: copy the user's `cache/onboarding.json` and trust the
     worktree in the lead's settings.

## Issues that cost time

- An attack that runs while code changes ends with "key changed during the attack", and bw records
  nothing. Commit first, then attack.
- `bw guard verify kimi` needs the hook block in the real `~/.kimi-code/config.toml`. The author's file
  holds the 2026-12-01 block, which bw no longer counts as installed.
- The flash seat failed to launch: `pi` now resolves to `~/.pi/agent/bin/pi`, outside the seat's
  sandbox grants (private tooling, outside this repo).

## Left alone

- The `AGY_SPIKE_PASSED` switch stays: it is a tested kill switch.
- A planted-hook attack (a hook entry written by the lead, loaded at the next start) is not in the
  attack. The rebuild at each start is the control.
- The keychain stays open to an agy lead (agy reads its login there); documented.

## Where to pick up

- Phase D (rule suggestions from marks): design draft, then the design panel.
- The author's hand steps are in the final report of this session.

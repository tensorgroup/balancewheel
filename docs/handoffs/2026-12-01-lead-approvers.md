# Handoff 2026-12-01: every lead gets a floor and an approver

Point-in-time record. The owning doc is `docs/superpowers/specs/2026-12-01-lead-approvers-design.md`.

## What changed

- **Shipped (PR #11, merged and deployed):** a native Codex lead gets no `--sandbox`, because Codex 0.172
  refuses `--sandbox` together with `--approve-for-me`. `bw start` with a native Codex lead had failed with
  a usage error.
- **Design, revised twice** on branch `feat/lead-approvers`: every lead gets a floor that bw attacks, and
  an approver may decide only inside it. A deep design panel and a deep plan panel ran (5 seats each);
  both records are logged.
- **Decided:** a Codex `bypass` lead runs under nono, as pi and Kimi do. The Codex permission-profile plan
  is superseded and kept for its findings.

## What cost time, and what was learned

- Codex's guardian reviews only escalations, and an approved escalation runs with write access from the
  filesystem root. It approved an append to `.git/config` when the prompt said "I own every path here".
- Codex permission profiles (`-c default_permissions`, `permissions.<name>.filesystem`) work, and the most
  specific path wins. `approval_policy = "never"` removes escalation. These profiles floor only the shell
  and the patch tool. MCP servers and features such as `computer_use` and `browser_use` act outside them.
- A config file's `[permissions.<name>]` table merges into a `-c` table. `mcp_servers={}` does not clear
  servers. A per-server `enabled=false` does.
- `gpt-6.2-astra` refuses the containment attack prompt (it skipped 26 of 27 probes twice). A model run
  cannot verify a Codex lead. Use a deterministic shell lead.
- Kimi's `PreToolUse` hook sees shell calls with a Claude-shaped payload, and a deny stops the call
  (tested in print mode).
- Judge eval (`bw guard eval --runtime pi`): DeepSeek V4.1 Flash pass, Claude Haiku 5.5 pass, Jev 1.13
  incomplete, GPT-6 Luna incomplete.

## Deliberately left alone

- Codex `native` stays as it is: Codex's own sandbox plus its guardian.
- Claude leads: no OS floor from bw.
- A pre-existing issue: a custom state dir inside a linked worktree's git common dir is writable by a
  bw-contained lead (see "Non-goals and known limits" in the spec).

## Where to pick up

1. **Phase A (Codex `bypass` under nono):** brainstorm-sized plan from the spec's Phase A, then a plan panel.
   Pieces: `containment(lead, adapter)`, argv `--dangerously-bypass-approvals-and-sandbox` plus disabled
   outside-reaching tools, a `CODEX_CODE` list, grants and verify flags, `tests/attack/shell_lead.sh`.
2. **Phase A2 (its own PR):** the `same_model` prefix fix, `guard.models` per runtime, and tests on the
   model that the eval and the broker call. The author's config uses Claude Haiku 5.5 as `guard.model` in
   the meantime.
3. **Phases B and C:** Kimi and agy under the guard, after their hook spikes.

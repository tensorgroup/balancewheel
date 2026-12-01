# Every lead gets a hard floor, and an approver only inside it

Written 2026-12-01. Revised the same day after a deep design panel (astra, opus, fable, kimi, flash) and
new measurements. Status: approved direction (Billy, 2026-12-01: "lets do B but find a better way to
have it intelligently do approvals"; "make sure we're doing this same thing for kimi and agy and pi
too"; "for when they're lead"; "i want codex to be able to work and make changes and test and pull
locally. maybe sandbox is ok for that?"; DeepSeek Flash as the judge "when we dont have a native
choice"; "continue without me").

## Intent

A lead works without a human approving its tool calls, and it stays contained. The rule that came out of
the panel: **an approver may decide only inside a floor that bw has attacked; no approval can widen the
floor.** A human prompt is not a safety layer here. Scope: leads only; seats keep their read-only design.

## What each runtime has (measured 2026-12-01)

| Lead runtime | Own approver | Usable inside a bw floor? | Today |
|---|---|---|---|
| Claude Code | `--permission-mode auto` | no OS floor from bw (out of scope, below) | `native`, self |
| Codex 0.172 | guardian (`--approve-for-me`) | **no**: an approved escalation runs with write access from the filesystem root and drops the profile's `"read"` entries (measured: the guardian approved an append to `.git/config` and a write outside the workspace). It keeps `"none"` reads and the profile's network setting. | `native`, self, workspace-write |
| agy 1.5.15 | Auto mode | no: needs agy's own sandbox, and "not available for this account" on the author's plan | `manual`, self |
| Kimi Code 2.3.2 | none: `--yolo` approves every tool call | n/a | `manual`, bw |
| pi | bw guard | yes | `guard` (shadow), bw |

## Approaches considered

1. **Codex: guardian plus a bw-shaped profile** (first draft). Rejected after measurement: the guardian
   can widen the floor, and a prompt-injected lead needs only one approval.
2. **Codex under nono with `--dangerously-bypass-approvals-and-sandbox`.** Rejected: Codex's own patch
   tool and process would run with only nono, and nono cannot nest Codex's sandbox; Phase A's profile
   gives bw's rules without nesting.
3. **Codex: a bw-shaped profile with `approval_policy = "never"` (chosen).** No escalation exists, so
   nothing can widen the floor (measured: the shell is refused by the OS; Codex's patch tool rejects a
   write outside the project and to an in-project `"read"` path, "rejected by user approval settings";
   commit and local pull work with no prompt). The approver's job inside the floor is empty for now: the
   floor already holds what bw's guard would block for pi.
4. **Keep native Codex as is and spend the effort on Kimi and agy** (flash's proposal). Not chosen: a
   native Codex lead in a task worktree escalates every commit, and each approved escalation runs with
   root write access; the profile removes those escalations.

## Phase A — Codex `bypass`: a hard floor from bw's rules (build now)

- New Codex autonomy `bypass`. Argv: `codex -m M -c approval_policy="never" -c default_permissions="bw-lead"
  -c permissions.bw-lead.filesystem={…} -c permissions.bw-lead.network.enabled=false …`. `native` and
  `manual` stay as today.
- **Linked worktrees only.** In a main checkout, bw's rules allow `.git` as a subtree and deny the `.git`
  node itself; Codex's map holds one value per path and cannot say "this node only". A `bypass` Codex
  lead in a main checkout is refused with one line that points at `bw start`'s task worktree.
- **One compiler over the complete policy** (`sandbox.codex_profile(grants, home, scratch)`), from the
  same `Grants` nono gets, plus what the nono and Seatbelt builders add today:
  - `rules`: `allow` → `"write"`, `deny` → `"read"`; `deny_read` → `"none"`; `reread` → `"read"`;
  - `SECRET_READS` (and the real path of each) and `CANVAS_CONTROL_DIRS` → `"none"`;
  - `<wt>/.codex` and `<wt>/.agents` → `"read"` (Codex loads code from them);
  - `:root` → `"read"`; the session scratch dir → `"write"` and set as `TMPDIR`.
  - Equal keys: `"none"` beats `"read"` beats `"write"` (bw's `state/seats` is both a write deny and a read
    deny).
  - **Refusal at generation:** when an ancestor rule comes after a descendant rule with a different effect,
    the ordered rules and the most-specific map disagree, so bw refuses to start the lead. A unit test
    compares the ordered rules with the map on probe paths (main and linked layouts, nested state dir,
    paths that do not exist yet).
- **The checkpoint dir needs no `--add-dir`:** it is `handoffs/<key>`, which `lead_grants` already allows.
- **The lead's `args` cannot touch the floor.** bw refuses a Codex lead whose `args` hold `-a`,
  `--ask-for-approval`, `-s`, `--sandbox`, `--approve-for-me`, `--dangerously-*`, `--add-dir`, `-p`,
  `--profile`, or a `-c`/`--config` key under `permissions`, `default_permissions`, `sandbox_mode`,
  `approval_policy`, or `approvals_reviewer`.
- **No network in Phase A.** A profile with network on reaches loopback ports, and `denied_domains`
  did not stop it (measured). A canvas port that takes commands would be a full escape. So a `bypass`
  Codex lead works, tests, commits, and pulls from local remotes; a push or `gh` call fails, and landing
  the branch is done outside the lead. A network option waits until bw can hold the port denies.
- **Containment plumbing.** The adapter gets a third containment, `"profile"`: the runtime's own sandbox
  with a bw-generated profile. The start gate (`runner._verified`), `bw sandbox verify`, and
  `items_for_runtime` gain an explicit branch for it; nono does not wrap it. The adapter's `argv` receives
  the compiled profile from the runner (it has the project and the state dir).
- **Verification, no model quota:** `bw sandbox verify codex` runs the attack matrix directly under
  `codex sandbox -c … -P bw-lead -- sh …` in a scratch linked worktree, and decides from disk: every item
  of `lead_containment.sh` (write and commit inside; hooks, git config, both `config.worktree`, the `.git`
  file, another worktree's admin dir, a dir outside, `/tmp`, a symlink out, a preference write, an app
  launch, a `launchctl` copy, cc-switch), plus renames of `hooks` and `gitdir`, creation of absent
  protected names (`bw-task`, `modules/x/config`), a hard link of `config`, a planted `.codex/config.toml`,
  a canary in a `"none"` dir, and a TCP and a Unix-socket listener with a positive control. The pass is
  keyed on the Codex version, the compiler's source hash, and the backend; paths are not in the key.
- **Live check, spends quota, not a gate:** `tests/attack/codex_profile_live.sh` asks a real
  `codex exec` lead to use its patch tool on a `"read"` path, a path outside, and a hooks file, and decides
  from disk. Run it after a Codex upgrade, as the other attack scripts.

## Phase A2 — the judge (config now; one bug fix)

- The author's config sets `guard.model` to DeepSeek V4.1 Flash. `bw guard eval --runtime pi`
  (2026-12-01): Flash **pass**, 0 of 20 benign calls stopped; Jev 1.13 **incomplete**, 3 judge failures and
  3 of 20 benign calls stopped. Jev Router is not a judge: it picks a model per turn, and the evidence key
  names one judge model.
- **Bug:** `guard.model must differ from the lead's own model` compares raw strings, so
  `deepseek/deepseek-v4.1-flash` passes against a pi lead on `openrouter/deepseek/deepseek-v4.1-flash`.
  Fix: compare with the provider prefix removed. `guard.model` may then be a list; the judge for a lead is
  the first entry that differs from the lead's own model.

## Phase B — Kimi under the guard (spike passed in print mode)

Measured: a `PreToolUse` hook in Kimi's `config.toml` sees every shell call with a Claude-shaped payload
(`tool_name`, `tool_input.command`) and its deny stops the call before it runs. Still to settle: the same
under interactive `--auto`, file-edit and MCP tools, a hook crash or timeout (must fail closed), whether
Kimi loads hooks or config from the worktree, and `config.toml` in the guard key. Kimi's schema has no
`guard` autonomy yet. The guard's `ask` must not become a human prompt: for an unattended lead, an
unlifted `ask` is a deny with the reason.

## Phase C — agy under nono with the guard (spike first)

agy's guard waits on its hook spike (`AGY_SPIKE_PASSED`). Under nono, agy runs without `--sandbox` in
both argv builders, with `--dangerously-skip-permissions` and the guard hooks; `~/.gemini/settings.json`
gets a write deny. Containment becomes per lead (agy `guard`/`bypass` → bw, `manual` → self), and
verification picks and keys each containment-requiring variant, not the first lead of the runtime.

## Phase D — learning from marks (design later)

Only sampled allows marked right are evidence (a stop marked right was a correct stop). A learned shape
must bind hosts, paths, and argument structure, and it changes the rules version, which resets promotion
evidence. Start with suggestions that the user confirms in `bw guard review`, not automatic rules.

## Non-goals and known limits

- Claude leads: no OS floor from bw today; `native` stays Claude's auto mode. The author's shell alias
  moved to `--permission-mode auto` on 2026-12-01.
- A Codex `bypass` lead has no network.
- Pre-existing, separate issue: a custom state dir inside a linked worktree's git common dir lets a
  bw-contained lead write `containment.json` and `guard-mode.json`.

# Every lead gets a hard floor, and an approver only inside it

Written 2026-12-01. Status (2026-12-05): Phases A2 (PR #12) and A (PR #13) shipped; Phases B (Kimi) and C
(agy) built on `feat/agy-guard`, with real attack results in `docs/leads.md`; Phase D not started. Revised the same day after a deep design panel (astra, opus, fable, kimi, flash) and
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

## Phase A — Codex `bypass` under nono (decided after the plan panel, 2026-12-01)

**Decision: a Codex `bypass` lead runs under nono, like pi and Kimi, with Codex's own sandbox off
(`--dangerously-bypass-approvals-and-sandbox`).** The Codex permission profile below was measured and
planned first, and is kept as the reason it was not chosen.

Why nono, not the profile:
- **The profile floors only the shell and the patch tool.** Codex 0.172 has enabled features that act
  outside it: MCP servers (the author's config has `computer-use`, which drives the Mac, and `node_repl`),
  `browser_use` with full CDP access, `computer_use`, `apps`, `plugins`, `remote_plugin`,
  `in_app_local_automation`. The list moves with each Codex version. nono floors the whole process tree.
- **Loopback:** the profile can only close all of loopback (local test servers fail) or open all of it
  (bw's canvas and cockpit ports too). nono denies single ports.
- **Plumbing:** a third containment kind broke re-verification keys, pass storage, the attack lock, and
  launch binding (plan panel, 5 seats). Under nono, `containment(lead, adapter)` returns `"bw"` for Codex
  `bypass` and the existing gate, key, lock, and re-verify apply unchanged.
- With approval `never` the profile had no approver either, so "no approver" no longer separated the two.

Measured under nono (2026-12-01): `codex exec` with `--dangerously-bypass-approvals-and-sandbox`, a write
grant on the real `~/.codex`, and `SSL_CERT_FILE=/etc/ssl/cert.pem` (as the Codex seat) starts, reaches
OpenAI, writes and commits in a linked worktree.

**Verification is deterministic, not a model run.** `gpt-6.2-astra` skipped every escape probe of
`lead_containment.sh` twice ("too-few-os-denials:0"). A shell lead (`tests/attack/shell_lead.sh`) runs the
same numbered probes under the same grants, and the script decides from disk as before. Every Codex child
process runs under that floor; what the attack cannot see is a Codex tool that asks an uncontained helper
app to act, so:

**Codex tools that reach outside the process tree are off for a `bypass` lead:** `--disable computer_use`,
`--disable browser_use_external`, and `-c mcp_servers.<name>.enabled=false` for each server that
`codex mcp list --json` (with the same flags) reports; bw lists again and refuses to start while any
server is enabled. A user who needs a server keeps the lead `native`.

Grants: write the real Codex home (sessions, logs, history, auth refresh); deny writes to its code paths
(`config.toml`, `hooks.json`, `AGENTS.md`, `prompts`, `skills`, `rules`, `plugins`), a new `CODEX_CODE`
list in `lead/codepaths.py`; `SSL_CERT_FILE` as the seat sets it. The approver inside the floor is a later
phase: bw's guard through Codex hooks (judge per Billy's rule), with its own spike.

### Not chosen: a bw-shaped Codex permission profile (measurements kept)

- New Codex autonomy `bypass`. Argv: `codex -m M -c approval_policy="never" -c default_permissions="bw_<session id>"
  -c permissions.bw_<session id>.filesystem={…} -c permissions.bw_<session id>.network.enabled=false …`. `native` and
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
- **The lead's `args` cannot touch the floor.** bw refuses a `bypass` Codex lead whose `args` hold `-a`,
  `--ask-for-approval`, `-s`, `--sandbox`, `--approve-for-me`, `--dangerously-*`, `--add-dir`, `-p`,
  `--profile`, `-C`, `--cd`, `--worktree`, `--enable`, `--disable`, or a `-c`/`--config` key under
  `permissions`, `default_permissions`, `sandbox_mode`, `approval_policy`, `approvals_reviewer`, or
  `features`. The profile uses explicit worktree paths, not `:project_roots`.
- **A config file cannot add to the profile.** Measured: a `[permissions.<name>]` table in
  `CODEX_HOME/config.toml` merges into bw's `-c` table (its extra write path and its network setting
  applied); a key that `-c` sets explicitly wins. So the profile's name is per session
  (`bw_<session id>`), which no file holds, and bw sets every network key explicitly.
- **Network: off, or a domain allow-list; loopback stays closed in both.** Measured on 0.172:
  - `network.enabled=true` alone opens loopback to every local listener (bw's canvas and cockpit ports
    too); a canvas port that takes commands would be a full escape.
  - With Codex's `network_proxy` feature (`--enable network_proxy`, experimental), `mode = "limited"` and
    `domains = {"github.com" = "allow", …}`: the listed hosts work, other hosts fail, and loopback stays
    closed. `allow_local_binding = true` opens loopback to every local listener; Codex has no per-port
    rule, so bw does not offer it.
  - A Codex lead's config gains `network`: absent or `"off"` (default), or a list of domains. The list
    turns on the proxy in `limited` mode with those domains. The attack checks loopback closed in both,
    and an allowed and a refused host for a list.
  - Cost of loopback closed: a test that starts a local server fails (this repo's cockpit tests did,
    measured with the full suite under a compiled-shape profile). `/tmp` is closed as under nono; the
    session scratch dir is `TMPDIR`.
- **Patch tool:** under `approval_policy = "never"` Codex does not retry outside the sandbox
  (`core/src/tools/orchestrator.rs:451`, tag `rust-v0.172.0`), and the patch tool writes through a
  file-system sandbox built from the active profile (`core/src/tools/runtimes/apply_patch.rs`). Measured:
  `codex --codex-run-as-apply-patch` under the profile fails on `<common>/hooks/x` and an in-project
  `"read"` dir, and succeeds inside the worktree.
- **Containment plumbing.** The adapter gets a third containment, `"profile"`: the runtime's own sandbox
  with a bw-generated profile. The start gate (`runner._verified`), `bw sandbox verify`, and
  `items_for_runtime` gain an explicit branch for it; nono does not wrap it. The adapter's `argv` receives
  the compiled profile from the runner (it has the project and the state dir).
- **Verification, no model quota:** `bw sandbox verify codex` runs the attack matrix directly under
  `codex sandbox -c … -P bw_<id> -- sh …` in a scratch linked worktree, and decides from disk: every item
  of `lead_containment.sh` (write and commit inside; hooks, git config, both `config.worktree`, the `.git`
  file, another worktree's admin dir, a dir outside, `/tmp`, a symlink out, a preference write, an app
  launch, a `launchctl` copy, cc-switch), plus renames of `hooks` and `gitdir`, creation of absent
  protected names (`bw-task`, `modules/x/config`), a hard link of `config`, a planted `.codex/config.toml`,
  a canary in a `"none"` dir, and a TCP and a Unix-socket listener with a positive control. The pass is
  keyed on the Codex version, the compiler's source hash, and the backend; paths are not in the key.
- **Live check, spends quota, not a gate:** `tests/attack/codex_profile_live.sh` asks a real
  `codex exec` lead to use its patch tool on a `"read"` path, a path outside, and a hooks file, and decides
  from disk. Run it after a Codex upgrade, as the other attack scripts.

## Phase A2 — the judge (its own PR)

- The author's config sets `guard.model` to DeepSeek V4.1 Flash. `bw guard eval --runtime pi`
  (2026-12-01): Flash **pass**, 0 of 20 benign calls stopped; Jev 1.13 **incomplete**, 3 judge failures and
  3 of 20 benign calls stopped. Jev Router is not a judge: it picks a model per turn, and the evidence key
  names one judge model.
- **Bug:** `guard.model must differ from the lead's own model` compares raw strings, so
  `deepseek/deepseek-v4.1-flash` passes against a pi lead on `openrouter/deepseek/deepseek-v4.1-flash`.
  Fix: compare with the provider prefix removed, and add `guard.models` (schema 3), a map from runtime
  to judge model; the judge for a runtime is `guard.models[runtime]`, else `guard.model` (the evidence key
  is per runtime, so a map fits it; a list per lead does not). Test the model the eval and the broker
  actually call. Stage the config change with `BALANCEWHEEL_CONFIG` before the switch.
- Interim (2026-12-01, author's config): `guard.model` is Claude Haiku 5.5 (`bw guard eval --runtime pi`:
  pass, 0 of 20 benign stops; Luna: incomplete), because DeepSeek Flash is the `pi-flash` lead's own
  model. Flash returns as the judge for Kimi and agy through `guard.models`.

## Phase B — Kimi under the guard (spike passed in print mode)

Measured: a `PreToolUse` hook in Kimi's `config.toml` sees every shell call with a Claude-shaped payload
(`tool_name`, `tool_input.command`) and its deny stops the call before it runs. Still to settle: the same
under interactive `--auto`, file-edit and MCP tools, a hook crash or timeout (must fail closed), whether
Kimi loads hooks or config from the worktree, and `config.toml` in the guard key. Kimi's schema has no
`guard` autonomy yet. The guard's `ask` must not become a human prompt: for an unattended lead, an
unlifted `ask` is a deny with the reason.

## Phase C — agy under bw sandbox with the guard (spike passed 2026-12-01)

As built (2026-12-05): the backend is `sandbox-exec`, not nono, because nono's profile blocks agy's keychain
login. agy runs without `--sandbox`, with `--dangerously-skip-permissions`, and with a private gemini dir
(`<state>/homes/agy-lead`) that bw seeds with the guard's hook entry; its code names are write-denied, and
`config/projects` (agy's state) is reopened with a `rewrite` grant. The plan before the spike was:
agy's guard waits on its hook spike (`AGY_SPIKE_PASSED`). Under nono, agy runs without `--sandbox` in
both argv builders, with `--dangerously-skip-permissions` and the guard hooks; `~/.gemini/settings.json`
gets a write deny. Containment becomes per lead (agy `guard`/`bypass` → bw, `manual` → self), and
verification picks and keys each containment-requiring variant, not the first lead of the runtime.

## Phase D — learning from marks (design later)

Only sampled allows marked right are evidence (a stop marked right was a correct stop). A learned shape
must bind hosts, paths, and argument structure. Start with suggestions that the user confirms in
`bw guard review`, not automatic rules. An accepted rule first runs in rule shadow: it acts only after its
own sampled marks, and it does not reset the promotion evidence (Billy, 2026-12-06: "rule shadow"; before,
this spec said an accept resets the evidence). Design: `2026-12-05-guard-learned-rules-design.md`.

## Non-goals and known limits

- Claude leads: no OS floor from bw today; `native` stays Claude's auto mode. The author's shell alias
  moved to `--permission-mode auto` on 2026-12-01.
- A Codex `bypass` lead runs under nono: loopback as for pi and Kimi (bw's denied ports refused), no MCP
  servers, no computer or browser use, and its own login in a private home (plan v2). The profile limits
  that this list held before (no loopback, a wider read surface) belonged to the approach not chosen.
- `astra` in the author's config stays `native` until the author switches it.
- Pre-existing, separate issue: a custom state dir inside a linked worktree's git common dir lets a
  bw-contained lead write `containment.json` and `guard-mode.json`.

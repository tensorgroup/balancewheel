# Codex `bypass` lead under nono, with a private Codex home — Implementation Plan (v2)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A Codex lead with `autonomy: "bypass"` runs under bw's sandbox with Codex's own sandbox and approvals off, in a private Codex home that bw owns, with every tool that reaches an outside process turned off and checked from inside the floor, and a deterministic containment attack.

**Architecture:** v1 of this plan granted write on the user's live `~/.codex`; the plan panel (2026-12-01) showed that folder holds the Codex binary, daemon sockets, and other code. v2 gives the lead `CODEX_HOME=<state>/leads/codex-home`, its own login, and a config bw writes at each start; the real `~/.codex` is unreadable except Codex's install. Containment is per lead (`runtimes.containment(lead, adapter)`), and everything that handles `"bw"` applies.

**Tech Stack:** Python 3.9+ stdlib; bash; codex-cli 0.172 (macOS).

**Spec:** `docs/superpowers/specs/2026-12-01-lead-approvers-design.md`, Phase A.

## Global Constraints

- Python 3.9+ stdlib. `python3 -m unittest discover -s tests`. Synthetic fixtures. Privacy check before each commit. Usage map and CHANGELOG in the same commit as a config-key or module change.
- `native`/`manual` Codex leads and schema-2 leads: argv byte for byte as today.
- Lead Codex home: `<state>/leads/codex-home` (mode 0700). Login: the user runs `CODEX_HOME=<home> codex login` once; bw refuses the start without `<home>/auth.json` and prints that command.
- bw writes `<home>/config.toml` at each start (atomic, new inode, no follow): no `mcp_servers`, no `notify`, no hooks, `[features]` with each name in `CODEX_OUTSIDE_FEATURES` set to `false`. It copies `~/.codex/AGENTS.md` to `<home>/AGENTS.md` when that is a regular file.
- `CODEX_OUTSIDE_FEATURES = ["computer_use", "browser_use", "browser_use_external", "browser_use_full_cdp_access", "in_app_browser", "in_app_local_automation", "apps", "plugins", "remote_plugin"]`.
- `CODEX_CODE` (one list in `lead/codepaths.py`, imported by `seats/adapters.py`): today's seat entries plus `AGENTS.md`, `AGENTS.override.md`, `hooks.json`, `plugins`, `packages`, `bin`, `computer-use`. Write-denied inside the lead home; the link node of each is denied too.
- Bypass argv after `-m M`: `--dangerously-bypass-approvals-and-sandbox --no-daemon`, a `--disable <f>` per `CODEX_OUTSIDE_FEATURES` entry, then a `-c mcp_servers.<name>.enabled=false` per server the check found (bare key; a name outside `[A-Za-z0-9_-]+` refuses the start), then the lead's `args`, then the prompt. No `--sandbox`.
- Grants: write `<home>`; read Codex's install (`seats.grants._install_reads(["codex"], …)`); deny writes to `CODEX_PROJECT_CODE` in the worktree; env `CODEX_HOME=<home>`, and `SSL_CERT_FILE=/etc/ssl/cert.pem` when it exists and neither `SSL_CERT_FILE` nor `CODEX_CA_CERTIFICATE` is set.
- A bypass Codex lead's `args` are an allow-list: `-c model_reasoning_effort=<v>`, `-c model_reasoning_summary=<v>`, `-c model_verbosity=<v>`, `--search`, `--no-alt-screen`, `-i`/`--image <path>`. Anything else: `leads.<name>.args: <arg> is not allowed for a Codex bypass lead`.
- The containment key gains `attack_sha` (sha of `tests/attack/lead_containment.sh` and `tests/attack/shell_lead.sh`) and `grants_sha` (sha of the runtime's `verify_flags(lead)`), for every bw-contained runtime; this re-keys pi and Kimi once (CHANGELOG says so).

## Review Focus

1. A `native` Codex lead first and a `bypass` one second: sandbox verify, `items_for_runtime`, and re-verification pick the `bypass` lead; the registry shows `not required` for the native lead. (Task 3)
2. A project `.codex/config.toml` with an MCP server in the worktree: the check from inside the floor finds it and the start refuses. (Task 5)
3. `codex mcp list` or `codex features list` failing, timing out, or printing an unexpected shape: refuse (fail closed). (Task 5)
4. A capped current lead hands off to a bypass Codex lead whose check fails: rotation stays on the current lead. (Task 5)
5. The lead home missing its login, or `config.toml` replaced by a link: refuse with the login command, or rewrite the file as a new inode. (Task 2)

---

### Task 1: Attack fixes and the shell lead
**Files:** `tests/attack/lead_containment.sh` (fingerprint a directory by `find … -type f | sort | xargs shasum` and its listing; count `exit=` lines when the lead is the shell lead: one per probe), create `tests/attack/shell_lead.sh`, `lead/containment.py` (`attack_sha`, `grants_sha`), `lead/verify.py` (pass `grants_sha`). Tests: `tests/test_containment.py`, a new `tests/test_shell_lead.py` (runs the shell lead on a prompt with two `shell:` lines and checks one `exit=` per line, in order, with spaces in a path kept).
- [ ] Failing tests → implement → `python3 -m unittest tests.test_containment tests.test_shell_lead tests.test_lead_verify` PASS → commit `test: a deterministic shell lead, directory fingerprints, and attack and grant hashes in the containment key`.

### Task 2: The lead Codex home
**Files:** create `lead/codexhome.py` with `home(state) -> str`, `login_hint(state) -> str`, `has_login(state) -> bool`, `seed(state, user_codex_home) -> None` (writes `config.toml` and `AGENTS.md` per Global Constraints with the no-follow, new-inode pattern of `seats/seed.py`); `lead/codepaths.py` (`CODEX_CODE`, `CODEX_OUTSIDE_FEATURES`); `seats/adapters.py` imports `CODEX_CODE`. Tests: `tests/test_codexhome.py` (config text has every feature `false` and no `mcp_servers`/`notify`/`hooks`; a link at `config.toml` is replaced by a regular file, not written through; `has_login` false without `auth.json`); update `tests/test_codepaths.py` for the new list.
- [ ] Failing tests → implement → PASS → commit `feat: a private codex home for bypass leads`.

### Task 3: Per-lead containment and its readers
**Files:** `lead/runtimes.py` (`containment(lead, adapter)`), `lead/runner.py:233,247,778`, `lead/verify.py` (`sandbox_verify` and `items_for_runtime` pick the first lead by preferred order whose containment is `"bw"`; `_lead` itself unchanged for guard callers; `_reverify` uses the same pick; a runtime whose `verify_argv` is the shell lead skips the plan-cap hold and the model-refusal retry and cooldown, because it spends no quota), `lead/registry.py` (verification per lead: `not required` for a self-contained lead), `lead/status.py`. Tests per Review Focus 1 in `tests/test_lead_verify.py`, `tests/test_registry.py`, `tests/test_status.py` (or the files that test them), and `test_containment_per_lead` in `tests/test_runtimes.py`.
- [ ] Failing tests → implement → PASS → commit `feat: containment is per lead`.

### Task 4: The Codex bypass adapter
**Files:** `lead/runtimes.py` (`_codex_argv` builds the bypass argv per Global Constraints and never adds `--sandbox` for it; the Codex adapter's `grants`, `verify_argv` = `[<ROOT>/tests/attack/shell_lead.sh]`, `verify_flags`, all per lead). Tests in `tests/test_runtimes.py`: exact bypass argv with two MCP names; a name with a dot refuses; grants and verify flags hold the lead home, the install reads, the worktree `CODEX_PROJECT_CODE` denies, and the env; `native` argv unchanged.
- [ ] Failing tests → implement → PASS → commit `feat: the codex bypass argv and grants`.

### Task 5: The check from inside the floor
**Files:** `lead/runtimes.py` (`codex_check(lead, project, state, backend, run) -> list[str]`: under `sandbox.wrap` with the lead's grants, in the worktree, it runs `codex features list` and `codex mcp list --json` with the final flags; it returns the MCP disable flags; it raises `RuntimeError` with the reason on a login missing, a list failing or timing out (20 s each), an unexpected shape, a server still enabled after the disable flags, or any `CODEX_OUTSIDE_FEATURES` entry still `true`), `lead/runner.py` (call it beside `_guard_ready` at the first start and at rotation, so a failure stays on the current lead; call it again in `_launch` just before `Popen`; seed the home first). `tests/fixtures/run_runner.py` gains a flag that fakes the two Codex lists. Tests per Review Focus 2, 3, 4, and a launch test that the final argv holds the flags.
- [ ] Failing tests → implement → PASS → run the real check once against the author's Codex install with a scratch lead home: expect a refusal naming the missing login; after `CODEX_HOME=<scratch> codex login` is not possible here, record that the login step stays the user's → commit `feat: a codex bypass lead starts only when its tools stay inside the floor`.

### Task 6: Turn it on in the config (last)
**Files:** `metrics/config.py` (`SUPPORTED_AUTONOMY["codex"]` gains `bypass`; the args allow-list), `lead/runtimes.py` (`AUTONOMY_FLAGS["codex"]["bypass"]`), `tests/test_config_v3.py` (replace the assertion that Codex refuses `bypass`; allow-list cases), `CHANGELOG.md`, usage map.
- [ ] Failing tests → implement → full suite PASS → `bw sandbox verify codex` with a scratch config holding a bypass Codex lead (`BALANCEWHEEL_CONFIG`): expect a recorded pass → commit `feat: codex bypass autonomy`.

### Task 7: Docs
`docs/leads.md` (Codex bypass: the private home, its login, what is off, the shell-lead attack, the limits: no MCP, no computer use, the user's skills and plugins not loaded), `docs/stack.md`, the spec (status; the superseded profile limits marked as such), `docs/reference-implementation.md` if it lists lead autonomy. Commit `docs: codex bypass leads`.

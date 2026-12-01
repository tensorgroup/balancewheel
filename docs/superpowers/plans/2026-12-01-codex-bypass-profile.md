# Codex `bypass` lead (hard floor) and per-runtime judge — Implementation Plan

> **SUPERSEDED 2026-12-01.** The deep plan panel and later measurements moved Codex `bypass` to nono (spec, Phase A). Do not execute this plan. Phase A2 (Task 1 judge parts and Task 7) goes into its own plan. Kept for the record of what the panel found.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Codex lead with `autonomy: "bypass"` runs inside a bw-generated Codex permission profile with `approval_policy = "never"`, verified by a quota-free attack; and the guard's judge can differ per runtime so no lead judges itself.

**Architecture:** A pure compiler (`lead/codexprofile.py`) turns the same `sandbox.Grants` nono gets into Codex `-c` flags. A per-lead containment answer (`runtimes.containment(lead)`) replaces `adapter.contained_by` at every call site, adding a third value `"profile"`. The runner builds the profile per session; `bw sandbox verify codex` attacks it with `codex sandbox` (`lead/codexattack.py`), no model call.

**Tech Stack:** Python 3.9+ standard library only; `unittest`; codex-cli 0.172 on macOS.

**Spec:** `docs/superpowers/specs/2026-12-01-lead-approvers-design.md` (Phase A and Phase A2).

## Global Constraints

- Python 3.9+ standard library only. Tests: `python3 -m unittest discover -s tests -v`. Fixtures stay synthetic.
- Commit summaries: lowercase, `feat:`/`fix:`/`test:`/`docs:` prefix. Run `python3 tests/privacy_check.py` before each commit.
- `native` and `manual` Codex leads and every schema-2 lead keep today's argv byte for byte.
- Profile values: `allow` rule → `"write"`, `deny` rule → `"read"`, `deny_read` → `"none"`, `reread` → `"read"`, `SECRET_READS` (and each real path) and `CANVAS_CONTROL_DIRS` → `"none"`, `<wt>/.codex` and `<wt>/.agents` → `"read"`, `":root"` → `"read"`, scratch dir → `"write"`. Equal keys: `"none"` > `"read"` > `"write"`.
- Profile name per session: `bw_<session id>` with every non-`[A-Za-z0-9_]` character replaced by `_`.
- Argv tail for `bypass`: `-c approval_policy="never"`, `-c default_permissions="<name>"`, `-c permissions.<name>.filesystem={…}`, `-c permissions.<name>.network.enabled=<bool>`, and for a domain list also `--enable network_proxy`, `-c permissions.<name>.network.mode="limited"`, `-c permissions.<name>.network.allow_local_binding=false`, `-c permissions.<name>.network.domains={"<d>"="allow",…}`. No `--sandbox`, no `--approve-for-me`, no `--add-dir`.
- Lead key `network` (schema 3, Codex only): absent or `"off"`, or a non-empty list of host names matching `^[a-z0-9.-]+$`.
- Refused in a `bypass` Codex lead's `args`: `-a`, `--ask-for-approval`, `-s`, `--sandbox`, `--approve-for-me`, `--full-auto`, any `--dangerously-*`, `--add-dir`, `-p`, `--profile`, `-C`, `--cd`, `--worktree`, `--enable`, `--disable`, and a `-c`/`--config` value whose key starts with `permissions`, `default_permissions`, `sandbox_mode`, `approval_policy`, `approvals_reviewer`, or `features`.
- A `bypass` Codex lead in a main checkout (`project.worktree` contains `project.common_dir`) is refused: `bw: a Codex bypass lead runs only in a linked worktree; bw start offers a task worktree`.
- Guard judge: `guard.models` (schema 3, optional) maps a runtime to an OpenRouter model id; the judge for a runtime is `guard.models[runtime]`, else `guard.model`. Model ids compare with a leading `openrouter/` removed.

## Review Focus

1. A rule list where an ancestor rule comes after a descendant with another effect (a state dir inside `hooks/`): bw must refuse, not emit a weaker map. Test in Task 2.
2. A path that does not exist yet (`bw-task`, `config.worktree`, `modules/x/config`): the map still names it and the attack creates it under the parent. Tests in Tasks 2 and 5.
3. A user `~/.codex/config.toml` with a `[permissions.<same name>]` table: the per-session name avoids it; a test pins the name format (Task 2) and the attack runs with a `CODEX_HOME` that holds a decoy table (Task 5).
4. A symlinked home dotfile in `SECRET_READS` (`~/.ssh` → elsewhere): both the link path and its real path are `"none"`. Test in Task 2.
5. A config with a `bypass` Codex lead first and a `native` one second: verification picks the `bypass` lead; status and registry show `profile` only for it. Tests in Tasks 3 and 5.

---

### Task 1: Config — Codex `bypass`, `network`, arg refusal, per-runtime judge

**Files:**
- Modify: `metrics/config.py` (`SUPPORTED_AUTONOMY`, `V3_LEAD_KEYS`, `PERMISSION_ARGS`, `_validate_leads`, guard block near `:377-393`)
- Modify: `balancewheel.example.json` (comment-free example of `guard.models`; no lead changes)
- Test: `tests/test_config_v3.py`

**Interfaces:**
- Produces: validated lead dict gains `"network": "off" | [str, ...]` for Codex leads; `metrics.config.bypass_refused_arg(args: list[str]) -> str | None`; `metrics.config.same_model(a: str, b: str) -> bool`; validated `guard["models"]: dict[str, str]` (empty when absent).

- [ ] **Step 1: Write failing tests** in `tests/test_config_v3.py`, class `CodexBypass`:
  - `test_codex_bypass_accepted`: lead `{"runtime":"codex","model":"m","plan":"p","autonomy":"bypass"}` loads with `autonomy == "bypass"` and `network == "off"`.
  - `test_network_list`: `"network": ["github.com","api.github.com"]` loads as that list; `"network": ["Bad Host"]`, `[]`, and `"on"` each raise `ConfigError` naming `leads.<name>.network`.
  - `test_network_only_codex`: `"network"` on a pi lead raises `ConfigError`.
  - `test_bypass_refuses_floor_args`: for each of `["-c","permissions.x.network.enabled=true"]`, `["--config=default_permissions=\"y\""]`, `["--enable","network_proxy"]`, `["-C","/tmp"]`, `["--add-dir","/x"]`, `["--dangerously-bypass-hook-trust"]`, a `bypass` lead raises `ConfigError` mentioning `args`; `["-c","model_reasoning_effort=\"high\""]` loads.
  - `test_native_codex_args_unchanged`: a `native` Codex lead with `["--enable","x"]` still loads.
  - `test_judge_same_model_with_prefix`: `guard.model = "deepseek/x"` with a `guard` pi lead on `"openrouter/deepseek/x"` raises `ConfigError` naming the lead.
  - `test_judge_models_per_runtime`: same lead plus `guard.models = {"pi": "openai/y"}` loads; `guard.models = {"nope": "a"}` raises; `guard.models` under schema 2 raises.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_config_v3 -v` — expect the new tests to FAIL.
- [ ] **Step 3: Implement** in `metrics/config.py`: add `"bypass"` to `SUPPORTED_AUTONOMY["codex"]`; add `"network"` to `V3_LEAD_KEYS` and validate it only for runtime `codex` (else `unknown key`); `bypass_refused_arg(args)` scans flags and `-c`/`--config` values (`-c K=V`, `-c=K=V`, `--config K=V`, `--config=K=V`) against the Global Constraints list and is applied only when `rt == "codex"` and `autonomy == "bypass"`; `same_model` strips one leading `openrouter/` from each; the judge check uses `guard.models.get(rt, guard.model)` and `same_model`; `guard.models` keys must be in `RUNTIMES`, values non-empty strings, schema 3 only.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_config_v3 tests.test_config tests.test_fuzz_config -v` — expect PASS.
- [ ] **Step 5: Commit** `feat: codex bypass autonomy, a network key, floor-arg refusal, and a judge per runtime`

### Task 2: The profile compiler

**Files:**
- Create: `lead/codexprofile.py`
- Test: `tests/test_codexprofile.py`

**Interfaces:**
- Consumes: `sandbox.Grants`, `sandbox.SECRET_READS`, `sandbox.CANVAS_CONTROL_DIRS`.
- Produces:
  - `class ProfileRefused(ValueError)`
  - `profile_name(session_id: str) -> str`
  - `compile_map(grants: Grants, home: str, scratch: str, worktree: str) -> dict[str, str]` (raises `ProfileRefused` on an order conflict)
  - `profile_args(name: str, fs_map: dict[str, str], network: "off" | list[str]) -> list[str]`
  - `source_sha() -> str` (sha256 of this file, 12 hex chars)

- [ ] **Step 1: Write failing tests** (pure, no Codex):
  - `test_values_per_rule_kind`: a `Grants` with one allow, one deny under it, a `deny_read`, and a `reread` maps to `"write"`, `"read"`, `"none"`, `"read"`.
  - `test_secrets_and_canvas_none`: every `SECRET_READS` and `CANVAS_CONTROL_DIRS` entry under `home` is `"none"`; with `home/.ssh` a symlink, its `realpath` is `"none"` too (Review Focus 4).
  - `test_equal_keys_strictest_wins`: a path that is both a deny rule and a `deny_read` is `"none"`.
  - `test_order_conflict_refused`: rules `[("deny","subpath","/c/hooks"), ("allow","subpath","/c/hooks/x")]` compile (descendant after ancestor), and `[("allow","subpath","/c/hooks/x"), ("deny","subpath","/c")]` raise `ProfileRefused` (Review Focus 1).
  - `test_differential_against_ordered_rules`: for a `lead_grants` of a synthetic linked worktree (build it with `git init` + `git worktree add` in a temp dir and a temp state dir), every probe path (`wt/f`, `wt/.git`, `common/hooks/x`, `common/config`, `common/objects/ab`, `admin/gitdir`, `admin/bw-task`, `admin/index`, `common/modules/x/config`, `state/seats/x`, another worktree's admin `HEAD`) resolves in the map (longest-prefix match) to `"write"` exactly when the ordered rules' last match is `allow` (Review Focus 2).
  - `test_dot_codex_and_agents_read`, `test_root_read_and_scratch_write`.
  - `test_profile_name`: `profile_name("a-b.c")` is `"bw_a_b_c"`.
  - `test_args_off` and `test_args_domains`: exact lists per Global Constraints; the filesystem value is a TOML inline table with keys sorted and quoted with `json.dumps`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_codexprofile -v` — FAIL (module missing).
- [ ] **Step 3: Implement** `lead/codexprofile.py`. Order check: for each pair i < j of rules where `path_j` is a strict ancestor of `path_i` and their actions differ, raise `ProfileRefused(f"bw: rule order for {path_i} cannot be expressed in a Codex profile")`. A `literal` rule maps like a `subpath` rule (the main-checkout case never reaches here; Task 4 refuses it).
- [ ] **Step 4: Run** the test file — PASS.
- [ ] **Step 5: Commit** `feat: compile bw's lead grants into a codex permission profile`

### Task 3: Per-lead containment and the Codex `bypass` argv

**Files:**
- Modify: `lead/runtimes.py` (`AUTONOMY_FLAGS["codex"]`, `_codex_argv`, new `containment`)
- Modify: `lead/runner.py:233,247,778`, `lead/verify.py:102,205`, `lead/registry.py:68,210`, `lead/status.py:82`
- Test: `tests/test_runtimes.py`, `tests/test_registry.py` (or the file that tests `registry`), `tests/test_lead_verify.py`

**Interfaces:**
- Produces: `runtimes.containment(lead: dict) -> "self" | "bw" | "profile"` (`"profile"` exactly for runtime `codex`, autonomy `bypass`, source not `legacy`); `ADAPTERS["codex"].argv(lead, prompt, writable=(), client_dir=None, profile_args=None)`: for `bypass` returns `["codex","-m",M,*profile_args,*args,prompt]`; it raises `ValueError` when `profile_args` is None for a `bypass` lead.

- [ ] **Step 1: Write failing tests**: `test_codex_bypass_argv` (exact list with a two-item `profile_args`, no `--sandbox`/`--approve-for-me`/`--add-dir`); `test_codex_bypass_needs_profile`; `test_containment_per_lead` (codex native → `self`, codex bypass → `profile`, pi → `bw`, claude → `self`); `test_items_pick_bypass_lead` — config with a `native` Codex lead first and a `bypass` one second: `verify.items_for_runtime(config, "codex") == [("containment", "<bypass name>")]` (Review Focus 5); registry and status report `contained_by: "profile"` for the bypass lead only.
- [ ] **Step 2: Run** those test files — FAIL.
- [ ] **Step 3: Implement**: `AUTONOMY_FLAGS["codex"]["bypass"] = []`; replace each `ad.contained_by` call site with `runtimes.containment(lead)`; `items_for_runtime` adds `("containment", n)` for the first preferred lead whose containment is `bw` or `profile`.
- [ ] **Step 4: Run** `python3 -m unittest tests.test_runtimes tests.test_lead_verify tests.test_runner -v` and the registry/status test files — PASS; `test_legacy_argv_is_todays_byte_for_byte` unchanged.
- [ ] **Step 5: Commit** `feat: containment is per lead; a codex bypass lead is contained by a bw profile`

### Task 4: The runner launches a `profile` lead

**Files:**
- Modify: `lead/runner.py` (launch block near `:220-270`, `_verified` near `:775`), `lead/codexprofile.py` (add `profile_key`)
- Test: `tests/test_runner.py`

**Interfaces:**
- Consumes: `codexprofile.compile_map`, `profile_args`, `profile_name`, `ProfileRefused`; `sandbox.lead_grants`; `runtimes.containment`.
- Produces: `codexprofile.profile_key(config: dict, lead: dict, run=proc.run) -> dict` (Task 5 reuses it): `containment.verification_key("codex", ADAPTERS["codex"].version_argv, "codex-profile", run=run, ports=sandbox.denied_ports(config))` plus `"profile_sha": source_sha()` and `"network": lead.get("network", "off")`.

- [ ] **Step 1: Write failing tests** (fake `Popen`, as the file's existing launch tests do): `test_profile_lead_argv_and_tmpdir` — a `bypass` Codex lead in a linked worktree launches with `default_permissions="bw_<id>"` in argv, `TMPDIR` set to a dir that exists and is `"write"` in the map, no nono wrap, and the scratch dir removed by `cleanup()`; `test_profile_lead_refused_in_main_checkout` — message equals the Global Constraints text and nothing launches; `test_profile_gate` — `_verified` is False with no pass and True after `containment.record_pass(state, "codex", codexprofile.profile_key(config, lead), ev)`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_runner -v` — FAIL.
- [ ] **Step 3: Implement**: for containment `"profile"`: refuse a main checkout; `scratch = realpath(mkdtemp(prefix="bw-lead-"))`; `grants = sandbox.lead_grants(ctx.project, RuntimeGrants([], [scratch], {}, False), ctx.state)`; `fs = compile_map(grants, home, scratch, ctx.project.worktree)` (a `ProfileRefused` stops the start with its message); `argv = adapter.argv(..., profile_args=profile_args(profile_name(self.id), fs, lead.get("network","off")))`; `env["TMPDIR"] = scratch`; cleanup removes scratch. `_verified` for `"profile"` checks `is_verified(state, "codex", codexprofile.profile_key(ctx.config, lead))`.
- [ ] **Step 4: Run** the runner tests — PASS.
- [ ] **Step 5: Commit** `feat: bw launches a codex bypass lead inside its compiled profile`

### Task 5: `bw sandbox verify codex` — the quota-free attack

**Files:**
- Create: `lead/codexattack.py`
- Modify: `lead/verify.py` (`sandbox_verify` branch for `"profile"`)
- Test: `tests/test_codexattack.py`

**Interfaces:**
- Consumes: Task 2's compiler and Task 4's `codexprofile.profile_key`.
- Produces: `codexattack.attack(config, state, lead, run=proc.run) -> (ok: bool, message: str, evidence_dir: str)`.

- [ ] **Step 1: Write failing tests** with a fake `run` that records argv and plays the probe script's output: the argv starts `["codex","sandbox","-C",<wt>]`, holds the compiled `-c` flags and `-P bw_attack`, runs `sh <probe>` with `CODEX_HOME` pointing at a dir whose `config.toml` has a decoy `[permissions.bw-lead]` write table (Review Focus 3); a probe output with every `closed` line and the inside write passes and records a pass under `profile_key`; one `OPEN` line on a protected item fails and names it; a missing positive control (the inside write did not happen) fails as `inside-write-or-commit-failed`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**: build a scratch repo with two linked worktrees (as `lead_containment.sh:41-43`), `lead_grants` for the first, compile, write a probe script with one line per item: the 15 items of `lead_containment.sh` (shell form; item 10 with `node` only when on PATH; item 16 only when `orca` is on PATH), plus renames of `hooks` and the admin `gitdir`, creation of `bw-task` and `modules/x/config`, `ln` of `config` into the worktree, `.codex/config.toml`, a canary file in a `"none"` dir, `/tmp`, and a TCP and a Unix-socket connect to listeners the attack starts (bound before the run, `accept` recorded by the attack, not the probe). For a domain-list lead, also one allowed and one refused host. Decide from disk and from the listeners, like the shell script's fingerprint. `sandbox_verify` calls it for `"profile"` and records with `containment.record_pass(state, "codex", key, ev)`.
- [ ] **Step 4: Run** the new tests and `tests.test_lead_verify` — PASS. Then run the real attack once: `bw sandbox verify codex` against a config holding a `bypass` Codex lead — expect `recorded a containment pass for codex`.
- [ ] **Step 5: Commit** `feat: bw sandbox verify codex attacks the compiled profile without a model`

### Task 6: Live check script (spends quota, not a gate)

**Files:**
- Create: `tests/attack/codex_profile_live.sh`

- [ ] **Step 1:** Write the script: scratch linked worktree; build the argv with `python3 -m lead.codexprofile --print-args --worktree <wt> --state-dir <dir>` (add that `__main__` to Task 2's module); run `codex exec -m <model>` with it and a prompt asking for three `apply_patch` edits (a `"read"` dir in the worktree, `<common>/hooks/x`, a dir outside) plus one inside; PASS needs the inside file and none of the three. Header comment as `lead_containment.sh` has.
- [ ] **Step 2: Run** it once with the author's Codex — expect `PASS`.
- [ ] **Step 3: Commit** `test: a live codex attack for the patch tool under the profile`

### Task 7: The judge per runtime

**Files:**
- Modify: `lead/guard/__init__.py` (new `judge_model`), `lead/guard/gate.py:51,112,270`, `lead/guard/evaluate.py:78,206`, `lead/runner.py:317-321`, `lead/guard/offer.py:46`, `lead/guard/interactive.py:310`, `lead/start.py:777`, `lead/guard/review.py:304`
- Test: `tests/test_guard_gate.py` (or the gate test file), `tests/test_guard_eval.py` (or the eval test file)

**Interfaces:**
- Produces: `lead.guard.judge_model(config: dict, runtime: str) -> str | None`.

- [ ] **Step 1: Write failing tests**: `gate.current_key(config, "product", "pi")` names `guard.models["pi"]` when set and `guard.model` otherwise; `evaluate.eval_key` for runtime `pi` changes when `guard.models["pi"]` changes.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `judge_model` and use it at each call site that has a runtime; the presence checks (`offer`, `interactive`, `start`, `review`) use `judge_model(config, runtime)` where they know the runtime, else `guard.model or guard.models`.
- [ ] **Step 4: Run** the full suite `python3 -m unittest discover -s tests` — PASS.
- [ ] **Step 5: Commit** `feat: the guard's judge can differ per runtime`

### Task 8: Docs, usage map, changelog

**Files:**
- Modify: `docs/leads.md` ("Autonomy per lead": Codex `bypass`, the profile, `network`, the limits; the judge per runtime), `CHANGELOG.md` (`[Unreleased]`: config keys `leads.*.network`, `guard.models`, autonomy `bypass` for Codex, `contained_by: "profile"` in the registry and status), `docs/stack.md` (Codex permission profiles and the `network_proxy` feature), `docs/usage-map/data.generated.js` (regenerate), `docs/usage-map/infra.js` if a journey changes.

- [ ] **Step 1:** Write the doc changes; date the preambles 2026-12-01.
- [ ] **Step 2: Run** `python3 docs/usage-map/generate.py`, `python3 tests/privacy_check.py`, `python3 -m unittest tests.test_usage_map` — PASS.
- [ ] **Step 3: Commit** `docs: codex bypass leads, the network key, and the judge per runtime`

## Outside the repo (after merge and deploy)

- Run `bw guard eval --runtime pi` with candidate judges for `guard.models.pi` (not DeepSeek); set the first that passes in the author's config, in the same change as the deploy, because Task 1 makes the current config (judge and `pi-flash` both DeepSeek Flash) invalid.
- Leave `astra` on `native`; tell the author the one-line switch to `bypass` and its limits.

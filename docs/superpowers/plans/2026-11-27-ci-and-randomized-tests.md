# CI and randomized tests (Balancewheel phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the suite in CI on every pull request, enforce the privacy rules with a script, refuse duplicate config keys, add seeded randomized tests for the parsers that read damaged or hostile input, and fix the crashes they find.

**Architecture:** One GitHub Actions workflow. A stdlib privacy script under `tests/`. Randomized tests are plain `unittest` modules that draw input from a seeded `random.Random`, with the seed printed on failure.

**Tech Stack:** Python 3.9+ standard library, GitHub Actions, Node 22.6+ (for the guard pi client tests only).

**Spec:** `docs/superpowers/specs/2026-11-27-skill-first-setup-design.md`, sections 1 and 2, plus the duplicate-key decision.

Revised 2026-11-27 after a four-seat plan review (one seat absent). Rulings that change the spec are listed in the spec's "Review changes" section by Task 5.

## Global Constraints

- Standard library only. No new dependency, no fuzzing library.
- Python 3.9 compatible syntax (no `match`, no `X | Y` types, no parenthesized context managers).
- Every `uses:` pinned by a 40-hex commit SHA with the tag in a trailing comment. `permissions: contents: read`. Every job sets `timeout-minutes`.
- Test data is generated. Never paste real logs, seat output, or panel records.
- Seeds: `BW_FUZZ_SEED` replays a run; `BW_FUZZ_ITERATIONS` (default 300) sets its length. The pull-request and push job pins `BW_FUZZ_SEED=20261127`, so a PR fails only on what it changed. A weekly scheduled job runs a new seed with `BW_FUZZ_ITERATIONS=5000` and opens an issue on failure. Without `BW_FUZZ_SEED`, a run picks a new seed and prints it on failure.
- Every subprocess call to `metrics/log.py` sets `BALANCEWHEEL_CONFIG` to the file under test (as `tests/test_config.py` and `tests/test_log.py` do). Never read the developer's own config.
- Exit codes do not change: `metrics/log.py config` exits 2 on a config error, with one line on stderr.
- The privacy check never stores a private term in the repo, not even in its own config. It stores SHA-256 hashes of lowercase terms.
- Commit prefixes: `feat:`, `fix:`, `test:`, `docs:` only.
- Regenerate `docs/usage-map/data.generated.js` (`python3 docs/usage-map/generate.py`) in the same commit as any change to a module, as `CLAUDE.md` requires.

## Review Focus

1. A config file with the same key twice at any depth, in an otherwise valid config: `log.py config` gives one line naming the key and "duplicate key", exit 2. (Task 2.)
2. Valid JSON with a wrong type in a config or log field (a list where a string belongs, a number where a list belongs): a one-line `config error:` or a skipped log line with a warning, never a `TypeError` traceback. (Tasks 3 and 4.)
3. A log cut mid-line, then appended to: the next append repairs the line break and every valid record survives. (Task 3.)
4. A string wrapped as `eval '<s>'`, `trap '<s>' EXIT`, or an `alias` value that sets a protected `BW_*` name: the guard never returns `allow`. (Task 3.)
5. A tracked file with a real-looking home path, email, temp path, or a private term: the privacy check names the file, line, and rule, and CI fails. (Task 1.)

---

### Task 1: CI workflow and the privacy check

**Files:**
- Create: `.github/workflows/ci.yml`
- Create: `tests/privacy_check.py` (script; scans `git ls-files` output)
- Create: `tests/privacy_terms.sha256` (one SHA-256 hex digest per line, `#` comments allowed; never plain terms)
- Create: `tests/privacy_allow.txt` (entries `<path>  <rule>  <sha256 of the stripped line>  # reason`)
- Create: `tests/test_privacy_check.py`

**Interfaces:**
- Produces: `privacy_check.scan(paths: list, read, terms: set, allow: set) -> list` of `Hit(path, line_no, rule, line_hash)`; `main(argv) -> int` returns 1 on any hit or any unused allow entry, else 0; `python3 tests/privacy_check.py --hash TERM` prints the digest of one term, so a maintainer can add a term without committing it.

- [ ] **Step 1: Write failing tests** in `tests/test_privacy_check.py`, using an in-memory `read`:
  - `test_flags_home_path`: a Unix home path with a user name that is not synthetic, the same at the end of a quoted string, a `/home/` path, and a Windows `Users` path → rule `home-path` each. The test builds each string from parts, so the file holds no leak-shaped literal.
  - `test_flags_temp_path`: a macOS per-user temp path, its `/private` form, and a root-user path → rule `temp-path` or `home-path`.
  - `test_allows_synthetic_homes`: `/synthetic/home/.ssh/`, `/Users/<name>/`, `~/.config/balancewheel`, `$HOME/x`, and the synthetic user names `alice`, `bob`, `user`, `runner` (`/Users/bob/`, `/home/user/`) → no hits.
  - `test_flags_email`: an address at a non-reserved domain → rule `email`.
  - `test_allows_reserved_email`: `x@example.com`, `x@example.org`, `x@example.net`, `t@example.invalid`, `x@y.example`, `x@a.test`, `1+u@users.noreply.github.com` → no hits.
  - `test_flags_private_term`: terms `{sha256("secretproj")}` and a line `see SecretProj/run.py` → rule `private-term` (tokens split on non-word characters, compared lowercase).
  - `test_flags_log_shape`: outside `tests/`, a line `{"ts": 1732700000, "type": "panel", "panel_id": "p1"}` → rule `log-shape`; the same line under `tests/fixtures/` → no hit.
  - `test_allow_entry_is_bound_to_content`: an allow entry for a line hides it; change the line → hit again; an allow entry that matches nothing → `main` returns 1 and names it.
  - `test_nul_bytes`: a text file with one NUL is still scanned line by line (decode with `errors="replace"`); a file whose first 8 KB has more than 30% non-text bytes is skipped as binary.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_privacy_check -v` → FAIL.
- [ ] **Step 3: Implement** `scan` with the rules above. `home-path`: a Unix home-path pattern (`Users` or `home` after a slash, then a name) and the Windows `Users` pattern, minus the synthetic names. `temp-path`: the macOS per-user temp directory and the root-user directory. `email`: `[\w.+-]+@([\w-]+\.)+[\w-]+`, minus `example.com`, `example.org`, `example.net`, any `.example`, `.invalid`, `.test`, `.localhost` domain, and `users.noreply.github.com`. `log-shape`: a JSON object line with a `"ts"` key and one of `"panel_id"`, `"session_id"`, `"seat"`, in a file outside `tests/`. `private-term`: token digests in `terms`.
- [ ] **Step 4: Run** the tests → PASS. Then run `python3 tests/privacy_check.py` on the repo. Every hit is a real leak (fix it in this task) or a reviewed false positive (an allow entry with a reason). Report each hit and its decision. The plan file and this test file must pass without allow entries (use the synthetic names).
- [ ] **Step 5: Ask nothing about terms.** Leave `tests/privacy_terms.sha256` with a header comment and no digests. The maintainer adds digests with `--hash`. Report this in the task report.
- [ ] **Step 6: Write** `ci.yml`:
  - Triggers: `push` to `main`, `pull_request`, `schedule: - cron: "41 5 * * 1"`.
  - Job `test` (not on schedule): matrix `os: [ubuntu-latest, macos-latest]`, `python: ["3.9", "3.x"]` (on macOS arm64, `setup-python` resolves 3.9 to the last arm64 build, 3.9.13; that is enough for a syntax and stdlib check, so keep the cell); pinned `actions/checkout`, `actions/setup-python`, `actions/setup-node` (`node-version: "22"`); env `BW_FUZZ_SEED: "20261127"`; run `python3 -m unittest discover -s tests -v`; `timeout-minutes: 20`.
  - Job `privacy` (not on schedule): checkout, setup-python `3.x`, `python3 tests/privacy_check.py`.
  - Job `fuzz-weekly` (schedule only): one OS, `BW_FUZZ_ITERATIONS: "5000"`, runs the four `tests.test_fuzz_*` modules; on failure, `gh issue create` with `GH_TOKEN: ${{ github.token }}` and `permissions: {contents: read, issues: write}`.
- [ ] **Step 7: Run** the suite locally → PASS. This repo's suite has only run on macOS. In the report, list every test that depends on the OS (`sandbox-exec`, `/private/var` realpath) and confirm each one skips or passes on Linux by reading its guard. Commit `test: run the tests and the privacy check in CI`.

### Task 2: Refuse duplicate config keys

**Files:**
- Modify: `metrics/config.py` (`load_config`)
- Test: `tests/test_config.py`

- [ ] **Step 1: Write failing tests**, each starting from a copy of `tests/fixtures/config.json` (valid today) with one duplicate added:
  - `test_duplicate_top_level_key`: the top-level `"tools"` key twice → `ConfigError` whose message names `tools` and says "duplicate key".
  - `test_duplicate_nested_key`: one key twice inside one seat object → `ConfigError` naming the key.
  - `test_log_config_duplicate_exits_2`: `metrics/log.py config` with `BALANCEWHEEL_CONFIG` set to such a file → exit 2, one stderr line containing "duplicate key", no traceback. Also assert the same file without the duplicate exits 0, so the test cannot pass for another reason.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_config -v` → FAIL.
- [ ] **Step 3: Implement:** `json.loads(raw, object_pairs_hook=_no_dupes)`, where `_no_dupes(pairs) -> dict` raises `ConfigError(f"duplicate key {key!r}")`. Keep the existing `JSONDecodeError` handling.
- [ ] **Step 4: Run** the full suite → PASS (`balancewheel.example.json` and every fixture must still load). Regenerate the usage map. Commit `fix: refuse duplicate keys in the config`. CHANGELOG: this is a contract change; a config with a duplicate key loaded before and is now refused.

### Task 3: Randomized tests

**Files:**
- Create: `tests/fuzzing.py` (shared helpers, not a test module)
- Create: `tests/test_fuzz_store.py`, `tests/test_fuzz_config.py`, `tests/test_fuzz_merge.py`, `tests/test_fuzz_guard.py`

**Interfaces:**
- Produces in `tests/fuzzing.py`: `seed() -> int`; `iterations() -> int`; `class FuzzCase(unittest.TestCase)` with `self.rng`, `self.fail_with(input_repr: str, why: str)` (message `seed=<n> input=<repr> why=<why>`), and `self.each(gen, check)`, which runs `iterations()` rounds and turns any unexpected exception inside `check(input)` into `fail_with(repr(input), traceback summary)`, so every failure carries the seed and the input; generators `junk_text(rng, n) -> str` (ASCII, quotes, backslashes, `$`, `{`, `}`, `;`, `&&`, `|`, newlines, NUL, multi-byte), `mutate(rng, s) -> str` (delete, insert, duplicate, truncate a slice), `json_like(rng, depth) -> object` (a random JSON value of any type), and `swap_types(rng, obj) -> object` (returns a deep copy with one random value, at a random depth, replaced by a `json_like` value of a different type).

- [ ] **Step 1: Write the tests.** Each loops `iterations()` times and calls `fail_with` on the first broken property.
  - `test_fuzz_store`: append generated panel, usage, and amendment records with `store.append`, each with a unique `id` and a strictly increasing `ts` (pass them explicitly; `store.append` fills `ts` at one-second resolution, and two records in one second would share an id). Then corrupt the file: truncate the last line, insert junk lines, insert a NUL, insert `[]` and `"x"` lines, and swap types in some records (`swap_types` on the decoded record, re-encoded). Then append one more valid record. Properties: `store.load` raises nothing except `OSError`; every untouched valid record is in the result with its amendments folded; the record appended after the cut line is present (repair worked); the bad lines produced warnings.
  - `test_fuzz_config`: in-process loop over `load_config` on files built from `tests/fixtures/config.json` with `mutate` or `swap_types`. Property: either it returns, or it raises `ConfigError` whose message is one line; never any other exception. Then 20 subprocess runs of `metrics/log.py config` (with `BALANCEWHEEL_CONFIG`) on a sample of the same files: exit 0 or 2; on 2, exactly one stderr line starting `config error:`; never `Traceback`. Also two fixed cases with a definite outcome: the unchanged fixture exits 0; the fixture with `"schema_version": "x"` exits 2.
  - `test_fuzz_merge`: wrap generated finding lists in a fenced `json` block inside junk prose, so `panel.merge.parse` reaches its decoder. Inputs mix valid findings, findings with `swap_types` applied, over-long fields, and more than `MAX_PER_SEAT` entries. Properties: no exception; every kept finding has a `severity` in `SEVERITIES` and every field within its length limit; at most `MAX_PER_SEAT` kept; the lost counts are integers of 0 or more; kept plus lost equals the input count.
  - `test_fuzz_guard`: drive `decide(Call(...), ctx)` exactly as `GuardRulesTest` does (`tests/test_guard_rules.py`) with `junk_text` commands. Properties: `decide` never raises; `decision` is one of the values `rules.py` defines (`allow`, `ask`, `block`); a command that `lex` rejects gives `decision == "ask"` with rule `gray:unparseable`. Bypass property: for generated strings that assign a protected `BW_*` name (from the list `rules.py` protects) in varied forms, each wrapped as `eval '<s>'`, `trap '<s>' EXIT`, and `alias x='<s>'`, `decide` never returns `allow`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_fuzz_store tests.test_fuzz_config tests.test_fuzz_merge tests.test_fuzz_guard -v` with `BW_FUZZ_SEED=20261127`, then once with `BW_FUZZ_ITERATIONS=5000` and no seed.
- [ ] **Step 3: Triage.** For each failure, write the smallest input as a fixed regression test in the matching `tests/test_*.py`, marked `@unittest.expectedFailure` with a comment naming Task 4, and list it in the report. Do not weaken a property. Do not fix code in this task.
- [ ] **Step 4: Run** the full suite → PASS (expected failures count as passes), and confirm the four modules add under 30 seconds at the default iteration count. Commit `test: seeded randomized tests for the store, config, merge, and guard parsers`.

### Task 4: Fix what the randomized tests found

**Files:**
- Modify: the modules the Task 3 regressions name (expected: `metrics/config.py`, `metrics/store.py`; possibly `panel/merge.py`, `lead/guard/rules.py`)
- Test: the regression tests from Task 3

- [ ] **Step 1: For each regression**, remove `@unittest.expectedFailure` and run it → FAIL.
- [ ] **Step 2: Fix** with these rules:
  - Config: a wrong type is a `ConfigError` naming the key path and the expected type. Check types before every `in`, `set()`, hash, or iteration on a config value. Put raw keys and values in messages with `!r`, so a key holding a newline stays one line.
  - Store: a record whose fields have wrong types is skipped with one warning, the same as a bad line today.
  - Merge: a finding with wrong types is dropped and counted as lost.
  - Guard: any `allow` from the bypass property is a security bug. Fix the rule so the case is at least `ask`, and add the input to `tests/test_guard_rules.py`.
- [ ] **Step 3: Run** each regression → PASS; then the full suite and the four fuzz modules with `BW_FUZZ_ITERATIONS=5000` → PASS.
- [ ] **Step 4: Regenerate** the usage map. Commit one commit per module: `fix: <module> refuses wrong types instead of crashing`. CHANGELOG lines for each.

### Task 5: Docs

**Files:**
- Modify: `AGENTS.md` (Testing Guidelines: the randomized tests, the two env variables, the pinned CI seed and the weekly job, the privacy check and `--hash`, one line each)
- Modify: `CLAUDE.md` (the test command section: the same facts, briefly)
- Modify: `docs/superpowers/specs/2026-11-27-skill-first-setup-design.md` (section 2: the pinned PR seed and the weekly random seed replace "a new seed on each run"; section 1: the privacy check stores hashes; add both to "Review changes")
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Edit** the files. Update each doc's dated preamble where it has one.
- [ ] **Step 2: Run** `python3 -m unittest discover -s tests -v`, `python3 tests/privacy_check.py`, and `python3 docs/usage-map/generate.py` → PASS; commit any regenerated file.
- [ ] **Step 3: Commit** `docs: record CI, the privacy check, and the randomized tests`.

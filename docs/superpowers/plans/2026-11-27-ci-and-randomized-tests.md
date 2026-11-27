# CI and randomized tests (Balancewheel phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the suite in CI on every pull request, enforce the privacy rules with a script, refuse duplicate config keys, and add seeded randomized tests for the parsers that read damaged or hostile input.

**Architecture:** One GitHub Actions workflow. A stdlib privacy script under `tests/`. Randomized tests are plain `unittest` modules that draw input from a seeded `random.Random`, with the seed printed on failure.

**Tech Stack:** Python 3.9+ standard library, GitHub Actions, Node 22.6+ (for the guard pi client tests only).

**Spec:** `docs/superpowers/specs/2026-11-27-skill-first-setup-design.md`, sections 1 and 2, plus the duplicate-key decision.

## Global Constraints

- Standard library only. No new dependency, no fuzzing library.
- Python 3.9 compatible syntax (no `match`, no `X | Y` types, no parenthesized context managers).
- Every `uses:` pinned by a 40-hex commit SHA. `permissions: contents: read`.
- Test data is generated. Never paste real logs, seat output, or panel records.
- `BW_FUZZ_SEED` replays a run; `BW_FUZZ_ITERATIONS` (default 300) sets its length. Without `BW_FUZZ_SEED`, each run picks a new seed and prints it on failure.
- Exit codes do not change: `metrics/log.py config` exits 2 on a config error.
- The attack scripts in `tests/attack/` stay out of CI (they spend model quota).

## Review Focus

1. A config file with the same key twice at any depth (`{"seats": {}, "seats": {}}`, or twice inside one seat): `log.py config` gives one line and exit 2, never a silent last-wins load. (Task 2.)
2. A JSONL log cut mid-line, with a NUL byte, or with a non-object JSON line: `store.load` skips the bad line with a warning and keeps every valid record. (Task 3.)
3. A command the whole-command lexer cannot read: the guard verdict is `gray:unparseable` (an ask), never `allow`. (Task 3.)
4. A failing randomized test: the message names the seed and the input, so `BW_FUZZ_SEED=<n>` replays it. (Task 3.)
5. A tracked file that holds a home path such as `/Users/<name>/` or an email address: the privacy check fails CI and names the file and line. (Task 1.)

---

### Task 1: CI workflow and the privacy check

**Files:**
- Create: `.github/workflows/ci.yml`
- Create: `tests/privacy_check.py` (a script; `python3 tests/privacy_check.py` scans `git ls-files` output)
- Create: `tests/test_privacy_check.py`

**Interfaces:**
- Produces: `privacy_check.scan(paths: list, read) -> list` of `(path, line_no, rule)`; `main()` exits 1 when the list is not empty, 0 otherwise.

- [ ] **Step 1: Write failing tests** in `tests/test_privacy_check.py`, using an in-memory `read`:
  - `test_flags_home_path`: a line `see /Users/alice/x` → one hit, rule `home-path`.
  - `test_flags_email`: `mail bob@example.org` → rule `email`.
  - `test_allows_placeholders`: `~/.config/balancewheel`, `$HOME/x`, `/Users/<name>/`, `user@example.com` → no hits (documented placeholders).
  - `test_skips_binary`: bytes with a NUL → skipped, no error.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_privacy_check -v` → FAIL.
- [ ] **Step 3: Implement** `scan` with three rules: `home-path` (`/Users/[A-Za-z0-9._-]+/` or `/home/[A-Za-z0-9._-]+/` not followed by a placeholder like `<`), `email` (any address whose domain is not `example.com`, `example.org`, or `users.noreply.github.com`), and `private-impl` (a fixed list of names of the private reference implementation's paths, read from `tests/privacy_terms.txt`; create it with the terms the maintainers use, one per line, comments with `#`). An allow file `tests/privacy_allow.txt` lists `path:line` pairs that are known false positives.
- [ ] **Step 4: Run** the tests → PASS. Then run `python3 tests/privacy_check.py` on the repo. Every hit is either a real leak (fix it in this task) or a false positive (add it to `privacy_allow.txt` with a reason comment). Report each hit and its decision.
- [ ] **Step 5: Write** `ci.yml`: on `push` to `main` and `pull_request`. Job `test`: matrix `os: [ubuntu-latest, macos-latest]`, `python: ["3.9", "3.x"]` (macOS arm64 runners have no 3.9 in `setup-python`; if so, use 3.10 there and note it); pinned `actions/checkout`, `actions/setup-python`, `actions/setup-node` (`node-version: "22"`); run `python3 -m unittest discover -s tests -v`. Job `privacy`: `python3 tests/privacy_check.py`. Find the SHAs from the action repos' release tags and put the tag in a trailing comment.
- [ ] **Step 6: Run** the suite locally → PASS. Commit `ci: run the tests and the privacy check on every pull request`.

### Task 2: Refuse duplicate config keys

**Files:**
- Modify: `metrics/config.py` (`load_config`)
- Test: `tests/test_config.py`

- [ ] **Step 1: Write failing tests:**
  - `test_duplicate_top_level_key`: `{"schema_version": 3, "seats": {}, "seats": {}}` → `ConfigError` whose message names `seats` and says "duplicate key".
  - `test_duplicate_nested_key`: a duplicate inside one seat object → `ConfigError` naming the key.
  - `test_log_config_duplicate_exits_2`: `metrics/log.py config` on such a file → exit 2, one line on stderr, no traceback.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_config -v` → FAIL.
- [ ] **Step 3: Implement:** `json.loads(raw, object_pairs_hook=_no_dupes)`, where `_no_dupes(pairs) -> dict` raises `ConfigError(f"duplicate key {key!r}")`. Keep the existing `JSONDecodeError` handling.
- [ ] **Step 4: Run** the full suite → PASS (the shipped `balancewheel.example.json` and the fixtures must still load). Commit `fix: refuse duplicate keys in the config`. Add a CHANGELOG line.

### Task 3: Randomized tests

**Files:**
- Create: `tests/fuzzing.py` (shared helpers, not a test module)
- Create: `tests/test_fuzz_store.py`, `tests/test_fuzz_config.py`, `tests/test_fuzz_merge.py`, `tests/test_fuzz_guard.py`

**Interfaces:**
- Produces in `tests/fuzzing.py`: `seed() -> int` (from `BW_FUZZ_SEED`, else `random.SystemRandom().randrange(2**32)`); `iterations() -> int`; `class FuzzCase(unittest.TestCase)` with `self.rng` (a `random.Random(seed)`) and `self.fail_with(input_repr: str, why: str)`, which fails with `seed=<n> input=<repr> why=<why>`; generators `junk_text(rng, n) -> str` (mixes ASCII, quotes, backslashes, `$`, `{`, `}`, `;`, `&&`, `|`, newlines, NUL, and multi-byte characters), `mutate(rng, s) -> str` (delete, insert, duplicate, or truncate a slice), and `json_like(rng, depth) -> str`.

- [ ] **Step 1: Write the tests.** Each test loops `iterations()` times and calls `fail_with` on the first broken property.
  - `test_fuzz_store`: build valid panel and usage records with `metrics/store.append` into a temp file, then mutate the file (truncate the last line, insert junk lines, insert a NUL, insert `[]` and `"x"` lines). Properties: `store.load` raises nothing except `OSError`; every untouched valid record is still in the result; loading twice gives the same result.
  - `test_fuzz_config`: start from `balancewheel.example.json`, apply `mutate` or replace a random value with junk, write it, run `metrics/log.py config` as a subprocess. Properties: exit code is 0 or 2; on 2, stderr is exactly one line starting `config error:`; never a `Traceback`. Unknown keys under `tools.*` and `cockpit` are warnings (exit 0) by design.
  - `test_fuzz_merge`: feed `junk_text` and mutated real-shaped seat outputs (built from the templates the tests already use) to `panel.merge.parse` and `parse_detail`. Properties: no exception; every finding has the fields `_entry` sets.
  - `test_fuzz_guard`: feed `junk_text` commands to `lex`. Property: it returns or raises `ValueError`, nothing else. Feed the same commands through the rules entry point the existing guard tests use (`_shell` via the test harness in `tests/test_guard_rules.py`). Property: a command that `lex` rejects gives the decision `gray:unparseable`, never `allow`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_fuzz_store tests.test_fuzz_config tests.test_fuzz_merge tests.test_fuzz_guard -v`, then once more with `BW_FUZZ_ITERATIONS=5000`.
- [ ] **Step 3: Triage.** For each failure: keep the seed and input in a fixed regression test in the matching `tests/test_*.py`, and report it. Do not weaken a property. A real bug in `store`, `config`, or `merge` is fixed in this task if the fix is under about 20 lines; otherwise stop and report.
- [ ] **Step 4: Nested guard text.** `rules._code_sets_bw` returns "not flagged" for nested code (for example a `trap` body) that the lexer cannot read, and its docstring says this is deliberate. Do not change it. Add a randomized check that reports any nested string that `lex` rejects but `bash -n -c` accepts (skip if `bash` is absent). Such a string would be a bypass. Report every one found; do not fix them in this task.
- [ ] **Step 5: Run** the full suite → PASS, and confirm the run time added by the four modules at the default iteration count is under 30 seconds. Commit `test: seeded randomized tests for the store, config, merge, and guard parsers`.

### Task 4: Docs

**Files:**
- Modify: `AGENTS.md` (Testing Guidelines: the randomized tests, the two env variables, the privacy check, and CI, one line each)
- Modify: `CLAUDE.md` (the test command section: the same facts, without repeating AGENTS.md text that CLAUDE.md already imports or points to)
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Edit** the files. Update each doc's dated preamble where it has one.
- [ ] **Step 2: Run** `python3 -m unittest discover -s tests -v` and `python3 tests/privacy_check.py` → PASS. Run `python3 docs/usage-map/generate.py` if the module list changed; commit the result.
- [ ] **Step 3: Commit** `docs: record CI, the privacy check, and the randomized tests`.

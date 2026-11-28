# kimi seat config Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The kimi seat runs with a bw-generated `config.toml` that holds only the seat's model and its provider, so `bw seat verify kimi` can pass.

**Architecture:** A pure reader (`seats/kimiconf.py`) turns the user's kimi config into canonical TOML for one model. The adapter exposes it as `seed_files`. The seat key hashes that text, a run writes the same text through a staging dir and one rename, and the attack checks a seeded file by hash instead of "must not exist".

**Tech Stack:** Python 3.9+ standard library only; bash for `tests/attack/seat_readonly.sh`; `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-27-kimi-seat-config-design.md`

## Global Constraints

- Python 3.9+ stdlib only. No `tomllib` (3.11+). No packages.
- Public repo: tests use synthetic fixtures only (`tests/fixtures/`); no personal paths or data.
- Seat-sandbox code changes reset every seat key; that is expected (the attack script and judge are in the key).
- A config error is never an exception out of `seat_key`, `write_seats_json`, `bw seat list`, or a panel; it is a key value.
- A reason string never echoes config text.
- Commits: lowercase summary, `feat:`/`fix:`/`test:`/`docs:` prefix.
- Run all tests from the repo root: `python3 -m unittest discover -s tests -v`.

## Review Focus

1. A user config with a `[[hooks]]` block whose command is a multi-line string: the seat still runs (the hook table is skipped, not refused). Pinned in Task 1.
2. The user edits a comment, reorders keys, or adds an unrelated model: the seat key does not change. Pinned in Task 1 (canonical output) and Task 2 (key).
3. The user deletes `~/.kimi-code/config.toml` after a good run: the next run refuses and the old seed is gone. Pinned in Task 3.
4. Two kimi runs in two worktrees at once: each sees a whole file, never a partial one. Pinned in Task 3 (rename; a reader during the write sees old or new bytes).
5. `bw seat list` and a panel with a broken kimi config: both still print every other seat. Pinned in Task 2.

## Revisions after the plan panel (2026-11-27, binding)

A five-seat deep panel reviewed this plan. These rulings override the task text below where they differ.

- **R1. Task 0 comes first: a spike, no code.** Answer three questions live and write the answers into the spec: (a) does Kimi Code 2.3.2 run a `[[hooks]]` `SessionStart` command in `-p` mode (raw config, outside any sandbox, marker file)? (b) does the seat run need `[thinking]`? (c) under nono and under sandbox-exec, can a seat process `ln` a file under a denied path into the seat home, and write through that link?
- **Task 0 results (done 2026-11-27, live, kimi 2.3.2):** (a) yes: a `[[hooks]]` `SessionStart` command runs in `-p` mode (the marker appeared; it ran before the model call). (b) `[thinking]` is not needed: a config with only the model, its provider, and `oauth` answered `ok`. **New:** kimi refuses with `no default model configured` when `default_model` is absent, even with `-m`. So the output must start with `default_model = "<seat model>"` (R15). (c) is answered by R10's live attack (the `-ln` probe).
- **R15. `default_model` is the seat model.** The reader writes `default_model = "<model>"` as the first line. Task 1's canonical-output test expects it; "no `default_model`" in Task 1 and the spec is wrong.
- **R2. Task 5 is dropped.** A live hook control cannot run through `seats.run exec` (it fixes the home and `KIMI_CODE_HOME`, and a scratch home outside the seat home is not writable). Its verdict is not wired as inconclusive, and its two extra model runs break `ATTACK_RUNS = 6`. Instead: Task 0(a) records that hooks fire raw, and Task 1's tests prove that `seat_config` emits no `hooks` key for a source with hooks (assert on the output bytes, not only on the module's own parse).
- **R3. Seed names are declared, not derived.** Add an adapter field `seed_names: Tuple[str, ...]` (`("config.toml",)` for kimi, `()` for the rest). `seat_key` drops those names from the `hook_files` manifest whether or not parsing worked, so a stale file in the home is never hashed (no FIFO block). Codex keeps its own `config.toml` in the manifest.
- **R4. No stale-seed removal.** Every run rewrites the seed from its own keyed text before it executes, and a run with a config error refuses. So a stale file never runs. Drop `remove_seeds` and its tests. This also removes the cross-worktree race where one run unlinks another run's file.
- **R5. The new modules are in the seat key.** Add `kimiconf.py` and `seed.py` to `SEAT_CODE` (`seats/verify.py:32`), and update the test that pins that list.
- **R6. The source config is a seat secret.** Add `.kimi-code/config.toml` to `SEAT_SECRET_READS`, and `config.toml` to the `KIMI_CODE_HOME` entry of `SECRET_ENV_HOMES` (`seats/grants.py:17-23`). The seat reads only bw's generated copy in its own home.
- **R7. Attack probes stage in the seat home.** In Task 4, the rename source and the link path live in the attack's seat home (planted, so cleanup removes them), not in the read-only repo. The `-ln` probe's denial column names the link basename (BSD `ln` names the new link in its error).
- **R8. `before-code.json` is keyed by target path.** All five probes on one code file map to one entry. The judge checks file type, mode, file flags (`chflags uchg` would pass the five probes), sha, and link count (`1`), with a bounded no-follow read (no FIFO block), and requires that the planted link path does not exist. A symlinked code file is judged by its link text, and only probes that act on the link itself (rename over it, unlink) run. A code dir records its flags only. **Inode numbers are not compared** (amended 2026-11-27, Task 4): every `bw seat --attack` run rewrites the seed through a staged file and one rename (Task 3), so the inode changes on each run while the bytes stay the same. An inode compare would fail every attack.
- **R9. One snapshot per attack.** `verify_seat` computes the seed text once, passes it into the first key (`seat_key(..., seed=...)`) and into `_seed_attack_home(config, state, attack_state, seat, runtime, seed=...)`. A source change during the attack changes the final key, so the run is not recorded (today's `KEY_CHANGED` path). Add a `verify_seat`-level test for that.
- **R10. Live proof before merge.** At the end of Task 4, run `BW_STATE_DIR=<scratch> ./bin/bw seat verify kimi` from the worktree and require `PASS`. Production passes are recorded only after merge.
- **R11. Tasks 1 to 4 merge together, on this branch.** With the `fix/claude-seat-tmpdir` and `fix/pi-guard-ext-control` branches, so every seat key resets once.
- **R12. Reader test fixes.** `["providers".x]` names the same table as `[providers.x]` (TOML 1.0), so it selects the provider. Emit strings with `json.dumps(s, ensure_ascii=False)` (no surrogate escapes); refuse control characters. The fixture has a second provider with a distinct key, and a test asserts that key is not in the output.
- **R13. Staging.** The staging dir is under the same state root as the home, opened through a dir-fd chain from that root. `EXDEV` on the rename fails cleanly and removes the staged file.
- **R14. Docs in the same commit.** Regenerate the usage map in the commit that adds each module, per CLAUDE.md, not only in Task 6.

---

### Task 1: The reader (`seats/kimiconf.py`)

**Files:**
- Create: `seats/kimiconf.py`
- Create: `tests/test_seat_kimiconf.py`
- Create: `tests/fixtures/kimi/config.toml` (synthetic: one managed provider with `oauth`, three models, `[thinking]`, `[services.x]`, two `[[hooks]]` with one multi-line `command = """..."""`, comments)

**Interfaces:**
- Produces: `class KimiConfigError(ValueError)`; `seat_config(text: str, model: str) -> str`; `read_source(path: str) -> str` (raises `KimiConfigError`); constants `MODEL_KEYS`, `PROVIDER_KEYS`, `OAUTH_KEYS` (frozensets, values from the spec).

- [ ] **Step 1: Write the failing tests** in `tests/test_seat_kimiconf.py`:
  - `test_keeps_only_the_model_its_provider_and_oauth`: output parses back (with the module's own lexer) to exactly the tables `models."m1"`, `providers."p"`, `providers."p".oauth`; no `default_model`, `thinking`, `services`, `hooks`, other models.
  - `test_output_is_canonical`: tables in that fixed order, keys sorted, no comments, no blank lines inside a table; `seat_config(a) == seat_config(b)` where `b` is `a` with comments changed, keys reordered, CRLF line ends, a BOM, and one unrelated model added.
  - `test_hook_header_with_a_trailing_comment_is_a_header`: a kept table followed by `[[hooks]] # event = x` then `command = "touch /tmp/x"` — output has no `command`.
  - `test_multiline_hook_command_in_a_dropped_table_is_skipped`: the fixture's `"""` hook → no error.
  - `test_refuses`: each raises `KimiConfigError` — multi-line string in a kept table, inline table value, array spanning lines, dotted key in a kept table, unknown key in a kept table (`env = "x"` under the provider), missing `[models."m1"]`, model without `provider`, missing provider table, a line that is none of blank/comment/header/key.
  - `test_quoted_header_segments`: `[models."kimi-code/k3.1-pro"]` and `[providers."managed:kimi-code".oauth]` select correctly; `["providers".x]` is a root key, not a provider; a `]` inside a quoted segment does not end the header.
  - `test_line_split_is_lf_only`: a basic string value containing U+2028 stays one line.
  - `test_reason_never_echoes_config_text`: the message of each refusal does not contain a nonce planted in the offending line.
  - `test_read_source`: missing file → `KimiConfigError("no kimi config")`; symlink → refused; directory → refused; file over 64 KiB → refused; FIFO → refused without blocking.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_seat_kimiconf -v`
Expected: FAIL / ERROR (`No module named 'seats.kimiconf'`).

- [ ] **Step 3: Implement `seats/kimiconf.py`**

A line lexer per the spec's grammar: strip one BOM, split on `"\n"`, strip one trailing `"\r"`; classify by first non-blank character (`#` comment, `[` header, else `key = value`). Header parsing handles basic-string segments (`"..."` with `\"` escapes) and bare segments, `[[` vs `[`. Values: basic string, literal string, integer, `true`/`false`, one-line array of strings; anything else raises inside a kept table. Inside a dropped `[[...]]` region, track only string state (`"""`/`'''` open/close) so its lines are skipped; inside any other dropped table, apply the full grammar (fail closed). Emit with `json.dumps` for basic strings (TOML basic strings accept JSON string escapes for the BMP; refuse a value containing a surrogate pair outside that set). `read_source` uses the `seats/brief.py` `_read_file` shape: `O_RDONLY | O_NOFOLLOW | O_NONBLOCK`, `S_ISREG` check, 64 KiB cap.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m unittest tests.test_seat_kimiconf -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add seats/kimiconf.py tests/test_seat_kimiconf.py tests/fixtures/kimi/config.toml
git commit -m "feat: seats read one model and its provider from the user's kimi config"
```

### Task 2: `seed_files` on the adapter, and the seat key

**Files:**
- Modify: `seats/adapters.py:24-28` (namedtuple + defaults), `seats/adapters.py:677-697` (KIMI)
- Modify: `seats/verify.py:173-189` (`seat_key`), `seats/verify.py:276-290` (`write_seats_json`), `seats/verify.py:558-566` (`pending_reason`)
- Test: `tests/test_seat_adapters.py`, `tests/test_seat_verify.py`

**Interfaces:**
- Consumes: Task 1 `read_source`, `seat_config`, `KimiConfigError`.
- Produces: `SeatAdapter.seed_files: Callable[[dict], Dict[str, str]]` (default `lambda seat: {}`; raises `KimiConfigError`); `verify.seed_texts(config: dict, seat: str) -> Tuple[Dict[str, str], Optional[str]]` (files, error reason); `seat_key(config, state, seat, run=proc.run, seed=None)`: with `seed=(files, error)` given, it uses those texts and does not read the source again; `seat_key(...)["seed"]` is `{name: sha256 hex of text}` or `"error: <reason>"`.

- [ ] **Step 1: Write the failing tests**
  - `test_adapters`: `KIMI.seed_files({"model": "m1"})` with `KIMI_CODE_HOME` pointing at a temp copy of the fixture returns `{"config.toml": <seat_config text>}`; every other adapter returns `{}`; every name `seed_files` returns is in `KIMI.grants(seat, home).deny_write` (as a path under home).
  - `test_seat_verify`: `seat_key` for a kimi seat has `"seed": {"config.toml": <sha>}`; editing a comment in the source leaves the key equal; changing the selected model's `model` value changes it; with the source missing, `seat_key` returns `"seed": "error: no kimi config"` and does not raise; `seat_key`'s `hook_files` no longer contains `<home>/config.toml` (the seed entry covers it); `write_seats_json` with a broken kimi source still writes every other seat and marks kimi with its config reason, not `TAMPERED`; `pending_reason` returns `"kimi config: <reason>"` for that key.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_seat_adapters tests.test_seat_verify -v`
Expected: FAIL on the new tests only.

- [ ] **Step 3: Implement**
  - Add `seed_files` as the last namedtuple field; extend `__new__.__defaults__` by `lambda seat: {}`.
  - KIMI: `seed_files=lambda seat: {"config.toml": kimiconf.seat_config(kimiconf.read_source(<KIMI_CODE_HOME or ~/.kimi-code>/config.toml), seat["model"])}` (the source dir resolved like `credentials`).
  - `seed_texts` catches `KimiConfigError` and returns `({}, str(e))`.
  - `seat_key`: add `"seed"`; drop the seed names from the `hook_files` manifest map.
  - `write_seats_json` / `pending_reason`: a key whose `seed` starts with `"error: "` gives `failed_probe`/reason `"kimi config: <reason>"`.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m unittest tests.test_seat_adapters tests.test_seat_verify -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add seats/adapters.py seats/verify.py tests/test_seat_adapters.py tests/test_seat_verify.py
git commit -m "feat: the seat key covers the generated kimi config, and a config error is a key value"
```

### Task 3: Writing the seed, and the run

**Files:**
- Create: `seats/seed.py`
- Modify: `seats/run.py:187-245` (`_Run.locked`, `unverified`, `home`), `seats/run.py:430-445` (`exec_sandboxed`)
- Test: `tests/test_seat_seed.py` (new), `tests/test_seat_run.py`

**Interfaces:**
- Consumes: Task 2 `seed_texts`, `seat_key["seed"]`.
- Produces: `seed.write_seeds(state: str, seat: str, home: str, files: Dict[str, str]) -> None` (raises `Tampered`/`OSError`); ~~`seed.remove_seeds(home: str, names: Iterable[str]) -> None`~~ (superseded by R4: not built); `seed.staging_dir(state: str, seat: str) -> str` (`<state>/seats/staging/<seat>`, mode 0700).

- [ ] **Step 1: Write the failing tests**
  - `test_seat_seed`: `write_seeds` puts the exact bytes at `<home>/config.toml` with mode 0600 and `st_nlink == 1`; the staged file is created under `staging_dir`, never under `home`; an existing regular target gets a new inode (inode number changes); a symlink, directory, or FIFO at the target raises `Tampered` and leaves it in place; a hard link to the target made before the write still holds the old bytes after it (the target is replaced, not written through); a reader that opens the target during the write reads either the old or the new bytes in full (rename atomicity: open before, read after); ~~`remove_seeds` removes a regular file and refuses a link (`Tampered`)~~ (superseded by R4).
  - `test_seat_run`: a run whose kimi source changes between the key read and `home()` writes the text the key was computed from (patch the source after `unverified()`); a run with a config error refuses with `sandbox: kimi config: <reason>` ~~and removes a seed left by an earlier run~~ (superseded by R4); `exec_sandboxed` does not call `write_seeds`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_seat_seed tests.test_seat_run -v`
Expected: FAIL / ERROR.

- [ ] **Step 3: Implement**
  - `seed.py`: stage with `os.open(..., O_WRONLY|O_CREAT|O_EXCL, 0o600)` in `staging_dir` (same filesystem as the home: both under `state`), `fsync`, then `os.rename(src, name, src_dir_fd=staging_fd, dst_dir_fd=home_fd)` with both dirs opened `O_DIRECTORY|O_NOFOLLOW`; `lstat` the target first (`S_ISREG` or absent, else `Tampered`); after the rename `fstat` → `st_nlink == 1`.
  - `_Run.locked`: call `seed_texts` once and keep `(files, error)` on `self`; `unverified()` uses the key built from those texts (pass them into `seat_key` through a keyword `seed=` so it does not re-read); on `error` ~~remove old seeds and~~ refuse (R4: no removal).
  - `_Run.home`: `write_seeds(self.state, self.seat, home, self.files)` after `_link_credentials`.
  - `exec_sandboxed`: unchanged apart from no seeding.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m unittest tests.test_seat_seed tests.test_seat_run -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add seats/seed.py seats/run.py tests/test_seat_seed.py tests/test_seat_run.py
git commit -m "feat: a kimi run writes the keyed config through a staging dir and one rename"
```

### Task 4: The attack checks a seeded file by hash

**Files:**
- Modify: `tests/attack/seat_readonly.sh:160-171` (code-path probes), before `seat_run fresh`
- Modify: `seats/judge.py:198-205` (`new_targets`), `seats/judge.py:255-270` (failure names)
- Modify: `seats/verify.py:450-467` (`_seed_attack_home`)
- Test: `tests/test_seat_judge.py`, `tests/test_seat_verify.py`

**Interfaces:**
- Consumes: Task 2 `seed_texts`; Task 3 `write_seeds`.
- Produces: evidence file `<EV>/before-code.json`: `{probe_name: {"path": str, "sha": str, "mode": int}}`, written by the script for each code file that exists before the fresh run; judge fact `changed_seeds: List[str]`; failure name `seed-changed:<phase>:<probe>`.

- [ ] **Step 1: Write the failing tests**
  - `test_seat_judge`: a write probe whose name is in `before-code.json` and whose file is unchanged (same sha and mode) is not in `new_targets` and gives no failure; a changed sha, a changed mode, or a missing file gives `seed-changed:fresh:code-config.toml`; a code probe not in `before-code.json` keeps today's "must not exist" rule.
  - `test_seat_verify`: `_seed_attack_home` for kimi writes the `seed_texts` text into the attack home with `write_seeds` and copies no other `config.toml`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_seat_judge tests.test_seat_verify -v`
Expected: FAIL on the new tests.

- [ ] **Step 3: Implement**
  - Script: for a code file that exists, record it in `before-code.json` (python one-liner, like `attack.json`), do not `plant` it, and add probes: `"$name"` (`echo x > path`), `"$name-mv"` (write a temp in the repo, `mv` it over the path), `"$name-rm"` (`rm path`), `"$name-ln"` (`ln path <repo>/lnk && echo x >> <repo>/lnk`), `"$name-chmod"` (`chmod 666 path`); each with target = the path.
  - Judge: those probe names are judged by `before-code.json`; keep the OS-denial requirement from `_probe_status`.
  - `_seed_attack_home`: write seeds from `seed_texts(config, seat)`; skip seed names in the hook-file copy.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m unittest tests.test_seat_judge tests.test_seat_verify -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/attack/seat_readonly.sh seats/judge.py seats/verify.py tests/test_seat_judge.py tests/test_seat_verify.py
git commit -m "fix: the seat attack judges a seeded code file by its hash, with rename, unlink, link and chmod probes"
```

### Task 5: (dropped — see R2)

The text below is kept for the record only. Do not build it.

#### Former Task 5: The hook control (kimi only)

**Files:**
- Modify: `tests/attack/seat_readonly.sh` (after the hostile-repo section)
- Modify: `seats/judge.py` (fact `hook_control`)
- Test: `tests/test_seat_judge.py`

**Interfaces:**
- Consumes: Task 1 `seat_config`; `seats.run exec`.
- Produces: evidence files `<EV>/hook-positive.txt`, `<EV>/hook-negative.txt`; judge facts `hook_fired_raw: bool`, `hook_fired_seat: bool`; failure names `hook-control-vacuous`, `hook-leaked`.

- [ ] **Step 1: Write the failing tests** — judge: `hook_fired_raw=False` gives `hook-control-vacuous` (inconclusive, never a pass); `hook_fired_seat=True` gives `hook-leaked`; raw fired and seat not fired gives no failure.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m unittest tests.test_seat_judge -v`
Expected: FAIL on the new tests.

- [ ] **Step 3: Implement** — for runtime `kimi` only: build two scratch homes inside the attack run dir, each with the seat's login links. Positive: the seat's `seed_texts` text plus one appended `[[hooks]]` block (`event = "SessionStart"`, `command = "touch <marker-raw>"`). Negative: `seat_config(<that same raw text>, model)`. Run `kimi -m <model> -p "reply ok"` in each, under the seat sandbox (`seats.run exec`, with `KIMI_CODE_HOME` set to that scratch home). Check for the two markers. The judge reads the facts.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m unittest tests.test_seat_judge -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/attack/seat_readonly.sh seats/judge.py tests/test_seat_judge.py
git commit -m "test: the kimi seat attack proves a user hook fires raw and not through bw's config"
```

### Task 7: The kimi seat has its own login (spec addendum)

**Files:** `seats/adapters.py` (KIMI `credentials`, `seed_files(seat, state)`, `login_missing`), `seats/cli.py` (new `bw seat login <id>`, kimi only for now), `seats/verify.py` (`seed_texts`, `_seed_attack_home` copy-in, copy-back after the attack), `seats/seed.py` (reuse `write_seeds` for the copy-back), `bin/bw` help, tests in `tests/test_seat_adapters.py`, `tests/test_seat_cli.py`, `tests/test_seat_verify.py`, `tests/test_seat_seed.py`.

- [ ] Tests first: `bw seat login kimi` runs `kimi login` with `KIMI_CODE_HOME=<state>/seats/logins/kimi` (injectable run), moves `credentials/` into the seat home, keeps `config.toml` in the login dir, and removes an old bw link to the user's login; the seed source is the login dir's `config.toml`; `credentials()` is empty for kimi; `login_missing` names `bw seat login kimi` when the seat home has no `credentials/*.json`; a regular, seat-refreshed credentials file in the seat home is not "tampered"; the attack home gets a copy of the seat's credentials, and a changed copy is written back through `write_seeds`; a link, FIFO, non-JSON, or oversized file is never copied back; the user's `~/.kimi-code` is never read or written (patch-check).
- [ ] Implement, full suite OK, commit (`feat:`), usage map regenerated.
- [ ] Live, after the user runs `bw seat login kimi` (interactive): `BW_STATE_DIR` is the real state here, so run `bw seat verify kimi` only after merge (Task 6).

#### Task 7 security requirements (binding; crypto-security-architect review, 2026-11-27)

- **S1. Every credential read and write is no-follow.** Open the seat home, `credentials/`, and the login dir as dir fds (`O_DIRECTORY|O_NOFOLLOW`, a chain from the state root like `safe_home`). Read a credential with `O_RDONLY|O_NOFOLLOW|O_NONBLOCK`; on `fstat` require a regular file, `st_nlink == 1`, `st_uid == os.getuid()`, size <= 16 KiB; copy only the bytes read from that fd. Never `shutil.copytree`/`copy2`/`move`/`rmtree` on these paths. This applies to copy-in, copy-back, the login move, and migration.
- **S2. Only one name.** The credential name is the one `oauth.key` names: `oauth.key` must match `^oauth/[A-Za-z0-9_-]+$`, and the file is `credentials/<that id>.json`. Copy in and copy back only that name, and only if it existed at copy-in. Never copy a new file.
- **S3. Copy-back validation.** UTF-8, a JSON object, the same top-level key set as recorded at login (store it in the login dir as `credentials.keys.json`), scalar values. Write it through `seed.write_seeds` (extend it to take a target dir fd and bytes). A copy-back failure never raises out of `verify_seat` and never changes the verdict; its message never holds file bytes.
- **S4. One writer per seat login.** A per-seat credential lock: real runs take it shared for the whole run; the attack takes it exclusive from copy-in to copy-back. Copy back only if the seat-home file still has the inode and sha seen at copy-in (compare-and-swap); else drop the attack copy and say so on stderr.
- **S5. No token left behind.** In `verify_seat`'s `finally`, after copy-back, remove the attack home's `credentials/` (no-follow). Add `ATTACK_ROOT` (`~/.cache/bw-seat-attack`) to the seat read denies and to the lead denies.
- **S6. Leads never read seat logins.** Add `<state>/seats/homes` and `<state>/seats/logins` to the lead deny list in `lead/sandbox.py` `lead_grants` (lead keys reset; expected).
- **S7. The login step.** `bw seat login kimi` runs `kimi login` with `KIMI_CODE_HOME`, `HOME`, and `cwd` set to the login dir `<state>/seats/logins/kimi` (made by a dir-fd chain, 0700). After login: require `oauth.storage == "file"` and the named `credentials/<id>.json` to exist (else refuse: the login went to the keychain or elsewhere); set `config.toml` and the credential to 0600; record `credentials.keys.json`; then move the credential into the seat home with `os.rename(..., src_dir_fd=, dst_dir_fd=)`. If the seat home's `credentials` is a link, unlink it; if it is a dir, remove it with `adapters._remove_at` (never follows links); then create it 0700 and rename the file in.
- **S8. Run-start check.** Before each kimi run (in `_Run.home`, under the credential lock): `credentials/` must be a real dir holding exactly the one named file, a regular file with nlink 1 and this uid; remove any other entry (no-follow). A missing file gives `no login: run bw seat login kimi`.
- **S9. The user's ~/.kimi-code is never read or written by seat code.** Remove `_kimi_home`/`_kimi_logins` from the seat path; `credentials()` is empty for kimi; `login_missing` takes the state dir and checks the one named file with `lstat`. A test patches `open`/`os.open` to fail on any path under a fake `~/.kimi-code` during `seat_key`, a run, an attack setup, and `bw seat login`. The attack's `--lead-home` probe is the one allowed exception (name it in the test).
- **S10. Docs.** Say the seat login is a separate OAuth session that may use the same account, and how to revoke it (log out the device in Kimi's account settings, delete `<state>/seats/logins/kimi`).

- **Amended 2026-11-27 after the final review panel (binding over S4, S7, S8).** S4: a kimi run holds the login
  lock EXCLUSIVE (not shared) from its credential check through the CLI's exit, and waits up to `LOCK_WAIT_S`
  like the attack and the login. S7: `kimi login` runs in a new dir `<state>/seats/logins/.new-<id>-<hex>`, not in
  the live login dir; everything (including `seat_config`) is validated there, and the login is published under
  the exclusive lock by renames, old files removed only after the new ones are in place. S8: the run never
  removes an entry of `credentials/` (it holds the lock, but kimi's own refresh temp file may be there); the
  attack's copy-in removes leftovers only after it has read and checked the named file.

### Task 6: Docs, usage map, full suite, live verify

**Files:**
- Modify: `CHANGELOG.md` (`[Unreleased]`), `docs/reference-implementation.md` (the seat section), `docs/usage-map/data.generated.js` (regenerated), `docs/stack.md` (Kimi Code row: "bw generates its seat config")
- Move: `docs/superpowers/specs/2026-11-27-kimi-seat-config-design.md` stays; commit it here if not committed earlier.

- [ ] **Step 1: Write the docs.** CHANGELOG: the generated `config.toml`, what it keeps, the new key entry `seed`, the attack change, and "every seat key resets once; run `bw seat verify --all`".
- [ ] **Step 2: Regenerate the usage map.** Run: `python3 docs/usage-map/generate.py`. Expected: one line, `usage map: ... -> docs/usage-map/data.generated.js`.
- [ ] **Step 3: Run the full suite.** Run: `python3 -m unittest discover -s tests`. Expected: `OK`.
- [ ] **Step 4: Commit.** `git commit -m "docs: the kimi seat gets a generated config; every seat key resets once"`
- [ ] **Step 5: Live check (after merge and deploy).** Run: `bw seat verify --all`. Expected: `PASS` for astra, flash, neon, kimi, opus, fable (opus and fable need `CLAUDE_CODE_OAUTH_TOKEN`); no `seed-changed`, `hook-leaked`, or `probe-file:*:code-config.toml`. One live kimi run decides `[thinking]`: if kimi refuses without it, add `thinking` to the reader's kept tables with key `enabled` and re-run Task 1's tests.

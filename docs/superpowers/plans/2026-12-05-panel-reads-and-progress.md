# Panel reads and panel progress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Seats in a panel can read other repos the user allowed (`note:71c330b8`), and the user sees open panels in `bw status` and the cockpit (`note:46ab585a`).

**Architecture:** Part B of the design (§3, §4). Progress is a read-only scan of `state/panels/<key>/<pid>/panel.json` (new `panel/progress.py`), shown by `lead/status.py` and `cockpit/views.py`. Reads are a user-owned list (`panel/reads.py`, `state/panel-reads.json`), a panel field `reads` (real paths), a seat flag `bw seat --read DIR` that becomes a read grant in `seats/grants.py`, and a brief section.

**Tech Stack:** Python 3.9+ standard library; unittest; sandbox-exec and nono.

**Spec:** `docs/superpowers/specs/2026-12-05-inbox-close-and-panel-dirs-design.md` (§3, §4).

## Global Constraints

- Python 3.9+, standard library only.
- Lead-written text (target, checkpoint, read paths) goes through `safe()` before any terminal or page.
- At most 4 reads per panel (`READS_LIMIT = 4`).
- The list file is `state_dir/panel-reads.json`, mode 0600, written atomically (`paths.write_json_atomic`).
- A read dir is never a write grant.
- `seats/grants.py` changes, so the seat key changes: the CHANGELOG says "run `bw seat verify --changed`".
- A contained lead never writes the list: `lead/sandbox.py` adds write denies for `state/panel-reads.json` and `state/panel-reads.lock` (literal, like `GUARD_STATE`), for a custom `state_dir` inside a write grant. This resets the lead key: re-run `bw sandbox verify` for each contained lead after deploy. A lead shell cannot run `bw panel` (it cannot write `state/panels`, which is denied).
- Git in a read dir runs with `handoff.SAFE` flags and `handoff._env()`, the same as for the target, and only after the checks pass.
- Same-commit rules: CHANGELOG `[Unreleased]`, `docs/leads.md` date line, usage map regenerated, privacy check.

## Review Focus

1. A read path that is a symlink, or that is replaced by a symlink after the check: the seat launch refuses (Task 4 test).
2. A read path inside a secret dir, bw's state, the seat scratch root, or the lead session stores: refused before any git call (Task 3 test with a run that records calls).
3. A read path inside the lead's own worktree or equal to it: refused as "already granted" (Task 3).
4. A panel whose `panel.json` cannot be parsed: `bw status` shows `unreadable`, never a traceback (Task 1).
5. A lead-written checkpoint or target with escape codes: escaped in `bw status` and as text nodes in the cockpit (Tasks 1, 2).

---

### Task 1: `panel/progress.py` and the `bw status` section

**Files:** Create `panel/progress.py`; modify `lead/status.py`; test `tests/test_panel_progress.py`.

**Interfaces:**
- Produces: `progress.rows(state, now) -> list[dict]`. Each row: `{"key", "worktree", "id", "checkpoint", "state", "elapsed_s", "seats": [[name, status], ...]}`; an unreadable panel is `{"key", "id", "state": "unreadable"}`; a key whose dir cannot be listed is `{"key", "id": None, "state": "unreadable"}`.
- Seat status: `answering` when an ask in `ASK_OPEN` names the seat; else the seat's own status mapped: `queued`/missing → `pending`, `running` → `running`, `absent` → `absent (<reason>)`, any finished status → `done`.
- `progress.lines(rows) -> list[str]`: one line per row, `  <id> <checkpoint> <state> <elapsed> · <seat>: <status>, ...`, all panel text through `safe()`, worktree with the home shown as `~`.

- Bound the scan: at most `MAX_KEYS = 200` worktree keys and only ids whose dir has no logged mark; a failed panel is read once per call and dropped (a `failed` state is not shown). `pstate.panel_ids` already skips logged ones.
- [ ] Tests: queued, running, ready, answering, unreadable (bad JSON), a logged and a failed panel not shown, a task worktree's key with no registry entry shown, an escape code in checkpoint escaped, a key dir that is a symlink skipped as unreadable.
- [ ] Implement: list `state/panels` (no link followed: `pstate._no_links`), keys matching `pstate.KEY`, then `pstate.panel_ids`, then `pstate.load` per id; keep states in `pstate.OPEN`.
- [ ] `status.facts` gets `"panels": progress.rows(state, now)`; `render` adds `panels:` and the lines only when rows exist.
- [ ] Commit `feat: bw status shows open panels and each seat's state`.

### Task 2: cockpit Now view

**Files:** modify `cockpit/views.py`, `cockpit/page.html`; test `tests/test_cockpit*.py`.

- [ ] Test: `build(...)["now"]()["panels"]` equals `progress.rows`; the page script renders panel rows with `textContent` only (a test greps the panel render function for `innerHTML` and fails on it).
- [ ] Implement and commit `feat: the cockpit Now view lists open panels`.

### Task 3: the reads list and the checks

**Files:** create `panel/reads.py`; modify `panel/cli.py`, `bin/bw` usage, `lead/sandbox.py` (the two denies); test `tests/test_panel_reads.py`, `tests/test_sandbox*.py` (the denies are in the profile).

**Interfaces:**
- `reads.load(state) -> list[str]` (real paths; a missing file is `[]`; an unreadable or malformed file raises `ValueError`).
- `reads.add(state, path) -> str`, `reads.remove(state, path) -> bool` (under a lock file `panel-reads.lock`).
- `reads.check(state, config, project, paths, from_lead, run) -> list[str]`: the real paths, or `ValueError` with one plain reason. Order: count ≤ 4 and each an absolute string; `realpath`; (from_lead) on the list, else `ask the user to run: bw panel reads add <dir>`; the target overlap check (`seats.grants.check_read_dir`, Task 5); not inside the lead's worktree or its common dir; only then `resolve_project` and its worktree equals the path, and the read dir's common dir passes the same overlap check (it is granted too, as for the target).
- CLI: `bw panel reads` (list), `bw panel reads add <dir>`, `bw panel reads rm <dir>`; `add` runs the same check with `from_lead=False` and refuses a dir that fails it.

- [ ] Tests: on the list granted; refused (not on list, secret overlap, state dir, inside the worktree, not a top level, 5 paths, relative path); git never runs for a path that fails a step before the last (a fake `run` records calls); add/rm/list round trip; file mode 0600.
- [ ] Commit `feat: bw panel reads keeps the repos seats may read`.

### Task 4: the panel field, `--read`, and the re-check at each launch

**Files:** modify `panel/channel.py` (`reads` in `PANEL_FIELDS`, list of ≤4 strings), `panel/service.py` (`open_panel` runs `reads.check` and stores `reads` and `reads_from_lead`), `panel/state.py` (`INPUT_KEYS` gets `reads`, `reads_from_lead`), `panel/cli.py` (`--read DIR`, repeatable, `from_lead=False`), `panel/run.py` (`seat_argv(..., reads=())` adds `--read <dir>` per dir; `_round` and the ask launch re-check with `reads.recheck(state, panel)` and fail the seat as `absent (read dir changed)` when it fails), `panel/record.py` (`reads` with `~`).
- `reads.recheck(state, panel) -> Optional[str]`: None, or the reason. Each stored path: `realpath(p) == p`, still on the list when `reads_from_lead`, still passes the overlap check.

- `reads` is a list of `{"worktree", "common_dir"}` real paths in `panel.json`; `seat_argv` passes `--read <worktree>` for round 1 and for every ask (resumed) launch.
- [ ] Tests: a lead request with a listed dir stores it; an ask launch's argv carries `--read`; an unlisted dir refuses the request with the add hint; `bw panel --read` needs no list entry; a stored dir replaced by a symlink after the check: round 1 and an ask both refuse the seat; the record shows `~/...`.
- [ ] Commit `feat: panels read other repos the user allowed`.

### Task 5: seats: `--read` and the grant

**Files:** modify `seats/cli.py` (`--read DIR`, append), `seats/run.py` (pass `reads` to `seat_grants`), `seats/grants.py` (`seat_grants(..., reads=())`; new `check_read_dir(path, state, scratch_root, user_home)` raising `ValueError`; each read dir is added to `reads` only), `tests/attack/seat_readonly.sh` (a read dir: a write into it fails, a read of a marker file works, fresh and resumed).

- [ ] Tests: `seat_grants` with a read dir lists it in reads and in no write rule, on both backends' profiles; a read dir that overlaps a secret, the state, the scratch root, or the seat home raises.
- [ ] Real attack: `bw seat verify --changed` on sandbox-exec and nono seats; every seat passes.
- [ ] Commit `feat: bw seat --read grants a repo read-only`.

### Task 6: the brief

**Files:** modify `seats/brief.py` (`build(state, target, paths=(), reads=())`: the key includes, per read dir, its real path, HEAD, and the sha of its diffstat text; a section `## Other repos` names each dir (home as `~`), its branch, and `git diff --stat` against its own base, capped at 40 lines), `panel/run.py` passes `panel.get("reads")`.

- [ ] Tests: two read sets give two cache keys; the section lists each dir and its branch.
- [ ] Commit `feat: the panel brief names the other repos`.

### Task 7: docs and finish

- [ ] `AGENTS.md` module map (`panel/progress.py`, `panel/reads.py`); `setup/paths.txt` if it lists state files; CHANGELOG notes the request field `reads` and the record field `reads`.
- [ ] `docs/leads.md` (panel section: reads, `bw panel reads`, `bw status` panels), `lead/protocol/` panel text (the `reads` field; ask the user to add a dir), README everyday row, CHANGELOG (with the seat-key note), usage map, privacy check, full suite, Python 3.9 run of the changed modules.
- [ ] Code review panel and `code-reviewer`; fix; PR; merge on green CI; deploy; `bw seat verify --changed` and `bw sandbox verify <lead>` for each contained lead on the deployed install.

## Revisions after the plan panel (binding; they override the tasks above)

Panel: astra, opus, flash, kimi (or its stand-in). Ruled against the code.

**Order.** Task 5 (seats: `--read` and the grant, with `check_read_dir`) comes before Tasks 3 and 4. Each commit carries its own CHANGELOG and usage-map changes.

**R1. Lead writes to panel state.** `lead/sandbox.py` adds `("deny", "subpath", state/panels)` and literal denies for `state/panel-reads.json` and `state/panel-reads.lock`, after every allow (a custom `state_dir` can sit inside a lead's write grant). With `state/panels` write-denied, `panel.json` is bw's own, so the worker trusts its `reads` and `reads_from_lead`. Profile tests cover a custom state dir inside the common dir. After deploy: `bw sandbox verify` for each contained lead and `bw guard verify` for each guarded runtime (the lead key and the guard key change).

**R2. One checked shape.** A request gives `reads` as a list of at most 4 absolute path strings. bw stores `reads` as a list of `{"worktree": <real path>, "common_dir": <real path>}`. `reads.check` returns that list; `recheck`, `seat_argv`, `record`, and the brief read it.

**R3. Safe git discovery.** `reads.resolve(path, run) -> {"worktree", "common_dir"}` runs `git rev-parse --show-toplevel --git-common-dir --absolute-git-dir` with `handoff.SAFE` flags, `handoff._env()`, and `GIT_TIMEOUT`, never `resolve_project`. Before it runs: `realpath(path) == path`, the overlap check on the path. After: the top level equals the path, the overlap check on the common dir, and the git dir is the worktree's `.git` dir or a dir inside `<common>/worktrees/` (any other layout is refused: "unsupported git layout").

**R4. Bound at the seat launch.** `seat_argv` passes `--read <worktree>=<common_dir>` per read, for round 1, stand-ins, and every ask (resumed) launch. `bw seat` (seats/run.py) runs `reads.resolve` again on each worktree, refuses when the result differs from the given pair or a path is no longer its own real path, and only then passes both paths to `seat_grants(reads=...)`. `seat_grants` runs `refuse_overlap(p, [state, home, own_scratch] + writes)` and the secret check on both paths, and adds them to reads only.

**R5. Re-check before any git read.** `round1` runs `reads.recheck` before `seat_brief.build`, and each launch runs it again. `recheck` and `reads.remove` take the list lock, so a removal and an authorization do not interleave. A failed recheck fails the round (round 1) or the ask, with the reason.

**R6. Trusted origin.** `service.open_panel(..., from_lead)` is an explicit keyword with no default: the request path passes True, the CLI passes False. Tests pass both.

**R7. The list file.** Written by its own writer: `mkstemp` in the state dir, `fchmod 0600` before any byte, `fsync`, `os.replace`. A test checks the mode under umask 022. `setup/paths.txt` lists `panel-reads.json` (user-curated, backed up).

**R8. Hint quoting.** The refusal says `ask the user to add this dir: bw panel reads add <shlex.quote(path)>`, with the path through `safe()` after quoting.

**R9. The brief.** `build(..., reads=...)`: the key adds, per read dir, the real path, branch, HEAD, and the sha of the diffstat text. The diffstat is `git diff --stat <base>...HEAD` (committed range; no work-tree diff, so no clean filter runs), with `<base>` from `origin/HEAD` when it is set, else no diffstat. The section says "Seats open files there only to check a claim."

**R10. Record.** `record.build` gets `reads=` (paths with the home as `~`, through `safe()`), from `service.log_panel` and `amend`. An end-to-end test logs a panel with reads and reads the record back.

**R11. Attacks.** `tests/attack/seat_readonly.sh` gets a read dir that is a linked worktree: on fresh and resumed sessions, a write into the worktree and into its common dir fails, `cat` of a marker works, and `git -C <dir> log -1` works on nono. The plain runner in `seats/run.py` gets the same grants as the model run. On each backend, the attack also reads a sibling of the read dir and records the result: refused on nono; on sandbox-exec it is readable, and the docs say so.

**R12. The sandbox-exec limit.** On sandbox-exec, a seat already reads every path that no rule denies (`(allow default)`), so the user list limits what a seat *is told about*, not what it can open. `docs/leads.md` and the CHANGELOG say this plainly. The list is enforced on nono only.

**R13. A contained lead runs no `bw seat` and no `bw panel`.** Both write under `state/seats` or `state/panels`, which R1 and the existing rules deny. `docs/leads.md` states this; a profile test asserts both denies.

**R14. Progress (done in 2ab9652).** Per-key cap of 20 ids and 400 reads per call with a "not all shown" line; non-finite `created`; `RecursionError` on a deep panel.json; a queued panel shows its roster as pending.

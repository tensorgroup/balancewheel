# Task worktrees Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `bw start` in a worktree whose lead runs offers (one key) a new task worktree or a resume, starts the lead there, and bw removes task worktrees once their work is merged and nothing local would be lost.

**Architecture:** One new module, `lead/taskworktree.py`, holds the pure rules (ID, ignored-file match, the removal decision) and the git steps (make, facts, remove, sweep, choices, exit hook). `lead/start.py` tests the lock early, prompts, and swaps the project before every per-worktree step. `lead/runner.py` calls the exit hook. `lead/sandbox.py` denies lead writes to the marker and the record.

**Tech Stack:** Python 3.9+ standard library; git; optional `gh`. Tests: `python3 -m unittest discover -s tests -v`.

**Spec:** `docs/superpowers/specs/2026-11-29-task-worktrees-design.md`

## Global Constraints

- Python 3.9+ standard library only; every subprocess goes through `run=` (`lead/proc.py`, `run(argv, timeout, cwd=None) -> Result(rc, out, err, timed_out)`).
- Every git call in `lead/taskworktree.py` is `["git", "-C", <dir>, *SAFE, ...]` with `SAFE` from `lead/handoff.py`, run with `env=handoff._env()`; calls that read a worktree's files (`status`, `worktree add`, `worktree remove`) also add `handoff._filter_off(<dir>, env)` to the env, and when that returns None the step fails (make: error; removal: keep `"could not check: filters"`).
- Every git probe whose answer can allow a removal must succeed (`rc == 0`, not `timed_out`); any other result keeps the entry with `"could not check: <step>"`. Git runs from the main worktree (`-C main_worktree`, or `-C <folder>` only for that folder's own status), never from the folder bw is about to remove.
- Consumers read the config key with a default: `(config.get("task_worktrees") or {}).get("disposable", TASK_WORKTREE_DISPOSABLE)` (frozen snapshots may lack it).
- Import cycles: `lead/taskworktree.py` does `from . import runner` lazily inside functions (runner imports taskworktree).
- ID format `YYMMDD-HHMM-<4 lowercase hex>`; branch `bw/<ID>`; folder `<dirname(main_worktree)>/<basename(main_worktree)>.bw/<ID>`.
- Record: `<state>/worktrees/<repo_key>.json`, `repo_key = sha1(realpath(common_dir)).hexdigest()[:12]`; every change inside `locked_dir(<state>/worktrees.lock.d)`. Not in `setup/paths.txt`.
- Marker file `bw-task` in the worktree's own admin dir, JSON `{"id": ..., "base": ...}`.
- Default disposable list: `node_modules/`, `.venv/`, `venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `dist/`, `build/`, `target/`, `.next/`, `.DS_Store`. Config key `task_worktrees.disposable` (schema 3) replaces it.
- Empty task worktree age limit: 24 hours (`EMPTY_MAX_S = 86400`). Resume list: at most 5, newest first. `gh` timeout 20 s; git timeout 30 s.
- Output (spec §4 amended, see Task 7): a kept entry prints nothing, except an *actionable* keep reason (ignored non-disposable file, HEAD not on its branch, no default branch, submodule, could not check) at most once per 24 h per entry (`shown` timestamp in the entry). No `--verbose` flag.
- Spec deviations, deliberate: the prompt runs after the self-update step (a prompt before it would repeat in the restarted process); the `start` header keeps the original path and the `task worktree:` line names the new one; "no default branch" keeps even an empty worktree (more careful than spec rule 7).
- No task worktree is offered when stdin or stdout is not a terminal, when `bw start` is not in the foreground, or when `BW_SESSION` is set.
- Fixtures synthetic only (privacy firewall). Commit prefixes `feat:`/`fix:`/`test:`/`docs:`, lowercase summary.

## Review Focus

1. A user runs `bw start` inside a merged, idle task worktree: bw must open it (not sweep it), and print nothing alarming. → Task 5 test `test_sweep_skips_target_and_cwd`.
2. A repo cloned without `origin/HEAD`, or with no remote at all: make fails and removal keeps, and both show the fix command `git remote set-head origin -a`. → Task 3 `test_make_without_default_branch_fails_with_fix`, Task 4 `test_keep_no_default_branch`.
3. `gh` present but logged out or offline: removal must fall back to ancestry and never hang `bw start` past the timeout. → Task 4 `test_gh_error_falls_back_to_ancestry`.
4. Two `bw start` runs in the same minute in one repo: two distinct IDs, both recorded. → Task 2 `test_record_concurrent_adds_keep_both`, Task 3 `test_two_makes_same_minute`.
5. The user answers the prompt with end of input (Ctrl-D) or junk: treated as `c`, no lead. → Task 5 `test_prompt_eof_and_junk_mean_checks_only`.

---

### Task 1: The `task_worktrees` config key

**Files:**
- Modify: `metrics/config.py` (add `"task_worktrees"` to `V3_TOP_KEYS`; validate; put `task_worktrees: {"disposable": [...]}` in the loaded config with the default list)
- Modify: `balancewheel.example.json` (add `"task_worktrees": {"disposable": [ ...default list... ]}`)
- Test: `tests/test_config_v3.py`

**Interfaces:**
- Produces: `metrics/config.py` constant `TASK_WORKTREE_DISPOSABLE` (tuple of the default patterns); loaded config always has `config["task_worktrees"]["disposable"]` (list of str).

- [ ] **Step 1: Write the failing tests** in `tests/test_config_v3.py`:
  - `test_task_worktrees_default`: a v3 config without the key loads with `config["task_worktrees"]["disposable"] == list(TASK_WORKTREE_DISPOSABLE)`.
  - `test_task_worktrees_override`: `{"task_worktrees": {"disposable": ["out/"]}}` loads as `["out/"]`.
  - `test_task_worktrees_rejects`: unknown sub-key, a non-list, an empty string item, and a v2 config with the key each raise `ConfigError` (v2 message contains `needs schema_version 3`).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_config_v3 -v` → the three new tests FAIL.
- [ ] **Step 3: Implement** the validation in the style of `_validate_improve`, using `_string_list` for the list.
- [ ] **Step 4: Run** the same command → PASS; then `python3 -m unittest tests.test_config tests.test_config_v2 tests.test_fuzz_config -v` → PASS. Check that the example still loads: `python3 -c "import sys; sys.path.insert(0,'metrics'); import config; config.load_config('balancewheel.example.json')"`.
- [ ] **Step 5: Commit** `feat: task_worktrees.disposable config key`.

### Task 2: Pure rules and the record

**Files:**
- Create: `lead/taskworktree.py` (pure half)
- Test: `tests/test_taskworktree.py`, `tests/test_fuzz_taskworktree.py`

**Interfaces:**
- Produces:
  - `new_id(now: float, taken: Callable[[str], bool], rand: Callable[[], str] = <4 hex from secrets>) -> str` — `YYMMDD-HHMM-<hex>` in local time; draws again while `taken(id)`; raises `RuntimeError` after 20 draws.
  - `repo_key(common_dir: str) -> str`.
  - `task_folder(main_worktree: str, tid: str) -> str`.
  - `disposable(path: str, patterns: list) -> bool` — `path` as `git status --porcelain --ignored` prints it (a directory ends with `/`). A pattern ending in `/` (a directory pattern, e.g. `node_modules/`) matches only a directory path whose last component equals the name, at any depth (`node_modules/`, `web/node_modules/`), never a file of that name (`build` the file is not disposable). Other patterns use `fnmatch` on the last component of a file path.
  - `Facts` namedtuple: `exists, listed, marker_ok, lead_free, panels_open, branch, head_ref, branch_tip, base, dirty, op_in_progress, ignored (tuple of paths), probe_failed (Optional[str]: the step name), default_ref, gh (one of "merged", "no", "unknown"), ancestor (bool), created, now`. `branch` is the entry's branch (`bw/<ID>`).
  - `decide(f: Facts, patterns: list) -> (str, str)` — returns `("drop", reason)`, `("keep", reason)`, or `("remove", reason)`. Order and reasons exactly as spec §4 rules 1–7: not exists or not listed or marker mismatch → `drop`; lead not free → keep `"a lead runs"`; panels open → keep `"a panel is open"`; `head_ref != "refs/heads/" + branch` → keep `"HEAD is not on <branch>"`; dirty → keep `"uncommitted changes"`; op in progress → keep `"a git operation is in progress"`; `probe_failed` → keep `f"could not check: {probe_failed}"`; first non-disposable ignored path p → keep `f"ignored file {p}"`; `default_ref is None` → keep `"no default branch; run git remote set-head origin -a"`; `branch_tip == base` → remove `"empty for 24 hours"` when `now - created >= EMPTY_MAX_S` else keep `"no commits yet"`; `gh == "merged" or ancestor` → remove `f"{branch} merged"`; else keep `"not merged"`.
  - `Record(state, common_dir)` context manager: on enter takes `locked_dir(os.path.join(state, "worktrees.lock.d"))` and loads `entries` (list of dicts with keys `id, path, admin, branch, base, created, phase, tip, shown`; `phase` in `active|removing|branch-pending`; `tip` is the sha proved merged, set before removal; `shown` the last time a keep reason printed); `save()` writes atomically; a malformed file is kept aside as `<name>.bad` and read as empty (never silently overwritten).
  - `ENTRY_KEYS`, `EMPTY_MAX_S = 86400`, `RESUME_MAX = 5`.

- [ ] **Step 1: Write failing tests** in `tests/test_taskworktree.py`:
  - `test_new_id_format`: `re.fullmatch(r"\d{6}-\d{4}-[0-9a-f]{4}", new_id(...))`; with `taken` true for the first two draws, the third draw is returned.
  - `test_disposable`: `node_modules/` True, `web/node_modules/` True, `x.pyc` True, `build/` True, `build` (a file) False, `.env` False, `data.sqlite` False, `notes/` False.
  - `test_decide_order`: one test per row above, each built from a passing base `Facts` with one field changed; assert the exact tuple.
  - `test_record_roundtrip_and_malformed`.
  - `test_record_concurrent_adds_keep_both`: two child processes (`multiprocessing`, spawn) each add one entry under `Record` → both entries present.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_taskworktree -v` → FAIL (module missing).
- [ ] **Step 3: Implement** the pure half of `lead/taskworktree.py`.
- [ ] **Step 4: Fuzz test** `tests/test_fuzz_taskworktree.py` using `tests/fuzzing.py`'s seed and iteration helpers (follow `tests/test_fuzz_merge.py`): random `Facts` → `decide` returns `remove` only if `exists and listed and marker_ok and lead_free and not panels_open and head_ref == "refs/heads/" + branch and not dirty and not op_in_progress and probe_failed is None and every ignored path disposable and default_ref is not None and ((gh == "merged" or ancestor) and branch_tip != base or branch_tip == base and now - created >= EMPTY_MAX_S)`; and returns `drop` only if `not (exists and listed and marker_ok)`.
- [ ] **Step 5: Run** both test files → PASS. **Commit** `feat: task worktree rules and record`.

### Task 3: Making a task worktree, and the resume list

**Files:**
- Modify: `lead/taskworktree.py`
- Test: `tests/test_taskworktree_git.py` (real temp repos: a bare `origin` with a commit on `main` and `HEAD` set, a clone as the main worktree, `git remote set-head origin -a`)

**Interfaces:**
- Consumes: Task 2.
- Produces:
  - `default_ref(worktree, run) -> Optional[str]` — `git symbolic-ref -q refs/remotes/origin/HEAD` → e.g. `"refs/remotes/origin/main"`, else None.
  - `default_local(worktree, run) -> Optional[str]` — the local branch of the same short name (`refs/heads/main`) when it exists and has a commit; None otherwise. `make` errors are: no `origin/HEAD` → `"no default branch; run git remote set-head origin -a"`; no local branch → `"no local main branch; run git branch main origin/main"` (with the real name).
  - `make(state, project, run, now, config) -> dict` — the new entry; raises `TaskWorktreeError(str)` with a plain reason. Steps: base sha = `rev-parse <default_local>` (None → error `"no default branch; run git remote set-head origin -a"`); ID by `new_id` with `taken` = folder exists, or `refs/heads/bw/<id>` exists, or any `refs/remotes/*/bw/<id>` exists (`for-each-ref`), or the folder's `worktree_key` has state (`<state>/handoffs/<key>` or `<state>/inbox-view/<key>` exists), or an entry has that id; `git worktree add -b bw/<id> <folder> <sha>` (when it fails because the branch or folder appeared meanwhile, draw a new ID once more, then fail); write the `bw-task` marker in `git -C <folder> rev-parse --absolute-git-dir` and store that path as the entry's `admin`; add the entry under `Record`; return it.
  - `lock_free(state, worktree_key) -> bool` — read-only probe: no lock file → True; else open `O_RDONLY` (never create), `LOCK_EX|LOCK_NB`, close. Used by `idle`, the dry run, and `facts`.
  - `read_entries(state, common_dir) -> list` — the record read with no lock and no file created (the dry run and `idle` use it).
  - `idle(state, project, run) -> list` — entries whose folder exists, whose marker matches, and whose lock is free (`lock_free`), newest `created` first, at most `RESUME_MAX`; each dict gets `commits` (`rev-list --count <base>..bw/<id>`).
  - `TaskWorktreeError(Exception)`.
  - `log_event(config, ev)` — `store.append(store.log_path(config), {"type": "task_worktree", "ts": ..., **ev})`, errors swallowed; `ev` has `phase` in `made|resumed|removed|kept` and `id`, never a path.

- [ ] **Step 1: Write failing tests:** `test_make_creates_worktree_branch_marker_entry` (branch is `bw/<id>`, HEAD is that branch, base equals `origin/main` sha, marker JSON matches, entry recorded, folder under `<repo>.bw/`); `test_make_bases_on_default_not_head` (main worktree checked out on a feature branch with an extra commit → base is still main's sha); `test_make_without_default_branch_fails_with_fix`; `test_make_without_local_default_fails_with_fix`; `test_two_makes_same_minute` (fixed `now`) → two IDs; `test_make_runs_no_hooks` (a `post-checkout` hook in `.git/hooks` that writes a file → file absent); `test_idle_lists_free_newest_first`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_taskworktree_git -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS. **Commit** `feat: make task worktrees and list idle ones`.

### Task 4: Facts, removal, sweep, exit hook

**Files:**
- Modify: `lead/taskworktree.py`
- Test: `tests/test_taskworktree_git.py`

**Interfaces:**
- Consumes: Tasks 2–3; `panel.state.open_panels(state, key)`; `projects.worktree_key`; `runner.Lock`.
- Produces:
  - `facts(state, entry, project, run, now, lead_free: bool) -> Facts` — `head_ref` from `git symbolic-ref -q HEAD` (empty when detached); `dirty` from `status --porcelain --untracked-files=all --ignore-submodules=none`; `op_in_progress` when any of `MERGE_HEAD`, `rebase-merge`, `rebase-apply`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG` exists in the admin dir; `ignored` from `status --porcelain --ignored` lines starting `!! `; `gh` from `gh pr view <branch> --json state,headRefOid,baseRefName` run with `cwd=main_worktree` (gh finds the repo from its remote; timeout 20 s; rc≠0, timeout, bad JSON, or `gh` missing → `"unknown"`; `"merged"` only when state `MERGED`, `headRefOid == branch_tip`, and `baseRefName` equals the default branch's short name; else `"no"`); `ancestor` from `merge-base --is-ancestor <tip> <default_ref>`.
  - Facts are collected in two stages so `gh` runs only when needed: first everything for rules 1–6 (with `gh="unknown", ancestor=False`); if `decide` then says keep `"not merged"`, compute `ancestor`; only if that is False, call `gh`; then `decide` again. `panels_open` is True when `panel.state.open_panels(state, key)` is non-empty (queued, running, or ready) or when that worktree's panel work dir exists but cannot be listed.
  - `remove_if_done(state, entry, project, run, now, config) -> Optional[str]` — under `Record`, and with the entry's lead lock file held by bw (`runner.Lock(state, key)`, non-blocking `acquire`; failure → keep `"a lead runs"`; the fd is closed at the end) for the whole call: compute facts, `decide`. On `drop`: never `git worktree prune`; remove only the entry's `admin` dir, and only when its `gitdir` file names `<entry path>/.git` and that path does not exist; drop the entry. On `remove`: save `phase="removing"`, `tip=<branch_tip>`; `git worktree remove <folder>` (no `--force`; rc≠0 → back to `active`, keep with git's first stderr line); save `phase="branch-pending"`; `git update-ref -d refs/heads/<branch> <tip>` (the stored tip); `runner.write_pin(state, key, None)`; drop the entry; `log_event`. A `removing` or `branch-pending` entry whose folder is gone retries only `update-ref -d` with its stored `tip` (a failure keeps it, quietly). A `removing` entry whose folder still exists goes back to `active` and is judged again. Returns the printable line for a removal, a keep reason worth showing, or None. Never raises (any exception → None, entry kept).
  - `sweep(state, project, run, now, config, skip: set) -> list[str]` — every entry of the repo except those whose real path is in `skip`; returns the lines to print (removals always; actionable keep reasons at most once per 24 h per entry).
  - `is_task(state, project, run) -> Optional[dict]` — the entry for `project.worktree` when the record and the marker agree; else None. Used for the `start.md` line.
  - `on_exit(state, project, run, config, say, now=None)` — `now` defaults to `time.time()`; for `bw lead`'s own worktree when it is in the record: calls `remove_if_done`; when it removed it, `say(f"bw: task worktree removed ({reason}); this shell's folder is gone — cd elsewhere")` with the real reason (`bw/<ID> merged` or `empty for 24 hours`).

- [ ] **Step 1: Write failing tests** (real repos; `gh` faked by wrapping `run` so `argv[0] == "gh"` returns a canned `Result`):
  - `test_remove_after_ancestry_merge` (commit on task branch, merge into origin main, fetch) → folder gone, branch gone, entry gone, pin gone.
  - `test_remove_after_squash_via_gh` (gh says MERGED with matching oid and base `main`) → removed.
  - `test_keep_gh_wrong_base`, `test_keep_gh_oid_mismatch`.
  - `test_gh_error_falls_back_to_ancestry` (gh rc 1 and gh timeout each, merged by ancestry) → removed.
  - `test_keep_detached_head`, `test_keep_other_branch`, `test_keep_dirty`, `test_keep_untracked`, `test_keep_ignored_env` (`.gitignore` has `.env`, file present) and `test_remove_with_node_modules_only`.
  - `test_keep_when_lead_lock_held`, `test_keep_when_panel_open` (create a panel via `panel.state.create` with an open state for the key).
  - `test_keep_no_default_branch`, `test_keep_failed_ignored_scan` (a `run` wrapper fails `status --ignored`) → folder, branch, and entry all kept, `test_keep_op_in_progress` (a real conflicting merge), `test_keep_submodule` (an initialised submodule; git refuses removal; the reason prints).
  - `test_empty_removed_after_24h_kept_before`.
  - `test_branch_moved_after_check_not_deleted` (a `run` wrapper commits on the branch before the `update-ref` call) → branch kept, entry stays `branch-pending`.
  - `test_crash_after_folder_removed_recovers` (stop after `worktree remove` by raising from the wrapper; a fresh `sweep` call deletes the branch with the stored tip and drops the entry).
  - `test_gh_only_called_when_needed` (dirty tree, or merged by ancestry → the wrapper records no `gh` call).
  - `test_keep_notice_once_a_day` (ignored `.env`: first sweep returns the line, a second at +1 h returns nothing, a third at +25 h returns it).
  - `test_panel_ready_keeps` (a `ready` panel for the key).
  - `test_drop_entry_for_missing_folder_leaves_user_worktrees` (a user-made worktree whose folder is also deleted stays listed by `git worktree list`).
  - `test_marker_mismatch_never_removed` (rewrite the marker id) → folder still present.
  - `test_sweep_skips_target_and_cwd`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: remove merged task worktrees`.

### Task 5: `bw start` — early lock test, prompt, swap, sweep, dry run

**Files:**
- Modify: `lead/start.py` (new helper `_second_task(...)` called right after the self-update block, before `if update: rep.begin("Updates")`; recompute `profile`, `plans`, `here` after a swap; sweep call; `_dry_run` gets a read-only probe; the docstring's step list)
- Modify: `lead/startview.py` only if a helper is needed for the extra line; otherwise add the line through `_summary_lines`.
- Test: `tests/test_start.py`

**Interfaces:**
- Consumes: Tasks 3–4; `runner.Lock`, `runner.read_pin`, `runner.write_pin`, `holder_line`.
- Produces:
  - Lock tests reuse `_lead_running(state, project)` (it may create the lock file; fine outside the dry run). The dry run uses `taskworktree.lock_free`.
  - `_offerable(out, stdin, env, foreground) -> bool` — both terminals, `foreground(stdin)`, and `"BW_SESSION" not in env`.
  - `_second_task(config, state, project, run, rep, stdin, env, now, bw) -> (project, mode, code)` — `mode` in `"free"` (lock free: nothing printed), `"held"` (held, not offerable: nothing printed here; `_workspace` prints the holder line as today), `"checks"` (held, the user chose checks only), `"new"`, `"resume"`. `code` is not None only on a failure. When held and offerable it prints the holder line once, the menu (spec §1 text: `[Enter] start a second task in a new worktree (from <default short name>)`, `[N] resume <id> (<commits> commits, no lead)` numbered from 2, `[c] just run the checks`), reads one line. Enter → `make`; a listed number → that entry; `c`, EOF, or anything else → `"checks"` (prints `· not opening another`). On swap: `refuse_inside(new, bw, config.get("path"))` (refusal → print, code 2); for `"new"` only, copy the pin (`write_pin(state, new.worktree_key, read_pin(state, old.worktree_key))` when set); print `✓ task worktree: <path> (branch <b>, from <short> <sha7>)` or `· resuming task worktree <path>`, `log_event`. `TaskWorktreeError` → `rep.bad` with its text, code 1.
  - The sweep runs after `_second_task` and before Updates, with `skip = {project.worktree (after any swap), the original target's worktree, the worktree of cwd}`; its lines go to `Also`.
  - After a swap, recompute `profile` and `plans` for the new project; `here` is True when `_offerable` held and the original target was the worktree of cwd (`_in_this_worktree` evaluated before the swap) and `tab` is not set; `_start_here` and `_open_tab` get the new project.
  - `_workspace` gets a new keyword `open_lead=True`; mode `"checks"` passes False, so nothing opens even if the holder exits during the checks (it prints nothing more).
  - The summary gets the spec §3 line whenever `taskworktree.is_task(state, project, run)` returns an entry (also for a direct `bw start` in a task worktree), through `_summary_lines` for that key.
  - `_dry_run` gets `offerable: bool` (from `_offerable`, computed in `start()` before the dry-run return); when `not taskworktree.lock_free(state, key)` and `offerable`, print `would offer a second task: git worktree add -b bw/<id> <folder> <sha>` (an example ID from `new_id`) and the idle list; creates nothing.

- [ ] **Step 1: Write failing tests** in `tests/test_start.py`. `StartCase.start()` uses a non-terminal `io.StringIO`, and `make_repo` has no origin: add a `TtyIO` (StringIO with `isatty() -> True`), pass it as `out` and as `stdin`, pass `foreground=lambda s: True`, and add a fixture that makes a bare origin, pushes `main`, and runs `git remote set-head origin -a`. Hold the lock as the existing test near line 416 does (a child holding the flock). Tests:
  - `test_second_task_enter_makes_and_swaps` (stdin `"\n"`) → output has `task worktree:` once and the holder line once; `start.md` exists for the new key and contains `bw/`; the `chdir` fake receives the new worktree.
  - `test_second_task_resume_number`.
  - `test_prompt_eof_and_junk_mean_checks_only` (stdin `""` and `"zz\n"`) → `not opening another` exactly once, holder line exactly once, no new worktree.
  - `test_checks_only_never_opens_when_holder_exits` (the holder child exits after the prompt is answered `c`) → no tab, no execve.
  - `test_pin_not_copied_on_resume`.
  - `test_start_md_line_for_direct_start_in_task_worktree`.
  - `test_no_offer_without_terminal`, `test_no_offer_with_bw_session` → today's output.
  - `test_pin_copied_to_task_worktree`.
  - `test_dry_run_offers_and_creates_nothing` (held target, one idle candidate whose lock file is absent → the candidate's lock file is still absent after; no new folder).
  - `test_sweep_runs_and_skips_target` (a merged task entry is removed, the target entry is not).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_start -v` → new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python3 -m unittest tests.test_start tests.test_runner -v` → PASS.
- [ ] **Step 5: Commit** `feat: bw start offers a second task in a new worktree`.

### Task 6: `bw lead` exit hook and the sandbox denies

**Files:**
- Modify: `lead/runner.py` (in `run`, the normal-exit path: after `refresh()` and the boundary decision, before `return 0`: `os.close(lock.fd)` is not safe while bw still writes metadata — so call `lock.write({})` as today, then `os.close(lock.fd)`, then `taskworktree.on_exit(state, project, run, config, ctx.say)` where `run` is `run()`'s own parameter (`Context` has no `run`), inside `try/except Exception` that says `bw: task worktree check failed (<ExceptionName>)`)
- Modify: `lead/sandbox.py` (`lead_grants`: in the linked-worktree branch add `("deny", "literal", os.path.join(own_admin, "bw-task"))`; after the `state/seats` deny add `("deny", "subpath", os.path.join(state, "worktrees"))` and `("deny", "subpath", os.path.join(state, "worktrees.lock.d"))`)
- Test: `tests/test_runner.py`, `tests/test_sandbox.py`

**Interfaces:**
- Consumes: Task 4 `on_exit`.

- [ ] **Step 1: Write failing tests:** `test_exit_removes_merged_task_worktree`, `test_exit_keeps_when_child_holds_inherited_lock` (a leftover child process keeps the inherited fd), and `test_switch_does_not_remove` in `tests/test_runner.py` (use the file's fake runtime pattern; `tests/fixtures/run_runner.py`'s `fake_run` gains a `gh` case that returns rc 127 so no test calls a real `gh`; the repo fixture gets the bare origin from Task 5); `test_lead_grants_deny_task_marker_and_record` in `tests/test_sandbox.py` (assert the three deny rules are present and come after the allows they override).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `python3 -m unittest tests.test_runner tests.test_sandbox -v` → PASS.
- [ ] **Step 5: Commit** `feat: bw lead removes its merged task worktree on exit`.

### Task 7: Docs, usage map, changelog

**Files:**
- Modify: `docs/leads.md` (a "Second tasks and task worktrees" part under `bw start`: the prompt, who gets it, the folder/branch/ID, the removal rules and keep reasons, the `task_worktrees.disposable` key; update the two "already has a lead" sentences at lines ~299 and ~312; date the preamble)
- Modify: `README.md` (one line in the everyday commands about a second task, if that list names `bw start`)
- Modify: `docs/start/` only if its Quick start shows the held-lock output (it must stay copied from a real run: run the real command after deploy and paste)
- Modify: `CHANGELOG.md` `[Unreleased]`: config key `task_worktrees`, new `task_worktree` log event, new state paths `worktrees/` (live, not restorable)
- Modify: `docs/usage-map/infra.js` if a journey lists `bw start` steps; regenerate `docs/usage-map/data.generated.js` with `python3 docs/usage-map/generate.py`
- Modify: `docs/architecture.md` / `docs/roadmap.md` only if they state "one lead per project"
- Modify: the spec, §4 "Output": replace the `--verbose` sentence with the once-per-24-h rule from Global Constraints, and note the deliberate deviations listed there

- [ ] **Step 1:** Make the edits. Use the `bw-regen-docs` skill's checklist.
- [ ] **Step 2: Run** `python3 docs/usage-map/generate.py`, `python3 tests/privacy_check.py`, and the full suite `python3 -m unittest discover -s tests -v` → all pass.
- [ ] **Step 3: Commit** `docs: second tasks and task worktrees`.

# Task worktrees: a second lead in one project — design

Date: 2026-11-29 (updated 2026-11-29: §4 Output and the deviations follow the code; later that day, the final review's fixes in §1, §4, and §5). Status: built, revised after a builder check and a deep design panel (five
seats, 72 raw findings, 25 after triage, all verified against the code). Approach 1 below was
chosen by the user, and a prompt (§1, "Confirmation").

## Intent

A user sometimes wants two large tasks to move at the same time in one project. Today
`bw start` in a worktree that already has a lead prints the holder and stops
(`lead/start.py`, `_workspace`). Two leads in one checkout must not happen: they would edit
the same files and share one git index. But two worktrees of one repository are already two
independent tasks with separate locks, handoffs, and inboxes (`lead/projects.py`). So the
capability exists. The gap is the manual steps: make a worktree, name it, start a lead there,
and remove it after the work is merged.

The user wants this to be automatic: no names to choose, no flag to remember, and no
worktrees left behind.

## Goals

1. **Easy second lead.** `bw start` in a worktree whose lead lock is held offers a new
   *task worktree* (one key press) and starts a lead in it, or resumes an idle one.
2. **No names.** bw makes the ID, the folder, and the branch.
3. **Automatic removal.** bw removes a task worktree (and its local branch) when its work is
   merged and nothing in it would be lost.
4. **Safe by construction.** bw never removes a worktree that it did not make, never removes
   one that a lead or a panel still uses, and never loses an uncommitted, unmerged, or
   local-only file.

## Non-goals

- Two leads in one checkout.
- A command to manage task worktrees by hand (`git worktree list` covers it).
- Removing remote branches. The forge's "delete branch on merge" setting does that.
- Fetching. A task made from a stale local default branch, or a merge that bw has not
  fetched yet, only delays removal; it never removes early.
- Copying ignored local setup (`.env`, a venv) into a new task worktree, or initialising
  submodules. The lead does that, as in any fresh clone.

## Anti-goals (failure even if it works)

- Any removal that loses work: a dirty tree, an ignored local-only file, commits that are not
  in the merge, or commits on a detached `HEAD`.
- Removing a worktree the user made with `git worktree add`.
- A second lead that the user did not ask for: a routine re-run of `bw start`, a script, or a
  lead that runs `bw start` itself.
- Running a lead-written hook outside the sandbox.

## Constraints

- Python 3.9+ standard library only. All shell-outs go through `lead/proc.py` (`run=`).
- **Every git call bw makes here uses the `SAFE` flags** (`lead/handoff.py`: no hooks, no
  fsmonitor, no submodule recursion). `git worktree add` otherwise runs `post-checkout`, and a
  repo whose `core.hooksPath` points inside a worktree has lead-editable hooks.
- The sandbox refuses a lead worktree inside bw's state dir (`refuse_overlap` in
  `lead/sandbox.py`), so task worktrees live in a normal folder. `lead_grants` already gives a
  linked worktree its own admin dir back; no new grant is needed (all five seats checked this).
- Privacy firewall: tests use synthetic repos under a temp dir.
- Docs: `docs/leads.md`, `docs/start/` (terminal output copied from real runs), the README
  Quick start if its output changes, the usage map (regenerate), and `CHANGELOG.md`.

## Approaches

1. **Remove when merged (chosen).** Remove the worktree and the local branch when the work is
   proved merged into the default branch and nothing local would be lost. A task can continue
   across days until its merge.
2. **Remove when the lead exits with everything pushed.** Rejected: "done" is the merge, not
   the end of one session.
3. **Remove when the lead exits, always.** Rejected: it loses uncommitted work.

Also considered: a `--new <name>` flag (the first draft). Rejected by the user: names and
flags are steps they do not want.

## Design

### 1. When `bw start` offers a task worktree

**Where in `start()`.** The lock test moves to the start of `start()`, right after the project
is resolved and before plans, the pin, the decision, `start.md`, the registry, and the
background checks. When the target's lock is held and a task worktree is chosen, bw makes it
(§2), resolves it as the new `project`, re-runs `refuse_inside` for it, copies the target's
pin to the new `worktree_key`, and runs every later step on the new project. So the lead that
bw announces is the lead that starts, and the new lead's `start.md` holds the summary and the
background results.

**Who may get one.** Only a person at a terminal. bw does not offer or make a task worktree
when stdin or stdout is not a terminal, when `bw start` does not own the terminal, or when
`BW_SESSION` is set (the caller is a lead). In those cases bw keeps today's behavior: the
holder line, `not opening another`, and the rest of the run (updates, checks, quota).

**Confirmation (the user chose a prompt).** One prompt, before any slow step. Enter takes
the default:
  ```
  ~/code/library already has a lead: claude (since 14:26)
    [Enter] start a second task in a new worktree (from main)
    [2]     resume 241128-0930-a3f1 (3 commits, no lead)
    [c]     just run the checks
  ```
Idle task worktrees of this repo (lock free, not yet removed) are listed as resume choices,
newest first, at most 5. `c` (or end of input) keeps today's behavior: the holder line and the
rest of the run, with no lead. So bw's own advice "run `bw start` again when it ends"
(`lead/start.py:668`) stays safe. Rejected: no prompt (a routine re-run would open a lead).

**Where the lead opens.** When the target was the current directory's worktree and `bw start`
owns the terminal, the new lead starts in this terminal (`_start_here` on the new worktree).
Otherwise it opens on the canvas with the new path.

**Lines.** `· ~/code/library already has a lead: claude (…)`, then
`✓ task worktree: ~/code/library.bw/241129-1447-c2e0 (branch bw/241129-1447-c2e0, from main 393ac9f)`,
then the usual decision line. `--dry-run` uses a read-only lock probe (it opens the lock file
only if it exists, and creates nothing) and prints `would offer a second task: git worktree
add …`.

**Failures.** If the worktree cannot be made, bw prints the reason with a `✗` and exits 1. A
repository with no default branch it can find, or an unborn default branch, is a failure
with that reason.

### 2. Names, base, and places

- **ID:** `YYMMDD-HHMM-<4 random hex>`. It does not repeat, so a new task never reuses an old
  task's `worktree_key` state or a remote branch name. bw picks it before `git worktree add`
  and checks that the folder, the local branch, and `refs/remotes/*/bw/<ID>` are free.
- **Base:** the local default branch (§4, "default branch"), not the held worktree's `HEAD`.
  The second task must not carry the first task's unmerged commits. Resume (option a) uses the
  existing worktree as it is.
- **Folder:** `<parent of the main worktree>/<main worktree basename>.bw/<ID>`, for example
  `~/code/library.bw/241129-1447-c2e0`. bw makes the `.bw` folder on first use.
- **Branch:** `bw/<ID>`, by `git <SAFE> worktree add -b bw/<ID> <folder> <base sha>`.
- **Ownership marker:** after the add, bw writes `bw-task` (the ID and the base sha) into that
  worktree's own admin dir (`git rev-parse --absolute-git-dir`). The sandbox denies a lead
  writes to its admin dir's pointers and config, and bw adds `bw-task` to that deny list in
  `lead_grants`. A path counts as a bw task only when the record (§3) and the marker agree.

### 3. The record

One JSON file per repository: `<state>/worktrees/<repo-key>.json`, where `repo-key` is the
SHA-1 of the real `common_dir` (the same style as `projects.worktree_key`). Every change is a
read-modify-write inside `locked_dir("worktrees.lock.d")`, as `write_pin` does. Each entry:
`id`, `path`, `branch`, `base`, `created`, `phase` (`active` or `branch-pending`).

bw writes the entry after `git worktree add` succeeds; a crash in between leaves only an
unrecorded worktree, which bw never removes. The record is live state, so it is **not** added
to `setup/paths.txt` (that file lists only state that is safe to restore). The sandbox denies
lead writes to `<state>/worktrees`, as it does for `<state>/seats`, for the case where a custom
state dir is inside a write grant.

The lead's `start.md` gets one line in bw's own words: this is a bw task worktree on branch
`bw/<ID>`; bw removes it after the branch is merged into the default branch; commit and push
the work; do not switch branches or detach `HEAD` here.

### 4. When bw removes a task worktree

**Where it runs.**
- **Sweep at `bw start`:** over the repo's record, after the lock test and the choice in §1.
  The sweep skips the worktree that this `bw start` targets or opens, and the current
  directory's worktree.
- **At `bw lead` exit:** after `_rating` and the refresh, for the lead's own worktree. bw
  closes its own lock descriptor first, then takes a fresh non-blocking flock (so a leftover
  child that inherited the old descriptor still blocks removal). Not on a mid-session switch.
  bw prints one line telling the user that the shell's folder is gone, when it removed it.

**Facts and the rule.** For each entry, under the record lock and the worktree's own flock
(held for the whole removal), bw removes it only when **all** of these hold, in order:

1. **It is still bw's task.** The folder exists, `git worktree list --porcelain` lists it, and
   its `bw-task` marker matches the entry. If the folder is gone or the marker does not match,
   bw drops the entry. A drop only forgets the entry: it never deletes an admin dir. The admin
   dir's index and HEAD reflog can hold the only reference to a commit, and git's own prune
   (with its expiry) owns that cleanup. It never removes a folder whose marker does not match.
   A folder that is there but that git does not list is kept, with the reason `git does not
   list it; run git worktree repair <path>`.
2. **No lead uses it.** Its lead flock is free.
3. **No panel uses it.** No open panel (queued or running) has that `worktree_key`.
4. **`HEAD` is on its branch.** `HEAD` is the symbolic ref `refs/heads/bw/<ID>`. A detached
   `HEAD`, or a worktree on any other branch, is kept, with that reason.
5. **The tree is clean:** `git status --porcelain --untracked-files=all
   --ignore-submodules=all` prints nothing (bw never enters a submodule: its config could run a
   filter), the index has no gitlink (`160000` in `git ls-files -s`, also with an empty folder:
   `git worktree remove` refuses it), no index entry
   is marked assume-unchanged or skip-worktree (`git ls-files -v`), and no git operation is in
   progress (merge, rebase, cherry-pick, bisect).
6. **Ignored files are all disposable.** `git status --porcelain --ignored` lists ignored
   paths. Each one must match the disposable list: the default is build and dependency output
   (`node_modules/`, `.venv/`, `venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.mypy_cache/`,
   `.ruff_cache/`, `dist/`, `build/`, `target/`, `.next/`, `.DS_Store`). The config key
   `task_worktrees.disposable` replaces the default list. Any other ignored path (`.env`,
   `*.sqlite`, notes) keeps the worktree, and bw names the first such path.
7. **The work is merged into the default branch.** Let `tip` be the sha of `bw/<ID>`.
   - **Default branch:** the target of `refs/remotes/origin/HEAD` when it is set (for example
     `origin/main`); otherwise unknown, and the worktree is kept with the reason "no default
     branch; run `git remote set-head origin -a`".
   - **Proof A (gh):** `gh pr view bw/<ID> --repo <host/owner/repo> --json
     state,headRefOid,baseRefName` says `MERGED`, `headRefOid == tip`, and `baseRefName` is the
     default branch. bw parses `--repo` from `git remote get-url origin` (https and scp-style ssh
     URLs) and removes `GH_REPO` and `GH_HOST` from `gh`'s environment. When bw cannot parse the
     URL, it does not ask `gh` ("no answer"). Each `gh` call has a timeout.
   - **Proof B (ancestry):** `tip` is an ancestor of the default branch's remote-tracking ref.
   - The work is merged when A **or** B proves it. A `gh` error, a timeout, or no PR is "no
     answer", not a failure: bw then uses B alone. Without either proof the worktree is kept.
   - `tip == base` (no commits) is not merged. An empty task worktree is removed after 24 hours
     when rules 1–6 hold and its base is an ancestor of the default branch's remote-tracking ref,
     because it then holds no work.
8. **Remove.** Right before the remove, bw runs the scans of rules 5 and 6 again. It checks
   again that `HEAD` is `refs/heads/bw/<ID>` at the judged tip, that no git operation is in
   progress, and the identity (the folder's git dir and the marker). Any change or failure keeps
   the entry.
   `git <SAFE> worktree remove <folder>` (no `--force`: git still refuses a dirty
   tree or a submodule). When the remove fails and git still lists the folder with the same git
   dir and marker, git deleted nothing: the entry goes back to `active` with git's reason. Any
   other failure, or a timeout, marks it partly removed. After a remove that worked, set the
   entry's phase to `branch-pending`, and delete the branch with `git update-ref -d refs/heads/bw/<ID>
   <tip>`, which fails if the branch moved after the check. bw skips the delete while any worktree
   that `git worktree list` shows has the branch checked out. Then drop the entry and the
   worktree's pin. A later sweep finishes a `branch-pending` entry the same way.

bw leaves the lock file (unlinking a flock file breaks mutual exclusion) and the other
per-worktree state (inbox records, handoffs, panel records): they are history and metrics.

**Output.** One Also line per removal, `· removed task worktree ~/code/library.bw/… (bw/…
merged)`. A kept entry prints nothing. There is no `--verbose` flag. An entry kept for a reason the
user can act on prints at most once in 24 hours for each entry (the `shown` time in the entry). The
reasons are an ignored file that is not disposable, a detached or switched `HEAD`, no default
branch, `could not check: <step>`, `has submodules`, `files marked assume-unchanged or
skip-worktree`, `git does not list it; run git worktree repair <path>`, a refusal by `git worktree
remove` (git's first error line), and `partly removed; copy what you need from <path>, then delete
the folder`. A failure keeps the entry and never
stops `bw start` or changes `bw lead`'s exit code.

**Deliberate deviations from this design, as built.** The code is the authority:
- The prompt runs after the self-update step. A prompt before it would run again in the
  restarted process.
- The `bw start` header keeps the path the user gave. The line `task worktree:` names the new one.
- When the repository has no default branch bw can use, bw keeps even an empty task worktree. This
  is more careful than rule 7.
- End of input at the prompt takes `c`, not Enter. The user gets no lead that the user did not ask for.
- A remove that times out, or that fails after it deleted something, leaves a folder partly
  deleted. It is kept with the reason `partly removed; copy what you need from <path>, then delete
  the folder`. bw never prints a deleting command. When the folder is gone, a later sweep deletes
  the branch.

### 5. Where it lives

- New module `lead/taskworktree.py`: `make`, `choices` (resume list), `sweep`,
  `remove_if_done`, and the record. Pure functions take collected facts (ID choice, the
  removal rule, the ignored-file match) so they test without git.
- `lead/start.py`: the early lock test, the prompt, the project swap, and the sweep call.
- `lead/runner.py`: the exit-path call.
- `lead/start.py` `_summary_lines`: the task line in `start.md`.
- `lead/sandbox.py`: deny writes to `bw-task` and `<state>/worktrees`.
- `metrics/config.py`: the `task_worktrees.disposable` key; `balancewheel.example.json`.

## Left to the builder

- Test layout: unit tests for the pure rules, and integration tests with real temp git repos
  (a bare origin with `HEAD`, the main worktree, task worktrees) for make, resume, the sweep,
  and every keep reason in §4. `gh` is faked through `run=`. A fuzz test for the removal rule
  over random fact sets fits `tests/test_fuzz_*.py`.
- Exact wording of the lines, in the style of `docs/leads.md` ("What `bw start` prints").
- Whether the usage map shows task worktrees as a new journey step.

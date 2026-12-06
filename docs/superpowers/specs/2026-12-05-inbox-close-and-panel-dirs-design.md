# Inbox close, panel directories, and panel progress (design, 2026-12-05)

Four fixes from `bw improve` notes. Each fix removes a step that a user takes by hand today.

| # | Note | What got in the way |
|---|---|---|
| 1 | `note:d37520b4` | 15 stale asks in `bw inbox`. An ask stays open after its lead ends, or after the question was answered another way. |
| 2 | `note:500c88da` | A lead worked in a nested worktree (`.claude/worktrees/<name>`). bw ran the seats in the outer checkout, which did not hold the change. |
| 3 | `note:71c330b8` | Seats could not read a sibling repo (`../other-repo`). A review of work there reached only the lead's repo. |
| 4 | `note:46ab585a` | A required panel ran for minutes. The user had to ask the lead for its status. |

Two PRs: part A is 1 and 2, part B is 3 and 4. Revised after the design panel (astra, opus, kimi,
flash): the session-end close needs a clean exit and covers a whole run; the nested-worktree request field
was dropped for bw-made task worktrees without `origin`; other-repo reads need a user list; progress reads
panel state, not the registry.

## 1. Inbox: close asks

What exists: a lead withdraws its own ask (`@withdraw`). `expire` withdraws asks whose worktree folder is
gone. `bw inbox` shows each ask's age and marks one older than `inbox.stale_hours` (24) "maybe stale". A
withdrawn ask stays in the record, and a later user answer still counts and reaches the view.

The change:

1. **`bw inbox close <id>... [--reason TEXT]`.** The user withdraws open asks by id. The record is a
   `withdraw` event with `"from": "user"` and the reason (default "closed by you"). Each id that is not an
   open ask prints one line. The command exits 1 when it closed no id. It uses `withdraw_many`, so the
   open check and the append happen under the inbox lock (a concurrent answer wins or loses cleanly).
2. **`bw inbox close --stale [--project]`.** The user withdraws every open ask that `bw inbox` marks
   "maybe stale" (all projects, or only this worktree with `--project`). It prints each closed id and
   first line. With `stale_hours` 0 it closes nothing and says so.
3. **A lead run that ends cleanly closes its asks.** When `bw lead` ends with reason `exit` **and the
   lead process exit status is 0**, bw withdraws the open asks that sessions of this `run()` call
   ingested (the ids of every session in the run, so asks handed over at a switch are included). The
   record has `"from": "bw"`, `"cause": "lead-ended"`, and the reason "its lead ended" (`by` already
   holds a lead's name on lead withdraws). bw prints one line:
   `bw: closed N open ask(s) of this lead — bw inbox --all shows them; bw answer <id> still works`.
   - Any other exit status, a signal, or a bw failure path closes nothing.
   - A switch closes nothing: the handoff carries the asks to the next lead.
   - The withdraw runs after the last drain, so an ask published on the way out is included.
   - Config: `inbox.close_on_exit` (boolean, default `true`). `false` keeps today's behavior.
   - Accepted limit: an ask file left by a bw crash before ingest is ingested by the next session and
     counts as that session's ask.
4. **`bw inbox --all` labels.** The withdraw line names who closed it: "closed by you", "withdrawn by the
   lead", "closed when its lead ended", "expired by bw" (worktree gone).
5. **An answer to a closed ask.** `bw answer` on a withdrawn ask records the answer as today and prints
   one more line: "this ask was closed; the next lead sees your answer without the question — put the
   context in your answer". The view keeps holding answers only (Design decision 10).

## 2. Task worktrees in a repo with no `origin` remote

Since 2026-11-30, bw makes the lead's task worktree, so a panel runs in the folder with the edits. One
case is left. With no `origin/HEAD`, bw makes no task worktree, and the lead protocol tells the lead to
add a worktree under `.claude/worktrees/<name>`. A contained lead cannot do that (`lead/sandbox.py`
denies writes to `<common>/worktrees`), and when the user makes it, panels run in the outer checkout.

Change: bw makes the task worktree itself in that case, and the nested fallback goes away.

- `taskworktree.default_ref` falls back to the main checkout's own branch (`git symbolic-ref -q HEAD` in
  the main worktree, a `refs/heads/<name>` with a commit) **only when the repo has no `origin` remote**.
  That branch is the base for `make` and the merge target for the sweep (`merge-base --is-ancestor`).
  With an `origin` remote and no `origin/HEAD`, bw keeps today's advice (`git remote set-head origin -a`).
- The GitHub check in the sweep is skipped for a local default (there is no remote).
- `checkpoint.md` and `docs/leads.md` drop the `.claude/worktrees/` fallback. The lead recommends
  `bw start` in every case.
- No panel request field changes. Panels already run in the lead's worktree.

## 3. Panels: read other repos the user allowed

Change: the user keeps a list of repos that seats may read; a panel may add any of them.

- **The list is the user's.** `bw panel reads add <dir>`, `bw panel reads rm <dir>`, `bw panel reads`
  (list). bw stores real paths in `state_dir/panel-reads.json` (0600, bw-owned; every lead and seat
  sandbox denies writes there, like the other state files). Default: empty. A lead cannot add to it.
- **A request names dirs from the list.** New optional request field `"reads": ["<absolute path>", ...]`,
  at most 4. `bw panel ... --read DIR` (repeatable) at the user's own terminal does the same and needs no
  list entry (the user is the one asking). Checks, in this order, before bw runs git in the dir:
  1. a lead request's path, after `realpath`, is on the list (else: `ask the user to run: bw panel reads
     add <dir>`);
  2. the path passes the same target check that `seat_grants` makes for a seat's target (no overlap
     with seat secrets, bw's state dir, the seat scratch root, the lead session stores);
  3. it is not inside the lead's worktree (already granted);
  4. `resolve_project` on it gives that path as the worktree top level.
- **Bound to the checked paths.** `panel.json` stores the real paths. Each seat launch (round 1 and every
  ask) re-checks them (steps 1 to 3 against the stored list, and `realpath` unchanged) and refuses to
  start when one fails.
- **Seats:** `bw seat ... --read DIR` (repeatable) adds each dir as a read grant and no write grant in
  `seat_grants`, after the same target check. On nono (an allow-list of reads) this is what lets the seat
  read the dir. On sandbox-exec, reads are a deny list, so the grant changes nothing there.
  - This changes `seats/grants.py`, so the seat key changes and every seat needs `bw seat verify` again.
    The CHANGELOG says so.
  - The seat attack gets a read dir: a write into it must fail, and a read of a file in it must work, on
    fresh and resumed sessions, on both backends.
- **Brief:** a "Other repos" section names each dir with its branch and a bounded diffstat against its
  own base. The brief cache key includes the read set, so two panels with different sets never share a
  brief. Seats open files there only to check a claim.
- **Record:** the panel record gets `"reads": [<paths with the home shown as ~>]`.

Why a user list: a seat sends what it reads to another vendor. A lead request alone must not choose
what leaves the machine. A folder next to the repo can be another client's work.

## 4. Panel progress where the user looks

Change: show open panels in `bw status` and in the cockpit.

- **Source:** every worktree key that has panel state under the state dir (not the registry, which
  misses task worktrees and panels whose lead has ended). For each key, `panel_ids` then `load` per id,
  so a panel that cannot be read shows as `unreadable` instead of disappearing.
- **`bw status`** gets a `panels:` section. One line per open panel (`queued`, `running`, `ready`):
  `<panel id> <checkpoint> <state> <elapsed> · <seat>: <status>, ...`. A seat status is `running`,
  `done`, `absent (<reason>)`, `pending`, or `answering` (a cross-examination ask is in flight for it).
  Lead-written text (target, checkpoint) goes through `safe()`.
- **Cockpit:** the Now view gets the same rows as JSON (`panels`). The page renders them with text
  nodes only (no HTML from panel data).
- No new notice and no polling.

## Tests (each with a failing test first)

- 1: close by id; an unknown id; `--stale` with and without `--project`; `stale_hours` 0; a clean exit
  closes the run's asks, including asks from a session before a switch; a nonzero exit, a signal, and a
  switch close nothing; `close_on_exit` false closes nothing; the `--all` labels; the hint on an answer to
  a closed ask; the config loader accepts and rejects the new boolean.
- 2: no `origin` remote: `make` bases on the main checkout's branch, and the sweep treats a branch merged
  into it as merged; an `origin` remote with no `origin/HEAD` still refuses with today's advice; a
  detached main checkout refuses.
- 3: a request read on the list is granted; refused: not on the list, a secret overlap, the state dir,
  inside the lead's worktree, not a top level, more than 4; git never runs for a path that fails steps
  1 to 3; a stored path replaced by a symlink after the check refuses the seat launch (round 1 and ask);
  two panels with different read sets get different briefs; `--read` at the terminal needs no list entry;
  grants hold the dir read-only on both backends; the real attack: a write into the read dir fails and a
  read works, on sandbox-exec and nono.
- 4: `bw status` lines for queued, running, ready, answering, and unreadable panels; a task worktree's
  panel with no lead running; escaped text; the cockpit JSON.

## Out of scope

- Note 5 (`note:69209812`, the default-checkout rule in another project): a project rule, not bw.
- Closing asks that were "answered another way" by reading lead transcripts: bw cannot tell. The
  session-exit close and `close --stale` cover the cases in the note.

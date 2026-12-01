# `bw start <lead>`, one worktree rule, and one set of user instructions for every lead

Written 2026-11-30. Short design (a small change in three parts). Approved by the maintainer in
conversation; the panel reviews the plan and the code.

## Intent

The user sometimes wants a given lead for one start (`bw start astra`, `bw start neon`,
`bw start kimi`) while plain `bw start` keeps rotating. Leads on other runtimes (Codex, Kimi,
agy, pi) do not read `~/.claude/CLAUDE.md`, so they miss the user's rules: one lead made a branch
in the main checkout where the user wanted a worktree. Every lead should get the same user
instructions, and keep getting them as those instructions change.

## Goals

1. `bw start <lead> [path]` and `bw start --use <lead> [path]` start that lead for this start only.
2. Every bw lead is told where to work: a quick, small fix on the checked-out branch; any other
   change in a git worktree under `<repo>/.claude/worktrees/<name>`.
3. `bw setup instructions` copies the user's primary instructions file into the user-level
   instructions file of each lead runtime, in a managed block; `bw start` reports when a copy is
   stale.

## Non-goals

- No change to `bw lead --use` (it stays the sticky per-worktree pin).
- No hardcoded lead names: names resolve from the user's config.
- bw does not write repo files for this; repo-level instruction files are esc's job
  (OpenEscapement's managed block). esc gets the worktree rule as a pack rule only.

## Approaches considered

- **One-run choice vs. writing the pin.** The pin outlives the start, so the next plain
  `bw start` would still use the chosen lead. Chosen: one run (`bw lead --use X --once`).
- **Instructions: symlink, pointer, or copied block.** A symlink replaces the runtime file and
  loses runtime-specific text; a "read ~/.claude/CLAUDE.md" pointer fails in a sandbox with a
  private home (Kimi) and depends on the model obeying it. Chosen: a copied, marked block; text
  outside it stays the user's own (the local layer).
- **Worktree rule in each runtime's file vs. the bw lead protocol.** The protocol reaches every
  bw lead today with no setup. Chosen: both — the rule goes in the protocol, and the copied
  user file carries the rest of the user's rules.

## Design

### 1. Lead name resolution (`runner.resolve_lead`)

Exact lead name; else the one lead with a dash-separated name part equal to the word
(`neon` → `agy-neon`); else the one lead whose runtime equals the word (`codex` → `astra`).
None or several: an error that lists the leads. `bw lead --use` resolves the same way.

`bw start` positional words: two words are `<lead> <path>`. One word is a path when it holds a
`/` or names `.`/`..`; else a lead when it resolves (refused if a folder of that name is also
here: "write ./NAME for the folder"); else a path when it exists; else an error naming the leads.
Resolution runs before the self-update and the tool updates. The self-update restart reuses
`sys.argv`, so the choice survives it.

### 2. One-run lead through `bw start`

`start()` takes `use`. Every pin read in `start.py` (plans touched, the decision, the redecision,
the dry run) uses `use` in place of the stored pin; the task-worktree pin copy still copies only the
stored pin. The lead command (the tab's `.command` file, the Orca argv, the in-terminal `execve`) becomes
`bw lead --use=X --once` (one word, so a name that starts with `-` survives). A named lead that cannot
start now is refused in `bw start` and in `bw lead --once`; no other lead starts in its place. `runner.run(once=True)` keeps `X` as `pinned` for the whole session
(start, running, boundary decisions) and writes no pin. The `lead` override event still fires.

### 3. Where to work (lead protocol)

`lead/protocol/checkpoint.md` gains the rule in goal 2. A lead already in a linked worktree
(`--git-dir` differs from `--git-common-dir`) works there; the rule says how to tell, so it holds on a
direct `bw lead` and after a handoff, not only after `bw start`. A bw-contained lead (pi, Kimi) cannot
write `.git/worktrees`; when git refuses, it asks the user and recommends a bw task worktree.

### 4. `bw setup instructions [--check]`

Config key `instructions`: `{"source": "~/.claude/CLAUDE.md", "targets": {...}}` with defaults
per runtime (Codex `~/.codex/AGENTS.md`, pi `~/.pi/agent/AGENTS.md`, agy and Kimi at their
documented user-level paths; a runtime with no documented path is skipped and named). Each
target gets a block between `<!-- bw:instructions begin sha256=... -->` and
`<!-- bw:instructions end -->`; text outside the block is kept; a hand-edited block is reported
and left alone until `--force` (which backs the file up first); a broken or repeated marker is never
written, `--force` included. A symlinked target is written through, and the file mode is kept. A backup goes to bw's backup dir before the first write.
`--check` exits 1 on drift. `bw start` refreshes a block that is stale, before the lead opens, and says
nothing about a runtime with no block. A target equal to the source is skipped (so with another source,
Claude Code's file is a target like the others).

## Review

Astra reviewed this design on 2026-11-30. Taken: a named lead that cannot start is refused (1); the
linked-worktree test in the rule (4); an ambiguous word never falls back to a folder (5); `--use=X` (6);
malformed markers and a backup before `--force` (11); the contained-lead fallback in the rule (3, in part).
Not taken now: bw making the worktree before launch (3; a question for the maintainer: where bw task
worktrees live), one `.command` file per launch (7; there before this change), and verification picking
the named lead when two leads share a bw-contained runtime (8; no such config yet).

Code review (2026-11-30, `code-reviewer` and a deep panel): fixed the marker parsing (one ordered
pair, an end line at EOF, a bad begin line), a source that holds a block, bw start's lines before any
setup, the refresh order, the early refusal and the dry run, read errors, backup mode and names, the
temp file, a write race, CRLF, `setup/paths.txt`, `targets` merged over the defaults, paths that start
with `/` or `~/`, the git-dir test, name-or-runtime ambiguity, `bw start neon --tab <path>`, an empty
`--use`, and the Kimi home. Left: bw adopting a worktree a lead made, and one `.command` file per launch.

## Left to the builder

Exact default target paths come from each runtime's docs (verified on the installed versions).
The message wording follows the existing `bw setup` commands.

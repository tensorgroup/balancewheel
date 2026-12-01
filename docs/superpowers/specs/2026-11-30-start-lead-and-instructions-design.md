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
the dry run, the task-worktree pin copy) uses `use` in place of the stored pin. The lead command
(the tab's `.command` file, the Orca argv, the in-terminal `execve`) becomes
`bw lead --use X --once`. `runner.run(once=True)` keeps `X` as `pinned` for the whole session
(start, running, boundary decisions) and writes no pin. The `lead` override event still fires.

### 3. Where to work (lead protocol)

`lead/protocol/checkpoint.md` gains the rule in goal 2. A bw task worktree keeps its own line
(`TASK_LINE`): the lead is already in a worktree and works there.

### 4. `bw setup instructions [--check]`

Config key `instructions`: `{"source": "~/.claude/CLAUDE.md", "targets": {...}}` with defaults
per runtime (Codex `~/.codex/AGENTS.md`, pi `~/.pi/agent/AGENTS.md`, agy and Kimi at their
documented user-level paths; a runtime with no documented path is skipped and named). Each
target gets a block between `<!-- bw:instructions begin sha256=... -->` and
`<!-- bw:instructions end -->`; text outside the block is kept; a hand-edited block is reported
and left alone until `--force`. A backup goes to bw's backup dir before the first write.
`--check` exits 1 on drift. `bw start` adds a check item when a block is stale or missing.
Claude Code is the source runtime, so it is never a target.

## Left to the builder

Exact default target paths come from each runtime's docs (verified on the installed versions).
The message wording follows the existing `bw setup` commands.

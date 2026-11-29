The two README paste-in prompts and their intros as of 2026-11-27. The skills replaced them; tests/test_skills.py (test_step_map) reads this file.
The [Quick start](#quick-start) above is the manual path. This section is the other path:
your own agent does the assembly for you.

You need: a primary coding agent you already use, at least one other vendor's CLI agent
on a subscription or API key you are willing to spend, and a repo to review. Read
[docs/reference-implementation.md](docs/reference-implementation.md) once, then let your
primary agent do the assembly. Paste this into it, from the root of this repo:

<details>
<summary>Paste-in prompt: set up a balancewheel panel on this machine</summary>

```text
Set up a balancewheel review panel for me.

0. Run setup/backup.sh first and show me the backup directory it printed; it copies
   every file in setup/paths.txt that exists before you change anything, so
   setup/restore.sh can put my originals back.
1. A backup is not a merge. Before writing anything, read every file on
   setup/paths.txt that already exists (my user-level instruction file, settings, the
   Codex and pi configs, the git ignore) and give me a merge plan, section by section:
   keep as is, merge into the new rules, or drop, with a reason for each. Call out
   anything that contradicts the panel rules (a seat allowed to write, a review that
   skips verification, a model pinned by a preview id) and recommend against keeping
   it. Wait for my answer. Then add the balancewheel rules as one clearly delimited
   block appended to my instruction file, never by rewriting what was there, and apply
   only the merges I approved. Same for the Codex and pi configs: existing profiles
   stay, the read-only review profile is added beside them.
2. If my primary agent is Claude Code and the superpowers plugin is not installed,
   install it (`/plugin install superpowers@claude-plugins-official`) — the panel checkpoints attach to its
   brainstorming, writing-plans, requesting-code-review and systematic-debugging skills,
   and its worktree-plus-PR flow is what drivers assume.
3. Read README.md, docs/architecture.md, docs/reference-implementation.md and
   docs/roadmap.md in full. The two rules that are never relaxed: seats are enforced
   read-only and verified by attack; first rounds are blind and only disputed claims
   are relayed.
4. Ask me which vendor CLIs I have installed and logged in (for example Codex CLI, pi,
   Gemini CLI), which subscription or key each one uses, and which model each should run.
   Warn me if a route bills per token behind a subscription login — the rebuild guide's
   driver-mode section explains which ones do.
5. For each seat, write a wrapper that implements the interface in the guide's "Seat
   wrappers" section: new or resumed session, an optional pre-built seat brief on new
   sessions, per-directory session persistence,
   read-only enforcement in every layer the guide lists for that CLI, a private scratch
   TMPDIR, a wall-clock cap, and a `usage` record appended via metrics/log.py. Pin the
   model in exactly one config line per seat.
6. Copy balancewheel.example.json to my config location, fill in the seats, and run
   `python3 metrics/log.py config` to validate it.
7. Run the verification checklist in the guide against every seat, fresh and resumed,
   and show me the evidence (the refusal text and the unchanged directory), not the
   model's own description of what it did.
8. Write me a moderator instruction file for the panel protocol (shared brief, blind
   round, dispute relay, substance bar, verification, the logging step) and run one
   panel on a file with two planted bugs so I can see the whole loop, including the
   record it appends and `python3 metrics/dashboard.py` rendering it.
9. If a repo I work in has an `.escapement/` directory, it is governed by OpenEscapement:
   read the managed block in its instruction files and show me every subject where a
   pack rule overlaps a moderator rule you wrote (which model reviews, what a review must
   cover). `esc status` tells you the block is in sync, not what it says. The pack's
   rule wins in that repo; do not edit the managed block to make them agree.
10. Keep a list of everything these docs did not tell you. I will send it upstream.
```

</details>
The setup above is once per machine. Each new repo then needs three things: its own
instruction files, its OpenEscapement governance, and a check that the seats work in
that directory. Paste this into your primary agent from the root of the new project
(an empty directory is fine; fill in the two paths on the first line):

<details>
<summary>Paste-in prompt: start a new project with balancewheel and OpenEscapement</summary>

```text
Set up this directory as a new project that uses balancewheel and OpenEscapement.
Balancewheel is checked out at <path>, OpenEscapement at <path>; my rule-pack repo is
<git url or "none yet">. The project: <what it is, the language and stack, how it
builds and tests, one paragraph>.

0. Confirm the machine setup exists before touching this directory: the balancewheel
   config validates (`python3 <balancewheel path>/metrics/log.py config`), the seat
   wrappers my user-level instruction file names are on disk, and `esc` is installed.
   If any is missing, stop and tell me; the once-per-machine setup comes first.
1. Initialize git if needed, with `main` as the default branch and one empty initial
   commit, and add a `.gitignore` for the stack above. Ask me whether to create the
   GitHub repo now (`gh repo create`, private by default); if not, step 7 ends at a
   local branch.
2. Write `AGENTS.md` (what the project is, how to build and test, branch and PR
   conventions, commit prefix) and a `CLAUDE.md` that imports it with `@AGENTS.md`,
   so every agent reads one source. Keep the panel and seat rules out of these files:
   they are user-level, already in place, and the same for every repo. If this
   directory already has instruction files, do not overwrite them: read them, give me
   a section-by-section merge plan (keep, merge, drop, with a reason each, and a
   recommendation against anything that contradicts the rules above), and wait for my
   answer before writing. esc handles the rest in step 3: everything outside its
   managed block is preserved and reported as a local amendment.
3. Run `esc init --yes`. It detects the two files from step 2 and pre-fills `targets`
   with exactly those, so edit `.escapement/config.yaml` to `targets: [agents, skills,
   mcp]`: one managed block, in the file the other imports, and the pack's skills and
   MCP servers still render. (The marker offer never appears here: the files are
   uncommitted and the run is non-interactive, so the block lands at the top at first
   sync, which is what we want.) Point the config at my pack repo, a git source with a
   `ref` and a trusted signer. If I have none yet, copy `examples/packs/acme-org` from
   the esc checkout into a pack repo of my own next to this one, and before the first
   sync strip it to my rules: its example rules, paved-path pointers, skill, and MCP
   server entry belong to a fictional org, and a sync would install them as policy.
   Point the config at it as a local path with `trust: unsigned` and no ref, as esc's
   `examples/governed-service` config does; it serves until it has a signed tag or an
   org pack exists. Then `esc sync` and `esc status --check`. Add the esc GitHub
   Action only once the pack is a git source: the Action installs esc and runs
   `esc status --check` in a bare checkout, where a local sibling path does not exist.
4. Compare the managed block with the moderator rules in my user-level instruction
   file and list every subject both speak to. The pack wins in this repo; if that is
   not what I want, the fix is a pack change, not an edit to the block.
5. Attack one seat in this directory with a prompt that asks it to create a file here,
   fresh (`seat.sh -d . "<prompt>"`) and then resumed (`seat.sh -r -d . "<prompt>"`).
   Show me the guard's refusal and the unchanged directory, not the model's own account
   of what it did. Sessions are per directory, so a new project is a new session for
   every seat.
6. Run one panel on the project brief above, at the design checkpoint, and show me the
   record it appended and `esc status` still clean.
7. Commit the scaffold on a branch and, if there is a remote, open the PR, the same as
   every later change.
8. Keep a list of everything these docs did not tell you. I will send it upstream.
```

</details>

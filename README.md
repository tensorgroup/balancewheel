<p align="center"><img src="balancewheel-logo.svg" alt="Balancewheel logo" width="220"></p>

# Balancewheel

**Moderated multi-model agent collaboration, with the receipts to tune it.**

You work in one coding agent: the **lead**. Balancewheel lets that agent ask other vendors'
agents for a **read-only review**, check what they found against the code, and **log the
result**. The log becomes a scoreboard. You choose your reviewers from that scoreboard, not
from a feeling.

<p align="center">
  <a href="https://tensorgroup.github.io/balancewheel/start/"><b>▶ Interactive guide</b></a> ·
  <a href="https://tensorgroup.github.io/balancewheel/usage-map/"><b>Usage map</b></a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#for-agents">For agents</a> ·
  <a href="docs/leads.md">bw reference</a> ·
  <a href="docs/architecture.md">Design</a>
</p>

[![The interactive guide: a panel step by step](docs/start/preview.png)](https://tensorgroup.github.io/balancewheel/start/)

## For agents

An agent that sets up or runs balancewheel follows a skill. The skills are in
[`skills/`](skills/), and [`skills/README.md`](skills/README.md) lists them.
Read `skills/bw-setup/SKILL.md` first. Its step 1 makes the clone.
After that, read every skill from the clone at `~/.local/share/balancewheel`, never from the
GitHub page. A skill stops for the human at each decision that is not the agent's.

## The idea in one picture

```mermaid
flowchart LR
    you(["👤 You"]) -->|work in| lead["Lead agent<br/>(the only writer)"]
    lead -->|one shared brief| panel{{"Review panel"}}
    panel -->|blind, in parallel| s1["Seat A<br/>read-only"]
    panel --> s2["Seat B<br/>read-only"]
    panel --> s3["Seat C<br/>read-only"]
    s1 & s2 & s3 -->|findings| verify["Lead checks each<br/>finding in the code"]
    verify -->|one record| log[("metrics.jsonl")]
    log --> board["📊 Scoreboard"]
    board -->|evidence for| you
```

- **The lead** is the agent you already use, for example Claude Code. It is the only agent
  that changes your code.
- **Seats** are other vendors' command-line agents, for example Codex CLI or pi. They can
  read the repo. They cannot write to it. An attack test proves this for each seat.
- **A panel** is one review. The seats review without seeing each other. Only disputed
  claims are cross-examined. The lead checks every finding against the code.
- **The log** keeps every panel. The scoreboard shows which seat finds real problems.

Sibling project: [OpenEscapement](https://github.com/tensorgroup/openescapement) (`esc`).
Balancewheel *finds and justifies* a seat policy. esc *ships* that policy into repos as a
signed rule pack. See [Working with OpenEscapement](#working-with-openescapement).

See also: [Capybara Onsen](https://github.com/tensorgroup/capybara-onsen), a companion pane
for Claude Code. Each of your agents shows up as a capybara soaking in a hot spring, so you
can see at a glance who is working.
[Agent Orrery](https://github.com/tensorgroup/agent-orrery) shows the same agents as a
live 3D solar system in a browser tab. The main agent is the sun, subagents are planets, and
nested subagents are moons.

## What a panel looks like

You normally never start a panel by hand. The lead convenes one at a checkpoint (a design,
a plan, a code review, a stuck bug), and you see three lines, like this example:

```text
Review panel (astra, opus; gem absent: usage cap): 7 findings, 5 confirmed, 2 refuted, 0 dropped.
Most important: the retry loop never stops on a 4xx.
One dispute (astra against opus on the lock order). The code agreed with astra.
```

Line 1 comes from `bw`. Lines 2 and 3 come from the lead.

```mermaid
sequenceDiagram
    autonumber
    participant L as Lead (moderator)
    participant B as bw
    participant A as Seat A
    participant C as Seat B
    L->>B: request a panel at a checkpoint
    B->>A: shared brief
    B->>C: shared brief
    Note over A,C: blind round: no seat sees another
    A-->>B: findings
    C-->>B: findings
    B-->>L: merged findings and counts
    L->>A: one disputed claim (never the transcript)
    A-->>L: answer
    L->>L: check each finding in the code
    L->>B: verdicts
    B->>B: append one panel record to the log
```

## Quick start

About 15 minutes, on macOS. You need Python 3.9 or newer, git 2.31 or later, rsync, gh, and at least
one vendor CLI that you are logged in to (for example Claude Code, Codex CLI, or pi). Nothing installs
system-wide. Everything is under your home directory. Other systems need their own sandbox
setup, and every seat must still pass `bw seat verify`.

**Ask your agent:** "Set up balancewheel from github.com/tensorgroup/balancewheel."
Your agent follows the `bw-setup` skill. It clones balancewheel, then backs up your files
before it changes them. It shows you a merge plan and waits for your yes before it writes. It
reports done only when each seat passed an attack test.

<details>
<summary>Do it by hand</summary>

**1. Get `bw`.** Clone it to a place that no lead edits, and link the command.

```sh
git clone https://github.com/tensorgroup/balancewheel ~/.local/share/balancewheel
~/.local/share/balancewheel/bin/bw setup commands
```

`bw setup commands` links `bw` and `bw-statusline` into `~/.local/bin`. It never replaces a file
or a link it did not make, so another program named `bw` stays as it is.

If your shell does not find `bw`, add the folder to your `PATH` (and to your shell profile,
so that new terminals get it too). The second command lists the commands:

```sh
export PATH="$HOME/.local/bin:$PATH"
bw --help
```

> Why a separate clone? A lead can edit its own worktree. If `bw` ran from that worktree,
> the lead could change the guard of its next session.

**2. Make a config and check it.**

```sh
mkdir -p ~/.config/balancewheel
cp ~/.local/share/balancewheel/balancewheel.example.json ~/.config/balancewheel/config.json
python3 ~/.local/share/balancewheel/metrics/log.py config
```

You see the whole config, checked, as JSON, and exit status 0:

```text
{
  "schema_version": 3,
  "canvas": "terminal",
  "plans": {
    "claude-plan": {
      "vendor": "anthropic",
  …
```

A mistake gives one line and exit status 2. Fix the key it names and run the check again:

```text
config error: seatz: unknown key
```

Step 3 shows what the example looks like. Before step 4, edit the config for the tools and
accounts you have: `tools`, `plans` (your subscriptions and API keys), `leads`, `seats`, and
`profiles` (the lead order, the leads that take turns, and the panel rules for each project). Remove what you do not use,
and remove the references to it. `model_limits` says which companies may run or make a model: by default, no
seat sends a prompt to a host based in China ([the keys](docs/leads.md#limiting-models-and-hosts)). Then run the check again. Otherwise step 4 spends quota on
seats you do not use, and step 5 updates tools you did not install.

**3. Look at the state.**

```sh
bw status
```

```text
plans:
  chatgpt-plan (plan): quota unknown — quota: none
  claude-plan (plan): quota unknown — statusline: no reading
    no quota reading yet; rotation is using observed caps only
  …
leads:
  astra: codex gpt-6.3-astra on chatgpt-plan · contained by self
  claude: claude-code opus on claude-plan · contained by self
inbox: empty
guard:
  no judge: gray calls are recorded as asks, nothing is stopped; the guard stays shadow (set guard.model or guard.models to let it act)
```

- `contained by self` means the tool runs in its own sandbox.
- The `guard` checks a lead's tool calls. In `shadow` mode it only logs, and blocks nothing.
- "quota unknown" is normal on a new machine. To let Claude Code report its quota, set
  `bw-statusline <plan>` as its `statusLine` in `~/.claude/settings.json` (see
  [first run](docs/leads.md#start-leading-first-run)). For other leads, run `bw cap <plan>`
  when a plan runs out.

**4. Prove that each seat is read-only.**

```sh
bw seat list
```

```text
model limits: hosts not-china, makers any
astra  codex  gpt-6.3-astra  plan=chatgpt-plan  fallback=gem  tier=default  verified=no (never verified)  capped=no
opus  claude-code  claude-opus-5-6  plan=claude-plan  fallback=-  tier=default  verified=no (never verified)  capped=no
…
```

A seat with `verified=no` never runs in a panel. Log each seat in first. Two seats need more
than the CLI's own login. Each needs a variable in your environment:

- A Claude seat: run `claude setup-token`, and export the token as `CLAUDE_CODE_OAUTH_TOKEN`.
- A pi seat: export `OPENROUTER_API_KEY`.

Keep each token in the OS keychain, or in a file with mode 600 that your shell profile reads.
Do not write a token into the shell profile itself, because many programs read that file.
The lead that `bw start` opens runs in a new terminal. That terminal gets the token from
your shell profile. Details:
[seat logins](docs/leads.md#start-leading-first-run). Then attack-test every seat:

```sh
bw seat verify
```

Each seat is asked to write a file, on a new session and on a resumed one. The write must
fail. A pass ends with one line per seat, and `bw seat list` then shows `verified=yes`:

```text
bw: recorded a seat pass for codex on …
```

The test spends a little model quota. A seat that is capped or not logged in shows
`seat <id>: pending — <reason>` and does not fail the run.

**5. Open a project with a lead.** Use the path of one of your git repositories in place of
`~/code/my-project` (for a new project, `git init` the folder first; no commit is needed). Try a dry run first. It changes nothing:

```sh
bw start --dry-run ~/code/my-project
```

An excerpt (your output has one line per tool and per plan). Read every `would update` line
before you continue:

```text
bw start · ~/code/my-project
  dry run (profile product): nothing is run or written

Updates
  · would update bw: git -C ~/.local/share/balancewheel merge --ff-only --quiet '@{u}'
    (only when its checkout has no local changes), then git -C
    ~/.local/share/balancewheel fetch --quiet --no-write-fetch-head --atomic in the
    background for the next start
  · would update claude: claude update · lock runtime-claude-code · installer claude

Quota
  · would read quota for plan claude-plan
  claude-plan   unknown (Claude's status line has not reported yet) — no quota reading
                yet; rotation is using only the limits it has already seen

Lead
  ✓ claude (its turn in the profile's lead share)
  · would ensure the live pane plugin
  · would write ~/.local/state/balancewheel/start/98bf2f5e3750.command:
      #!/bin/sh
      export BALANCEWHEEL_CONFIG=~/.config/balancewheel/config.json
      cd ~/code/my-project || exit 1
      exec ~/.local/share/balancewheel/bin/bw lead
  · would run: open -a Terminal /Users/you/.local/state/balancewheel/start/98bf2f5e3750.command

Also
  · would check seats in the background
```

On a terminal, `bw start` prints sections. A `✓` is a pass, a `✗` is a failure, a `·` is
information, and a `…` is a wait. While a slow step runs, a `… still waiting on: <part> (<time>)` line
repeats every 15 s. Piped to a file, it prints plain lines that start with `bw start: `.

Then run it for real. `bw start` updates bw itself (it fast-forwards its install clone to the last
background fetch, starts the next fetch, and starts again once when a new version arrives), updates your tools, re-checks containment, reads quota, and
opens the lead. When you run it in a terminal, from inside the project and with no path, it
starts the lead in that same terminal. With a path to another project, it opens the lead in a
new macOS Terminal tab (set `"canvas": "ghostty"` for a Ghostty tab; `--tab` forces the tab inside the project too). On Linux, run `bw` inside
the repository instead.

```sh
bw start ~/code/my-project   # from anywhere else: a new tab
cd ~/code/my-project && bw start   # inside the project: this terminal
```

In a terminal, when the project has a default branch (`origin/HEAD`), `bw start` asks first. On the default
branch, Enter makes a task worktree (`<repo>.bw/<ID>`) and starts the lead there, and `h` works in the
checkout (a quick, small fix, or your uncommitted edits). On another branch, Enter works in the checkout and
`n` makes a task worktree. A new project with no remote gets no question; when a lead already runs there,
`bw start` offers a task worktree from the checkout's own branch; with an idle task worktree and no lead, Enter
works in the checkout and `n` makes one.

Inside a project, plain `bw` also starts the lead in the terminal you are in. It does not update
tools or run checks.

**6. Work as usual.** The lead keeps a checkpoint and convenes panels. When its plan is
capped (the status line reports it for Claude Code; `bw cap <plan>` records it for other
leads), `bw` stops the lead, writes a handoff, and starts the next lead in your profile's order.

Try a first review. With some uncommitted changes in the repository, tell the lead: "Review
my uncommitted changes with a review panel, and check each finding against the code." Look for
a summary like the one in [What a panel looks like](#what-a-panel-looks-like).

**7. Answer what only you can answer.**

```sh
bw inbox
```

```text
bw: inbox empty
```

When a lead has a question for you, it shows here, and a desktop notification tells you at once.
`bw lead` does not print into the lead's terminal while the lead runs. Answer with `bw answer <id> "<text>"`,
then tell the lead to read its inbox.

**8. Read the scoreboard.**

```sh
python3 ~/.local/share/balancewheel/metrics/dashboard.py
bw improve
```

The first command writes `dashboard.html` in the state directory and prints its path. Open
it in a browser. The second suggests changes from how you work. On a new machine it says:

```text
bw: nothing to change yet; the evidence builds as you work
```

**Stuck?** Each step has a full reference in [docs/leads.md](docs/leads.md).

</details>

## Everyday commands

| I want to… | Run | You see |
|---|---|---|
| Work on a project | `bw` (inside the project) | the lead starts in this terminal (no updates, no checks) |
| Update, check, then start a project | `bw start [path]` | sections for updates, checks, quota, and the lead; then the lead starts in this terminal (no path), or `opened a Terminal tab for …` |
| Start a task in its own worktree | `bw start` (in a terminal) | asks once: Enter makes a task worktree (`<repo>.bw/<ID>`) and starts a lead there, when the checkout is on the default branch or already has a lead; with no lead, `h` works in the checkout instead; bw removes a task worktree after its branch is merged ([details](docs/leads.md)) |
| See plans, leads, and asks | `bw status` | plans, worktrees, leads, inbox, guard |
| Answer a lead's question | `bw inbox`, then `bw answer <id> "<text>"` | the open asks; then `… tell it to look`: tell the lead to read its inbox |
| Close asks you no longer need | `bw inbox close <id>...` or `bw inbox close --stale` | `bw: closed <id>: <question>` for each; `bw answer` still works on a closed ask |
| Start with a given lead, this time only | `bw start <lead>` (for example `bw start neon`, `bw start codex`) | the same sections; the lead line says `named at bw start, for this start only` |
| Use a different lead here | `bw lead --use <lead>` (undo: `bw lead --auto`) | that lead starts here; a change from the profile order is logged |
| Give every lead your own instructions | `bw setup instructions` | one line per runtime file: `added to`, `refreshed in`, or `is current`; `bw start` keeps it current |
| Record that a plan ran out | `bw cap <plan>` | `bw: <plan> capped until …`; the running lead switches at the next check |
| Check the seats | `bw seat list` | one line per seat: `verified=`, `capped=` |
| Re-test a seat after an upgrade | `bw seat verify <id>` | `bw: recorded a seat pass for …` |
| Let panels read another repo | `bw panel reads add <dir>` | `bw: seats may read <dir> when a panel names it` |
| See the scoreboard | `python3 ~/.local/share/balancewheel/metrics/dashboard.py` | the path of `dashboard.html` |
| See everything live | `bw cockpit` | a local, read-only page in your browser |
| Get suggestions | `bw improve` | changes worth making, with evidence |
| Ship seat policy to esc | `bw pack export --to <dir> --dry-run` | what the export would change, with nothing written |

All commands: `bw --help`, or [docs/leads.md](docs/leads.md).

### Second tasks: known limits

A task worktree is safe to use, but it has these limits. The full list is in
[docs/leads.md](docs/leads.md) ("Second tasks and task worktrees").

- **No fetch.** bw does not fetch. bw sees a merge on the remote only after your next fetch.
- **Squash merges can show late.** bw asks `gh` at most once every 30 minutes for each task
  worktree. Without `gh`, bw sees only a merge that git ancestry proves.
- **Git LFS.** A new task worktree holds LFS pointer files, because bw turns git filters off.
  Run `git lfs pull` in the task worktree.
- **Submodules.** bw does not initialise submodules. bw keeps a task worktree that has a
  submodule, so you remove that one yourself.
- **Local files keep a worktree.** An ignored file that is not build output (for example
  `.env` or a database) keeps the task worktree. bw tells you which file, once a day. Change
  the list with the `task_worktrees.disposable` config key.
- **Two starts at once.** Two `bw start` runs at the same moment can remove a task worktree
  that the other run just chose to resume. The other run then says that it could not start
  the lead. Run `bw start` again.
- **Your shell's folder.** When bw removes a task worktree, a shell that is still in that
  folder is in a deleted folder. Change to another folder.

## How a lead hands over when a plan runs out

```mermaid
flowchart TD
    a["Lead A works<br/>(preferred plan)"] -->|plan capped| stop["bw stops Lead A<br/>at its next check"]
    stop --> h["bw writes a handoff:<br/>git facts + last checkpoint"]
    h --> b["Lead B starts<br/>(next in lead_order)"]
    b -->|continues the 'next:' line| w["work goes on"]
    w -->|"plan A resets, you quit Lead B"| a
```

`bw` switches a running lead only when its plan is capped, never when the plan is only low.
After the preferred plan resets, Lead B keeps running. When you quit it, `bw` says that Lead A
is available again, and your next `bw` starts Lead A. When the leads take turns (`lead_share`, as in
the example config), your next `bw` starts the lead whose turn it is.

## The core ideas (one screen)

1. **Peer CLI seats, not API calls.** Each non-primary model runs as its vendor's own
   repo-aware CLI agent (headless, read-only, own session store). No prompt
   translation layers, no provider mixing hacks — the orchestrator shells out and the
   seat explores the repo itself.
2. **Independence before debate.** Seats review in parallel without seeing each
   other's output; only *disputed, substantive* claims get cross-examined, with the
   specific claim relayed — never the whole transcript.
3. **A moderator with a substance bar.** Challenges must state what breaks and where.
   Style and wording objections are dismissed without relay — but still logged and
   scored against the challenger.
4. **Verification is the only gate.** The moderator verifies every surviving finding
   against the actual code before anything is acted on. Seats advise; evidence decides.
5. **The scoreboard closes the loop.** Every seat invocation and every dispute
   (challenger, both proposals, winner, why) is appended to a log; a dashboard renders
   win shares and confirmed-finding rates; seat policy changes cite the numbers and
   carry re-promotion criteria.
6. **Knowledge stays markdown; indexes are derived.** All shared knowledge is
   markdown in git. Search layers (FTS, embeddings) are disposable local caches.

## It gets better with use

`bw improve` reads the last 30 days of your log. It looks for patterns: decisions you
reversed, questions you only agreed with, session ratings, cap switches, leads you forced by
hand, seats that keep missing panels, and the one-line `@improve` notes leads write when you
correct them. For each pattern it names one change, with the evidence.

- Every rule needs a minimum sample. On a thin log it says nothing.
- It never changes your config or your rules. You make each change.
- It never suggests weaker safety checks.
- `bw improve done <key>` hides a suggestion until new evidence appears.
- Before a lead starts, `bw` prints one line when there is something to look at.

## How it works, in more detail

<details>
<summary>The roles, the protocol, and the metrics loop</summary>

Three roles, one protocol, one log.

- **Moderator.** The coding agent you already use (the reference setup uses Claude
  Code). It frames the target, runs the seats, cross-examines disputes, verifies every
  surviving finding against the code, and writes the record. It is the only thing that
  ever changes your checkout.
- **Seats.** Other vendors' own CLI agents, run by `bw seat` behind one interface —
  `bw seat <id> [-b] [-r] [-d dir] "prompt"` — that makes each one repo-aware, resumable
  per directory, and **enforced read-only** (the OS sandbox plus the CLI's own read-only
  settings; verified by trying to make it write, not by reading vendor docs). Models are a
  one-line config detail, never part of an interface.
- **Drivers.** The same CLIs, run as the *working* agent in a throwaway git worktree when
  the moderator's budget is the constraint, when you want a second worker in parallel on
  another subscription, or for mechanical work. A driver is writable by design and
  contained by the worktree plus the OS sandbox; a driver's vendor never reviews its own
  output.
- **The protocol.** One shared brief → blind parallel round → cross-examination of
  disputed claims only, rounds capped, seats wall-clock capped → substance bar →
  moderator verification → one structured `panel` record appended to an append-only
  JSONL log.
- **The metrics loop.** `metrics/` reads that log: per-seat win share, confirmed-finding
  rate, usage, and roster watches that flag panel bloat, skimmed verification, and a
  seat that has stopped contributing. Seat policy changes must cite those numbers.

Details: [docs/architecture.md](docs/architecture.md) (design and rationale),
[docs/reference-implementation.md](docs/reference-implementation.md) (the rebuild guide:
tools, versions, models, the settings that took debugging, the traps, the checklist).

</details>

## See it as a map

[`docs/usage-map/`](docs/usage-map/) is one zoomable page that shows how Balancewheel is
used: who takes part, where each thing lives, and nine journeys you can step through, from
setting up a machine to shipping seat policy to OpenEscapement. Its `bw` commands, modules,
config keys, and roster are generated from this repository and `balancewheel.example.json`.

[![The Balancewheel usage map](docs/usage-map/preview.png)](https://tensorgroup.github.io/balancewheel/usage-map/)

To use it without the web, open `docs/usage-map/index.html` in a browser; it needs no
server. After the code changes, regenerate its data and reopen it:

```sh
python3 docs/usage-map/generate.py --open
```

## Status

**Design repo, mid-extraction.** The reference implementation runs as the author's
private tooling and is dogfooded daily. What is here: the full design, the rebuild guide,
dated session handoffs, and the code (Python 3.9+, standard library only, tested). Every
directory in the planned shape is here now, under the roadmap amendments of 2026-10-24
and 2026-11-22:

- `metrics/` — the log, the watches, and the dashboard.
- `lead/` and `bin/bw` — leads, rotation, the guard, and the starter.
- `seats/` — the runner behind `bw seat`: headless argv per runtime, the brief,
  per-directory sessions, caps and stand-ins, the OS sandbox for every seat, usage
  records, and attack-based verification.
- `panel/` — the seat briefs (templates) plus the mechanics behind `bw panel`. The
  moderator stays whatever agent you already run.
- `packs/` — `bw pack export`, the export of the catalog entries marked `"owner": "bw"` in esc's
  `model-seats` pack.

The first tagged release that calls the extraction complete still waits for the last
criterion in [docs/roadmap.md](docs/roadmap.md): one person other than the author has
built the setup from this README and the skills alone.

## What gets installed, and where

Nothing is installed system-wide and nothing runs as a service. A setup edits or creates
a handful of files under your home directory, and `setup/paths.txt` is the single list of
them — the backup and restore scripts read the same file. Credentials are on purpose not
on it: the setup reads them and never writes them, and a backup that copies tokens around
is a liability. In the reference setup the paths are:

<details>
<summary>Every path a setup touches, the dependencies, and backup and restore</summary>

| Path | What lives there | Setup does |
|---|---|---|
| `~/.config/balancewheel/config.json` | seats, state dir, watches | creates from `balancewheel.example.json` (a setup built before `metrics/` was extracted may still have these paths built into its own scripts instead) |
| `~/.claude/CLAUDE.md`, `~/.claude/settings.json` | moderator rules, permissions | appends / edits |
| `~/.claude/commands/`, `~/.claude/skills/` | the panel and seat slash commands; the balancewheel user skills | creates files; `bw setup skills` adds one link per balancewheel skill and leaves your own skills as they are |
| `~/.local/bin/bw`, `~/.local/bin/bw-statusline` | the two commands, linked into the clone | one link each (`bw setup commands`); refuses a file or a link it did not make |
| `~/.agents/skills/` | Agent Skills that Codex CLI and pi read | one link per balancewheel skill (`bw setup skills`) |
| `~/.claude/scripts/` | seat wrappers, guards, driver launcher | creates files |
| `~/.claude/state/` | metrics JSONL, session tables, seat agent dirs, dashboard | creates; grows. The directory is not backed up wholesale — dashboards and indexes rebuild, and seat agent dirs hold credentials — but **the metrics log inside it is**, resolved from your config's `metrics_log`. It is the one thing here you cannot regenerate |
| `~/.codex/config.toml`, `~/.codex/review.config.toml` | default profile, read-only review profile | edits / creates |
| `~/.pi/agent/settings.json`, `~/.pi/agent/models.json` | pi defaults and model pins | edits — *only if pi runs from its default agent dir; the reference setup gives each pi seat its own agent dir under the state dir, so these stay untouched there*. bw reads `models.json` to check a pi lead against `model_limits`, and writes nothing there |
| `~/.codex/AGENTS.md`, `~/.pi/agent/AGENTS.md`, `~/.gemini/GEMINI.md` | each lead runtime's own user instructions | `bw setup instructions` adds a marked block copied from `~/.claude/CLAUDE.md` (backs the file up first; text outside the block stays yours); `bw start` keeps the block current |
| `~/.config/git/ignore` | tool-litter patterns | appends |
| `~/.codex/hooks.json`, `~/.gemini/settings.json`, `~/.gemini/config/hooks.json`, `~/.kimi-code/config.toml`, `~/.pi/agent/extensions` | vendor hook config | *nothing* — listed because [Orca](docs/orca.md), an optional canvas, adds its status hooks here (and to the Claude Code settings and Codex config above, plus pi extensions) on first launch; back up before installing it |
| `~/.cc-switch/settings.json` | [cc-switch](docs/stack.md)'s settings (usage view; optional) | creates, only when absent, before its first launch (`bw setup cc-switch`); refuses to overwrite a file that differs |
| `~/.local/state/balancewheel/panel-reads.json` | the repos you let panel seats read (`bw panel reads add <dir>`); the user's own list | nothing at setup; backed up |
| `~/.local/state/balancewheel/inbox.jsonl` | the asks leads put to you, bw's notices, and your answers (`bw inbox`, `bw answer`); the user's own record | nothing at setup; backed up. Its `inbox-view/` answers files are regenerated from it and stay out |
| `~/.codex/auth.json`, `~/.pi/agent/auth.json`, your secrets file | credentials | reads only; never written, never backed up |

Everything on that list is under your home directory. A repo's own instruction files
(`CLAUDE.md`, `AGENTS.md`, `.claude/skills/`) are not on it: the setup never writes them,
and that is the layer [OpenEscapement](#working-with-openescapement) governs.

**Dependencies** (install and log in yourself; the setup does not do it for you):

- A primary agent: the reference setup uses [Claude Code](https://code.claude.com) with the
  superpowers plugin.
- One or more seat harnesses: [Codex CLI](https://github.com/openai/codex) on a ChatGPT
  subscription, and/or [pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent)
  on Node 22.19 or newer — install it with a manager that pins the tool to its own Node
  (`volta install @earendil-works/pi-coding-agent`), because pi's Node floor moves between
  releases and a plain `npm install -g` binds the copy to whichever Node is active. pi can
  also use the ChatGPT subscription; a Claude subscription through pi bills per token — see
  the rebuild guide.
- An OpenRouter key if you want a cheap metered seat.
- Python 3.9+ (standard library only) for `metrics/` and the tests; git and `gh` for the
  branch-and-PR flow; `sandbox-exec` (ships with macOS) if pi is used as a driver;
  shellcheck optional, for the wrappers.

**Back up first, restore if you want out:**

```sh
setup/backup.sh              # copies every existing listed path to ~/.balancewheel/backups/<UTC stamp>/
setup/backup.sh --dry-run    # shows what would be copied
setup/restore.sh --list      # backups on disk and what each holds
setup/restore.sh             # puts the latest backup back (after backing up the current state first)
setup/restore.sh <stamp>     # a specific one; --dry-run shows the plan
```

The backup reports listed paths that do not exist as "absent"; that is normal and means
the setup either has not created them yet or, as above, keeps that state elsewhere.

**If your setup keeps anything outside that list — an older layout, state in an unusual
place — put it in `~/.config/balancewheel/paths.local.txt`, one path per line.** The backup
appends it to `setup/paths.txt`, so you never have to edit a tracked file to protect your
own machine, and the restore picks it up because each backup carries the list it used.
Check what you are actually covered for with `setup/backup.sh --dry-run` before trusting it.

A restore is reversible because it snapshots the current state before touching anything.
It only restores paths that existed when the backup was taken; a file the setup *created*
is reported and left for you to delete, so nothing disappears that the script did not
first copy. Set `BALANCEWHEEL_BACKUP_ROOT` to keep backups elsewhere.

</details>

## Getting started

**Ask your agent:** "Set up balancewheel from github.com/tensorgroup/balancewheel."
Your agent follows the `bw-setup` skill. You need a primary coding agent, at least one other
vendor's CLI agent that you are logged in to, and a repo to review. The table gives the
sentence for each other skill. To set up by hand, do the "Do it by hand" steps in the
[Quick start](#quick-start).

| Say to your agent | Skill | What it does |
|---|---|---|
| "Set up balancewheel from github.com/tensorgroup/balancewheel." | `bw-setup` | Sets up a review panel on this machine: a backup, a merge plan, the config, the links, and an attack test of each seat. |
| "Set up this directory as a new project with balancewheel and OpenEscapement." | `bw-new-project` | Sets up git, the instruction files, esc, a seat attack in the new directory, and a first panel. |
| "Add a seat to balancewheel." Or change a model, a plan, a lead, or a profile. | `bw-configure` | Changes the config with a backup and a diff, and verifies each changed seat again. |
| "I upgraded &lt;CLI&gt;. Verify the balancewheel seats again." | `bw-maintain` | Verifies the seats after an upgrade, acts on the watches, updates balancewheel, and restores a backup. |

<details>
<summary>Do it by hand</summary>

`bw setup skills` links each skill into `~/.claude/skills` and `~/.agents/skills`:

```sh
bw setup skills
```

```text
bw setup skills: linked ~/.claude/skills/bw-configure -> ~/.local/share/balancewheel/skills/bw-configure
bw setup skills: linked ~/.claude/skills/bw-maintain -> ~/.local/share/balancewheel/skills/bw-maintain
bw setup skills: linked ~/.claude/skills/bw-new-project -> ~/.local/share/balancewheel/skills/bw-new-project
…
```

`bw setup skills --check` prints one `ok` line per link and a `source` line, and exits 0:

```sh
bw setup skills --check
```

```text
bw setup skills: ok ~/.claude/skills/bw-configure
…
bw setup skills: source ~/.local/share/balancewheel/skills
```

To check which skills a runtime loads, see the
[pi section of the reference guide](docs/reference-implementation.md#seat-pi-metamuse-ember-11-via-openrouter).

</details>

Nothing in this repo assumes a particular vendor. The reference setup names its own
choices so you can see a working combination, and its history shows why the model
names live in config: the first seat model was retired by its provider within a week.

### Starting a new project

The setup above is once per machine. Each new repo then needs three things: its own
instruction files, its OpenEscapement governance, and a check that the seats work in
that directory.

**Ask your agent:** "Set up this directory as a new project with balancewheel and OpenEscapement."
Run it from the root of the new project. Your agent follows the `bw-new-project` skill.
It needs esc 0.2.0 or later.

<details>
<summary>Do it by hand</summary>

`skills/bw-new-project/SKILL.md` in the clone is the manual checklist. Do each step in order.
Each step names its command and what a pass looks like. Do not skip step 2 (the merge plan)
or step 5 (the seat attack in the new directory).

</details>

## Using it

- **Work the way you already do, on branches, by pull request.** The reference setup runs
  the [superpowers](https://github.com/obra/superpowers) skill lifecycle in Claude Code:
  brainstorm → worktree → written plan → execute → verify → review → finish the branch. We
  recommend it; it already puts every change in its own worktree and lands it by PR, which
  is the shape the panel and the drivers assume.
- **Review** happens at checkpoints of that lifecycle, not at the end: when a design
  converges, when a plan is written, at code review, and in debugging when the first
  hypothesis fails. Convene the panel, verify what survives, log the record.
- **Drive** when the moderator's budget is the constraint, when a second worker on a
  different subscription can take an independent, well-specified task in parallel, or
  for mechanical work. Start in your primary agent; reach for a driver from there. Match
  driver strength to how well-specified the work is: a weaker model is fine behind a
  written plan, tests, and the panel, and wrong for anything ambiguous. A driver's branch
  finishes like any other: pushed, opened as a PR, reviewed by the panel with the driver's
  vendor excluded.
- **Lead** with `bw lead` in each project's worktree; let rotation move you off a capped
  plan instead of switching tools by hand (see [docs/leads.md](docs/leads.md)).
- **Read the scoreboard** before changing roles. A seat is dropped or demoted on logged
  outcomes over a window, never on one bad review, and every change states what would
  earn the role back.

## Leads and rotation

The full reference for `bw` is in **[docs/leads.md](docs/leads.md)**: switching, what
`bw` detects by itself, containment, autonomy and the guard, `bw start`, quota sources,
question triage, the inbox, the cockpit, and the first-run steps with each seat's login.

## Working with OpenEscapement

[OpenEscapement](https://github.com/tensorgroup/openescapement) (`esc`) and balancewheel
are two layers of the same idea: rules that agents read every session. They divide the
work by *where the rule lives*.

| | Balancewheel | OpenEscapement |
|---|---|---|
| **Governs** | how *your* agent collaborates: moderator rules, seats, drivers, the scoreboard | what an *organization* requires in a repo: policy, paved paths, skills, MCP servers |
| **Writes to** | your home directory: the configuration in `setup/paths.txt`, plus its state directory and backups; and, only when you run `bw pack export --to <dir>`, the catalog entries marked `"owner": "bw"` and the `version` of esc's `model-seats` `pack.json` | the repo: a managed block in `CLAUDE.md` / `AGENTS.md` / `GEMINI.md`, `GOVERNANCE.md`, `.claude/skills/`, `.mcp.json`, and its own `.escapement/` |
| **Installed** | once per machine | once per repo (`esc init`, `esc sync`), from a signed pack the org maintains |
| **Changes by** | a moderator instruction edit that cites the scoreboard | a pack version bump, reviewed as a diff in a PR |

They write the same file in one place only: `bw pack export --to <dir>` rewrites the catalog entries marked `"owner": "bw"` and the `version` of esc's `model-seats` `pack.json`, only when you run it. esc never writes your agent's configuration: nothing
under `~/.claude/`, no wrapper, no credential. What it does keep under your home
directory is its own: a pack cache in the OS cache directory and, if you run its portal,
that data under `~/.escapement/server`. Its one look at agent configuration is a read,
when `esc status` notices a pack-provided skill whose name also exists under
`~/.claude/skills` and reports it as an informational duplicate. Balancewheel's setup
never edits a repo's instruction files.

```mermaid
flowchart LR
    subgraph home["Your home directory: balancewheel"]
        log[("panel log")] --> exp["bw pack export"]
    end
    subgraph escrepo["OpenEscapement"]
        pack["model-seats pack.json<br/>bw's catalog entries"] --> sync["esc sync"]
    end
    subgraph repo["Each governed repo"]
        block["managed block in<br/>CLAUDE.md / AGENTS.md"]
    end
    exp -->|you run it| pack
    sync --> block
    block -->|agents read it| agent["your agent"]
```

**One, the other, or both.** Each works alone; together they close a loop.

- *Balancewheel only.* You want a review panel and a scoreboard for your own agent, and
  there is no org policy to ship. Nothing here needs esc: the moderator rules live in
  your user-level instruction file and go with you to every repo.
- *OpenEscapement only.* An org wants its rules in every repo's instruction files,
  signed and drift-checked. Nothing in esc needs a panel; its model packs carry model
  guidance whoever wrote it, and a repo can be governed before anyone has a seat.
- *Both.* You run the panel, and the policy it justifies (which model holds which seat,
  on what evidence) has to reach more than your machine. The log is the evidence; the
  pack is the delivery. esc's `examples/packs/` already carries model packs for
  Anthropic, OpenAI, and Z.ai, the vendors behind the reference setup's seats, each
  status with its reason and, where it departs from the vendor's own default, the
  condition that would reverse it, and a `model-seats` pack that is this repo's seat
  policy in pack form: seats named by role, the models behind them a dated config
  detail. `bw pack export` regenerates its bw entries and keeps every other byte. The pack needs
  esc 0.2.0 or later. `bw pack export` refuses a pack that still has `pack.yaml`. After an export, do four steps, in
  the order that `bw pack export` prints them. Run `esc render --stdout` in a repo that uses the pack, to check that esc
  loads it. Paste the changelog bullet that bw wrote to `state_dir/packs/model-seats-<version>.md` into esc's
  `CHANGELOG.md`. Commit `pack.json` and `CHANGELOG.md` together in the esc repo. Make a new signed tag on that commit.

**Install balancewheel first, then esc per repo.** That is the recommended order, not a
dependency: neither tool reads the other's state. Balancewheel is the working
environment; esc is what each repo asks of whoever works in it. Your agent reads both the user-level file and the repo's file, and
where a pack rule and a moderator rule disagree on the same subject (which model reviews,
what a review must cover), the pack's rule is the org's call for that repo. Reconcile by
comparing your rule with the managed block after `esc sync`, never by editing the block:
esc reports the edit as drift, `esc status --check` fails the build, and `esc sync`
declines to overwrite the edit until someone forces it. Adjust your own rule, or open a
PR against the pack.

**The hand-off.** Balancewheel's log is the evidence a seat policy stands on, and a rule
pack is the form that policy takes once it applies to more than one person. The
`packs/` directory exports seat policy in esc's rule-pack shape (roles per target kind,
the substance bar, the re-promotion criteria), with the dashboard numbers cited in the
pack's changelog and the version bump reviewed like any policy change. esc's `model-seats` example pack is that policy in pack form today, written by hand;
`bw pack export` now regenerates its bw catalog entries from the log. Once a pack carries the panel protocol as a
skill, keep the pack's copy in each repo and drop your user-level one, so the version
agents run is the signed one.

## Maintaining it

**Ask your agent:** "I upgraded &lt;CLI&gt;. Verify the balancewheel seats again."
Your agent follows the `bw-maintain` skill. To change a seat, a plan, a lead, or a model, say
"Change the model of the &lt;seat&gt; seat." Your agent follows the `bw-configure` skill.
The `bw-maintain` skill also acts on the watches, updates balancewheel, and restores a backup.
An update and a restore each wait for your yes. With `updates.self_update` on (the default), `bw start`
brings in new bw code and skills itself, with no diff and no yes. To review each update first, turn
`updates.self_update` off, or run `bw start --no-self-update` and ask your agent to update balancewheel.

<details>
<summary>Do it by hand</summary>

- **Re-verify by attack after any harness upgrade.** Both directions for drivers (a write
  inside must land; a write to the checkout, including through a symlink, must be
  refused) and the read-only checklist for seats. An upgrade is the one thing that can
  silently loosen a guard.
- **Log every panel**, with the findings themselves, not just counts — the watches and
  the dashboard are only as honest as the records. Verdicts come from the moderator's
  code check, never model self-report.
- **Act on the watches.** They are printed after each panel: triage in-panel when
  findings bloat, re-verify a sample when nothing was refuted, consider dropping a seat
  that has stopped contributing. Roster changes are a human decision.
- **Keep temp files out of the checkout.** Wrappers reset `TMPDIR` to a private scratch
  directory; the guide's "Temp-dir hygiene" section says why and what to ignore.
- **Date the docs.** Each doc's preamble says when it was written and what changed
  since; session handoffs under `docs/handoffs/` are point-in-time and the owning doc
  wins when they disagree.
- **Run the tests** from the repo root: `python3 -m unittest discover -s tests -v`. They
  cover `metrics/` and exercise the backup and restore scripts against a temporary home.

</details>

## License

[Apache-2.0](LICENSE). Copyright 2026 Tensor Group, LLC and William Zajac; the `NOTICE` file carries the attribution that downstream copies must keep.

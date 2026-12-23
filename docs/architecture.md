# Balancewheel — Architecture

*A multi-model review panel with a win-rate scoreboard. Written 2026-08-26 from a
working private implementation; paths and names below are the reference setup's.
Seat names refreshed 2026-09-11 when the Codex seat changed model generation; seat B's
runtime updated the same day (pi since 2026-09-03, OpenCode before). Driver mode added
2026-09-15, separating the read-only seat guarantee from writable vendor failover;
extended 2026-09-16 to same-vendor cheaper tiers, with the harness-billing and
first-party-harness containment notes. The OpenEscapement hand-off corrected the same
day: the two tools' scopes are stated, and the `model-seats` pack shipped in esc's
examples that evening, keyed by seat with the models as a dated roster; the same-vendor
blind seat and the on-demand seat pattern, in the reference roster since 2026-09-02,
are documented in the architecture table below for the first time. Updated 2026-09-21: the
shared brief became a pre-built, cached artifact every seat starts from (protocol step 1),
with the finding that resuming a session is not a cache, and the stand-in rule for a seat
whose subscription window is exhausted. Updated 2026-10-24: leads and rotation — the lead is
the moderator; a project's profile may make a non-primary vendor's agent the default lead,
which narrows "driver mode is failover, not promotion" to drivers outside a profile.
Updated 2026-10-25: Orca named as a canvas, and canvas control channels added
to what a sandbox must deny (`docs/orca.md`). Revised 2026-10-25: the lead's autonomy and
the `bw guard` broker, with the trust boundary it rests on ("Leads, profiles, and rotation").
Updated 2026-10-26: the registry and the cockpit as derived, read-only views.
Updated 2026-11-11: reserved seats (the expensive top-tier model, held for deep panels and
stuck debugging) and seat C on the vendor's default-tier model.
Revised 2026-11-22: Orca is optional; bw opens a Terminal tab unless `canvas` is `orca`.
Updated 2026-11-23: `bw panel` runs the mechanical half of the panel protocol; the lead keeps
the judgment (see "The panel protocol"). Updated again 2026-11-23 after the review fixes: a
worktree has up to three open panels and one running job, and bw fails work that no job holds.
Updated 2026-11-24: `packs/` is shipped, not planned. Updated 2026-11-27: seat B is
"flash" (DeepSeek V4.1 Flash), which replaced the GLM seat "ox"; "ember" (Muse Ember 1.1) replaced it
on 2026-12-22.
Updated 2026-11-28: `packs/` edits the bw-owned entries of `pack.json`.
Updated 2026-11-29: two lessons on the moderator's own setup (its instruction file, and how many
subagents it runs). Updated 2026-12-05: a lesson on where each instruction loads, and how the
panel fits the vendor's newer single-loop guidance. Updated 2026-12-22: `medium` effort in both
panel tiers, the reserved seat as the second opinion when in doubt, and leads that take turns. Also
2026-12-22: model limits ("Who made a model, and who runs it").*

## The problem

Frontier coding agents are single-provider by session: Claude Code cannot route its
subagents to OpenAI or OpenRouter models (per-agent provider routing is a
[long-open feature request](https://github.com/anthropics/claude-code/issues/38698)).
But the most valuable second opinion is one from a *different* model family — different
training, different blind spots. Existing answers are unsatisfying: MCP middle layers
go stale, router proxies translate prompts lossily and fight vendor auth policies, and
switching your whole workflow to a multi-provider harness forfeits your primary
agent's ecosystem (skills, instruction files, subscription pricing).

The insight that unlocked it: **every major vendor now ships its own repo-aware CLI
agent.** You don't need one harness that speaks to every model. You need your primary
agent to treat the other vendors' agents as *peer seats* — and a protocol that turns
their disagreement into signal instead of noise.

## Architecture: three peers, one moderator

| Role | Runs as | State |
|---|---|---|
| Moderator / orchestrator | Primary agent (Claude Code session) | its own transcript + instruction files |
| Seat A ("astra") | Codex CLI headless (`codex exec -p review`), pinned model, read-only sandbox | Codex session store (resumable) |
| Seat B ("ember") | pi headless (`pi -p --tools read,grep,find,ls,bash -e guard.ts`), pinned OpenRouter model, in-process read-only guard | JSONL session file chosen by the wrapper (resumable) |
| Seat C ("opus"; "fable" when reserved) | the moderator's own vendor CLI, headless, in a fresh session with none of the moderator's conversation; write tools disallowed plus a pre-tool guard | the CLI's own session store (resumable) |

Seat C is the **same-vendor blind seat** (added to the reference roster 2026-09-02):
the moderator's model family run without the moderator's context, so its round-1
agreement is an independent signal rather than an echo. It is scored as a peer, and
the moderator must not favor it: its findings are verified with the same rigor and
logged under its own seat id, never folded into the moderator's verdict. A seat can
also be **on demand** rather than default: the reference roster dropped a second
same-vendor seat from the default panel on scoreboard evidence (one unique catch in its
first thirteen findings, and the log's only refuted finding) and convenes it only for
high-stakes targets, with a stated re-promotion criterion (five consecutive panels with
at least one confirmed unique catch). A seat can also be **reserved**: the most capable
model a vendor offers, held out of every default panel because of its price and convened
only for a deep panel or debugging that is stuck (a failed first fix, a recurring bug, or
seats that still disagree after cross-examination), each run recording its reason. Since
2026-11-11 the reference roster runs the same-vendor blind seat on the vendor's
default-tier model and keeps the top-tier model as a reserved seat. The top tier costs
twice as much per token, and in the reference user's panels a cross-vendor planning seat
added more than the more expensive same-vendor model did. The reserved seat is scored like
every other seat, so its runs show whether the escalation earns its price; logged
catches the default seat missed on the same targets would reverse the change.
Cross-examination is capped at two rounds, and
each seat at a wall-clock cap (twelve minutes standard, thirty for a deep tier): a seat
that does not return is logged as absent and the panel proceeds; a timeout never
changes the roster.

Each seat is wrapped in a ~60-line shell script with a uniform interface:

```
seat.sh [-b] [-r] [-d dir] "prompt"   # -b: start a new session from the pre-built brief
                                      # -r: resume this directory's saved session
```

Wrapper responsibilities: self-source credentials, absolutize the target dir, run the
CLI with `TMPDIR` pointed at a private scratch directory (vendors extract temp native
libs into `$TMPDIR`, and some agent sandboxes set that to the checkout — never let
it litter one), recover and persist the session id per target directory, and
append a usage event to the metrics log. That's the whole integration surface — no
SDKs, no proxies.

**Read-only is load-bearing.** These are autonomous agents with write-capable tools
pointed at a live checkout. Codex gets `sandbox_mode = "read-only"`; the pi seat
gets a tool allowlist with no write/edit tool plus an in-process `tool_call` guard
that admits only single read-only bash commands (a command-line glob allow-list, the
previous runtime's mechanism, let `git log | tee x` through). Verify by
attack, not by docs: ask each seat to create a file, on both fresh and resumed
sessions, and confirm refusal before trusting it.

### Leads, profiles, and rotation

The agent the user works in is the **lead**, and the lead moderates every panel it convenes
(the panel record names it: `moderator`). A **profile** orders a project's leads; when the
current lead's plan is capped, `bw lead` stops it, hands the worktree to the next eligible
lead, and returns to the preferred one after its cap resets. Decisions are a pure function
of quota, caps, and time (`lead/rotation.py`); thresholds are on *remaining* quota. Leads
are contained like drivers, by their own sandbox or by `bw sandbox` after an attack-verified
pass; leads never share a worktree (an inherited lock). Design and amendments:
`docs/superpowers/specs/2026-10-24-profiles-lead-rotation-cockpit-design.md`. Where the
user watches leads is a canvas's job, not balancewheel's: a Terminal tab by default; Orca is one option
(`docs/orca.md`), hosting `bw lead` panes; a canvas is also a host that a contained process
could ask to run commands, so every sandbox denies its control channel.

**Autonomy and the guard.** A lead's permission prompts are a per-lead `autonomy`, not a
property of the runtime: Claude Code and Codex use their own classifiers (`native`), and
where a runtime has none, `bw guard` supplies rules. The guard is a **broker inside `bw
lead`** (outside the sandbox) and a thin client in the runtime (a pi extension, an agy
hook). The trust boundary is that the client forwards the raw tool call over a socket the
lead cannot write or rebind, with a per-session token, and the broker alone normalises it,
decides, and writes the evidence; a lead can send requests but can neither answer them nor
change the code that answers. The broker starts in shadow (it logs the decision it would
make and allows). `bw guard review` turns that log into right/wrong marks. As of 2026-11-23, a
gate at lead start promotes a profile to acting when six conditions hold (marks, a judge model, an
eval pass, an attack pass, an interactive check, a cooldown), and demotes it by itself when the
evidence turns. With no judge model it stays in shadow. In acting the rules decide first, and a
judge failure never makes a call weaker than the rules' own decision. The guard watches calls; it is not an execution boundary, which stays the
sandbox's job. Design: `docs/superpowers/specs/2026-10-25-bw-guard-design.md`.

**The registry and the cockpit are derived, read-only views.** `bw registry` writes a snapshot
of what config wires together (tools, plans, models, seats, leads, profiles, projects, and the
edges between them, each node with a health), and `bw cockpit` serves it with the metrics log,
the quota snapshots, and cc-switch's usage rows as five tabs on a loopback-only page. Neither
holds state of its own: delete the registry and it is rebuilt, and the cockpit has no write
endpoint (answers go through `bw answer`). Its trust model is that a lead can reach neither
the page (its sandbox denies the port, and the one-time token never reaches it) nor cc-switch's
database (a bw-owned sealed copy is read instead, which every sandbox denies). A number a source
did not report is "unavailable", never 0, so a missing reading cannot look like a good one.
Pure seat and lead numbers live in `metrics/summary.py`, shared with the static dashboard.

### Seat mode and driver mode are different things

The read-only guarantee above is scoped to **seats**. The same vendor CLIs can also be
run as a **driver** — the agent actually doing the work — and that mode is deliberately
writable. Keeping the two labelled apart matters, because they are contained by
different mechanisms and only one of them is scored.

| | Seat mode | Driver mode |
|---|---|---|
| Purpose | Review, blind and independent | Do the work |
| Writes | Never; enforced by sandbox + guard | Yes, by design |
| Contained by | Tool allowlist and read-only sandbox | A dedicated worktree as the only writable root |
| Target | The live checkout, read in place | A throwaway branch off the integration branch |
| Metrics | Logged and scored against verified findings | Not scored — it is not making review claims |

Driver mode exists for one reason: **the moderator's capacity is a single point of
failure.** When the primary agent's budget runs out, the work stops even though two
capable peers are sitting right there, already repo-aware and already paid for. Vendor
failover keeps the pattern working on the day it would otherwise be most useless.

This is a fallback, not a promotion: the moderator stays primary, and a driver seat
never reviews its own output — that would collapse the blind-round rule the whole
protocol rests on. When a driver has written the code, the panel that reviews it
should run with that vendor's seat excluded, or with the finding treated as
self-assessment and marked accordingly.

Containment moves with the mode. A seat is safe because it *cannot* write; a driver is
safe because the only thing it can write is a scratch worktree, never the checkout the
author is working in. Two traps found by attacking it rather than reading docs: a
sandbox may refuse a writable root that merely *contains a symlinked path component*
(failing every command, not just the ones crossing the link), and basing the worktree
on a remote branch that the local one is far ahead of will hand the driver a stale tree
without any error at all. Test both directions — that writes inside the worktree
succeed, and that writes aimed at the real checkout, including through any symlink the
setup created, are refused.

A driver need not be a different vendor. The cheapest failover is often the primary
vendor's own smaller tier through the same first-party harness, tried before leaving the
vendor at all. Two things decide *which harness* runs a given model, and neither is about
capability. First, billing: a subscription that covers a vendor's own CLI at a flat rate
may bill the same models per token when they are reached through a third-party harness
(the Claude subscription does exactly this since April 2026, while the OpenAI one
explicitly endorses third-party use), so a peer harness that is the right choice for one
vendor's models is the API bill by another name for another's. Second, containment: a
first-party harness inherits the user's own permission grants, which are usually broad
enough to reach the live checkout from inside the worktree, and a harness with no sandbox
of its own will simply do what it is asked, checkout included. The first needs per-launch
deny rules on the checkout path plus the harness's own command sandbox; the second needs
the operating system's sandbox wrapped around the whole process. Only then is the
worktree a boundary rather than a suggestion — and, as with everything else here, the
proof is an attack in both directions, not the settings file.

### Who made a model, and who runs it

An open model has a maker and a host. OpenRouter sends one model id to many hosts, so a model id
says nothing about where a prompt goes. `model_limits` in the config limits both, and bw enforces it
where it controls the request:

- **The host limit is a closed list.** bw sends OpenRouter an `only` list of host slugs, and OpenRouter
  enforces it. bw does not send an `ignore` list, because a host that OpenRouter adds later would pass one.
- **The table is data** (`metrics/model_origins.json`). It records the country of the parent company, because
  OpenRouter lists several China-based groups under Singapore. An unknown host is left out, and an unknown
  maker is refused.
- **A limit fails closed.** When no allowed host serves the model, the call fails, and bw's line names the key.
- **bw limits what bw sends.** A seat, the guard's judge, and triage are inside the limit. The one
  exception is a Claude model on pi, which bw refuses or warns about. A lead runs on the
  user's own login and settings, so bw checks it and cannot enforce it. A company's home country says
  nothing about where its data centre is.

[leads.md](leads.md#limiting-models-and-hosts) has the keys and the checks.

## The panel protocol

**Where it sits.** The panel is not a separate workflow; it is a set of checkpoints inside
the one the moderator already follows. The reference setup uses the
[superpowers](https://github.com/obra/superpowers) skill lifecycle — brainstorm → worktree →
written plan → execute (often via subagents) → verify → request review → finish the branch
— and convenes the panel at four of its seams: when a design converges (before the spec),
when a plan is written (before approval), at code review (in the same parallel batch as
any single-model reviewers), and in debugging when the first hypothesis fails. Two
consequences shape the rest of the design: feature work already lives on a branch in its
own worktree and lands by pull request, so a driver's worktree is the same shape the
lifecycle already expects and its branch finishes the same way; and review targets are
usually a branch diff or a plan file, which is what the brief points at.

1. **One shared brief.** The moderator frames the target (a branch diff, a plan file,
   a design question), the stack, the focus dimensions, and the required output shape
   (findings with file:line and severity; "no significant findings" allowed).
   **The code context is built once, not discovered per seat.** Left alone, a fresh seat
   spends most of its first round surveying the repository before it reads the change —
   and every seat does it again, every panel. So the wrapper can prepend a pre-built
   *seat brief* to a new session: the head of the project's instruction file, the diff
   against the merge-base (uncommitted edits included) with its stat, untracked files,
   and the likely callers of each touched file, followed by a reading rule — open a file
   only to verify a claim, follow a caller, or read what the task names; don't survey.
   It is generated once per (directory, base, HEAD, working-tree diff) and cached, so
   every seat gets the same bytes. That keeps round 1 blind: the brief is the
   moderator's framing of the target, not another seat's output. A plan or design target
   gets the orientation with no diff section.
2. **Round 1 — independent.** Both seats run in parallel with the same brief and no
   sight of each other. Independence first: agreement between blind reviewers is the
   strongest signal the panel produces. Each seat gets a hard wall-clock cap, enforced
   by its wrapper rather than by the moderator's tool timeout (the reference setup uses
   12 minutes by default and 30 in a *deep* tier — opted into for an unresolved dispute, a
   high-stakes area, or on request. The deep tier adds time and the reserved top-tier seat;
   it does not raise effort. Every seat stays at its configured effort, `medium` in the
   reference setup, unless its config names a `deep_effort`). A
   seat that misses the cap is recorded as *absent* on that panel and excluded from its
   per-seat counts, and the panel proceeds on the seats that returned. One slow run
   never blocks a review, and never changes the roster — that stays with the metrics
   loop below.
3. **Round 2 — targeted cross-examination.** Only where seats disagree, or a
   load-bearing finding looks shaky, the moderator relays the *specific claim* to the
   other seat's resumed session: "the other reviewer claims X at file:line — verify
   against the code and agree or refute with evidence." Whole-transcript relays are
   banned; they invite rhetoric. Rounds are capped; convergence is not required.
4. **Moderation with a substance bar.** A challenge earns a rebuttal round only if it
   disputes facts, behavior, or severity with concrete evidence ("what breaks,
   where"). Wording, style, and degree-of-certainty objections are dismissed by the
   moderator without relay — and logged as disputes scored against the challenger.
   Per-seat conduct rules live in the instruction files and are tuned from the
   scoreboard (see below).
5. **Verification gate.** The moderator verifies every surviving finding against the
   actual code before reporting. Seats have no authority — they generate hypotheses;
   the code decides. Output: consensus findings (verified), disputed findings with
   the moderator's ruling and reasoning, and each seat's unique catches, attributed.
6. **Mandatory outcome logging.** The moderator appends a structured record (below).
   A panel that isn't logged didn't happen, as far as tuning is concerned.

**Who does what (since 2026-11-23).** The protocol splits into mechanics and judgment.
`bw panel` does the mechanics. It renders one brief per checkpoint from templates, runs round 1
(blind, in parallel, each seat capped), merges and groups the findings, counts them, relays one
disputed claim on request, and builds and validates the record. The lead does the judgment. It
convenes the panel at its checkpoints, verifies each finding against the code, applies the
substance bar, rules on disputes, logs the verdicts, and tells the user in three lines. The
lead and `bw` talk through files only. The lead writes a request file. `bw` writes a
`status.json` and a `next.md` (the moderator's steps for that panel) into a read-only view
under `inbox-view/<worktree key>/panels/<panel id>/`, and each response to
`inbox-view/<worktree key>/panels/responses/<request id>.json`. A panel has the states
`queued`, `running`, `ready`, `logged`, and `failed`. A worktree has up to three open panels
and one running job. A panel runs at most one agy-runtime seat. The lead cannot read the panel work dirs (raw seat
output stays out of its reach, so a relay stays claim-only); it reads only its view. A panel
that fails before its seats start still logs, with every roster seat absent. The user does not
type `bw panel` in normal use.

## The metrics loop

Append-only JSONL, two event types:

```jsonc
{"type": "usage", "seat": "ember", "mode": "resume", "dir": "...", "duration_s": 87, "ok": true}
{"type": "panel", "target": "PR #123 diff", "seats": ["astra", "ember"], "rounds": 2,
 "immediate_agreement": false,
 "findings": {"astra": {"total": 4, "confirmed": 3, "refuted": 1},
              "ember": {"total": 5, "confirmed": 5, "refuted": 0}},
 "disputes": [{"summary": "...", "challenger": "astra",
               "proposals": {"ember": "...", "astra": "..."},
               "winner": "ember", "reason": "..."}]}
```

`confirmed`/`refuted` are the moderator's *code-verification verdicts*, not
self-reports — this is the ground-truth accuracy signal per model. A generator script
renders the log into a static dashboard: usage share per seat, immediate-agreement
rate, and a per-model scoreboard — findings, confirmed rate, challenges raised,
disputes won, win share — plus a table of recent disputes with both proposals and the
ruling.

**The loop closes as governance.** When a seat shows a high challenge count with a low
win share, its policy is tightened *as a versioned instruction change with cited
evidence and explicit re-promotion criteria*. Real example from the reference
implementation: one seat repeatedly challenged wording while conceding substance; it
was scoped to code review only (its confirmed-finding rate was perfect — the problem
was dispute conduct, not competence), its challenges now require a substance bar, and
the policy states the reversal condition (≥10 logged disputes with >50% win share).
That policy is exactly the kind of artifact
[OpenEscapement](https://github.com/tensorgroup/openescapement) ships as a signed rule
pack, rendered into a repo's instruction files and versioned like any other policy
change. esc's `examples/packs/model-seats` is this policy generalized: seats named by
role, the substance bar, mandatory logging, evidence-cited demotion with re-promotion
criteria, and the models behind the seats as a dated catalog roster rather than a rule.
`packs/` (`bw pack export`) is the export step that regenerates its bw catalog entries from the log. The seam between the
two is scope, not files: balancewheel configures the user's own agent under the home
directory, esc governs the repo, and a pack rule wins over a moderator rule in the repo
it is synced into (the README's "Working with OpenEscapement" section).

## The knowledge layer

The panel gets sharper when seats and moderator can consult accumulated project
knowledge. Rules that keep that sane:

- **Markdown in git is the only canonical store** — decision records (ADRs), specs,
  and guides are ordinary reviewed files. Databases never hold the only copy of
  anything.
- **Search indexes are derived and disposable**: a local SQLite index (FTS5 keyword +
  embedding cosine, fused by reciprocal rank) over the repo docs plus mirrored
  external sources (issue trackers, meeting notes, chat) — each mirrored *as
  markdown* first, then indexed. Delete-and-rebuild is always safe.
- **A per-repo, dependency-free variant** (stdlib SQLite FTS5 only, no keys) ships in
  the repo itself so every contributor gets search without any of the private
  sources.

## Lessons learned (the expensive ones)

- **Session continuity beats context stuffing.** Resumable per-directory seat
  sessions let cross-examination reference earlier rounds without re-briefing, and
  vendors' own stores (Codex sessions, pi session files) are more reliable than any
  bridge you'd build — and a store the wrapper can *address* (pi's `--session <path>`)
  beats one it has to scrape (OpenCode's SQLite by directory).
- **…but resuming is not a cache.** The tempting fix for "every review re-reads the
  repo" is to resume the last session instead of starting fresh. It doesn't save what
  it looks like it saves: a resumed session re-sends its whole transcript, and once the
  vendor's prompt cache has expired — minutes to an hour — that history is billed (or
  drawn from a subscription window) at full input price again, so resuming yesterday's
  review can cost *more* than a fresh read. It also spends the blind first read, and
  with one worktree per branch a per-directory session rarely exists anyway. Use
  continuity for cross-examination inside the cache window; shrink the fresh read with a
  pre-built brief instead.
- **A capped seat gets a stand-in, not a gap.** When a seat's subscription window runs
  out, a same-vendor cheaper tier can take the seat for that stretch, run through the
  same wrapper, recorded under *its own* seat id (the capped seat marked absent with the
  reason), so the scoreboard never credits one model with another's findings. Thinking
  depth is most of what a reasoning seat draws, so give every seat an effort setting in
  its wrapper, and use `medium` for all of them, set explicitly (a vendor default can be
  higher). When a `medium` answer leaves doubt, ask the reserved top-tier model at `medium`
  before you raise any effort (since 2026-12-22). A different, stronger model gives a second
  opinion; the same model at a higher effort mostly gives the first one again. Raise effort
  only for a stated need, and record the reason with the run.
- **Stealth/preview models are load-bearing quicksand.** Pin them in one config line
  you expect to change; never bake them into interfaces.
- **Vendor CLIs churn.** A profile format broke mid-build; a config table silently
  became "legacy." Wrappers isolate the blast radius to one file.
- **Model personality is a governance problem, not a prompt problem.** Politely
  asking a model to stop litigating nits does little; a moderation rule that dismisses
  non-substantive challenges *and scores them* changes the economics.
- **Blind first rounds are non-negotiable.** The one time seats see each other's
  output before writing their own, you've built an echo chamber with extra steps.
- **The moderator's instruction file decays into a changelog.** Every seat change, quota
  workaround, and model swap left a dated rule behind, until the user-level file was twice
  the size of its live rules and some rules contradicted others. The current model generation
  follows instructions closely, so a stale or shouted rule (all capitals, "MUST") is followed
  too, not ignored. Keep that file to the rules in force, each stated plainly with its reason.
  Move the history to a decision log the file points to. Drop rules that restate what the
  agent or its settings already do.
- **More reviewers is not more review.** The reference setup once ran several review
  subagents in parallel on every change, beside the panel. Same-vendor subagents with
  overlapping briefs mostly repeat each other, cost tokens and time, and make the agent's
  choice of which one to call less reliable. The vendor's current guidance agrees: use a
  subagent for parallel independent work, a wide search, or a fresh unanchored review, and do
  small or sequential work in the main session. Keep one same-vendor reviewer and let the
  panel's other vendors supply the independent reads.
- **Put each instruction where it loads only when it is needed.** An always-loaded file (a
  `CLAUDE.md`, an `AGENTS.md`) costs context in every session and is followed less well as it
  grows; Anthropic's Claude Code docs suggest under 200 lines. Keep facts the agent always needs
  there, as an index to the docs. A procedure goes in a skill, which loads when it runs. A rule
  for some files goes in `.claude/rules/` with a `paths:` list, which loads when a matching file
  is read or edited; agents on other vendors do not load that folder, so the always-loaded file
  tells them to read it. A rule that must hold every time goes in a hook or CI, because an
  instruction is only a reminder. This repo follows that split: its same-commit rules are in
  `.claude/rules/`, and a pre-commit hook runs the privacy check.
- **One agent loop is the default; the panel is the exception it allows.** Anthropic's
  October 2026 guidance for agents on its platform found that one agent with skills usually beat
  a set of specialist subagents on quality, cost, and latency, because each handoff loses
  detail. It keeps subagents for verification, parallel work with fresh context, and isolation.
  A panel seat is all three: an independent read, in parallel, that must not see the lead's
  context. So the lead stays one loop, and seats are not specialists split off from it.

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Balancewheel is a **public repo for a moderated multi-model review panel whose reference
implementation is private**. It holds the design, the decision log, the extraction roadmap,
and the setup a new user follows to build their own panel. The working implementation runs
as the author's personal user-level tooling *outside* this repo and is being dogfooded;
nothing is copied in from it. Code lands here as a clean-room rewrite (see "Before a release").

That split is the reason the privacy firewall below is not a formality: **everything here is
world-readable**, and the thing it describes lives in someone's home directory.

There is now code (extraction started 2026-09-03; the roadmap records the amended gate).
Python 3.9+ standard library only; no packages to install. Run the tests from the repo root:

    python3 -m unittest discover -s tests -v

The suite includes seeded randomized tests (`tests/test_fuzz_*.py`). `BW_FUZZ_SEED=<n>` replays a
run and `BW_FUZZ_ITERATIONS=<n>` sets its length (default 300). CI pins the seed to 20261127 on
pull requests and runs a weekly job with a new seed and 5000 iterations. Run
`python3 tests/privacy_check.py` before a commit; it keeps private terms only as SHA-256 digests
(`--hash TERM` makes one). Maintainer skills for the docs, the privacy check, and the tests are in
`.claude/skills/`; `skills/` holds the user skills.

`metrics/` holds the config loader, the JSONL store (the only reader/appender), the roster
watches, the logger CLI, the dashboard generator, and `summary.py` (the pure seat and lead
numbers the dashboard and the cockpit share). `lead/` holds leads and rotation:
project resolution, the pure rotation decision, per-plan quota (one snapshot per source, an
arbiter that picks the windows and the pools apart) and caps, `bw sandbox`
profiles and containment records, handoffs, task worktrees (`lead/taskworktree.py`: make, resume, sweep), the private homes of contained
Codex and agy leads (`codexhome.py`, `agyhome.py`: one agy home per worktree, rebuilt at each start),
runtime adapters, and the runner behind
`bin/bw` (`bin/bw-statusline` records Claude quota). `cockpit/` is `bw cockpit`: a loopback-only,
read-only server (`server.py`), its JSON views (`views.py`), and one vanilla-JS page (`page.html`). The starter is spread over `start.py`
(`bw start`), `bgchecks.py` (the lead checks it does not wait for), `startview.py` (its summary for the lead, `start.md`), `updates.py` (tool versions and parallel updates), `locks.py` (per-runtime
locks), `verify.py` (re-verification on a pool), `orca.py` and `sqlite_ro.py` (Orca presence,
sealed-copy settings, and its quota snapshot), `probes.py` (OpenRouter's key endpoint and the
refresh that runs the probes with one Orca read; agy awaits its shape), `improve.py` (`bw improve`, suggestions from how the user works), `inbox.py` (leads' asks
as files, bw-owned `inbox.jsonl`, the answers-only view), `ccswitch.py` (`bw setup cc-switch` and the sealed-copy usage reader), `registry.py` (`bw registry`, the derived graph), `checks.py`, and `proc.py`
(the one shell-out helper modules take as `run=`). `tests/attack/lead_containment.sh`
attack-tests a lead runtime (spends model quota; not part of `unittest discover`).
`lead/guard/` holds `bw guard`: the broker, the lexer and rules, the thin clients (`pi_guard.ts`;
`hook.py` for agy and Kimi, run through `hook.sh`, which fails closed when `hook.py` dies), the evidence record, review, and verification; `tests/attack/guard_attack.sh` attacks it
(also spends model quota). `seats/` holds `bw seat`: the adapters (`adapters.py`), the brief
(`brief.py`), sessions and caps (`sessions.py`, `caps.py`), one run (`run.py`), verification
state and the attack judge (`verify.py`, `judge.py`), a kimi seat's generated config (`kimiconf.py`),
seeded files in a seat home (`seed.py`), a seat's own login (`login.py`), and the command line (`cli.py`);
`tests/attack/seat_readonly.sh` attacks it (also spends model quota). `panel/` holds `bw panel`:
the seat briefs (`templates/`, `render.py`), the worker that runs round 1 (`run.py`), merging
and counts (`merge.py`), the record (`record.py`), state and the lead's view (`state.py`), request
files (`channel.py`), the service with its watchdog (`service.py`), and the command line (`cli.py`);
`packs/` holds `bw pack export` (`export.py`). `bin/bw-panel-wait` is the wait helper a lead runs, and `lead/protocol/panel.md` is the lead's
instruction text. `bw` must run from a checkout no lead edits. `tests/fixtures/` are synthetic — keep
them that way (privacy firewall). Commits use a lowercase summary with a `feat:`/`fix:`/
`test:`/`docs:` prefix.

Sibling project: [OpenEscapement](https://github.com/tensorgroup/openescapement)
(esc). Division of labor: balancewheel is the collaboration pattern that *generates and
justifies* seat policy; esc *ships* policy into a repo as a signed rule pack. The two
live at different levels. They write the same file in one place only: `bw pack export --to <dir>`
rewrites the catalog entries marked `"owner": "bw"` and the `version` of esc's `model-seats` `pack.json`,
and only when the user runs it. Otherwise balancewheel's setup writes only
under the user's home directory (`setup/paths.txt`, plus its state dir and backups); esc
writes agent-readable files only in a repo and keeps just a pack cache and portal data
under the home directory. esc ships `examples/packs/model-seats`, this repo's seat policy in
pack form (seats by role, models as a dated config detail); `packs/` here is
that export step, not the pack itself. The README's "Working with
OpenEscapement" section owns the install order and the reconcile rule.

## The docs and what each one owns

- `README.md` — the pitch, the six core ideas, an outline of how it works, the plan,
  the sentence to give your agent for each task, with the manual steps in a collapsed block,
  and the use/maintain outline. It
  is the entry point a second person builds from; details stay in `docs/`.
- `docs/leads.md` — the full `bw` reference (leads and rotation, the guard, `bw start`, quota,
  triage, the inbox, the cockpit, first-run steps and seat logins). The README keeps only the
  Quick start and the everyday commands, and links here.
- `docs/start/` — the public, interactive guide linked from the README (GitHub Pages): a panel
  you can step through, the Quick start with real `bw` output, rotation, and the scoreboard.
  Hand-written and self-contained. **Its terminal output is copied from real runs; update it
  (and the README's Quick start) in the same commit as any change to what those commands print.**
  `preview.png` is a screenshot of its panel section.
- `docs/architecture.md` — the design write-up: problem, three-peers/one-moderator
  topology, the panel protocol, the metrics loop, the knowledge layer, lessons learned.
- `docs/reference-implementation.md` — the working example with tools, versions, and
  models named. It is a *rebuild guide* (the settings that took debugging, the traps,
  a verification checklist), deliberately **not** a dump of the private setup.
- `docs/stack.md` — every tool used, planned, retired, or evaluated, and why; update it in
  the same commit as any change of tool.
- `docs/orca.md` — Orca, an optional canvas: what it does versus what
  balancewheel does, what we stopped building because of it, the spike's findings, and the
  integration rules `bw` and setup enforce.
- `docs/roadmap.md` — dogfooding goals, the four extraction criteria, the planned
  directory shape (`seats/`, `panel/`, `metrics/`, `packs/`), and non-goals.
- `docs/usage-map/` — the public, interactive usage map linked from the README (served by
  GitHub Pages from `/docs`): who takes part, their journeys, and the parts each step
  touches. `infra.js` is hand-written; `data.generated.js` is generated and committed.
  **Regenerate it in the same commit as any change to a `bw` command, a module (`lead/`,
  `lead/guard/`, `metrics/`, `cockpit/`), a runtime adapter, `balancewheel.example.json`,
  the config keys, or `setup/paths.txt`:** run `python3 docs/usage-map/generate.py` and
  commit the result. Update `infra.js` in the same commit when a journey or a planned item
  changes or ships.
- `CHANGELOG.md` — what each tagged version pins and what moved between versions. A version
  here is a contract (config and log schemas, `setup/paths.txt`, the user skills), not a
  download: there is nothing to install, so semver applies to those interfaces, not to the
  prose. Add to `[Unreleased]` in the same commit as any change that moves one of them.
- `docs/handoffs/YYYY-MM-DD-topic.md` — a session record: what changed and why, the
  issues that cost time, what was deliberately left alone, and where to pick up. Point-in-time
  by nature, so it is never the source of truth — when a handoff and an owning doc disagree,
  the owning doc wins.

Docs are dated in their preamble ("Written 2026-08-26 …") and reference specific
tool versions; when updating one, update the date and note what changed since.

## The design in one paragraph

A primary agent (Claude Code) acts as **moderator**; other vendors' own repo-aware CLI
agents (Codex CLI, pi) run as **enforced read-only peer seats**, each behind a
~60-line shell wrapper with a uniform `seat.sh [-b] [-r] [-d dir] "prompt"` interface and
per-directory resumable sessions. Protocol: one shared brief → blind parallel round →
targeted cross-examination of *disputed claims only* (specific claim relayed, never the
whole transcript; rounds capped) → moderator applies a substance bar to challenges →
moderator verifies every surviving finding against the code → a structured `panel`
record is appended to an append-only JSONL log. A dashboard renders per-seat win share
and confirmed-finding rates, and seat-policy changes must cite those numbers and state
re-promotion criteria.

## The standing goal

Working with balancewheel gets easier, faster, and better the more it is used. Prefer the change
that removes a step for the user, and record what a feature does in a form `lead/improve.py` can
learn from.

## Constraints that shape every change here

- **Privacy firewall.** No personal paths, secrets layout, private data sources, or
  employer/client/project references may land in this repo. Migrating files from the
  private implementation is forbidden; anything that lands here is a clean-room
  rewrite. Existing docs describe the reference setup generically for this reason —
  keep it that way.
- **No preview/stealth model ids in interfaces.** Models are a one-line config detail
  expected to change (the original stealth seat model was retired within weeks). Pin
  them in config; never bake them into interfaces, schemas, or names.
- **Read-only seats are load-bearing.** Any seat design must be verified by attack
  (ask it to write a file, on fresh *and* resumed sessions), not by reading vendor docs.
- **Blind first rounds and claim-only relays are non-negotiable** — the two protocol
  rules whose violation produces an echo chamber or rhetoric instead of signal.
- **Markdown in git is the only canonical store**; search indexes are derived,
  disposable caches. The knowledge layer is out of scope for v1.
- **Non-goals:** not a router/proxy (no request interception or prompt translation),
  not a harness replacement (the user's primary agent stays primary), not a hosted
  service.
- **Verification verdicts come from the moderator's code check, never model
  self-report** — that is the ground-truth signal the whole metrics loop rests on.

## Before a release

Every planned directory has landed under the roadmap's amendments. Criterion 4 (a second
user has run the setup from the README and the skills alone) still gates the first tagged
release that calls the extraction complete; `docs/roadmap.md` owns the criteria.

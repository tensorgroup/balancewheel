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
    python3 tests/run_parallel.py   # the same tests in several processes; CI runs this one

The suite includes seeded randomized tests (`tests/test_fuzz_*.py`). `BW_FUZZ_SEED=<n>` replays a
run and `BW_FUZZ_ITERATIONS=<n>` sets its length (default 300). CI pins the seed to 20261127 on
pull requests and runs a weekly job with a new seed and 5000 iterations.
`python3 tests/privacy_check.py` keeps private terms only as SHA-256 digests (`--hash TERM` makes
one). `python3 tests/hooks/install.py` installs a pre-commit hook that runs an installed copy of it on
the index (`--index`: the committed blobs); CI runs it again. Maintainer skills for the docs, the privacy check, and the tests are in
`.claude/skills/`; `skills/` holds the user skills.

`AGENTS.md` holds the module map (what each file in `metrics/`, `lead/`, `cockpit/`, `seats/`,
`panel/`, `packs/`, `bin/`, and `claude/` owns). Read it before you change code. `bw` must run from a checkout
no lead edits. Commits use a lowercase summary with a `feat:`/`fix:`/`test:`/`docs:` prefix.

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
  Hand-written and self-contained; its terminal output is copied from real runs
  (`.claude/rules/quick-start-output.md`).
- `docs/architecture.md` — the design write-up: problem, three-peers/one-moderator
  topology, the panel protocol, the metrics loop, the knowledge layer, lessons learned.
- `docs/reference-implementation.md` — the working example with tools, versions, and
  models named. It is a *rebuild guide* (the settings that took debugging, the traps,
  a verification checklist), deliberately **not** a dump of the private setup.
- `docs/stack.md` — every tool used, planned, retired, or evaluated, and why
  (`.claude/rules/stack.md`).
- `docs/orca.md` — Orca, an optional canvas: what it does versus what
  balancewheel does, what we stopped building because of it, the spike's findings, and the
  integration rules `bw` and setup enforce.
- `docs/roadmap.md` — dogfooding goals, the four extraction criteria, the planned
  directory shape (`seats/`, `panel/`, `metrics/`, `packs/`), and non-goals.
- `docs/usage-map/` — the public, interactive usage map linked from the README (served by
  GitHub Pages from `/docs`): who takes part, their journeys, and the parts each step
  touches. `infra.js` is hand-written; `data.generated.js` is generated and committed
  (`.claude/rules/usage-map.md` says when).
- `CHANGELOG.md` — what each tagged version pins and what moved between versions. A version
  here is a contract (config and log schemas, `setup/paths.txt`, the user skills), not a
  download: there is nothing to install, so semver applies to those interfaces, not to the
  prose (`.claude/rules/changelog.md`).
- `docs/handoffs/YYYY-MM-DD-topic.md` — a session record: what changed and why, the
  issues that cost time, what was deliberately left alone, and where to pick up. Point-in-time
  by nature, so it is never the source of truth — when a handoff and an owning doc disagree,
  the owning doc wins.

## Same-commit rules

The rules that say "update X in the same commit as Y" are in `.claude/rules/`. Each one has a
`paths:` list, and Claude Code loads it when it reads or edits a matching file. They cover the usage
map, the real output in the Quick start, the CHANGELOG, doc dates, `docs/stack.md`, synthetic
fixtures, and containment attacks. Other agents read them by hand: `AGENTS.md` says so.
Before a commit, check each rule whose paths match a file you changed.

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

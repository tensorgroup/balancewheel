# Repository Guidelines

## Project Structure & Module Organization

`metrics/` holds the Python package: `config.py` (config loader), `store.py` (the JSONL
store), `watches.py` (roster watches), `log.py` (the logger CLI), and `dashboard.py` (the
dashboard generator). `seats/` holds `bw seat`: seat adapters, the brief, sessions, caps, one
run, verification, and the CLI. `panel/` holds `bw panel`: seat brief templates and the texts
the lead reads (`render.py`), the roster and stand-ins (`roster.py`), the round 1 worker
(`run.py`), merging and counts (`merge.py`), the panel record (`record.py`), state and the
lead's view (`state.py`), request files (`channel.py`), the service (`service.py`), and the
CLI (`cli.py`). Tests live in `tests/`, with synthetic data in `tests/fixtures/`. Prose
lives in `README.md` and `docs/`; `docs/superpowers/` holds the specs and plans behind the
extraction. `balancewheel.example.json` is the annotated config example. `setup/` holds `paths.txt` (the
home-directory paths a setup touches) and the `backup.sh` / `restore.sh` pair around it;
`tests/test_setup_scripts.py` runs both against a temporary `HOME`.
`skills/` holds the user skills; `bw setup skills` links them. `.claude/skills/` holds the maintainer skills.

`lead/` (with `lead/guard/`), `cockpit/`, `packs/`, `bin/`, and `claude/` hold the rest; `CLAUDE.md`
has the full module map. The reference implementation still runs outside this repo and is
dogfooded; code here is a clean-room rewrite, and `docs/roadmap.md` owns the release criteria.

## Build, Test, and Development Commands

Python 3.9+, standard library only. There is nothing to install and no build step.

- `python3 -m unittest discover -s tests -v` runs the suite from the repo root.
- `python3 -m unittest tests.test_store -v` runs one module while developing.
- `python3 metrics/log.py --help` is the logger CLI (`panel`, `usage`, `watches`, `resolve`,
  `amend`, `check`, `config`).
- `python3 metrics/dashboard.py --help` renders the dashboard.
- `python3 docs/usage-map/generate.py [--open]` regenerates the public usage map's data
  (`docs/usage-map/data.generated.js`, committed). Run it in the same commit as any change to
  a `bw` command, a module, a runtime adapter, `balancewheel.example.json`, the config keys,
  or `setup/paths.txt`; `CLAUDE.md` has the details.

## Coding Style & Naming Conventions

Four-space indentation, `snake_case` for functions and modules, and a module docstring that
says what the module owns. Standard library only — adding a dependency is a design decision,
not an implementation detail, so raise it first. Keep modules single-purpose: the seams are
the point of the extraction.

## Testing Guidelines

`unittest` from the standard library. Name tests `test_*.py` inside `tests/`, mirroring the
module under test. Fixtures in `tests/fixtures/` are **synthetic and must stay that way** —
never paste real logs, real seat output, or real panel records into this repo. Add regression
coverage for behavioral changes, and cover the legacy/malformed shapes too: the store folds
amendments and repairs truncated appends, so its edge cases are the ones that bite.

- `tests/test_fuzz_*.py` feed seeded random input to the store, the config loader, `panel/merge.py`,
  the guard, and the `pack.json` scan and splice in `packs/export.py`. `BW_FUZZ_SEED` replays a run. `BW_FUZZ_ITERATIONS` sets its length (default 300).
  A failing seed becomes a fixed regression test.
- CI pins `BW_FUZZ_SEED=20261127` on pull requests and pushes, so a PR fails only on what it changed.
  A weekly job runs a new seed with `BW_FUZZ_ITERATIONS=5000` and opens an issue on failure.
- `python3 tests/privacy_check.py` fails on home paths, temp paths, real emails, log-shaped lines,
  and private terms. It stores terms only as SHA-256 digests (`tests/privacy_terms.sha256`); add one
  with `--hash TERM`. An allow entry in `tests/privacy_allow.txt` is bound to path, rule, and line hash.
- `python3 tests/hooks/install.py` installs a git pre-commit hook that runs that check on the staged
  files. Run it once per clone. The hook goes into the git dir, which a contained lead cannot write.

## Commit & Pull Request Guidelines

Work on a branch in its own worktree and land it by pull request against `main`; that is
the superpowers lifecycle the maintainer runs, and driver-mode branches follow the same
path. Commit summaries are lowercase with a `feat:` / `fix:` / `test:` / `docs:` prefix. Keep
commits focused. Docs carry a dated preamble ("Written 2026-08-26 …") and name specific tool versions —
when you change a doc, update its date and note what changed since.

## Security & Configuration

**The privacy firewall is the hard constraint.** No personal paths, secrets layout, private
data sources, or employer/client/project references may land in this repo. Migrating files from
the private implementation is forbidden; anything that lands here is a clean-room rewrite. The
existing docs describe the reference setup generically for exactly this reason — keep it that
way, and check your diff before committing.

Two more that shape every change: **no preview or stealth model ids in interfaces** (models are
a one-line config detail and they get retired), and **markdown in git is the only canonical
store** — search indexes are derived, disposable caches.

## Maintainer skills

These skills live in `.claude/skills/` only, for agents that maintain this repo. They are not user skills.
There is no `.agents/skills/` here, because an agy seat refuses a repo that has one.

- `bw-regen-docs`: regenerate the usage map and refresh the docs a change makes stale.
- `bw-privacy-check`: run the privacy check on a branch and fix each hit.
- `bw-test`: run the suite, replay a fuzz seed, and add a regression test.

## Agent-Specific Instructions

Read `CLAUDE.md` before substantive work. It and this file are complementary: this file covers
structure, commands, and conventions; `CLAUDE.md` carries the design rationale and the
constraints that shape every change. Where they ever disagree, `CLAUDE.md` wins.

Two rules worth stating twice, because violating them produces confident-looking garbage rather
than an error: **read-only seats are load-bearing** — verify a seat by attacking it (ask it to
write a file, on fresh *and* resumed sessions), never by reading vendor docs — and **blind first
rounds and claim-only relays are non-negotiable**, since violating either yields an echo chamber
instead of signal. Verification verdicts come from the moderator's own check against the code,
never from a model's self-report.

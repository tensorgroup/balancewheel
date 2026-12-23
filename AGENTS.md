# Repository Guidelines

## Project Structure & Module Organization

`metrics/` holds the config loader, the model limits (`limits.py`, with the table of hosts and makers in `model_origins.json`), the JSONL store (the only reader/appender), the roster
watches, the logger CLI, the dashboard generator, and `summary.py` (the pure seat and lead
numbers the dashboard and the cockpit share). `lead/` holds leads and rotation:
project resolution, the pure rotation decision, the turns of leads that share (`turns.py`), per-plan quota (one snapshot per source, an
arbiter that picks the windows and the pools apart) and caps, `bw sandbox`
profiles and containment records, handoffs, task worktrees (`lead/taskworktree.py`: make, resume, sweep), the private homes of contained
Codex and agy leads (`codexhome.py`, `agyhome.py`: one agy home per worktree, rebuilt at each start),
runtime adapters, the check of a pi lead's own host limit (`pilimits.py`), and the runner behind
`bin/bw` (`bin/bw-statusline` records Claude quota). `cockpit/` is `bw cockpit`: a loopback-only,
read-only server (`server.py`), its JSON views (`views.py`), and one vanilla-JS page (`page.html`). The starter is spread over `start.py`
(`bw start`), `bgchecks.py` (the lead checks it does not wait for), `startview.py` (its summary for the lead, `start.md`), `updates.py` (tool versions and parallel updates), `locks.py` (per-runtime
locks), `verify.py` (re-verification on a pool), `orca.py` and `sqlite_ro.py` (Orca presence,
sealed-copy settings, and its quota snapshot), `probes.py` (OpenRouter's key endpoint and the
refresh that runs the probes with one Orca read; agy awaits its shape), `improve.py` (`bw improve`, suggestions from how the user works), `inbox.py` (leads' asks
as files, bw-owned `inbox.jsonl`, the answers-only view), `ccswitch.py` (`bw setup cc-switch` and the sealed-copy usage reader), `registry.py` (`bw registry`, the derived graph), `checks.py`, and `proc.py`
(the one shell-out helper modules take as `run=`). `tests/attack/lead_containment.sh`
attack-tests a lead runtime (spends model quota; not part of `unittest discover`).
`lead/guard/` holds `bw guard`: the broker, the lexer and rules, the thin clients (`pi_guard.ts`; `hook.py` for agy, run through `hook.sh`, which fails closed when `hook.py` dies),
the evidence record, review, learned rules (`learn.py`: eligibility, candidates, the rule fold, the snapshot, and the lift the broker calls; `trust.py`: when the guard log's layout can be trusted), and verification; `tests/attack/guard_attack.sh` attacks it
(also spends model quota). `seats/` holds `bw seat`: the adapters (`adapters.py`), the brief
(`brief.py`), sessions and caps (`sessions.py`, `caps.py`), one run (`run.py`), verification
state and the attack judge (`verify.py`, `judge.py`),
the files bw seeds into a private lead home and the no-follow file helpers (`seed.py`), the other repos a seat may read
(`readdirs.py`), and the command line (`cli.py`);
`tests/attack/seat_readonly.sh` attacks it (also spends model quota). `panel/` holds `bw panel`:
the seat briefs (`templates/`, `render.py`), the roster and stand-ins (`roster.py`), the worker that runs round 1 (`run.py`), merging
and counts (`merge.py`), the record (`record.py`), state and the lead's view (`state.py`), request
files (`channel.py`), the service with its watchdog (`service.py`), the open-panel rows for `bw status` and the
cockpit (`progress.py`), the user's list of repos seats may read (`reads.py`), and the command line (`cli.py`);
`packs/` holds `bw pack export` (`export.py`). `bin/bw-panel-wait` is the wait helper a lead runs, and `lead/protocol/panel.md` is the lead's
instruction text. `claude/` holds the Claude Code live-pane plugin (`claude/live-pane`, TypeScript with its own
tests). `bw` must run from a checkout no lead edits.

Tests live in `tests/`, with synthetic data in `tests/fixtures/`. Prose lives in `README.md` and
`docs/`; `docs/superpowers/` holds the specs and plans behind the extraction.
`balancewheel.example.json` is the annotated config example. `setup/` holds `paths.txt` (the
home-directory paths a setup touches) and the `backup.sh` / `restore.sh` pair around it;
`tests/test_setup_scripts.py` runs both against a temporary `HOME`. `skills/` holds the user skills;
`bw setup skills` links them. `.claude/skills/` holds the maintainer skills, and `.claude/rules/`
holds the same-commit rules (see "Same-commit rules" below). The reference implementation still
runs outside this repo and is dogfooded; code here is a clean-room rewrite, and `docs/roadmap.md`
owns the release criteria.

## Build, Test, and Development Commands

Python 3.9+, standard library only. There is nothing to install and no build step.

- `python3 -m unittest discover -s tests -v` runs the suite from the repo root.
- `python3 tests/run_parallel.py` runs the same tests in several processes. CI runs this one.
- GitHub's Intel Macs drop about 1 CI job in 12. `.github/workflows/rerun.yml` runs such a job again, up to twice. A job that failed, or that hung with its machine alive, stays red.
- `python3 -m unittest tests.test_store -v` runs one module while developing.
- `python3 metrics/log.py --help` is the logger CLI (`panel`, `usage`, `watches`, `resolve`,
  `amend`, `check`, `config`).
- `python3 metrics/dashboard.py --help` renders the dashboard.
- `python3 docs/usage-map/generate.py [--open]` regenerates the public usage map's data
  (`docs/usage-map/data.generated.js`, committed). Run it in the same commit as any change to
  a `bw` command, a module, a runtime adapter, `balancewheel.example.json`, the config keys,
  or `setup/paths.txt`; `.claude/rules/usage-map.md` has the details.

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
- `python3 tests/hooks/install.py` installs a git pre-commit (and pre-merge-commit) hook that runs that
  check on the index, the bytes a commit records. Run it once per clone, from a checkout you have
  reviewed. It copies the hook and the checker into the git dir's `hooks/`, which a contained lead
  cannot write, so a commit runs that copy and reads staged files only as data. Run it again after
  `tests/privacy_check.py` changes; the hook warns when the staged checker differs. CI runs
  `privacy_check.py --index` too.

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

## Same-commit rules

`.claude/rules/` holds the rules that tie one change to another in the same commit: the usage map,
the real output in the Quick start, the CHANGELOG, doc dates, `docs/stack.md`, synthetic fixtures,
and containment attacks. Each file starts with a `paths:` list. Claude Code loads a rule when it
reads or edits a matching file. Other agents do not, so read them yourself: before a commit, open
each rule whose paths match a file you changed, and follow it.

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

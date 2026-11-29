# AI-maintained Balancewheel: skills first, CI, and randomized tests

Written 2026-11-27. Status: design, waiting for approval. Revised the same day
after a builder check and a five-seat design review, and again after phase 1
was built (the privacy check stores hashes; the CI seed is pinned), and again
during phase 2 planning (the agent skills root is deferred), and again
after the phase 2 review (2026-11-28: the esc release order); the
"Review changes" section at the end lists what changed. Companion design for OpenEscapement:
`docs/superpowers/specs/2026-11-27-ai-maintained-esc-design.md` in that repo.

## Intent

Few people will maintain Balancewheel. An AI agent will do most of the
maintenance, and users will set it up through their own agent.

- A human only starts the work. The human tells an agent one sentence, for
  example "set up balancewheel from github.com/tensorgroup/balancewheel".
- The agent does every other step through a skill. The two paste-in prompts
  in the README ("Getting started" and "Starting a new project") go away.
  Skills replace them and keep every safety step they have.
- When a step fails, the skill tells the agent what to read and what to do
  next.
- Some decisions are not the agent's to make: what to keep in the user's
  files, roster changes, a restore, and an update of the skills themselves.
  The skill asks.
- Checks run in CI by themselves.
- The docs show the skill first. A collapsed "by hand" section keeps the
  manual commands.

## Decisions carried over from the esc design

- **No port.** Balancewheel stays Python 3.9+ with the standard library
  only.
- **Config stays JSON.** It is already JSON. This design adds duplicate-key
  refusal to the loader, to match the esc decision (`json.loads` keeps the
  last duplicate today).
- **Skills live in the repo, and the README is the entry point for agents.**
- **Stop rules.** A skill stops for the human on a security event, the same
  as in esc.

## What does not apply, and why

- **Signed releases and reproducible builds.** Balancewheel publishes no
  binaries. Users install by `git clone`. Deferred: when the repo tags
  releases, sign the tags with SSH keys, and have the setup skill run
  `git verify-tag` before it links `bw`.
- **A vulnerability scan.** There are no dependencies. If one is added, that
  change also adds a scan to CI.

## Goals

1. CI runs the unit tests on every push to main and every pull request.
2. Randomized tests cover the parsers that read untrusted or damaged input.
3. User skills cover setup, a new project, configuration, and maintenance.
4. Maintainer skills cover the repo's own routine work.
5. A CI check enforces the privacy rules, not only a skill.
6. The README and `docs/start/` lead with the skill.

## Non-goals

- No change to the seat rules: seats stay read-only and verified by attack,
  and first rounds stay blind.
- No release process.
- No new dependency.

## Anti-goals

- A skill that writes to a user's files without the backup and the approved
  merge plan.
- A skill that reports a setup as done while any seat is unverified.
- Real logs, seat output, or panel records in this repo.

## Design

### 1. CI

Add `.github/workflows/ci.yml`: `python3 -m unittest discover -s tests -v`
on `ubuntu-latest` and `macos-latest`, with Python 3.9 and the newest
Python. Install Node 22.6 or newer, so the guard pi client tests run instead
of skipping. The `sandbox-exec` tests run on macOS only; that is expected.
Pin every action by commit SHA. `permissions: contents: read`. The attack
scripts in `tests/attack/` spend model quota and stay out of CI.

Add a `privacy` job: `tests/privacy_check.py` fails on real-looking logs,
seat output, home and temp paths, real email addresses, and private terms in
tracked files. It never stores a private term: `tests/privacy_terms.sha256`
holds SHA-256 digests of lowercase terms, and `--hash TERM` makes one. A
reviewed false positive goes in `tests/privacy_allow.txt`, bound to its path,
rule, and line hash.

### 2. Randomized tests

Python's standard library has no fuzzer. Add `tests/test_fuzz_*.py` with
seeded `random` input. The pull-request and push job pins `BW_FUZZ_SEED=20261127`, so a PR fails
only on what it changed. A weekly scheduled job runs a new random seed with
`BW_FUZZ_ITERATIONS=5000` and opens an issue on failure. Without
`BW_FUZZ_SEED`, a run picks a seed and prints it on failure.
`BW_FUZZ_SEED` replays a seed, and `BW_FUZZ_ITERATIONS` (default 300) sets the
length of a run.
A failing seed becomes a fixed regression test. All input is generated.

| Target | Properties |
|---|---|
| `metrics/store.py` fold and truncated-append repair | the only allowed exception is `OSError` from file access; bad lines are skipped with a warning; a valid record is never lost; a second repair changes nothing |
| `metrics/log.py config` (the command, which owns the exit code) | a bad file gives one line and exit 2, never a traceback; unknown keys under `tools.*` and `cockpit` stay warnings, as designed; duplicate keys are an error (new) |
| `panel/merge.py` | no exception; counts match the input findings |
| `lead/guard/lexer.py` | the only exception is `ValueError` (unterminated quotes), as designed |
| guard rules (`lead/guard/rules.py`) | text that does not lex is never allowed: `_shell` gives `gray:unparseable` (an ask), and the test checks that `_bw_env` does not return "not flagged" for text it could not lex |

The last row may expose a bug: `_bw_env` returns `False` on text that does
not lex. If the test confirms that, phase 1 fixes it.

### 3. Skills

All skills state their commands once and map each error to the next action.

**Which setup the skills encode.** The `bw` commands in the Quick start
(`bw seat`, `bw panel`, the config check). That is the shipped code. The
paste-in prompt describes the older path, where the agent writes seat
wrappers by hand. Its safety rules carry over; its hand-written wrappers do
not.

**User skills** (`skills/` at the repo root):

- `bw-setup`. Order:
  1. Clone to `~/.local/share/balancewheel` (the backup script lives in the
     clone, so the clone comes first). Read every skill from the clone, never
     from GitHub's `main` page.
  2. Run `setup/backup.sh` and show the human the backup directory.
  3. Read every existing file on `setup/paths.txt` and give a merge plan,
     section by section (keep, merge, or drop, with a reason). Call out
     anything that contradicts the panel rules. Wait for the answer.
  4. Apply only the approved merges. Add the rules as one delimited block
     appended to the instruction file, never a rewrite. Existing Codex and pi
     profiles stay; the review profile goes beside them.
  5. Link `bw`, write the config, run `metrics/log.py config`.
  6. For each seat: warn when a route bills per token behind a subscription
     login; pin the model in one config line.
  7. Run `bw seat verify` and read each seat's line. A `pending` seat or a
     failure stops the skill. Exit 0 alone does not mean verified, because
     verify exits 0 while seats are pending. Never pass `bw start
     --no-verify`.
  8. Report with evidence (the command output), never the model's own
     account.
  9. Never edit an esc managed block.
  10. Link the user skills into the user-level skills directories, and
      record the clone's commit in the backup directory so a restore can
      also return the skills to that commit.
- `bw-new-project`: replaces the "Starting a new project" prompt. It keeps
  its steps: git init if needed, the merge plan for the repo's existing
  instruction files, `esc init` and `esc sync` with the esc skills, the
  warning to remove the example pack, a seat attack in the new directory
  (fresh and resumed), and a branch plus pull request.
- `bw-configure`: add or remove a seat, a plan, a lead, or a profile; run
  `metrics/log.py config` after each change. A roster change needs the
  human's yes.
- `bw-maintain`: after any harness or CLI upgrade, run the attack
  verification again; act on the roster watches (roster changes need a yes);
  update tools. A restore with `setup/restore.sh` replaces whole directories,
  so it needs a yes. Before a `git pull` of the clone, show the diff of
  `skills/` and get a yes, because the pull changes the skills the agent
  follows.

**Step map.** The spec's plan carries a table: each step of each old
paste-in prompt, and the skill line that now does it. A step with no line is
a defect.

**Backup coverage.** Add every user-level skills directory that the setup
links into to `setup/paths.txt`. `CLAUDE.md` then requires a usage map
regeneration and a CHANGELOG entry, because `paths.txt` is a contract.

**Maintainer skills** (this repo's `.claude/skills/` and `.agents/skills/`):

- `bw-regen-docs`: run `docs/usage-map/generate.py`, recapture the outputs
  in the README and `docs/start/`, update each changed doc's dated preamble.
- `bw-privacy-check`: run the CI privacy script on a diff, and explain each
  hit.
- `bw-test`: run the suite, run the randomized tests longer, turn a failing
  seed into a regression test.

`AGENTS.md` gets a short "Maintainer skills" list.

### 4. The esc JSON change

`bw pack export` (`packs/export.py`) reads and edits `pack.yaml`: it
rewrites the `version:` line and finds its catalog section by YAML comment
markers. When esc moves to `pack.json`, the exporter must:

- read and write `pack.json`;
- mark the catalog entries it owns with a field (for example
  `"owner": "bw"` on each entry), because JSON has no comments;
- keep its current safety checks (exactly one version, X.Y.Z form, the
  version outside the owned section).

The "Starting a new project" text also names `.escapement/config.yaml` and a
YAML `targets` list. The new skill uses `config.json`. This lands in the
same cycle as esc phase 2.

### 5. Docs

- `README.md`: a "For agents" section near the top. "Quick start" starts
  with "Ask your agent: set up balancewheel", and today's steps move into a
  `<details>` block named "Do it by hand". "Getting started" and "Starting a
  new project" point to the skills. "Maintaining it" lists the maintain
  skill first.
- `docs/start/`: the agent sentence first, the manual steps in an
  expandable panel.
- `docs/roadmap.md`: the deferred tag signing.
- `CHANGELOG.md`: the setup prompt was a versioned contract; record that the
  skills replace it.
- Regenerate `docs/usage-map/data.generated.js` when a command, a module, or
  `setup/paths.txt` changes.
- Update the dated preamble of each changed doc.

## Order of work

1. CI, the privacy check, randomized tests, duplicate-key refusal.
2. User skills, then maintainer skills.
3. The exporter change (with esc phase 2).
4. Docs, skill first.

Each phase is one branch and one pull request.

## Left to the builder

- The iteration count for the CI run.
- The exact user-level skills directories each runtime reads.
- The privacy script's patterns.

## Review changes (2026-11-27)

- The skills encode the `bw` Quick start path; the paste-in prompt's safety
  rules carry over, mapped step by step.
- A fourth user skill replaces the "Starting a new project" prompt.
- The setup order is clone, back up, plan.
- `bw seat verify` exit 0 is not enough; the skill reads each seat's status.
- Skill links are in the backup list, and a restore returns the skills to a
  recorded commit.
- Human yes for roster changes, restores, and skill updates.
- Randomized test properties now match the documented behavior. (Superseded:
  this said the seed rotates. Pull requests and pushes pin the seed; only the
  weekly job draws a new one. See "Changes after phase 1 was built" below.)
- A CI privacy check, duplicate-key refusal, and the exporter change are
  added.

Changes after phase 1 was built (2026-11-27):

- The pull-request and push job pins the seed (20261127). A weekly job runs a
  random seed with 5000 iterations.
- The privacy check stores private terms as SHA-256 hashes, not as text.
- The randomized tests found and fixed these bugs:
  - The config loader raised `TypeError` on a wrong-typed value; it now gives one line and exit 2.
  - The config loader kept the last of two duplicate keys in silence; it now refuses them.
  - The store raised `TypeError` on a record with a wrong-typed `ts` or id; it now skips it with one warning.
  - The store raised `TypeError` on a panel whose `disputes` is a true number or
    boolean; it now skips that panel. A string or object `disputes` reads as none,
    with one warning.
  - The guard raised `ValueError` on a NUL byte in a glob.
  - The guard allowed `rm -rf \x00/` and `cat \x00~/.ssh/id_rsa`, which bash runs
    without the NUL byte. This gap existed before this branch. The guard now
    judges two readings of a command with a NUL byte: every NUL removed, and the
    text up to the first NUL. It keeps the stronger decision, and never less
    than `ask:nul-byte`, which the judge cannot lift. A block stays a block.

Changes during phase 2 planning (2026-11-27):

- Maintainer skills ship in `.claude/skills/` only. `.agents/skills/` waits until
  agy can ignore project skills. An agy seat refuses a repo that has that
  directory (`AGY_PROJECT_CODE` in `seats/adapters.py`).
- The Codex seat has a gap. Codex reads a repo's `.agents/skills`, and
  `CODEX_PROJECT_CODE` does not list it. The roadmap tracks the fix in
  `docs/roadmap.md`.
- `bw setup commands` and `bw setup skills` replace the `ln -sf` steps. They
  refuse a link they did not make, and they record each link they make.

Changes after the phase 2 review (2026-11-28):

- `bw-new-project` writes `.escapement/config.json`. Only an esc release that
  writes JSON config can run it. Released esc (0.1.x) writes
  `.escapement/config.yaml`. The skill's step 0 runs `esc version` and stops on
  any esc below 0.2.0, with an upgrade message.
- **Release order: esc 0.2.0 must ship before this Balancewheel release.** esc
  0.2.0 is the first esc release that writes JSON config (esc phase 2). Until it
  ships, `bw-new-project` stops at step 0 for every user.
- The skills never print a whole config, a settings file, or a seat transcript.
  `metrics/log.py config --warnings` and `--get KEY` check a config without
  printing it, and `metrics/config_diff.py` shows a config change as key paths.

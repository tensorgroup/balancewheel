---
name: bw-regen-docs
description: Regenerate the usage map and update the docs that a change makes stale. Use when a change touches a bw command, a module, a runtime adapter, balancewheel.example.json, the config keys, or setup/paths.txt.
---

# Regenerate the docs

This skill keeps the docs in step with the code. The docs are public. Show the human each change before any commit.

## 1. Regenerate the usage map

Run `python3 docs/usage-map/generate.py`. Show the human the diff of `docs/usage-map/data.generated.js`. Put the regenerated file in the same commit as the change that caused it. The recorded commit hash lags by one commit, as in every earlier commit on this branch. Accept that lag.

## 2. Find the changed commands

Run `git diff main --stat`. It covers committed and uncommitted edits. List each `bw` command that the diff changes. Read each changed command with its `--help` output.

## 3. Refresh the terminal output

Run each changed command again. For `bw start`, capture only `bw start --dry-run <path>`. Without `--dry-run`, bw start updates the real CLIs on this machine and runs a Homebrew upgrade. Set `HOME` to a new temporary directory. Pass the example config with `BALANCEWHEEL_CONFIG=<repo path>/balancewheel.example.json`, using the literal path. Copy terminal output only from a real run.

Put that output into the README Quick start and into `docs/start/index.html`. Replace only the blocks that the change made stale.

## 4. Update the prose

Update the dated preamble of each doc you change. Add a line to `CHANGELOG.md` under `[Unreleased]` when a contract moved. A contract is the config schema, the log schema, or `setup/paths.txt`. For a command change, update `docs/leads.md`. A change to `setup/paths.txt` also needs a new row in the README table "What gets installed".

## 5. Check and hand over

Run the bw-privacy-check skill on the changed docs. Show the human the full diff. Wait for the human's yes before any commit. Never use --no-verify.

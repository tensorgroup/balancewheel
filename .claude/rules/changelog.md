---
paths:
  - "balancewheel.example.json"
  - "bin/**"
  - "lead/**"
  - "seats/**"
  - "panel/**"
  - "metrics/**"
  - "cockpit/**"
  - "packs/**"
  - "setup/paths.txt"
  - "skills/**"
  - "CHANGELOG.md"
---
# CHANGELOG contract

A balancewheel version is a contract, not a download. It pins the config and log schemas,
`setup/paths.txt`, and the user skills in `skills/`. Semver applies to those interfaces, not to
the prose.

Add an entry under `[Unreleased]` in `CHANGELOG.md` in the same commit as any change that moves one
of those interfaces. A user who upgrades reads the CHANGELOG to learn what can break.

The code behind those interfaces is spread over `metrics/`, `lead/`, `seats/`, and `panel/`, so
this rule loads for any code change. Add an entry also for a change a user notices: a new command,
new output, or a seat or lead key change that resets verification.

---
paths:
  - "balancewheel.example.json"
  - "setup/paths.txt"
  - "skills/**"
  - "metrics/config.py"
  - "metrics/store.py"
  - "metrics/log.py"
  - "panel/record.py"
  - "CHANGELOG.md"
---
# CHANGELOG contract

A balancewheel version is a contract, not a download. It pins the config and log schemas,
`setup/paths.txt`, and the user skills in `skills/`. Semver applies to those interfaces, not to
the prose.

Add an entry under `[Unreleased]` in `CHANGELOG.md` in the same commit as any change that moves one
of those interfaces. A user who upgrades reads the CHANGELOG to learn what can break.

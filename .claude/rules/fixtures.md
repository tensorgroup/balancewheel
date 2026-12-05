---
paths:
  - "tests/fixtures/**"
  - "tests/test_*.py"
---
# Synthetic fixtures

Every fixture in `tests/fixtures/` is synthetic. Do not paste a real log, real seat output, a real
panel record, or a real path into this repo, and do not derive a fixture from one. This repo is
public, and the privacy firewall in `CLAUDE.md` is the hard constraint.

Generate the data yourself. Use `example.com` addresses and synthetic names (`alice`, `bob`). The
pre-commit hook and CI run `tests/privacy_check.py`, and a hit fails both.

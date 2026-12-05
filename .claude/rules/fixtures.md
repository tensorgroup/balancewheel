---
paths:
  - "tests/fixtures/**"
  - "tests/test_*.py"
---
# Synthetic fixtures

Every fixture in `tests/fixtures/` is synthetic. Do not paste a real log, real seat output, a real
panel record, or a real path into this repo, and do not derive a fixture from one. This repo is
public, and the privacy firewall in `CLAUDE.md` is the hard constraint.

Generate the data yourself. Use `example.com` addresses and synthetic names (`alice`, `bob`). CI runs
`tests/privacy_check.py`, and so does the pre-commit hook once `tests/hooks/install.py` installs
it. A hit fails both.

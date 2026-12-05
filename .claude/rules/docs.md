---
paths:
  - "README.md"
  - "docs/**/*.md"
---
# Doc dates and owners

Each doc has a dated preamble ("Written 2026-08-26 …") and names specific tool versions. When you
change a doc, update its date and say what changed since.

Each fact has one owning doc; the list is in `CLAUDE.md`, "The docs and what each one owns". Change
the fact in its owner, and link to it from other docs.

A handoff in `docs/handoffs/` is a point-in-time record. It is never the source of truth: when a
handoff and an owning doc disagree, the owning doc wins.

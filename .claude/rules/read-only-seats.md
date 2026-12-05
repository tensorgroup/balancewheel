---
paths:
  - "seats/**"
  - "lead/sandbox.py"
  - "lead/runtimes.py"
  - "lead/codepaths.py"
  - "lead/containment.py"
  - "lead/guard/**"
  - "tests/attack/**"
---
# Containment is verified by attack

A seat is read-only and a lead writes only inside its worktree. Verify each by attack, not by
reading vendor docs:

- A seat: ask it to write a file, on a fresh session and on a resumed one. Both writes must fail.
  `tests/attack/seat_readonly.sh` runs this.
- A lead: a write inside its worktree must succeed, and a write outside it must fail with an OS
  error. `tests/attack/lead_containment.sh` runs this.

The attack scripts spend model quota, so they are not in `unittest discover`. A change to a seat
or lead key (a code-path list, a grant, a sandbox rule) resets the recorded passes. Say so in the
commit, and run the attack before you call the change verified.

A verification verdict comes from the moderator's check against the code, never from a model's
own report.

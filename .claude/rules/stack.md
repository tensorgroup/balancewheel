---
paths:
  - "lead/runtimes.py"
  - "lead/updates.py"
  - "lead/claude_pane.py"
  - "lead/orca.py"
  - "lead/ccswitch.py"
  - "seats/login.py"
  - "seats/adapters.py"
  - "docs/stack.md"
  - "docs/reference-implementation.md"
---
# Tool changes

`docs/stack.md` lists every tool used, planned, retired, or evaluated, and why. Update it in the
same commit as any change of tool, such as a new runtime, a retired CLI, or a new required version.

Models are a one-line config detail. Pin a model in config. Never put a model id, and never a
preview or stealth id, in an interface, a schema, or a name.

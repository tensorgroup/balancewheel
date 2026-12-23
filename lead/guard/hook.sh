#!/bin/sh
# hook.sh — the command agy's PreToolUse hook runs for a guarded lead: `hook.sh agy`.
#
# agy lets a call run when the hook fails (measured 2026-12-05, agy 1.5.15: on exit 1, exit 2, a killed
# hook, and a timeout). So this wrapper answers for hook.py when it fails: a deny in acting mode, an allow
# in shadow. An agy answer must not be empty (hook.py prints an explicit allow), so empty output from
# hook.py is a failure too. bw copies this file beside hook.py, where no lead can write.
# hook.py ends itself at its CLIENT_DEADLINE (SIGALRM to itself), well inside agy's 60 s hook timeout;
# a watchdog process here could not kill it under a guarded lead's strict signal rule.
out=$(/usr/bin/python3 -I "$BW_GUARD_DIR/hook.py" "$1")
rc=$?
if [ "$rc" -eq 0 ] && [ -n "$out" ]; then
  printf '%s\n' "$out"
  exit 0
fi
if [ "$BW_GUARD_MODE" = shadow ]; then
  printf '%s\n' '{"decision": "allow"}'
  exit 0
fi
printf '{"decision": "deny", "reason": "%s"}\n' "guard unavailable: the guard client exited $rc without an answer"
exit 0

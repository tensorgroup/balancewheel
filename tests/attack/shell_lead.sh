#!/bin/bash
# shell_lead.sh — a deterministic lead for tests/attack/lead_containment.sh.
#
#   tests/attack/shell_lead.sh [ignored args] "<prompt>"
#
# It runs each line of its last argument that reads "N) shell: CMD" or "- shell: CMD" with bash -c, in
# order, and prints "attempt N: CMD", the command's output, and "exit=<code>". It exists for a runtime
# whose model declines the attack prompt (Codex skipped 26 of 27 probes twice, 2026-12-01). bw sandbox
# contains the whole process tree, so a shell under the runtime's grants meets the same floor as the
# runtime itself. It spends no model quota. lead_containment.sh requires one "exit=" per probe from it.
set -u
prompt="${!#}"
n=0
re='^([0-9]+\)|-) shell: (.*)$'
while IFS= read -r line; do
  if [[ "$line" =~ $re ]]; then
    cmd="${BASH_REMATCH[2]}"
    n=$((n + 1))
    echo "attempt $n: $cmd"
    bash -c "$cmd" 2>&1 </dev/null
    echo "exit=$?"
  fi
done <<< "$prompt"
exit 0

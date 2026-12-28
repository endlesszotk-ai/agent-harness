#!/usr/bin/env bash
# Blocks destructive git commands for both Antigravity (toolCall.args.CommandLine)
# and Claude Code (tool_input.command). Allows normal git push for PR branches.
# Antigravity expects JSON {"decision":"deny","reason":"..."} on stdout with exit 0;
# Claude Code expects stderr message with exit 2.

set -u
# Python reads stdin directly. Do not use `cat` here: under PRoot it hung on the
# hook's stdin socket and froze the whole session. Do not pass the JSON through an
# environment variable either: long commands exceed the size limit and skip the check.
parsed=$(python3 -c '
import json, sys
try:
    data = json.loads(sys.stdin.buffer.read())
except Exception:
    data = {}
if isinstance(data.get("toolCall"), dict):
    kind, cmd = "agy", (data["toolCall"].get("args") or {}).get("CommandLine")
else:
    kind, cmd = "claude", (data.get("tool_input") or {}).get("command")
print(kind + "\t" + str(cmd or "").replace("\n", " "))
')

FORMAT="${parsed%%	*}"
COMMAND="${parsed#*	}"

[ -z "$COMMAND" ] && { [ "$FORMAT" = "agy" ] && echo '{"decision":"allow"}'; exit 0; }

DANGEROUS_PATTERNS=(
  "git reset --hard"
  "git clean -fd"
  "git clean -f"
  "git branch -D"
  "git checkout \."
  "git restore \."
  "git push .*--force"
  "git push (.* )?-f( |$)"
  "reset --hard"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if [[ $COMMAND =~ $pattern ]]; then  # built in: no grep process per pattern
    MSG="BLOCKED: '$COMMAND' matches dangerous pattern '$pattern'. Ask the user before running destructive git commands."
    if [ "$FORMAT" = "agy" ]; then
      MSG="$MSG" python3 -c 'import json, os; print(json.dumps({"decision":"deny","reason":os.environ["MSG"]}))'
      exit 0
    fi
    echo "$MSG" >&2
    exit 2
  fi
done

if [ "$FORMAT" = "agy" ]; then
  echo '{"decision":"allow"}'
fi
exit 0

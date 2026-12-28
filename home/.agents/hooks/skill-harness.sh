#!/usr/bin/env bash
# Antigravity + universal skill harness entry point (/root/.agents/hooks/).
# Modes: session-start | pre-invocation | pre-tool | post-tool | check | checklist
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="${1:-check}"

case "$MODE" in
  session-start | pre-invocation | pre-tool | post-tool | check | checklist) ;;
  *) echo "usage: skill-harness.sh session-start|pre-invocation|pre-tool|post-tool|check|checklist" >&2; exit 2 ;;
esac

if ! command -v python3 >/dev/null 2>&1; then
  if [ "$MODE" = "check" ] || [ "$MODE" = "checklist" ]; then
    echo "skill-harness: python3 not found" >&2
    exit 1
  fi
  echo '{}'
  exit 0
fi

shift
exec python3 -I "$HERE/skill_harness.py" "$MODE" "$@"

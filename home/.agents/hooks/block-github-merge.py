#!/usr/bin/env python3
"""PreToolUse hook: block GitHub PR merge operations.

Blocks:
  - run_command matching `gh pr merge` or GitHub REST `/pulls/.../merge` API calls
  - MCP tool calls to `github/merge_pull_request`
"""
from __future__ import annotations

import json
import re
import sys

BLOCK_CMD_PATTERNS = [
    r"\bgh\s+pr\s+merge\b",
    r"\bgh\s+api\b[^\n;|&]*?/pulls/[^/\s]+/merge\b",
    r"api\.github\.com/repos/[^\s]+/pulls/[^/\s]+/merge\b",
    r"\bmergePullRequest\b",
]


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        sys.stdout.write("{}")
        return 0

    tc = payload.get("toolCall") or {}
    tool_name = str(tc.get("name") or "")
    args = tc.get("args") or {}

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        for pat in BLOCK_CMD_PATTERNS:
            if re.search(pat, cmd, re.IGNORECASE):
                sys.stdout.write(
                    json.dumps(
                        {
                            "decision": "deny",
                            "reason": "Blocked GitHub PR merge command by /root/.agents/hooks.json policy. Please merge manually or explicitly authorize.",
                        },
                        ensure_ascii=False,
                    )
                )
                return 0

    if tool_name == "call_mcp_tool":
        server = str(args.get("ServerName") or "")
        mcp_tool = str(args.get("ToolName") or "")
        if server == "github" and mcp_tool == "merge_pull_request":
            sys.stdout.write(
                json.dumps(
                    {
                        "decision": "deny",
                        "reason": "Blocked GitHub MCP merge_pull_request by /root/.agents/hooks.json policy.",
                    },
                    ensure_ascii=False,
                )
            )
            return 0

    if tool_name.endswith("merge_pull_request"):
        sys.stdout.write(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": "Blocked GitHub merge_pull_request by /root/.agents/hooks.json policy.",
                },
                ensure_ascii=False,
            )
        )
        return 0

    sys.stdout.write("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

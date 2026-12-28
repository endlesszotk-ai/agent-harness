# Universal Skill Harness (`/root/.agents/`)

Adapted from `freelance-web-portfolio/.claude/` for **Antigravity** and **any agent / project** under `/root`.

## How it works
- **Skills** live in `/root/.agents/skills/`.
- **Hooks** are registered globally in `/root/.gemini/config/hooks.json` (calling `/root/.agents/hooks/skill-harness.sh` with absolute paths) so they automatically apply inside **every** git repo, not just `/root`. The GitHub merge block is registered there too. The local `/root/.agents/hooks.json` is set to `"enabled": false` to prevent duplicate execution. `/root/.gemini/config/skills` symlinks to `/root/.agents/skills`.
  - `SessionStart` → announces harness, active git state, and existing handoff file; resets per-conversation state.
  - `PreInvocation` → gated on `invocationNum == 0`; recommends base skills (`guidelines`, plus `checklist` if `docs/PROJECT_CHECKLIST.md` exists) and matching domain/conditional skills.
  - `PreToolUse` (`run_command|edit_file|write_file`) → blocks destructive git commands (`reset --hard`, `clean -f`, `branch -D`, `checkout .`, `restore .`, force push), and gates matching layer/QA actions **once per session** until the relevant `SKILL.md` is read.
  - `PostToolUse` (`read_file`) → records skills as read when their `SKILL.md` is read.
- **Routes** live in `/root/.agents/hooks/skill-routes.json`.

## Claude Code: agy first, then 3 tiers
`tier_harness.py` (registered in `/root/.claude/settings.json` by `kit install`) keeps project code with agy, and lets `coder` take over when `agy-run` exits 5. Agents: `/root/.claude/agents/{coder,scanner}.md`. Adapted from the Line-direct-order harness; rules are in `/root/CLAUDE.md`.

## Validate
```bash
bash /root/.agents/hooks/skill-harness.sh check
python3 /root/.agents/hooks/test_git_guard.py   # after changing the git guard
python3 -B /root/.agents/hooks/test_tier_harness.py   # after changing tier_harness.py
```

## Multi-agent compatibility
- **Antigravity**: automatically discovers `/root/.agents/skills/`, `/root/.agents/hooks.json`, and `/root/AGENTS.md`.
- **Claude Code / Codex / others**: can read `/root/AGENTS.md`, `/root/.agents/skills/*/SKILL.md`, and run `git-guardrails-claude-code/scripts/block-dangerous-git.sh` (supports both Antigravity and Claude Code JSON payloads).
- **Precedence**: project-level rules (`<repo>/AGENTS.md`, `<repo>/GEMINI.md`, `<repo>/CLAUDE.md`) always win on conflict.

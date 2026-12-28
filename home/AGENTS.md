# Workspace Agent Rules (`/root`)

Universal harness shared by **Antigravity**, **Claude Code**, and any other agent working in `/root`.

- **Precedence:** Project-level instructions (`<repo>/AGENTS.md`, `<repo>/GEMINI.md`, `<repo>/CLAUDE.md`) win over this file on conflict, except hooks, agy enforcement and same-named skills, where this machine's shared versions are used.
- **Shared universal skills (11)** in `/root/.agents/skills/` (routed via `/root/.agents/hooks/skill-routes.json`):
  - Base: `guidelines` (plus `checklist` when the active repo has `docs/PROJECT_CHECKLIST.md`).
  - Domain: `checklist`, `qa` (lint, typecheck, tests, build, diff review, risk class).
  - Conditional: `tdd`, `diagnosing-bugs`, `code-review`, `scrutinize`, `research`, `grilling`, `handoff`, `git-guardrails-claude-code`.
- **Project-specific skills:** use the project's `.claude/skills/` first (tracked in git, current). Copies in a project's `.agents/skills/` may be older, for example in `freelance-web-portfolio`.
- **Antigravity opened directly by the user:** do the work yourself, with the same skills and git/merge guards. `/root/CLAUDE.md` describes how Claude delegates; its agy-run, PLAN.md and tier rules do not apply to you. Never call `agy-run`. In a project, read its `AGENTS.md` / `GEMINI.md` / `CLAUDE.md` and its own skills first.
- **Handoffs:** If a repo already has `.claude/HANDOFF.md`, keep using it; otherwise use `.agents/HANDOFF.md`.
- **Safety:** Destructive git commands (`reset --hard`, `clean -f`, `branch -D`, `checkout .`, `restore .`, force push) are blocked by the global hooks in `/root/.gemini/config/hooks.json` (agy) and `/root/.claude/settings.json` (Claude); normal `git push` is allowed for PR branches.
- **GitHub Actions CI, all projects (user, 2026-12-26):** ignore its results; jobs do not start because of billing. Do not wait for it, fix it or treat it as a blocker. The evidence is the project's own lint, typecheck, test and build run locally on the exact commit; never claim CI passed. Operational jobs (`db-backup`, `prod-migrate`) are not CI: tell the user when they do not run.
- **Check harness:** `bash /root/.agents/hooks/skill-harness.sh check`

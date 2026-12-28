---
name: qa
description: Universal QA and pre-merge verification checklist. Lint, typecheck, tests, build, browser checks, diff review, and risk classification before PR, merge, or deploy.
---

# QA & Pre-Merge Verification (Universal)

Applies to any repository before opening a PR, merging, pushing a release, or deploying. Active repository rules (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) and repo-specific QA skills always win on conflict.

## 1. Verification checks

Run the checks the active repository actually defines (check `package.json`, `Makefile` or `scripts/`):
- **Lint** (e.g. `npm run lint`)
- **Typecheck** (e.g. `npx tsc --noEmit`)
- **Tests** (e.g. `npm test` or pytest/node tests)
- **Build** (e.g. `npm run build`)
- Report each check honestly: **PASS**, **FAIL**, or **NOT RUN** (with reason).

## 2. Diff & scope review

1. Check `git status` and `git diff --stat` (or `git diff <base>...HEAD`).
2. Confirm no secrets, `.env` files, build artifacts, or unintended edits are staged.
3. Confirm changes are surgical and match the requested task.

## 3. Runtime / UI checks (when applicable)

- For web UI changes, note whether desktop/mobile viewport and console errors were verified or mark **NOT RUN** if no browser is available.
- For database migrations, verify rollback/safety and never run destructive changes against production without explicit Owner approval.

## 4. Merge & deploy discipline

- Normal `git push` is allowed for task/PR branches; destructive git commands (`reset --hard`, `clean -f`, `branch -D`, force push) are blocked.
- Do not merge to `main` or deploy to production without local checks on the exact commit (GitHub Actions is ignored, see `/root/AGENTS.md`) and Owner approval (unless explicitly delegated in the repo's instructions).
- Classify risk honestly: **low** (docs/comments), **medium** (UI/non-critical logic), **high** (auth, payments, DB schema, production deploy).

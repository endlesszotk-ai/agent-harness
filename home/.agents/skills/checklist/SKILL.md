---
name: checklist
description: Protocol for reading and updating docs/PROJECT_CHECKLIST.md and handoff files (.claude/HANDOFF.md or .agents/HANDOFF.md) when a repository maintains them.
---

# Project Checklist Protocol (Universal)

Applies only when the active repository has `docs/PROJECT_CHECKLIST.md`. Skip if the repo does not maintain a checklist. Active repository rules (`AGENTS.md` / `GEMINI.md` / `CLAUDE.md`) win on conflict.

## 1. At session start

1. Check if `docs/PROJECT_CHECKLIST.md` exists.
2. Read the current phase/status summary and any open Owner-request rows (`O-xx`) relevant to the task.
3. If the repo has a checklist helper script (e.g. `bash .claude/hooks/skill-harness.sh checklist`), use it instead of reading the entire file.
4. Check `.claude/HANDOFF.md` (if present) or `.agents/HANDOFF.md` only when resuming earlier work or checking `## Next`.

## 2. Status labels

- **PASS**: Verified with evidence (command output, commit/PR SHA, test result, or browser check).
- **PARTIAL**: Some checks done; note what remains unverified.
- **NOT RUN**: Not executed yet (never mark PASS based on assumption).
- **BLOCKED**: Waiting on Owner input, credentials, external service, or environment.

## 3. At task end

1. Update the affected step(s) with honest status and brief evidence (commands run, PR/commit SHA, dates).
2. Do **not** append next-action to-do lists into the checklist if the repo keeps `## Next` in its `HANDOFF.md`.
3. **Archive as you go**, only for step rows this task touched: when a row turns PASS (✅) with evidence over about 400 characters, or passes 1,000 characters in any status:
   - Run `python3 /root/.agents/hooks/checklist_archive.py -C <project> <ID>`: it copies the row verbatim to `docs/PROJECT_CHECKLIST_ARCHIVE.md` (no ID = list long rows).
   - Then shorten the row in the main file to about 400 characters: keep the ID, status, **every open condition**, PR/SHA, and add "full: archive". If the open conditions need more room, keep them all.
   - Never remove the row or change its status for this, and never do it to Owner rows (`O-xx`). Commit both files together.
4. Never delete historical evidence or rewrite past Owner approvals.
5. Commit checklist updates alongside the work on the task branch (when working inside a git repo with PR workflow).

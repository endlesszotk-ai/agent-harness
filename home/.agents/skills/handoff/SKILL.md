---
name: handoff
description: Save a session handoff to .agents/HANDOFF.md (or existing .claude/HANDOFF.md) at the end of a task, or resume from it in a new session. Works with Antigravity, Claude Code, and any agent.
---

One file, committed in the repo: use **`.claude/HANDOFF.md`** if it already exists in the active repository, otherwise **`.agents/HANDOFF.md`**. It is overwritten each time (never appended), so it always describes only the latest state. Keep it under about 4,000 characters.

## Save (default, at the end of a task or when context is nearly full)

1. Overwrite the handoff file (`.claude/HANDOFF.md` if present, else `.agents/HANDOFF.md`). The first lines are fixed so session-start hooks can read them:
   `# Handoff`, then `Updated: YYYY-MM-DD HH:MM (Asia/Bangkok) | branch | short SHA`.
2. Sections, in order:
   - **State** — what is done, merged or open (PR numbers and head SHAs), and what is mid-flight.
   - **Next** — the exact next actions, most important first, and anything waiting on the Owner. Keep it current and short (about 1,000 characters).
   - **Decisions** — choices already made that must not be reopened.
   - **Gotchas** — environment or process traps found this session.
   - **Suggested skills** — which skills the next agent should read/activate.
3. Reference, never copy: PRs, commits, `docs/PROJECT_CHECKLIST.md` (if present), specs and ADRs are cited by number or path. The checklist stays the durable record of step status and evidence; the handoff only carries what the next session needs to resume.
4. Redact secrets and personal data (keys, tokens, passwords, private URLs, client details). Never put unpublished client material or contact details here.
5. If the user passed a focus, tailor **Next** to that focus.
6. Commit it on the working branch with the work. If another branch already changed the file, keep the newer content and re-merge instead of dropping either side.

## Resume (any "handoff resume" or "continue earlier work" prompt)

1. Read `.claude/HANDOFF.md` if present, otherwise `.agents/HANDOFF.md`.
2. Verify it against reality before trusting it: `git status`, `git branch --show-current`, `git log -5 --oneline`, and open PR state. If git and the handoff disagree, git wins; say what changed.
3. Follow the normal first-prompt workflow in the active repo's `AGENTS.md` / `GEMINI.md` / `CLAUDE.md` — the handoff does not replace it.
4. Tell the user in 3–5 lines: what you are continuing, what changed since the handoff, and any Owner decision still pending. Do not redo anything marked done.

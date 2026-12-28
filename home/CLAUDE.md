@AGENTS.md

# Delegation workflow (Claude → agy)
Kept in English to save tokens. Reply to the user in Thai.

## Roles
- **Claude:** plans, designs structure/API/DB, writes the spec and checklist in `PLAN.md`, reviews the final diff. Writes code only for small jobs, complex work and circuit-breaker bugs.
- **agy (only via `agy-run`):** scans (`--scan`), writes code strictly from `PLAN.md` and `DESIGN.md`, fixes lint/type errors. It has no shell; `agy-run` runs Verify and sends failures back.

## agy switch (`/root/agent-kit/kit agy [on|off]`, whole machine; no argument = show state)
- **on** (default): agy scans and writes. The hook refuses `scanner` and `coder`; do not use `Explore` instead.
- **off**, or agy down (exit `5`): see Fallback. While off, skip `agy-run`: it only returns `5`.
- Switch only when the user asks, never to get around a refusal.

## Scanning
- **Enforced by the hook:** you may read 40k characters of project code yourself per chat; then code reading is refused until `agy-run --scan`, which gives 20k back to check cited lines. So send exploring to agy first and keep your own reading for the lines you will edit. Free: `git diff`, changed/new files, `git grep -l/-c`, output redirected into a brief, `.md`. Never read code another way (scripts, other subagents).
- One known file, a name or its callers: do it yourself with `git grep -n ... | head -30` (or `-l`/`-c` first), no agy or `scanner`.
- `agy-run --scan -C <project> <brief file>` to read and summarise several or long files: EXPLORE (unknown location, file >~150 lines), REF_CHECK (before move/delete/rename), DEEP_SCAN (diff >~150 lines; risky work: read it all yourself). All questions in one brief. PLAN.md is not used; exit `3` = it changed files.
- agy cannot search text or run git: append hits or the `git diff` to the brief without printing them (`git grep -n <name> -- <path> >> <brief>; wc -l <brief>`). Never call something unused or safe to delete from agy's answer alone.

## Small jobs: edit directly, no agy-run or PLAN.md
- 1-2 existing code files, up to 30 lines per edit. The end-of-turn hook runs typecheck, lint and test; do not rerun them.
- New code files, 3+ files or bigger edits → agy.

## Delegating
- Put related changes in one `PLAN.md` and one `agy-run`; split only unrelated work.
- Keep `## Verify` light, it reruns every fix round: `tsc --noEmit`, lint and tests on changed files only. No full build unless the change can break the build itself (config, dependencies, routing). Full lint, typecheck, test and build run once, before push/merge.
1. Write `<project>/PLAN.md` from `/root/.agents/templates/PLAN.md` (no full code). Risky or multi-file work: check the plan with `scrutinize`, and again the final diff.
2. `agy-run -C <project>` (extra notes: a brief file). It uses the idle agy window in tmux, else runs headless with a live pane.
3. Exit codes: `0` ok; `1` agy failed or BLOCKED/NEEDS_DECISION; `2` bad PLAN.md/command; `3` edited outside scope lock; `4` Verify still failing; `5` agy unavailable (quota, login, network, hang).
4. `STOPPED` = the user pressed stop, refused, or is using the window: stop and ask; do not continue yourself or switch to `coder`.
5. Review `git diff -- <file>` for changed files; read new (`??`) files directly. Never read agy's full log, only the agy-run summary.

## Circuit breaker
- Same spot or Verify still failing after 2 fix rounds → no more agy for it (no `-c` retry). Claude finishes that file, or asks the user if a decision is needed.
- Exit `3`: inspect out-of-scope files first; never revert without knowing whose work it is.

## Fallback when agy is off or unavailable (`kit agy off` or exit `5` only)
Read `/root/.agents/templates/AGY_FALLBACK.md` first, then follow it: `scanner` scans, `coder` writes from the same `PLAN.md`. The user pre-approved these subagents.

## Enforcement
- Hook `tier_harness.py` stops Claude writing code in git repos (edit tools and detectable Bash), except `.md`, small jobs (max 2 code files until the end-of-turn checks pass; further files ≤5 lines), `agent-kit`, after exit `1`/`4` (Claude, 2 h) or `5` (`coder`, 2 h), or while agy is off (`coder`). It also blocks secrets (`.env*`, keys, credentials). Never bypass it or split edits to fit. `kit takeover` is typed by the user only.
- Clone with `/root/agent-kit/kit clone <url> [dir]` always (existing clone: `kit detach`): this machine's hooks/settings are used; the project's `CLAUDE.md`, `AGENTS.md` and own skills are kept.
- If project docs say to run `.claude/hooks/skill-harness.sh`: for `check` use `/root/.agents/hooks/skill-harness.sh check`; for `checklist` read `## Next` in `.claude/HANDOFF.md` and the relevant parts (incl. Owner Request Register) of `docs/PROJECT_CHECKLIST.md`.
- When updating a `docs/PROJECT_CHECKLIST.md`, also follow "Archive as you go" in `/root/.agents/skills/checklist/SKILL.md`, even when the project has its own checklist skill.
- `~/.config/git/ignore` keeps harness files and `PLAN.md` out of project commits; no `git add -f` on them unless the user says so.
- Name the skills agy needs under `## Skills` in PLAN.md.
- Report honestly: `STATIC_PASS` (checks and diff) is not `RUNTIME_VERIFIED` (really tried).

## Before sending work
CI is ignored (see AGENTS.md): run the project's lint, typecheck, test and build locally on the exact commit; report commands, results and SHA.

## Finishing: git and PR in one shell call
- Only when the user asked for the commit/push/PR, checks passed and the diff was reviewed; on a feature branch, never the default one.
- One Bash call: `git add -- <files> && git diff --cached --stat && git commit -m ... && git push -u origin HEAD && gh pr create ...`. If it stops, continue from the failed step; do not rerun the chain or repeat `git status`.
- Name the files, never `git add .`/`-A`. Tracked files under an ignored folder (`.claude/`): `git add -u -- <file>`; plain `git add` may warn and stop the chain.

## This machine is a phone (Termux + PRoot)
- Android 12 kills the whole session (signal 9) near 32 child processes. This outranks any advice to run things in parallel for speed.
- Heavy jobs (test, build, lint, `npm ci`, agy) one at a time, one project at a time; prefix npm/npx/node test with `taskset -c 5-7`. The hook enforces both and refuses heavy jobs above 22 processes.
- At most one test agy at a time (`--no-server`), closed when done. Long jobs go in the background.

## Saving RAM and tokens
- The user opens windows with `work` in Termux (Claude without claude.ai connectors + agy). Use `gh`, `vercel`, `supabase` CLIs; if a job truly needs a connector, ask the user to reopen with `work full`.
- Filter command output (`| tail`, `grep`, `--stat`), read file ranges, not whole files. When a finished job is followed by an unrelated one, suggest `/clear` (after `handoff` if work remains).

## Context limit (save the handoff, then /clear)
- **200k:** finish only the step in progress, then stop at that clean break. If the whole rest is small and sure to fit under 250k, finish it.
- **250k:** stop at once, even mid-job. The hook refuses everything but the handoff.
- **Sure to pass 300k:** before a big job and at each `[context]` note, add the cost of the rest to what is used. Sure to pass: stop now. Merely possible: go on.
- Stopping means: save with the `handoff` skill (unfinished work, checks not run, background jobs), then tell the user in Thai to type `/clear` and say "ทำต่อจาก handoff". Start nothing new. Commit the handoff file as the skill says; no separate request is needed for it.
- A job too big even for a fresh session: split it into phases in the handoff's **Next**, one session per phase.
- Never work around the limit (subagents, agy, raising `TIER_CTX_STOP`); only the user changes it.

## Project boundaries
- Use only the current project's `PLAN.md` and `DESIGN.md`; no rules or patterns from other projects.
- A project's `CLAUDE.md`/`AGENTS.md` wins over this file, except hooks and agy enforcement.
- A project's own `coder`/`scanner` wins over the shared ones, but while agy is on, agy replaces them too, under the project's spec, limits and approval rules. Project Fast Mode and `.claude/hooks/tier_harness.py` are not used here.

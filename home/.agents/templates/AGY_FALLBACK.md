# Fallback when agy is off or unavailable (`kit agy off` or exit `5` only; 3 tier)
The user pre-approved subagents for this case.
1. Exit `5`: tell the user briefly why and try agy first on the next job. Switched off: no agy until the user turns it on.
2. Explore: unknown location or file >~150 lines → `scanner` EXPLORE (may run in parallel); before move/delete/rename → REF_CHECK.
3. Write: give the same `PLAN.md` to `coder`, one task (1-3 files) and one coder at a time; mention files agy left half-done. The main session may make edits ≤30 lines each.
4. Check: the hook runs Verify when `coder` ends (max 2 returns); do not rerun it. Compare `git status --short` with the scope lock and read the diff yourself; >~150 lines → `scanner` DEEP_SCAN (risky work: read it all yourself).
5. Retry: diagnose yourself, send only error, cause, change, and what must not break. Max 3 `coder` runs per task; same error twice → stop and offer the user 2 options.

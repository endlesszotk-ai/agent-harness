# PLAN: <task name>

## Goal
<1-3 lines>

## Non-goals
- <outside this task>

## Read only (do not edit)
- <path:lines, or "none">

## Skills
<!-- extra skills agy must read, one name per line (guidelines is always sent); may be empty -->

## Scope lock
<!-- only these may be edited: one path per line, relative to the project; trailing / = whole folder; * allowed -->
- <path/to/file>

## Checklist
- [ ] <checkable behaviour, incl. contracts, function names and edge cases; Thai copy exactly as it must appear>

## Do not (from DESIGN.md)
- <no DESIGN.md: "none">

## Verify
<!-- one bash block, one complete command per line (no \ continuation), each must exit 0. Keep it light, it reruns every
     fix round: tsc --noEmit, lint/test on changed files (prefix npm/npx/node with taskset -c 5-7). No full build unless
     the change can break the build itself (config, dependency, routing). -->
```bash
<command>
```

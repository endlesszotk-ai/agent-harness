# Third-party skills

Source: https://github.com/mattpocock/skills (`skills/` folder), commit `fe3b143d813e0d9f0b22531e4e4c5f239745d643`, licensed under the MIT license reproduced at the end of this file. These copies came to this repository on 2026-12-17 from the Owner's other project harness, at the Owner's request, and were adapted for the portfolio.

`CLAUDE.md` and the `portfolio-*` skills win on any conflict with these skills. The upstream `agents/` folders (Codex metadata) were not copied.

## Copied (8)

| Skill | Why it fits this project | Changes from upstream |
|---|---|---|
| `tdd` (+ `tests.md`, `mocking.md`) | World logic (movement, collision, pathfinding, camera, input guard) and the CTA helpers need tests that cannot pass by construction | Repository note only |
| `diagnosing-bugs` (+ `scripts/`) | A build-a-failing-loop-first method for canvas, input and build bugs; has a redaction rule | Repository note only |
| `code-review` | Two-axis review (standards vs spec) in fresh-context sub-agents | Repository note redirects tracker and spec sources to this repo's docs; body unchanged |
| `research` | Font licensing, Thai shaping and browser/Next.js facts should come from primary sources | None |
| `grilling`, `grill-me` | Structured questioning of the Owner on open decisions (`O-xx` items: prices, project status, contact channels) | None |
| `handoff` | Hands a long session to a fresh agent | Rewritten: saves to `.claude/HANDOFF.md` (committed, overwritten) instead of the temp directory, adds a `resume` mode; the compact-and-redact idea is kept |
| `git-guardrails-claude-code` | A hook that blocks destructive git commands | Plain `git push` removed from the block list (PRs need it); force-push patterns added; repository note. **Not registered in `.claude/settings.json`**: run the skill to install it |

In every copied skill the frontmatter `description` was shortened (to save context on every session); the skill bodies are as stated in the table. The tests and mocking examples in `tdd/` are upstream's generic TypeScript examples (checkout, payment client); they illustrate test style only and describe no feature of this site.

## scrutinize (from thananon/9arm-skills)

Source: https://github.com/thananon/9arm-skills (`skills/engineering/scrutinize`), commit `a1fc303b274ed06c32d405ba5a6db00ded6e5663`, taken from the Owner's portfolio repository (`db253da`). The upstream repository has no licence file, so the MIT license below does not cover it. On 2026-12-25 the Owner said they have permission and asked for it to be added to this shared harness. That was relayed in chat, not seen in writing by the agent. It covers this one skill only.

## Not copied

- Upstream skills built around an issue tracker (`to-spec`, `to-tickets`, `implement`, `triage`, `wayfinder`, `setup-matt-pocock-skills`), `pr` (competes with the `portfolio-qa` PR rules), `domain-modeling` (would duplicate the docs listed in `CLAUDE.md`), `codebase-design` / `improve-codebase-architecture` (push restructuring, against the surgical-changes rule), and the rest of upstream's unrelated skills.

## License of mattpocock/skills

MIT License

Copyright (c) 2026 Matt Pocock

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

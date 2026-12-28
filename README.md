# agent-harness

ชุด harness ส่วนตัวสำหรับทำงานร่วมกันระหว่าง **Claude Code** กับ **Antigravity (`agy`)** บนมือถือ Android เครื่องเดียว (Termux + PRoot) โดยเผยแพร่แบบ **ดูอย่างเดียว (view-only showcase)**

- **Claude** วางแผน ออกแบบ เขียน `PLAN.md` และรีวิว diff สุดท้าย
- **`agy` (ผ่าน `agy-run`)** สแกนโค้ด (`--scan`) และเขียนโค้ดตาม `PLAN.md` โดยไม่มี shell
- **Hooks** บังคับกฎด้วยโค้ดจริง ไม่ใช่แค่เขียนไว้ใน prompt

> **English summary:** A personal, view-only showcase of an agent harness running on a single Android phone (Termux + PRoot). Claude plans, writes `PLAN.md`, and reviews the final diff; `agy` (wrapped by `agy-run`) scans and edits code without shell access; `agy-run` enforces the scope lock; hooks enforce secret protection, process limits, context limits, destructive-git blocking, and PR-merge blocking in code. Paths assume `/root`.

## ภาพรวมการทำงาน

```mermaid
flowchart LR
    A["Claude วางแผน"] --> B["เขียน PLAN.md (Scope lock + Verify)"]
    B --> C["เรียก agy-run -C <project>"]
    C --> D["ตรวจ Scope lock & รัน Verify"]
    D -->|"ผ่าน"| E["Claude รีวิว git diff"]
    D -->|"ไม่ผ่าน (สูงสุด 2 รอบแก้)"| C
```

## สิ่งที่บังคับใช้โดย hooks

### `home/.agents/hooks/tier_harness.py` (Claude Code hooks)
ทำงานในโหมด `pre-tool`, `post-tool`, `subagent-start`, `subagent-stop`, `stop` เพื่อบังคับกฎต่อไปนี้:

- **agy guard:** ป้องกันไม่ให้ Claude หรือ subagent แก้โค้ดใน git repo โดยตรง ยกเว้นงานเล็ก (`Edit` ไม่เกิน 30 บรรทัดต่อครั้ง สูงสุด 2 ไฟล์ต่อรอบก่อน checks ผ่าน), ไฟล์ `.md`, โฟลเดอร์ `agent-kit`, หรือหลัง `agy-run` ออกด้วย exit `1`/`4`/`5` หรือผู้ใช้สั่ง `kit takeover` / `kit agy off`
- **scan guard:** จำกัดการอ่านโค้ดโปรเจกต์ของ Claude เองที่ 40k ตัวอักษรต่อแชท เกินแล้วต้องใช้ `agy-run --scan` (คืนโควตา 20k ตัวอักษรสำหรับตรวจบรรทัดที่อ้างอิง)
- **Secret guard:** บล็อกทุก agent ไม่ให้อ่าน พิมพ์ หรือแก้ไฟล์ความลับ (`.env*`, keys, credentials, `~/.ssh`, `~/.aws`, `~/.kube`, `~/.config/gcloud`) ยกเว้น `.env.example`, `.env.sample`, `.env.template`, `.env.dist`
- **Phone guard:** บังคับใส่ `taskset -c 5-7` หน้าคำสั่ง `npm`/`npx`/`node --test` และกันการรันงานหนักซ้อนกันหรือเปิด process เกิน `TIER_MAX_PROCS` (ค่าเริ่มต้น 22) เพราะ Android 12 kill session ที่ประมาณ 32 child processes
- **Context limit:** เตือนที่ 150k/200k tokens และบล็อกทุกอย่างยกเว้นการบันทึก handoff ที่ 250k tokens (`TIER_CTX_STOP`)
- **Coder / Scanner limits (fallback):** `scanner` อ่านได้อย่างเดียวพร้อม Bash allowlist, `coder` ห้ามแก้ `PLAN.md` หรือ lockfile, บังคับ Scope lock และตรวจ anti-cheat (`@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `as any`, `catch {}`, `# noqa`, `# type: ignore`)

### Hooks อื่น ๆ
- **`home/.agents/hooks/skill_harness.py` (เรียกผ่าน `skill-harness.sh`):** ฉีด base skills (`guidelines` และ `checklist` เมื่อมี `docs/PROJECT_CHECKLIST.md`) จับคู่ domain/conditional skills จาก `skill-routes.json`, กันคำสั่ง git ที่ทำลายข้อมูล และบังคับให้อ่าน skill ก่อนทำ gate actions (เช่น `qa` ก่อน `git push`, `gh pr create`, deploy)
- **`home/.agents/hooks/block-github-merge.py`:** บล็อกคำสั่ง `gh pr merge`, GitHub REST `/pulls/.../merge`, `mergePullRequest` และ MCP `github/merge_pull_request`
- **`home/.agents/skills/git-guardrails-claude-code/scripts/block-dangerous-git.sh`:** บล็อก `git reset --hard`, `git clean -f`, `git branch -D`, `git checkout .`, `git restore .` และ force push ทั้งฝั่ง Claude Code และ Antigravity (อนุญาต `git push` ปกติสำหรับ PR branch)

### ตัวอย่างข้อความปฏิเสธ (คัดลอกตรงจากโค้ด)

```text
Secret guard: `{leaked[0]}` looks like a secret file (.env, keys, credentials). Do not read, print or edit it. Only .env.example/.sample/.template/.dist are allowed.
```

```text
phone guard: this phone kills the session (signal 9) when a job starts too many processes. Put `taskset -c 5-7` in front of the npm/npx/node test command itself, and run one such command at a time.
```

```text
Blocked GitHub PR merge command by /root/.agents/hooks.json policy. Please merge manually or explicitly authorize.
```

## Exit codes ของ `agy-run`

| Code | ความหมาย |
|---|---|
| `0` | สำเร็จ (`STATUS: DONE` และ Verify ผ่านครบ) |
| `1` | `agy` รายงานปัญหาเกี่ยวกับงาน (`BLOCKED`, `NEEDS_DECISION`, ไม่ตอบ หรือถูกผู้ใช้หยุด) |
| `2` | อินพุตไม่ถูกต้อง (`PLAN.md` ผิดรูปแบบ, ไม่มี git repo, หา skill ไม่เจอ หรือไม่ระบุ brief) |
| `3` | แก้ไฟล์นอก `## Scope lock` (หรือแก้ไฟล์ระหว่าง `--scan`) — ข้าม Verify และไม่ revert ให้ |
| `4` | Verify ยังไม่ผ่านหลังรอบแก้สูงสุด 2 รอบ หรือเจอ error ซ้ำ (circuit breaker) |
| `5` | `agy` ใช้งานไม่ได้ (หาย, quota, login, network, crash, เงียบเกิน `AGY_RUN_IDLE` ค่าเริ่มต้น 600s หรือถูกปิดด้วย `kit agy off`) |

## โครงสร้าง repo

```text
.
├── LICENSE                          # สงวนลิขสิทธิ์ (view-only); third-party skills ดู THIRD_PARTY.md
├── README.md                        # หน้านี้
├── kit                              # CLI จัดการสำเนา harness (save/diff/install/clone/detach/attach/agy/takeover/export)
└── home/                            # ไฟล์ที่ kit ติดตามเทียบกับ $HOME (/root)
    ├── AGENTS.md                    # กฎกลางที่ใช้ร่วมกันระหว่าง Claude Code และ Antigravity
    ├── CLAUDE.md                    # ขั้นตอนการแบ่งงาน Claude -> agy
    ├── .tmux.conf                   # ตั้งค่า tmux + OSC 52 clipboard สำหรับ Termux
    ├── .agents/
    │   ├── hooks.json               # ตัวอย่าง config hooks
    │   ├── hooks/                   # tier_harness.py, skill_harness.py, skill-harness.sh, block-github-merge.py, skill-routes.json, tests
    │   ├── skills/                  # 10 universal skills + THIRD_PARTY.md
    │   └── templates/               # PLAN.md, AGY_FALLBACK.md
    ├── .gemini/config/hooks.json    # config hooks ของ Antigravity
    └── .local/bin/                  # agy-run, ai-monitor.py
```

## คำสั่งและการติดตั้ง (จาก README เดิม)

```bash
./kit save "ข้อความ"            # หลังแก้ของกลาง: เก็บเข้า repo และ commit
./kit diff                       # ดูไฟล์ที่ต่างจากที่เก็บไว้
./kit install                    # กู้คืนลงเครื่อง (--force เขียนทับ โดยสำรองของเดิมก่อน)
./kit clone <url> [โฟลเดอร์]     # โคลนโดยตัด hook/settings และสกิลชื่อซ้ำของโปรเจกต์
./kit detach|attach <โปรเจกต์>   # ทำแบบเดียวกันกับโปรเจกต์ที่โคลนแล้ว / เอากลับมา
./kit agy [on|off]               # สวิตช์ทั้งเครื่อง: on = agy สแกนและเขียนโค้ด, off = ใช้ scanner กับ coder (ไม่ใส่ = ดูสถานะ)
./kit takeover <โปรเจกต์>        # ผู้ใช้เท่านั้น: ให้ Claude เขียนโค้ดเองได้ 2 ชั่วโมง
./kit export <โปรเจกต์>          # คัดลอกสกิลเข้าโปรเจกต์สำหรับใช้บน cloud
```

- `.config/git/ignore` กัน harness ในโปรเจกต์ไม่ให้ติดไปกับ push (ตั้งใจเพิ่มใช้ `git add -f`)
- **ไม่เก็บ:** token, credential, memory, settings ของ agy, ปลั๊กอินและ connector
- **ต้องติดตั้งเอง:** Claude Code, agy, git, python3, tmux และ login ใหม่

## ข้อจำกัด

- เป็นชุดตั้งค่าส่วนตัวสำหรับมือถือ Android เครื่องเดียว (Termux + PRoot)
- หลายไฟล์ผูก path ไว้กับ `/root` และ path ของ Termux (`proot-distro`)
- เผยแพร่เพื่อให้ดูแนวคิดและโครงสร้างเท่านั้น สงวนลิขสิทธิ์ (ดู `LICENSE` และ `home/.agents/skills/THIRD_PARTY.md`)

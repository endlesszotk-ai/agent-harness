# agent-kit (private)

สำเนาแบบมีเวอร์ชันของ harness กลาง: สกิล, hooks, กฎสั่งงาน, template PLAN.md, agy-run และ monitor

```bash
./kit save "ข้อความ"        # หลังแก้ของกลาง: เก็บเข้า repo และ commit
./kit diff                   # ดูไฟล์ที่ต่างจากที่เก็บไว้
./kit install                # กู้คืนลงเครื่อง (--force เขียนทับ โดยสำรองของเดิมก่อน)
./kit clone <url> [โฟลเดอร์] # โคลนโดยตัด hook/settings และสกิลชื่อซ้ำของโปรเจกต์
./kit detach|attach <โปรเจกต์> # ทำแบบเดียวกันกับโปรเจกต์ที่โคลนแล้ว / เอากลับมา
./kit agy [on|off]           # สวิตช์ทั้งเครื่อง: on = agy สแกนและเขียนโค้ด, off = ใช้ scanner กับ coder (ไม่ใส่ = ดูสถานะ)
./kit takeover <โปรเจกต์>   # ผู้ใช้เท่านั้น: ให้ Claude เขียนโค้ดเองได้ 2 ชั่วโมง
./kit export <โปรเจกต์>     # คัดลอกสกิลเข้าโปรเจกต์สำหรับใช้บน cloud (--with-scrutinize)
```

`.config/git/ignore` กัน harness ในโปรเจกต์ไม่ให้ติดไปกับ push (ตั้งใจเพิ่มใช้ `git add -f`)

ไม่เก็บ: token, credential, memory, settings ของ agy, ปลั๊กอินและ connector
ต้องติดตั้งเอง: Claude Code, agy, git, python3, tmux และ login ใหม่
repo นี้ต้องเป็น private เพราะ scrutinize ไม่มี license สำหรับเผยแพร่

#!/usr/bin/env python3
"""Copy long or finished checklist rows verbatim to the archive, so the main row can be shortened.

  checklist_archive.py [-C DIR]            list rows over the limit
  checklist_archive.py [-C DIR] ID [ID..]  append these rows, unchanged, to the archive
Never edits docs/PROJECT_CHECKLIST.md. Owner rows (O-xx) are refused.
"""
import datetime
import re
import subprocess
import sys
from pathlib import Path

LIMIT = 1000


def main(args):
    start = Path(".")
    if args[:1] == ["-C"]:
        start, args = Path(args[1]), args[2:]
    top = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    docs = Path(top.stdout.strip() or start) / "docs"
    main_file, archive = docs / "PROJECT_CHECKLIST.md", docs / "PROJECT_CHECKLIST_ARCHIVE.md"
    if not main_file.is_file():
        return f"not found: {main_file}"
    rows = {}
    for line in main_file.read_text(encoding="utf-8").splitlines():
        key = line.strip("| ").split("|")[0].strip(" *`") if line.startswith("|") else ""
        if key and key != "ID" and not set(key) <= set("-: ") and not re.match(r"O-\d", key):
            rows.setdefault(key, []).append(line)
    if not args:
        for key, lines in rows.items():
            for line in lines:
                if len(line) > LIMIT:
                    print(f"{key}: {len(line)} characters")
        return 0
    bad = [k for k in args if len(rows.get(k, [])) != 1]
    if bad:
        return f"nothing copied; need exactly one step row for: {', '.join(bad)}"
    old = archive.read_text(encoding="utf-8") if archive.exists() else "# Checklist archive\n\nAppend-only.\n"
    new = old if old.endswith("\n") else old + "\n"
    for key in args:
        if rows[key][0] in old:
            print(f"{key}: already in the archive")
            continue
        new += f"- {datetime.date.today()} — full row {key} before shortening: {rows[key][0]}\n"
        print(f"{key}: copied, now shorten the row in {main_file.name}")
    if new != old:
        archive.write_text(new, encoding="utf-8")
    return 0


sys.exit(main(sys.argv[1:]))

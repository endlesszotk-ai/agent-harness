#!/usr/bin/env python3
"""Universal Antigravity skill harness logic (called by skill-harness.sh).

Implements Antigravity's camelCase protojson hook contracts:
  session-start   SessionStart hook -> {"injectSteps": [{"systemMessage": ...}]}
  pre-invocation  PreInvocation hook -> gated on invocationNum == 0
  pre-tool        PreToolUse hook -> {"decision": "allow"|"deny", "reason": ...}
  post-tool       PostToolUse hook -> {} (tracks read SKILL.md files)
  check           CLI validator for SKILL.md files, routes, budgets, and gate tests
  checklist       CLI helper to print a short summary of docs/PROJECT_CHECKLIST.md
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

AGENTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS_DIR = os.path.join(AGENTS_DIR, "skills")
ROUTES_PATH = os.path.join(AGENTS_DIR, "hooks", "skill-routes.json")

DANGEROUS_GIT_PATTERNS = [
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+clean\s+-fd?\b",
    r"\bgit\s+branch\s+-D\b",
    r"\bgit\s+checkout\s+\.(?:\s|$)",
    r"\bgit\s+restore\s+\.(?:\s|$)",
    r"\bgit\s+push\b.*--force\b",
    r"\bgit\s+push\b(?:\s+.*)?\s-f(?:\s|$)",
]


def load_routes() -> dict:
    with open(ROUTES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def read_stdin_json() -> dict:
    try:
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))


def state_path(payload: dict) -> str:
    conv_id = str(payload.get("conversationId") or "default")
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", conv_id)
    art = payload.get("artifactDirectoryPath")
    if art and os.path.isdir(art):
        d = os.path.join(art, "scratch")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, f"skill-harness-{safe_id}.json")
    return os.path.join(tempfile.gettempdir(), f"agy-skill-harness-{safe_id}.json")


def load_state(payload: dict) -> dict:
    p = state_path(payload)
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"announced": [], "read": [], "gated": [], "first_done": False}


def save_state(payload: dict, st: dict) -> None:
    p = state_path(payload)
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:
        pass


def match_pattern(pattern: str, text: str) -> bool:
    if any(ord(c) > 127 for c in pattern):
        return pattern in text
    return bool(re.search(pattern, text, re.IGNORECASE))


def matched_skills(routes: dict, section: str, text: str) -> list[str]:
    out = []
    for name, cfg in routes.get(section, {}).items():
        if any(match_pattern(p, text) for p in cfg.get("patterns", [])):
            out.append(name)
    return out


def active_repo_root(payload: dict) -> str:
    cwd = payload.get("cwd")
    if cwd and os.path.isdir(cwd):
        return cwd
    ws = payload.get("workspacePaths") or []
    if ws and os.path.isdir(ws[0]):
        return ws[0]
    return os.getcwd()


def find_handoff(root: str) -> str | None:
    for rel in (".claude/HANDOFF.md", ".agents/HANDOFF.md"):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            return rel
    return None


def git_summary(root: str) -> str:
    try:
        branch = subprocess.check_output(
            ["git", "-C", root, "branch", "--show-current"],
            stderr=subprocess.DEVNULL, text=True, timeout=2
        ).strip()
        if not branch:
            return ""
        log = subprocess.check_output(
            ["git", "-C", root, "log", "-3", "--oneline"],
            stderr=subprocess.DEVNULL, text=True, timeout=2
        ).strip()
        return f"git: {branch} | {log.replace(chr(10), ' ; ')}"
    except Exception:
        return ""


def parse_frontmatter(path: str) -> tuple[dict, str]:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    meta: dict = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def required_for_tool(routes: dict, tool_name: str, args: dict) -> list[str]:
    needed: list[str] = []
    gate = routes.get("gate", {})
    if tool_name in ("edit_file", "write_file"):
        path = str(args.get("Path") or "")
        for skill, patterns in gate.get("paths", {}).items():
            if any(re.search(p, path) for p in patterns):
                needed.append(skill)
    elif tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        for skill, patterns in gate.get("commands", {}).items():
            if any(re.search(p, cmd) for p in patterns):
                needed.append(skill)
    return needed


def project_notes(root: str) -> list[str]:
    """Point agy at the rules and skills of the project it was opened in."""
    top = root
    while top != os.path.dirname(top) and not os.path.exists(os.path.join(top, ".git")):
        top = os.path.dirname(top)
    if not os.path.exists(os.path.join(top, ".git")):
        top = root
    notes = []
    rules = [os.path.join(top, n) for n in ("AGENTS.md", "GEMINI.md", "CLAUDE.md") if os.path.isfile(os.path.join(top, n))]
    if top != "/root":
        notes.append("Read /root/AGENTS.md for the shared rules. Do the work yourself; never call agy-run.")
    if rules and top != "/root":
        notes.append("Read these project rules before working: " + ", ".join(rules))
    found: dict[str, str] = {}
    for base in (".claude/skills", ".agents/skills"):  # .claude is the tracked, current copy
        folder = os.path.join(top, base)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            path = os.path.join(folder, name, "SKILL.md")
            if os.path.isfile(path) and not os.path.isdir(os.path.join(SKILLS_DIR, name)):
                found.setdefault(name, path)
    if found and top != "/root":
        notes.append("Project skills (read the ones the task touches): " + ", ".join(found.values()))
    return notes


def mode_session_start(routes: dict) -> None:
    payload = read_stdin_json()
    p = state_path(payload)
    try:
        if os.path.exists(p):
            os.remove(p)
    except OSError:
        pass
    root = active_repo_root(payload)
    lines = [
        "[skill-harness] Active via /root/.agents/hooks.json (universal for Antigravity & any project).",
        f"Skills dir: {SKILLS_DIR} | Repo rules (AGENTS.md / GEMINI.md / CLAUDE.md) win on conflict.",
        "Tiers: base=guidelines (+checklist when docs/PROJECT_CHECKLIST.md exists), "
        "domain/conditional loaded on demand via prompt keywords. Destructive git commands are blocked.",
    ]
    lines.extend(project_notes(root))
    g = git_summary(root)
    if g:
        lines.append(g)
    ho = find_handoff(root)
    if ho:
        lines.append(f"Handoff file present: {ho} (read only if resuming earlier work).")
    emit({"injectSteps": [{"systemMessage": {"systemMessage": "\n".join(lines)}}]})


def mode_pre_invocation(routes: dict) -> None:
    payload = read_stdin_json()
    # Gate strictly on invocationNum == 0 so we don't repeat on every tool follow-up.
    if int(payload.get("invocationNum", 0)) != 0:
        emit({"injectSteps": [], "terminationBehavior": ""})
        return
    st = load_state(payload)
    user_text = str(payload.get("lastUserInput") or "")
    root = active_repo_root(payload)
    notes: list[str] = []

    if not st.get("first_done"):
        base_skills = list(routes.get("base", []))
        if os.path.isfile(os.path.join(root, "docs", "PROJECT_CHECKLIST.md")):
            base_skills.extend(routes.get("base_when_checklist", []))
        paths = [os.path.join(SKILLS_DIR, s, "SKILL.md") for s in base_skills]
        notes.append("Base skills for this session: " + ", ".join(paths))
        st["first_done"] = True
        for s in base_skills:
            if s not in st["announced"]:
                st["announced"].append(s)

    hits_domain = [s for s in matched_skills(routes, "domain", user_text) if s not in st["announced"]]
    hits_cond = [s for s in matched_skills(routes, "conditional", user_text) if s not in st["announced"]]
    if hits_domain:
        notes.append("Matching domain skills: " + ", ".join(
            f"{s} ({SKILLS_DIR}/{s}/SKILL.md)" for s in hits_domain
        ))
        st["announced"].extend(hits_domain)
    if hits_cond:
        notes.append("Matching conditional skills: " + ", ".join(
            f"{s} ({SKILLS_DIR}/{s}/SKILL.md)" for s in hits_cond
        ))
        st["announced"].extend(hits_cond)

    save_state(payload, st)
    if not notes:
        emit({"injectSteps": [], "terminationBehavior": ""})
        return
    msg = "[skill-harness] " + " | ".join(notes)
    emit({"injectSteps": [{"systemMessage": {"systemMessage": msg}}], "terminationBehavior": ""})


def mode_pre_tool(routes: dict) -> None:
    payload = read_stdin_json()
    tc = payload.get("toolCall") or {}
    tool_name = str(tc.get("name") or "")
    args = tc.get("args") or {}

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        for pat in DANGEROUS_GIT_PATTERNS:
            if re.search(pat, cmd):
                emit({
                    "decision": "deny",
                    "reason": f"[skill-harness] Blocked dangerous git command matching {pat!r}. Ask the user before running destructive git commands.",
                })
                return

    needed = required_for_tool(routes, tool_name, args)
    if not needed:
        emit({"decision": "allow"})
        return

    st = load_state(payload)
    read_set = set(st.get("read", []))
    gated_set = set(st.get("gated", []))
    missing = [s for s in needed if s not in read_set and s not in gated_set]
    if not missing:
        emit({"decision": "allow"})
        return

    # Refuse once per skill per session; retry always passes so hooks never deadlock work.
    st["gated"] = list(gated_set | set(missing))
    save_state(payload, st)
    paths = ", ".join(f"{SKILLS_DIR}/{s}/SKILL.md" for s in missing)
    emit({
        "decision": "deny",
        "reason": f"[skill-harness] Read {paths} before this action (retried call will pass).",
    })


def mode_post_tool() -> None:
    payload = read_stdin_json()
    tc = payload.get("toolCall") or {}
    if tc.get("name") == "read_file":
        path = str((tc.get("args") or {}).get("Path") or "")
        m = re.search(r"/skills/([^/]+)/SKILL\.md$", path)
        if m:
            st = load_state(payload)
            if m.group(1) not in st["read"]:
                st["read"].append(m.group(1))
                save_state(payload, st)
    emit({})


def mode_check(routes: dict) -> None:
    problems: list[str] = []
    budgets = routes.get("budgets", {})
    desc_max = int(budgets.get("description_max_chars", 260))

    if not os.path.isdir(SKILLS_DIR):
        print(f"skill-harness check: FAIL (missing {SKILLS_DIR})", file=sys.stderr)
        sys.exit(1)

    folders = sorted(
        d for d in os.listdir(SKILLS_DIR)
        if os.path.isdir(os.path.join(SKILLS_DIR, d))
    )
    seen: dict[str, list[str]] = {}
    for tier in ("base", "manual"):
        for name in routes.get(tier, []):
            seen.setdefault(name, []).append(tier)
    for tier in ("domain", "conditional"):
        for name in routes.get(tier, {}).keys():
            seen.setdefault(name, []).append(tier)

    for folder in folders:
        skill_md = os.path.join(SKILLS_DIR, folder, "SKILL.md")
        if not os.path.isfile(skill_md):
            problems.append(f"skill {folder}: missing SKILL.md")
            continue
        meta, _ = parse_frontmatter(skill_md)
        if meta.get("name") != folder:
            problems.append(f"skill {folder}: frontmatter name {meta.get('name')!r} != folder")
        desc = meta.get("description", "")
        if not desc:
            problems.append(f"skill {folder}: missing description")
        elif len(desc) > desc_max:
            problems.append(f"skill {folder}: description {len(desc)} chars > {desc_max}")
        tiers = seen.get(folder, [])
        if len(tiers) != 1:
            problems.append(f"skill {folder}: classified {len(tiers)} times ({tiers}); must be 1")

    for name, tiers in seen.items():
        if name not in folders:
            problems.append(f"routes: {name} ({tiers}) has no folder in {SKILLS_DIR}")

    for section in ("domain", "conditional"):
        for name, cfg in routes.get(section, {}).items():
            for p in cfg.get("patterns", []):
                if any(ord(c) > 127 for c in p):
                    continue
                try:
                    re.compile(p)
                except re.error as e:
                    problems.append(f"routes: {name} pattern {p!r} invalid regex: {e}")

    # Gate self-tests
    cases = [
        ("run_command", {"CommandLine": "git push -u origin HEAD"}, "qa"),
        ("run_command", {"CommandLine": "gh pr create --fill"}, "qa"),
        ("run_command", {"CommandLine": "npx vercel deploy --prod"}, "qa"),
        ("edit_file", {"Path": "/root/Line-direct-order/.github/workflows/ci.yml"}, "qa"),
    ]
    for tool, args, want in cases:
        got = required_for_tool(routes, tool, args)
        if want not in got:
            problems.append(f"gate self-test failed: {tool} {args} -> {got}, expected {want}")

    if problems:
        print("skill-harness check: FAIL")
        for p in problems:
            print("  -", p)
        sys.exit(1)

    total_desc = sum(
        len(parse_frontmatter(os.path.join(SKILLS_DIR, d, "SKILL.md"))[0].get("description", ""))
        for d in folders
    )
    print(
        f"skill-harness check: PASS ({len(folders)} skills: "
        f"{len(routes.get('base', []))} base, {len(routes.get('domain', {}))} domain, "
        f"{len(routes.get('conditional', {}))} conditional, {len(routes.get('manual', []))} manual; "
        f"descriptions {total_desc} chars)"
    )


def mode_checklist(target: str | None) -> None:
    root = target or os.getcwd()
    path = os.path.join(root, "docs", "PROJECT_CHECKLIST.md")
    if not os.path.isfile(path):
        print(f"No docs/PROJECT_CHECKLIST.md in {root}")
        return
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    print(f"# Checklist preview ({path}, {len(lines)} lines)")
    for line in lines[:40]:
        print(line)
    if len(lines) > 40:
        print(f"... ({len(lines) - 40} more lines)")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    routes = load_routes()
    if mode == "session-start":
        mode_session_start(routes)
    elif mode == "pre-invocation":
        mode_pre_invocation(routes)
    elif mode == "pre-tool":
        mode_pre_tool(routes)
    elif mode == "post-tool":
        mode_post_tool()
    elif mode == "check":
        mode_check(routes)
    elif mode == "checklist":
        mode_checklist(sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        print(f"unknown mode: {mode}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()

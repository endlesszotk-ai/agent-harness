#!/usr/bin/env python3
"""Machine-wide Claude Code hooks: agy writes project code; when agy is unavailable the
3-tier team takes over (main session plans, `coder` (Sonnet) writes, `scanner` (Haiku) reads).

Modes (called from ~/.claude/settings.json, payload JSON on stdin):
  pre-tool       secret guard (all agents), scanner Bash allowlist, coder scope lock and
                 anti-cheat, agy guard (nobody but agy writes project code by default; coder and
                 scanner start only while agy is off or unavailable)
  post-tool      records code files changed by Edit/Write/Bash, reports coder's check result
  subagent-start registers a running subagent (the main Stop waits while a coder runs)
  subagent-stop  coder finished: run PLAN.md Verify, else the project's checks; failures go
                 back to coder (max 2)
  stop           main session finished with unchecked code: run the project's checks
Context limit (pre-tool and stop, main session only): at 250k tokens only the handoff may still be done.

Adapted 2026-12-26 from endlesszotk-ai/Line-direct-order .claude/hooks/tier_harness.py (0759679).
Differences: the repo is found from the edited file, "Opus guard" became the agy guard, PLAN.md
gives scope and checks, no Fast Mode. A crash never blocks work (fail-open, stderr line).
"""
from __future__ import annotations

import fnmatch  # hashlib, runpy and subprocess are imported where used: this runs on every tool call
import json
import os
import re
import shlex
import signal
import sys
import time
from pathlib import Path

CODE_EXT = {
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".scss", ".html", ".py", ".sh",
    ".lua", ".sql", ".prisma", ".json", ".yml", ".yaml", ".toml", ".svg",
}
SECRET_NAME = re.compile(
    r"^(\.env(\..+)?|\.envrc|.*\.(pem|key|p12|pfx|jks|keystore)|id_(rsa|ed25519|ecdsa|dsa).*"
    r"|credentials\.json|\.npmrc|\.pypirc|\.netrc|\.git-credentials|\.pgpass|.*\.tfstate.*)$",
    re.I,
)
SECRET_OK = re.compile(r"^\.env\.(example|sample|template|dist)$", re.I)
SECRET_DIRS = [os.path.expanduser(p) for p in ("~/.ssh", "~/.aws", "~/.kube", "~/.config/gcloud")]
LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb"}
CHEAT = [r"@ts-ignore", r"@ts-expect-error", r"eslint-disable", r"\bas any\b", r":\s*any\b",
         r"\bas unknown as\b", r"catch\s*(\([^)]*\))?\s*\{\s*\}", r"#\s*noqa", r"#\s*type:\s*ignore"]
SHELL_META = re.compile(r"[;&|<>`$\n\\]")
GIT_READ = re.compile(r"^git --no-pager (?:-c core\.quotepath=false )?(status|diff|log|grep|show)(?: (.*))?$")
GIT_BAD_FLAG = re.compile(
    r"^(--output.*|-o|-O.*|--ext-diff|--textconv|--open-files-in-pager.*|--no-index|--untracked|"
    r"--exec-path.*|--config-env.*|--git-dir.*|--work-tree.*|-C|--paginate|-p)$")
DENIED = False  # set by deny(): a hook run may print only one JSON object
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
CHECK_NAMES = ("typecheck", "lint", "test")
CODER_RUN_TTL_SEC = 1800  # a registered coder older than this is treated as gone
CHECK_SEC, CHECK_TOTAL_SEC = 240, 540  # the hook timeout in settings.json is 600
AGY_RUN = Path.home() / ".local" / "bin" / "agy-run"
MARKERS = Path.home() / ".cache" / "agy-run" / "takeover"  # written by agy-run and `kit takeover`
AGY_OFF = MARKERS.parent / "off"  # `kit agy off`: agy counts as unavailable everywhere until `kit agy on`
TAKEOVER_SEC = 2 * 3600
TINY, SMALL = 5, 30  # lines per Edit the main session may write itself: anywhere / in a small job
SMALL_FILES = 2  # a small job changes at most this many code files; counted until the end-of-turn checks
EXEMPT = {Path.home() / "agent-kit"}
READ_MAX = 40_000  # characters of project code the main session may read itself before agy must scan
READ_AFTER_SCAN = 20_000  # what each scan gives back, to check the lines agy cites
CTX_STOP = int(os.environ.get("TIER_CTX_STOP") or 250_000)  # hard stop: only the handoff after this
CTX_WRAP = 200_000  # finish the current step, then hand off
CTX_NOTES = (150_000, CTX_WRAP)  # tell Claude the size here, so it can judge the 300k rule


# ---------- helpers ----------
def git_root(path) -> Path | None:
    p = Path(os.path.realpath(path))
    return next((d for d in (p, *p.parents) if (d / ".git").exists()), None)


def repo_root(payload: dict, st: dict | None = None) -> Path:
    if st and st.get("root"):
        return Path(st["root"])
    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    paths = target_paths(payload.get("tool_name", ""), payload.get("tool_input") or {})[:1]
    return (git_root(cwd / paths[0]) if paths and paths[0] else None) or git_root(cwd) or cwd


def load_plan(root: Path) -> tuple[list, list]:
    """(Scope lock, Verify commands) of the repo's PLAN.md, parsed exactly as agy-run does."""
    try:
        import runpy
        return runpy.run_path(str(AGY_RUN))["parse_plan"]((root / "PLAN.md").read_text(encoding="utf-8"))
    except Exception:
        return [], []


def takeover(root: Path) -> str:
    """"" = agy must do it; "5" = agy unavailable, coder may; anything else = Claude may too."""
    import hashlib
    m = MARKERS / hashlib.sha256(str(root).encode()).hexdigest()[:16]
    off = "5" if AGY_OFF.exists() else ""
    try:
        return (m.read_text().strip() or "user") if time.time() - m.stat().st_mtime < TAKEOVER_SEC else off
    except OSError:
        return off


def subagent_guard(kind: str) -> str | None:
    """Reason to refuse starting coder/scanner, or None. Any repo's marker counts: the session's
    folder is often not the project, and quota, login or network trouble hits every project."""
    if kind not in ("coder", "scanner", "Explore") or AGY_OFF.exists():
        return None
    for m in MARKERS.glob("*"):
        try:
            if time.time() - m.stat().st_mtime < TAKEOVER_SEC and (kind == "coder" or m.read_text().strip() == "5"):
                return None
        except OSError:
            continue
    how = "agy-run --scan -C <project> BRIEF_FILE" if kind != "coder" else "agy-run -C <project>"
    return (f"agy is on, so it does the work of `{kind}`: run `{how}`. `{kind}` is allowed after agy-run exits 5 "
            "or when the user switches agy off (`kit agy off`).")


def load_config(root: Path) -> dict:
    try:
        return json.loads((root / ".claude" / "harness-checks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def state_path(name: str) -> Path:
    tmp = next((d for d in map(os.environ.get, ("TMPDIR", "TEMP", "TMP")) if d and os.path.isdir(d)), "/tmp")
    return Path(tmp) / f"tier-harness-{re.sub(r'[^A-Za-z0-9_-]', '', name)}.json"


def load_state(session: str) -> dict:
    try:
        return json.loads(state_path(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(session: str, st: dict) -> None:
    if session:
        state_path(session).write_text(json.dumps(st), encoding="utf-8")


def nlines(s: str) -> int:
    s = (s or "").replace("\r\n", "\n")
    if not s:
        return 0
    return len(s[:-1].split("\n")) if s.endswith("\n") else len(s.split("\n"))


def rel(root: Path, p: str) -> str | None:
    """Repo-relative POSIX path, or None when the path is outside the repo."""
    try:
        return Path(os.path.realpath(p if os.path.isabs(p) else root / p)).relative_to(root).as_posix()
    except ValueError:
        return None


def is_code(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return Path(name).suffix.lower() in CODE_EXT or name.endswith(".d.ts")


def globmatch(path: str, globs: list) -> bool:
    for g in globs or []:
        g = g + "**" if g.endswith("/") else g
        if fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.replace("**/", "")):
            return True
    return False


def is_secret(p: str) -> bool:
    real = os.path.realpath(os.path.expanduser(p))
    if any(real == d or real.startswith(d + os.sep) for d in SECRET_DIRS):
        return True
    name = (os.path.basename(real.rstrip("/")) or os.path.basename(p)).rstrip("*?")
    return bool(SECRET_NAME.match(name)) and not SECRET_OK.match(name)


def deny(reason: str) -> None:
    global DENIED
    DENIED = True
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))


def edit_parts(tool: str, ti: dict, root: Path) -> tuple[str, str]:
    """(old, new) text of one edit; Write compares with the file on disk."""
    if tool == "Write":
        try:
            old = Path(ti.get("file_path", "")).read_text(encoding="utf-8")
        except OSError:
            old = ""
        return old, ti.get("content", "")
    if tool == "MultiEdit":
        edits = ti.get("edits") or []
        return "\n".join(e.get("old_string", "") for e in edits), "\n".join(e.get("new_string", "") for e in edits)
    return ti.get("old_string", ""), ti.get("new_string", "")


# ---------- context limit ----------
CTX_FILES = {"HANDOFF.md", "PLAN.md", "PROJECT_CHECKLIST.md"}
CTX_BASH = re.compile(r"(?:cd|ls|pwd|date|mkdir|head|tail)\b|git\s+(?:-C\s+\S+\s+|--no-pager\s+)*"
                      r"(?:status|diff|log|show|branch|rev-parse|add|commit|push)\b|gh\s+pr\s+(?:create|view|list)\b")


def context_tokens(payload: dict) -> int:
    """Context size after the main session's last reply; 0 when unknown or just compacted."""
    try:
        with open(payload.get("transcript_path") or "", "rb") as f:
            size = f.seek(0, 2)
            for span in (1 << 19, 1 << 23):  # the last reply is nearly always in the first 512 KB
                f.seek(max(0, size - span))
                for line in reversed(f.read().split(b"\n")):
                    if b'"compact_boundary"' not in line and b'"usage"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:  # cut in half by the seek, or still being written
                        continue
                    if d.get("subtype") == "compact_boundary":
                        return 0
                    msg = d.get("message")
                    use = msg.get("usage") if d.get("type") == "assistant" and isinstance(msg, dict) else None
                    if use and not d.get("isSidechain") and msg.get("model") != "<synthetic>":
                        return sum(use.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                             "cache_read_input_tokens", "output_tokens"))
                if span >= size:
                    break
    except OSError:
        pass
    return 0


def handoff_only(tool: str, ti: dict) -> bool:
    """Is this call part of saving the handoff?"""
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        path = ti.get("file_path") or ""
        return os.path.basename(path) in CTX_FILES or path.endswith("/handoff/SKILL.md") or (
            "/.claude/projects/" in path and "/memory/" in path)
    if tool == "Bash":
        text = re.sub(r'"[^"]*"|\'[^\']*\'', "Q", split_heredocs(ti.get("command", ""))[0])
        parts = [x.strip() for x in re.split(r"&&|\|\||[;|\n]", text)]
        return all(CTX_BASH.match(x) for x in parts if x)
    return tool in ("TaskStop", "ToolSearch") or (tool == "Skill" and ti.get("skill") == "handoff")


def context_gate(payload: dict) -> str:
    """Deny everything but the handoff at the limit; below it, return a note at each size step."""
    session = payload.get("session_id") or ""
    if not session or payload.get("agent_type") or payload.get("agent_id"):
        return ""
    used, key = context_tokens(payload), session + "-ctx"
    if used >= CTX_STOP:
        tool, ti = payload.get("tool_name", ""), payload.get("tool_input") or {}
        if handoff_only(tool, ti):
            if tool in ("Edit", "Write", "MultiEdit") and os.path.basename(ti.get("file_path") or "") == "HANDOFF.md":
                save_state(key, {**load_state(key), "saved": True})
            return ""
        deny(f"context limit: {used // 1000}k tokens used, the user's limit is {CTX_STOP // 1000}k. Stop this job now, even if it is "
             "half done. Save the handoff with the `handoff` skill (state, next steps, what is unfinished or "
             "unchecked, background jobs still running), then tell the user to type /clear and resume from the "
             "handoff. Only the handoff files, git/gh pr commands for them and TaskStop still work.")
        return ""
    step = max((n for n in CTX_NOTES if used >= n), default=0)
    st = load_state(key)
    if st.get("step", 0) == step and not st.get("saved") and not st.get("asked"):
        return ""
    save_state(key, {"step": step})  # also forgets the limit after a /compact
    if step <= st.get("step", 0):
        return ""
    advice = ("Finish only the step in progress, then save the handoff and tell the user to /clear; start no new part"
              if step >= CTX_WRAP else "If the rest of this job is sure to pass 300k, save the handoff now and tell the "
              "user to /clear")
    return (f"[context] {used // 1000}k tokens used; work stops at {CTX_STOP // 1000}k. {advice} "
            "(see CLAUDE.md, Context limit).")


def context_stop(payload: dict) -> bool:
    """End of turn at the limit: ask once for the handoff, then tell the user to /clear. True = handled."""
    used, key = context_tokens(payload), payload["session_id"] + "-ctx"
    if used < CTX_STOP:
        return False
    st = load_state(key)
    if not st.get("saved") and not st.get("asked"):
        save_state(key, {**st, "asked": True})
        print(json.dumps({"decision": "block", "reason": (
            f"[context] {used // 1000}k tokens used, the user's limit is {CTX_STOP // 1000}k. Save the handoff now with the `handoff` "
            "skill, then tell the user to type /clear and resume from it. Do nothing else.")}))
        return True
    pending = load_state(payload["session_id"]).get("pending")
    print(json.dumps({"systemMessage": (
        f"[context] ใช้ไป {used // 1000}k แล้ว (เพดาน {CTX_STOP // 1000}k) "
        + ("บันทึก handoff แล้ว" if st.get("saved") else "ยังไม่พบว่ามีการบันทึก handoff")
        + " พิมพ์ /clear แล้วสั่ง \"ทำต่อจาก handoff\""
        + (f" | ยังไม่ได้รัน checks ของโค้ดที่แก้: {', '.join(pending[:8])}" if pending else ""))}, ensure_ascii=False))
    return True


# ---------- pre-tool ----------
def target_paths(tool: str, ti: dict) -> list:
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        return [ti.get("file_path", "")]
    if tool == "NotebookEdit":
        return [ti.get("notebook_path", "")]
    if tool in ("Grep", "Glob"):
        return [x for x in (ti.get("path"), ti.get("glob"), ti.get("pattern") if tool == "Glob" else None) if x]
    return []


def bash_tokens(cmd: str) -> list:
    try:
        return shlex.split(cmd, comments=False)
    except ValueError:
        return cmd.split()


def scanner_bash_ok(cmd: str, cfg: dict) -> str | None:
    """None when the scanner may run cmd, else the reason."""
    cmd = cmd.strip()
    allowed = {cfg.get(k, "") for k in CHECK_NAMES + ("build_optional",)} - {""}
    if cmd in allowed:
        return None
    if SHELL_META.search(cmd):
        return "shell metacharacters, chaining, redirection and substitution are not allowed"
    if any(re.fullmatch(rx, cmd) for rx in cfg.get("scanner_allowlist", [])):
        return None
    m = GIT_READ.match(cmd)
    if not m:
        return "not in the allowlist (project checks, scanner_allowlist, read-only `git --no-pager status|diff|log|grep|show`)"
    args = bash_tokens(m.group(2) or "")
    bad = [a for a in args if GIT_BAD_FLAG.match(a) or (":" in a and not a.startswith("-"))]
    if bad:
        return f"git argument not allowed: {bad[0]}"
    if m.group(1) == "show" and not {"--stat", "--name-only", "--name-status"} & set(args):
        return "git show needs --stat, --name-only or --name-status"
    return None


HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(.*?)(?:^[ \t]*\2[ \t]*$|\Z)", re.S | re.M)
SCRIPT_WRITE = re.compile(r"write_text|writeFile|\.write\(|open\([^)]*['\"][wax]\+?['\"]")
SCRIPT_PATH = re.compile(r"['\"]([\w./@()\[\]-]+\.\w+)['\"]")


def split_heredocs(cmd: str) -> tuple[str, list]:
    """(cmd without heredoc bodies, bodies): a body is data, not shell syntax."""
    bodies = [m.group(4) for m in HEREDOC.finditer(cmd)]
    return HEREDOC.sub(lambda m: "<< HEREDOC" + m.group(3) + "\n", cmd), bodies


def next_cwd(args: list, cwd: Path | None) -> Path | None:
    """Working directory after `cd args` (None when unknown)."""
    if not args:
        return Path.home()
    arg = os.path.expanduser(args[0])
    if arg == "-" or "$" in arg or (cwd is None and not os.path.isabs(arg)):
        return None
    return Path(os.path.realpath(os.path.join(cwd or "/", arg)))


def bash_write_targets(cmd: str, start: Path) -> list:
    """Absolute code files a Bash command would write (best effort; unknown paths are skipped)."""
    text, bodies = split_heredocs(cmd)
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters = True, ""
    try:
        tokens = list(lex)
    except ValueError:
        return []
    segments, seg = [], []
    for t in tokens + [";"]:
        if t and set(t) <= set(";|&()"):
            segments.append(seg)
            seg = []
        else:
            seg.append(t)
    hits, cwd = [], start

    def add(path: str) -> None:
        if "$" in path or (cwd is None and not os.path.isabs(path)):
            return
        r = os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(path)))
        if is_code(r) and r not in hits:
            hits.append(r)

    for seg in segments:
        words, i = [], 0
        while i < len(seg):
            if seg[i] in (">", ">>", ">|", "&>", "&>>") and i + 1 < len(seg):
                add(seg[i + 1])
                i += 2
                continue
            words.append(seg[i])
            i += 1
        while words and (words[0] in ("sudo", "env", "command") or re.match(r"^\w+=", words[0])):
            words.pop(0)
        if not words:
            continue
        name, args = os.path.basename(words[0]), words[1:]
        plain = [a for a in args if not a.startswith("-")]
        if name == "cd":
            cwd = next_cwd(args, cwd)
        elif name == "tee" or (name in ("sed", "perl")
                               and any(re.match(r"^(-[a-zA-Z]*i|--in-place)", a) for a in args)):
            for a in plain:
                add(a)
        elif name in ("cp", "mv") and len(plain) > 1:
            into = cwd and os.path.isdir(os.path.join(cwd, plain[-1]))
            for src in plain[:-1]:
                add(os.path.join(plain[-1], os.path.basename(src)) if into else plain[-1])
        elif re.match(r"^(python[\d.]*|node|tsx)$", name):
            for script in bodies + [args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-c", "-e")]:
                if SCRIPT_WRITE.search(script):
                    for path in SCRIPT_PATH.findall(script):
                        add(path)
    return hits


def agy_guard(payload: dict, paths: list) -> str | None:
    """Reason to refuse, or None. paths: absolute files this call writes."""
    tool, ti, agent = payload.get("tool_name"), payload.get("tool_input") or {}, payload.get("agent_type") or ""
    for path in paths:
        root = git_root(os.path.dirname(path))
        if root is None or root in EXEMPT or path.lower().endswith(".md"):
            continue
        state = takeover(root)
        if state and (agent == "coder" or state != "5"):
            continue
        if tool == "Edit" and not agent and not ti.get("replace_all"):
            size = max(nlines(ti.get("old_string", "")), nlines(ti.get("new_string", "")))
            direct = load_state(payload.get("session_id") or "").get("direct") or []
            others = [p for p in direct if p != path and git_root(os.path.dirname(p)) == root]
            if size <= (SMALL if state or len(others) < SMALL_FILES else TINY):
                continue
        if state:
            return (f"agy is off or unavailable for {root}: send this to the `coder` subagent with {root}/PLAN.md "
                    f"(edits up to {SMALL} lines may be made directly with Edit).")
        return (f"only a small job (Edit, up to {SMALL} lines each, at most {SMALL_FILES} existing code files) is done "
                f"directly; other code in {root} is written by agy. Write PLAN.md and run `agy-run -C {root}`; if that exits 5, "
                "use the `coder` subagent. Do not split the edit or go through the shell. If Claude must write it, "
                f"ask the user to type: ! /root/agent-kit/kit takeover {root}")
    return None


def code_reads(payload: dict) -> list:
    """(repo root, code files named) for each part of this call that prints project code. Diffs, file lists,
    counts and output sent to a file (a brief for agy) are free."""
    tool, ti = payload.get("tool_name"), payload.get("tool_input") or {}
    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    if tool in ("Read", "Grep"):
        path = os.path.realpath(cwd / (ti.get("file_path") or ti.get("path") or ""))
        listing = tool == "Grep" and ti.get("output_mode", "files_with_matches") != "content"
        root = git_root(path)
        if root is None or root in EXEMPT or listing or (os.path.isfile(path) and not is_code(path)):
            return []
        return [(root, [path] if os.path.isfile(path) else [])]
    if tool != "Bash":
        return []
    lex = shlex.shlex(split_heredocs(ti.get("command", ""))[0].replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.commenters, lex.whitespace_split = "", True  # keeps {a,b}.ts and $f in one piece
    try:
        tokens = list(lex)
    except ValueError:
        return []
    known = dict(m.groups() for t in tokens for m in [re.match(r"(\w+)=(.+)", t)] if m)
    tokens = [re.sub(r"\$\{?(\w+)\}?", lambda m: known.get(m[1], m[0]), t) for t in tokens]
    parts, sep = [[]], [";"]
    for t in tokens:
        if t in ("&&", "||", ";", "|", "&", "(", ")"):
            parts.append([])
            sep.append(t)
        else:
            parts[-1].append(t)
    found = []
    for i, args in enumerate(parts):
        while args and (args[0] in ("do", "then", "else", "{", "time") or re.match(r"\w+=", args[0])):
            args = args[1:]
        if not args:
            continue
        if args[0] == "cd":
            cwd = next_cwd(args[1:], cwd) or cwd
            continue
        if sep[i] == "|":
            continue  # filters what an earlier command printed
        end = next((j for j in range(i + 1, len(parts)) if sep[j] != "|"), len(parts))
        pipe = [t for p in parts[i:end] for t in p]
        if any(t in (">", ">>") and pipe[k - 1] != "2" and pipe[k + 1:k + 2] != ["/dev/null"] for k, t in enumerate(pipe)):
            continue
        cmd, rest, here = os.path.basename(args[0]), args[1:], cwd
        if cmd == "git":
            while rest and rest[0].startswith("-"):
                if rest[0] == "-C" and len(rest) > 1:
                    here = Path(os.path.realpath(here / os.path.expanduser(rest[1])))
                rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
            cmd = "git " + (rest.pop(0) if rest else "")
        search = cmd in ("grep", "egrep", "rg", "git grep")
        if not search and cmd not in ("cat", "sed", "head", "tail", "awk", "nl", "less", "more", "bat", "git show"):
            continue
        if search and any(re.fullmatch(r"-[a-zA-Z]*[lcqL][a-zA-Z]*|--(count|files.*|name-only|quiet)", t) for t in rest):
            continue
        if cmd == "git show" and any(t in ("--stat", "--name-only", "--name-status") for t in rest):
            continue
        names = [t.split(":", 1)[-1] if cmd == "git show" else t for t in rest if not t.startswith("-")]
        paths = [os.path.realpath(here / os.path.expanduser(n)) for n in names if len(n) < 300]
        files = [p for p in paths if os.path.isfile(p)]
        code = [p for p in files if is_code(p)]
        globbed = [n for n in names if is_code(n)]
        if not code and not globbed and (not search or files):
            continue  # documents, logs
        where = next((p for p in code or paths if os.path.exists(p) and git_root(p)), str(here))
        root = git_root(where)
        if root and root not in EXEMPT:
            found.append((root, code if len(code) >= len(globbed) else []))
    return found


def scan_guard(payload: dict) -> str | None:
    """Reason to refuse more code reading by the main session: past READ_MAX, agy scans."""
    key = (payload.get("session_id") or "") + "-scan"
    tool, ti = payload.get("tool_name"), payload.get("tool_input") or {}
    st = load_state(key)
    if tool == "Bash" and re.search(r"(?:^|[;&|\n]\s*)(?:\S*/)?agy-run\s(?=[^;&|\n]*--scan)(?![^;&|\n]*--help)", ti.get("command", "")):
        if st.get("spent", 0) > READ_MAX - READ_AFTER_SCAN:  # also when the scan then fails: never a dead end
            save_state(key, {"spent": READ_MAX - READ_AFTER_SCAN})
        return None
    if st.get("spent", 0) < READ_MAX:
        return None
    for root, files in code_reads(payload):
        state = takeover(root)
        if state and state != "5":
            continue  # Claude has to finish this code itself
        if files:
            import subprocess
            done = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-uall", "--", *files],
                                  capture_output=True, text=True, timeout=10).stdout
            if len(done.splitlines()) >= len(set(files)):
                continue  # reviewing changed and new files
        how = (f"start the `scanner` subagent (agy is off or unavailable for {root})" if state else
               f"put every open question in one brief file and run `agy-run --scan -C {root} BRIEF_FILE`")
        return (f"you have read {st['spent'] // 1000}k characters of project code yourself (limit {READ_MAX // 1000}k). "
                f"Now {how}; that gives {READ_AFTER_SCAN // 1000}k back for checking the cited lines. Still free: "
                "git diff, changed or new files, `git grep -l/-c`, and output redirected into the brief. "
                "Do not read the code another way.")
    return None


def count_read(payload: dict) -> None:
    session = payload.get("session_id") or ""
    if not session or payload.get("agent_type") or payload.get("agent_id"):
        return
    key, tool = session + "-scan", payload.get("tool_name")
    if tool in ("Agent", "Task"):
        if (payload.get("tool_input") or {}).get("subagent_type") == "scanner":
            save_state(key, {"spent": min(load_state(key).get("spent", 0), READ_MAX - READ_AFTER_SCAN)})
    elif code_reads(payload):
        out = payload.get("tool_response")
        text = out.get("stdout") if isinstance(out, dict) and "stdout" in out else json.dumps(out, ensure_ascii=False)
        save_state(key, {"spent": load_state(key).get("spent", 0) + min(len(text or ""), 30_000)})


# Android 12 kills the whole Termux session (signal 9) at about 32 child processes.
MAX_PROCS = int(os.environ.get("TIER_MAX_PROCS") or 22)  # room left for what the command itself starts
CORES = 3  # node, tsc and test runners start about one worker per visible core
AT_CMD = r"(?:^|[;&|(\n]|\bdo\b|\bthen\b)\s*(?:(?:\w+=\S*|time|env|timeout\s+\S+|nohup)\s+)*"
NODE_JOB = re.compile(AT_CMD + r"(?:npm\s+(?:ci|i|install|test|t|run\s+\S*(?:test|build|lint|check)\S*)\b|npx\s|vitest\b"
                      r"|playwright\b|next\s+build|tsc\b|eslint\b|(?:node|tsx)\s[^\n;&|]*--test\b)")
AGY_JOB = re.compile(AT_CMD + r"(?:\S*/)?agy(?:-run)?(?=\s|$)(?!\s+(?:--help|help|usage|models|changelog)\b)")


def limit_cores() -> None:
    """Fewer visible cores for this process and its children (the last ones are the fast ones)."""
    try:
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[-CORES:])
    except (AttributeError, OSError):
        pass


def phone_guard(cmd: str) -> str:
    text = split_heredocs(cmd)[0]
    text = re.sub(r"'[^']*'", "''", text)
    node, agy = NODE_JOB.findall(text), AGY_JOB.findall(text)
    if node:
        return (f"this phone kills the session (signal 9) when a job starts too many processes. Put `taskset -c 5-7` "
                "in front of the npm/npx/node test command itself, and run one such command at a time.")
    heavy = len(agy) + len(re.findall(r"\btaskset\s+-c\s+\S+\s+(?:npm|npx|node|tsx|vitest|playwright|next|tsc|eslint)\b", text))
    if not heavy:
        return ""
    if heavy > 1 and re.search(r"(?<![&>|<])&(?![&>\d])", text):
        return "do not run heavy commands side by side on this phone; run them one after another."
    count = sum(name.isdigit() for name in os.listdir("/proc"))
    if count > MAX_PROCS:
        return (f"{count} processes are open and Android kills the session near 32. Close leftovers you started, or ask "
                "the user to close windows they do not need, then retry.")
    return ""


def pre_tool(payload: dict) -> None:
    try:
        note = context_gate(payload)
    except Exception as error:  # never lose the guards below
        note = print(f"tier_harness context limit: {error}", file=sys.stderr) or ""
    if not DENIED:
        tool_guards(payload)
    if note and not DENIED:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}}))


def tool_guards(payload: dict) -> None:
    cwd = Path(payload.get("cwd") or os.getcwd()).resolve()
    root, tool = repo_root(payload), payload.get("tool_name", "")
    ti = payload.get("tool_input") or {}
    agent = payload.get("agent_type") or ""
    cfg = load_config(root)

    if tool in ("Agent", "Task"):
        why = subagent_guard(ti.get("subagent_type") or "")
        return deny("agy guard: " + why) if why else None

    # 1. Secret guard: every agent, every file tool and Bash.
    paths = target_paths(tool, ti)
    if tool == "Bash":
        # Heredoc bodies and quoted sentences are text, not file arguments (unless a shell runs the body);
        # `.data.key` is a jq filter, not a key file, unless such a file exists.
        cmd = ti.get("command", "")
        text = cmd if re.search(r"\b(ba|z)?sh\b[^\n]*<<", cmd) else split_heredocs(cmd)[0]
        paths = [t for t in bash_tokens(text) if not t.startswith("-") and not re.search(r"\s", t)
                 and not (re.fullmatch(r"\.[\w.\[\]]*\.?key", t) and not (root / t).exists())]
    leaked = [p for p in paths if p and is_secret(p)]
    if leaked:
        return deny(f"Secret guard: `{leaked[0]}` looks like a secret file (.env, keys, credentials). "
                    "Do not read, print or edit it. Only .env.example/.sample/.template/.dist are allowed.")

    # 2. Scanner: read-only, strict Bash allowlist.
    if agent == "scanner":
        if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            return deny("scanner is read-only.")
        if tool == "Bash":
            why = scanner_bash_ok(ti.get("command", ""), cfg)
            if why:
                deny(f"scanner Bash allowlist: {why}. Report what you could not run instead.")
        return

    # 3. Coder: PLAN.md scope, no lockfiles, no check-silencing.
    if agent == "coder" and tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = target_paths(tool, ti)[0] or ""
        if os.path.basename(path) in LOCKFILES:
            return deny("coder may not edit lockfiles; report NEEDS_DECISION.")
        r, (scope, _) = rel(root, path), load_plan(root)
        if r == "PLAN.md":
            return deny("coder may not edit PLAN.md; report NEEDS_DECISION.")
        if scope and not any((r or "").startswith(g) if g.endswith("/") else fnmatch.fnmatchcase(r or "", g) for g in scope):
            return deny(f"{r or path} is outside the Scope lock of {root}/PLAN.md; stop and report BLOCKED.")
        old, new = edit_parts(tool, ti, root)
        added = [rx for rx in CHEAT if len(re.findall(rx, new)) > len(re.findall(rx, old))]
        if added:
            return deny(f"Anti-cheat: this edit adds `{added[0]}`. Fix the real cause; if you cannot, "
                        "stop and report BLOCKED with the error instead of silencing it.")

    # 4. Reading: past a budget, agy scans.
    if not agent and not payload.get("agent_id"):
        try:
            why = scan_guard(payload)
        except Exception as error:  # never lose the guards below
            why = print(f"tier_harness scan guard: {error}", file=sys.stderr)
        if why:
            return deny("scan guard: " + why)

    # 5. agy guard: project code is agy's job unless agy is unavailable or gave up.
    if tool == "Bash":
        try:
            why = phone_guard(ti.get("command", ""))
        except Exception as error:  # never lose the agy guard below
            why = print(f"tier_harness phone guard: {error}", file=sys.stderr) or ""
        if why:
            return deny("phone guard: " + why)
        written = bash_write_targets(ti.get("command", ""), cwd)
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        written = [os.path.realpath(cwd / (target_paths(tool, ti)[0] or ""))]
    else:
        return
    why = agy_guard(payload, written)
    if why:
        deny("agy guard: " + why)


# ---------- post-tool ----------
def log_event(st: dict, event: str, agent_type: str = "", agent_id: str = "", note: str = "") -> None:
    """Append to the small per-session event log (last 20 kept)."""
    entry = {"e": event, "type": agent_type or "", "id": agent_id or "", "t": int(time.time())}
    if note:
        entry["note"] = note
    st["events"] = (st.get("events") or []) + [entry]
    st["events"] = st["events"][-20:]


def is_async_launch(response) -> bool:
    return isinstance(response, dict) and (response.get("isAsync") is True
                                           or response.get("status") == "async_launched")


def post_tool(payload: dict) -> None:
    try:
        count_read(payload)
    except Exception as error:
        print(f"tier_harness scan guard: {error}", file=sys.stderr)
    tool, ti = payload.get("tool_name", ""), payload.get("tool_input") or {}
    session = payload.get("session_id") or ""
    if not session:
        return
    if (tool in ("Agent", "Task") and ti.get("subagent_type") == "coder"
            and is_async_launch(payload.get("tool_response"))):
        return  # background coder still running: keep the check result for a later call
    st = load_state(session)
    changed = False
    cwd, written = Path(payload.get("cwd") or os.getcwd()).resolve(), []
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        written = [os.path.realpath(cwd / (target_paths(tool, ti)[0] or ""))]
    elif tool == "Bash":
        written = bash_write_targets(ti.get("command", ""), cwd)
    for path in written:
        root = git_root(os.path.dirname(path))
        if root is None or root in EXEMPT or not is_code(path):
            continue
        if not payload.get("agent_type") and path not in st.setdefault("direct", []):
            st["direct"].append(path)  # size of the main session's small job, see agy_guard
            changed = True
        if st.get("root") != str(root):
            st.update(root=str(root), pending=[])
        cfg, r = load_config(root), rel(root, path)
        if globmatch(r, cfg.get("check_paths") or ["**"]):
            pend = st.setdefault("pending", [])
            if r not in pend:
                pend.append(r)
            changed = True
        elif globmatch(r, cfg.get("manual_check_paths")):
            st["manual"] = changed = True
    result = None
    if not payload.get("agent_type"):
        result = st.pop("coder_check", None)
        manual = st.pop("manual", None) if result else None
        changed = changed or result is not None
    if changed:
        save_state(session, st)
    if result:  # tell the main session so it does not re-run the checks
        cfg = load_config(repo_root(payload, st))
        note = {
            "PASS": "checks (PLAN.md Verify or the project's own) PASSED after coder; do not re-run them now. Review the diff.",
            "FAIL": "checks still FAIL after coder's 2 fix rounds; diagnose and send a Delta Fix spec.",
            "NOT_RUN": f"checks NOT RUN after coder: {cfg.get('requires')} is missing. Run "
                       f"`{cfg.get('requires_hint', 'the install')}`, then the checks yourself.",
            "NO_CHECKS": "checks NOT RUN after coder: no PLAN.md Verify block and no harness-checks.json. Check it yourself.",
        }.get(result, "coder finished.")
        if manual:
            note += (" Files the hooks cannot verify changed: run "
                     f"`{cfg.get('manual_check_hint', 'their own checks')}` or report them NOT RUN.")
        note = "[tier-harness] " + note
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}}))


# ---------- checks ----------
def missing_requirement(root: Path, cfg: dict) -> bool:
    return bool(cfg.get("requires")) and not (root / cfg["requires"]).exists()


def run_one(cmd: str, cwd: Path, env: dict, timeout: int) -> str | None:
    """None when cmd passes, else its output. A timeout kills the whole process group."""
    import subprocess
    p = subprocess.Popen(["bash", "-o", "pipefail", "-c", cmd], stdin=subprocess.DEVNULL, cwd=cwd, env=env, text=True, errors="replace",
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        return "TIMEOUT error\n" + ANSI.sub("", out or "")
    return ANSI.sub("", out or "") if p.returncode != 0 else None


def project_checks(cfg: dict) -> list:
    return [(n, cfg[n]) for n in CHECK_NAMES if cfg.get(n) and "--watch" not in cfg[n]]


def run_checks(root: Path, cfg: dict, plan: list | None = None) -> tuple[bool, str]:
    """One command at a time: heavy parallel runs get killed (signal 9) on this phone."""
    limit_cores()
    from concurrent.futures import ThreadPoolExecutor  # slow import, only needed here
    env = dict(os.environ, CI="true", GIT_PAGER="cat", FORCE_COLOR="0")
    end = time.time() + CHECK_TOTAL_SEC

    def one(item):
        left = int(min(CHECK_SEC, end - time.time()))
        where = root if plan else root / (cfg.get("cwd") or "")
        return run_one(item[1], where, env, left) if left > 0 else "TIMEOUT error: no time left for this check"

    todo = [("verify", c) for c in plan] if plan else project_checks(cfg)
    with ThreadPoolExecutor(1) as pool:
        outs = list(pool.map(one, todo))
    fails = [(n, cmd, out) for (n, cmd), out in zip(todo, outs) if out is not None]
    if not fails:
        return True, ""
    parts, budget = [], 40
    for name, cmd, out in fails:
        keep = [l for l in out.splitlines() if l.strip() and not l.startswith(">")]
        if any(re.search(r"error|fail|✖|not ok|warning", l, re.I) for l in keep):
            keep = [l for l in keep if re.search(r"error|fail|✖|not ok|warning|^\s*(at |\S+:\d+)", l, re.I)] or keep
        take = keep[-max(5, budget // len(fails)):]
        parts.append(f"FAIL {name} (`{cmd}`):\n" + "\n".join(take))
    return False, "\n".join(parts)


def signature(summary: str, root: Path) -> str:
    norm = re.sub(r":\d+(:\d+)?|\(\d+,\d+\)|\d+(\.\d+)?\s*m?s\b", "", summary.replace(str(root), ""))
    import hashlib
    return hashlib.sha256(norm.encode()).hexdigest()[:16]


def subagent_start(payload: dict) -> None:
    session, agent_id = payload.get("session_id") or "", payload.get("agent_id") or ""
    if not session or not agent_id:
        return
    st = load_state(session)
    agent_type = payload.get("agent_type") or ""
    st.setdefault("running", {})[agent_id] = agent_type
    log_event(st, "subagent-start", agent_type, agent_id)
    save_state(session, st)


def subagent_stop(payload: dict) -> None:
    session = payload.get("session_id") or ""
    if not session:
        return
    st = load_state(session)
    agent_id = payload.get("agent_id") or ""
    running = st.setdefault("running", {})
    agent_type = payload.get("agent_type") or running.get(agent_id) or ""
    running.pop(agent_id, None)
    log_event(st, "subagent-stop", agent_type, agent_id)
    if agent_type != "coder":
        return save_state(session, st)
    root = repo_root(payload, st)
    cfg, plan = load_config(root), load_plan(root)[1]
    if not st.get("pending"):
        if st.get("manual"):
            st["coder_check"] = "MANUAL"
        return save_state(session, st)
    skip = "" if plan else "NOT_RUN" if missing_requirement(root, cfg) else "" if project_checks(cfg) else "NO_CHECKS"
    if skip:
        st["coder_check"] = skip
        log_event(st, "checks", agent_type, agent_id, "checks NOT RUN")
        return save_state(session, st)
    ok, summary = run_checks(root, cfg, plan)
    aid = agent_id or "coder"
    blocks = st.setdefault("coder_blocks", {})
    if ok:
        st["pending"], st["coder_check"] = [], "PASS"
        blocks.pop(aid, None)
        log_event(st, "checks", agent_type, agent_id, "checks PASS")
        return save_state(session, st)
    st["coder_check"] = "FAIL"
    log_event(st, "checks", agent_type, agent_id, "checks FAIL")
    if blocks.get(aid, 0) >= 2:  # leave it to the main session (Delta Fix spec); main Stop will re-check
        return save_state(session, st)
    blocks[aid] = blocks.get(aid, 0) + 1
    save_state(session, st)
    print(json.dumps({"decision": "block", "reason": (
        f"Checks failed after your edits (round {blocks[aid]}/2). Fix only errors caused by your change, "
        "inside your Allowed Files, without any-casts, ts-ignore, eslint-disable or deleted tests. "
        "If the cause is outside your files, stop and report BLOCKED.\n" + summary)}))


def stop(payload: dict) -> None:
    session = payload.get("session_id") or ""
    if not session or payload.get("agent_type"):
        return
    try:
        if context_stop(payload):  # fixing failed checks is not possible any more
            return
    except Exception as error:  # never lose the checks below
        print(f"tier_harness context limit: {error}", file=sys.stderr)
    st = load_state(session)
    running = st.get("running") or {}
    started = {e["id"]: e["t"] for e in st.get("events") or [] if e.get("e") == "subagent-start"}
    stale = [a for a, t in running.items() if t == "coder" and time.time() - started.get(a, 0) >= CODER_RUN_TTL_SEC]
    for a in stale:  # its SubagentStop never arrived: stop waiting for it
        running.pop(a)
    if "coder" in running.values():  # background coder still editing: check at its stop
        log_event(st, "stop", note="skipped: coder running")
        return save_state(session, st)
    if stale:
        log_event(st, "stop", note="dropped stale coder")
        save_state(session, st)
    root = repo_root(payload, st)
    cfg = load_config(root)
    if not st.get("pending") or not project_checks(cfg) or missing_requirement(root, cfg):
        if st.pop("direct", None):  # nothing to check or no way to: the next turn is a new small job
            save_state(session, st)
    if not st.get("pending") or not project_checks(cfg):
        return
    if missing_requirement(root, cfg):
        print(json.dumps({"systemMessage": f"[tier-harness] checks NOT RUN: {cfg['requires']} is missing "
                                           f"(`{cfg.get('requires_hint', 'install it')}`)."}))
        return
    ok, summary = run_checks(root, cfg)
    if ok:
        st.update(pending=[], direct=[], last_check="PASS", last_sig="", same_sig=0, stop_blocks=0)
        return save_state(session, st)
    sig = signature(summary, root)
    st["same_sig"] = st.get("same_sig", 0) + 1 if sig == st.get("last_sig") else 1
    st["last_sig"], st["last_check"] = sig, "FAIL"
    st["stop_blocks"] = st.get("stop_blocks", 0) + 1
    if st["same_sig"] >= 2 or st["stop_blocks"] >= 3:
        st["stop_blocks"], st["same_sig"] = 0, 0
        save_state(session, st)
        print(json.dumps({"systemMessage": "[tier-harness] checks still failing after repeated fixes; "
                                           "stopped the loop. Ask the user how to proceed.\n" + summary}))
        return
    save_state(session, st)
    print(json.dumps({"decision": "block", "reason": (
        "[tier-harness] lint/typecheck/test failed on the code changed this session "
        f"({', '.join(st['pending'][:8])}). Diagnose the root cause and fix it "
        "through the normal route (or report to the user if it is not fixable now).\n" + summary)}))


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    {"pre-tool": pre_tool, "post-tool": post_tool, "subagent-start": subagent_start,
     "subagent-stop": subagent_stop, "stop": stop}.get(mode, lambda p: None)(payload)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # fail-open: never lock the session
        print(f"[tier-harness] hook error ignored: {exc!r}", file=sys.stderr)
    sys.exit(0)

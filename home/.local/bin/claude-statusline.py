#!/usr/bin/env python3
"""Claude Code custom status line capturing live context & rate-limit data.

Reads the JSON payload Claude Code passes on stdin, saves it atomically to
$CLAUDE_STATUSLINE_CACHE_DIR/state.json (default ~/.cache/claude-statusline/state.json),
and prints a compact ANSI status line for Claude Code itself.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pwd
import socket
import sys
import time
from pathlib import Path

CACHE_DIR = Path(
    os.environ.get("CLAUDE_STATUSLINE_CACHE_DIR", str(Path.home() / ".cache" / "claude-statusline"))
)
STATE_FILE = CACHE_DIR / "state.json"

# ANSI colors (matching /root/.local/bin/agy-statusline.py)
RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"
BLUE = "\033[34m"


def make_bar(pct: float, width: int = 8) -> str:
    """Render a compact Unicode progress bar for a 0..100 percentage."""
    pct = max(0.0, min(100.0, pct))
    filled = int(round((pct / 100.0) * width))
    return "█" * filled + "░" * (width - filled)


def color_for_used(pct: float) -> str:
    if pct >= 85:
        return RED
    if pct >= 60:
        return YELLOW
    return GREEN


def format_countdown(resets_at: int | float | str | None) -> str:
    if resets_at is None or resets_at == "":
        return ""
    try:
        if isinstance(resets_at, (int, float)):
            target = dt.datetime.fromtimestamp(float(resets_at), tz=dt.timezone.utc)
        else:
            iso = str(resets_at).strip().replace("Z", "+00:00")
            target = dt.datetime.fromisoformat(iso)
            if target.tzinfo is None:
                target = target.replace(tzinfo=dt.timezone.utc)
        now = dt.datetime.now(dt.timezone.utc)
        secs = int((target - now).total_seconds())
        if secs <= 0:
            return "reset"
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        if days > 0:
            return f"{days}d{hours}h"
        if hours > 0:
            return f"{hours}h{mins}m"
        return f"{mins}m"
    except Exception:
        return ""


def short_model_name(model_obj: object) -> str:
    if not isinstance(model_obj, dict):
        return ""
    name = model_obj.get("display_name") or model_obj.get("id") or ""
    if not isinstance(name, str):
        return ""
    name = name.strip()
    if name.lower().startswith("claude-"):
        name = name[7:]
    elif name.lower().startswith("claude "):
        name = name[7:]
    return name


def save_state(payload: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        record = dict(payload)
        record["_captured_at"] = time.time()
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(record), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except Exception:
        pass


def prompt_segment(payload: dict) -> str:
    """Mirror the colored PS1 in ~/.bashrc (user@host:dir), without the trailing "$"."""
    try:
        workspace = payload.get("workspace")
        cwd = workspace.get("current_dir") if isinstance(workspace, dict) else None
        cwd = str(cwd or payload.get("cwd") or os.getcwd())
        home = str(Path.home())
        if cwd == home or cwd.startswith(home + os.sep):
            cwd = "~" + cwd[len(home):]
        cwd = "".join(c if c.isprintable() else "?" for c in cwd)

        try:
            user = pwd.getpwuid(os.geteuid()).pw_name
        except KeyError:
            user = os.environ.get("USER", "?")
        host = socket.gethostname().split(".")[0]

        try:
            chroot = Path("/etc/debian_chroot").read_text(encoding="utf-8").strip()
        except Exception:
            chroot = ""
        prefix = f"({chroot})" if chroot else ""

        return f"{prefix}{BOLD}{GREEN}{user}@{host}{RESET}:{BOLD}{BLUE}{cwd}{RESET}"
    except Exception:
        return ""


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}

    if payload:
        save_state(payload)

    try:
        cols_env = os.environ.get("COLUMNS")
        term_width = int(cols_env) if cols_env else int(payload.get("terminal_width") or 80)
    except Exception:
        term_width = 80
    bar_width = 6 if term_width < 75 else 8

    # The PS1 part gets its own line so it never crowds out the usage bars.
    prompt = prompt_segment(payload)
    if prompt:
        print(prompt)

    parts: list[str] = []

    model_name = short_model_name(payload.get("model"))
    if model_name:
        parts.append(f"{CYAN}{model_name}{RESET}")

    ctx_obj = payload.get("context_window") or {}
    if isinstance(ctx_obj, dict):
        ctx_pct = ctx_obj.get("used_percentage")
        if isinstance(ctx_pct, (int, float)):
            val = float(ctx_pct)
            c_color = color_for_used(val)
            parts.append(f"{BOLD}CTX{RESET} {c_color}{make_bar(val, bar_width)} {round(val)}%{RESET}")

    rate_limits = payload.get("rate_limits") or {}
    if isinstance(rate_limits, dict):
        for key, label in (("five_hour", "5H"), ("seven_day", "7D")):
            win = rate_limits.get(key)
            if not isinstance(win, dict):
                continue
            used = win.get("used_percentage")
            if not isinstance(used, (int, float)):
                continue
            val = float(used)
            u_color = color_for_used(val)
            cd = format_countdown(win.get("resets_at"))
            cd_str = f" {DIM}({cd}){RESET}" if cd else ""
            parts.append(f"{BOLD}{label}{RESET} {u_color}{make_bar(val, bar_width)} {round(val)}%{RESET}{cd_str}")

    cost_obj = payload.get("cost") or {}
    if isinstance(cost_obj, dict):
        total_cost = cost_obj.get("total_cost_usd")
        if isinstance(total_cost, (int, float)) and float(total_cost) > 0:
            parts.append(f"{DIM}${float(total_cost):.2f}{RESET}")

    if not parts:
        print(f"{DIM}CTX --  5H/7D waiting...{RESET}")
        return 0

    print("  ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

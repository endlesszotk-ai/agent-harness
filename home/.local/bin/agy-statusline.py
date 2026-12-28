#!/usr/bin/env python3
"""Antigravity CLI (agy) custom status line showing Context Window & Weekly Usage.

Displays progress bars and numbers on the left side of the agy status line:
  CTX ██░░░░░░ 24%  WK ██████░░ 74% (6d23h)

Enable inside agy with:
  /statusline /root/.local/bin/agy-statusline.py

Reset to default with:
  /statusline delete
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "agy-statusline"
CACHE_FILE = CACHE_DIR / "usage.json"
STATE_FILE = CACHE_DIR / "state.json"
LOCK_FILE = CACHE_DIR / "usage.lock"
CACHE_TTL_SECONDS = 300  # refresh quota every 5 minutes
LOCK_TTL_SECONDS = 30

# ANSI colors
RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"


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


def color_for_remaining(pct: float) -> str:
    if pct < 20:
        return RED
    if pct < 50:
        return YELLOW
    return GREEN


def format_countdown(reset_time: str | None) -> str:
    if not reset_time:
        return ""
    try:
        iso = reset_time.replace("Z", "+00:00")
        target = dt.datetime.fromisoformat(iso)
        now = dt.datetime.now(dt.timezone.utc)
        secs = int((target - now).total_seconds())
        if secs <= 0:
            return "now"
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


def refresh_cache() -> dict | None:
    """Fetch `agy usage --json` and atomically write to the cache file."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(CACHE_FILE)
        return data
    except Exception:
        return None
    finally:
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except Exception:
            pass


def spawn_background_refresh() -> None:
    """Launch a detached refresh process if no recent lock exists."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    try:
        if LOCK_FILE.exists() and (now - LOCK_FILE.stat().st_mtime) < LOCK_TTL_SECONDS:
            return
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--refresh"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def load_usage() -> dict | None:
    """Load cached usage JSON, triggering a background refresh if stale."""
    now = time.time()
    if CACHE_FILE.exists():
        try:
            age = now - CACHE_FILE.stat().st_mtime
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if age > CACHE_TTL_SECONDS:
                spawn_background_refresh()
            return data
        except Exception:
            pass
    spawn_background_refresh()
    return None


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--refresh":
        refresh_cache()
        return 0

    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    if payload:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(STATE_FILE)
        except Exception:
            pass

    term_width = int(payload.get("terminal_width") or 80)
    bar_width = 6 if term_width < 75 else 8

    parts: list[str] = []

    # 1. Context window
    ctx_obj = payload.get("context_window") or {}
    ctx_pct = ctx_obj.get("used_percentage")
    if isinstance(ctx_pct, (int, float)):
        c_color = color_for_used(float(ctx_pct))
        bar = make_bar(float(ctx_pct), bar_width)
        parts.append(f"{BOLD}CTX{RESET} {c_color}{bar} {round(float(ctx_pct))}%{RESET}")

    # 2. Usage / weekly limit (and any 5h bucket if present)
    usage = load_usage()
    groups = (((usage or {}).get("command") or {}).get("data") or {}).get("groups") or []
    for group in groups:
        for bucket in group.get("buckets") or []:
            frac = bucket.get("remaining_fraction")
            if not isinstance(frac, (int, float)):
                continue
            rem_pct = float(frac) * 100.0
            window = (bucket.get("window") or "").lower()
            label = "WK" if "week" in window else "5H" if ("5h" in window or "hour" in window) else "QUOTA"
            u_color = color_for_remaining(rem_pct)
            bar = make_bar(rem_pct, bar_width)
            cd = format_countdown(bucket.get("reset_time"))
            cd_str = f" {DIM}({cd}){RESET}" if cd else ""
            parts.append(f"{BOLD}{label}{RESET} {u_color}{bar} {round(rem_pct)}%{RESET}{cd_str}")

    if not parts:
        print(f"{DIM}CTX --  WK loading...{RESET}")
        return 0

    print("  ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

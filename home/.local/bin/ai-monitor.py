#!/usr/bin/env python3
"""Unified live terminal monitor for Claude Code + Antigravity (agy).

Designed for Termux mobile screens (40-100+ columns), Python 3 stdlib only.

Usage:
  ai-monitor                 Live dashboard (auto-refresh)
  ai-monitor --once          Print a single snapshot and exit
  ai-monitor --interval 3    Custom redraw interval in seconds
  ai-monitor --no-fetch      Use cached files only (never spawn `agy usage`)

Controls (interactive):
  r  Force refresh AGY usage quota now
  q  Quit
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import threading
import time
import tty
from pathlib import Path
from typing import Any

# Paths
CLAUDE_CACHE_DIR = Path(
    os.environ.get("CLAUDE_STATUSLINE_CACHE_DIR", str(Path.home() / ".cache" / "claude-statusline"))
)
CLAUDE_STATE_FILE = CLAUDE_CACHE_DIR / "state.json"
CLAUDE_DIR = Path.home() / ".claude"
CLAUDE_SESSIONS_DIR = CLAUDE_DIR / "sessions"
CLAUDE_PROJECTS_DIR = CLAUDE_DIR / "projects"
CLAUDE_MODEL_CATALOG_DIR = CLAUDE_DIR / "cache" / "model-catalog"

AGY_CACHE_DIR = Path.home() / ".cache" / "agy-statusline"
AGY_STATE_FILE = AGY_CACHE_DIR / "state.json"
AGY_USAGE_FILE = AGY_CACHE_DIR / "usage.json"

AGY_USAGE_REFRESH_INTERVAL = 60.0  # seconds in interactive mode
AGY_ONCE_MAX_CACHE_AGE = 300.0  # seconds before --once fetches fresh usage

# ANSI codes
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"
CLEAR_HOME = "\033[2J\033[H"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# In-memory caches (keyed by file signature so redraws stay fast)
_jsonl_cache: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_catalog_cache: tuple[tuple[str, int], dict[str, int]] | None = None


def visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def truncate_visible(text: str, max_width: int) -> str:
    """Truncate a string containing ANSI escapes to at most max_width visible chars."""
    if max_width <= 0:
        return ""
    if visible_len(text) <= max_width:
        return text
    out: list[str] = []
    vis = 0
    i = 0
    n = len(text)
    has_ansi = False
    limit = max(0, max_width - 1)
    while i < n and vis < limit:
        m = ANSI_RE.match(text, i)
        if m:
            out.append(m.group(0))
            i = m.end()
            has_ansi = True
            continue
        out.append(text[i])
        vis += 1
        i += 1
    result = "".join(out) + ("…" if max_width >= 1 else "")
    if has_ansi:
        result += RESET
    return result


def wrap_plain_words(text: str, width: int) -> list[str]:
    """Simple word-wrap for plain text lines."""
    width = max(10, width)
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= width:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def make_bar(pct: float, width: int) -> str:
    width = max(6, width)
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


def fmt_tokens(num: int | float | None) -> str:
    if num is None or not isinstance(num, (int, float)):
        return "--"
    val = float(num)
    if val >= 1_000_000:
        s = f"{val / 1_000_000:.2f}M"
        return s.replace(".00M", "M")
    if val >= 1_000:
        return f"{val / 1_000:.1f}k"
    return str(int(val))


def parse_timestamp_epoch(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            v = float(value)
            # Heuristic: ms epoch vs seconds epoch
            return v / 1000.0 if v > 1e12 else v
        iso = str(value).strip().replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.timestamp()
    except Exception:
        return None


def format_countdown(reset_val: Any) -> tuple[str, bool]:
    """Return (countdown_str, is_expired)."""
    epoch = parse_timestamp_epoch(reset_val)
    if epoch is None:
        return ("", False)
    secs = int(epoch - time.time())
    if secs <= 0:
        return ("reset", True)
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days > 0:
        return (f"{days}d{hours}h", False)
    if hours > 0:
        return (f"{hours}h{mins}m", False)
    return (f"{mins}m", False)


def format_age(epoch: float | None) -> str:
    if epoch is None:
        return ""
    secs = max(0, int(time.time() - epoch))
    if secs < 60:
        return f"{secs}s ago"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m ago"
    hours = mins // 60
    if hours < 24:
        return f"{hours}h{mins % 60}m ago"
    days = hours // 24
    return f"{days}d ago"


def load_json(path: Path) -> dict[str, Any] | None:
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def get_term_width() -> int:
    env_cols = os.environ.get("COLUMNS")
    if env_cols and not sys.stdout.isatty():
        try:
            return max(32, int(env_cols))
        except ValueError:
            pass
    cols, _rows = shutil.get_terminal_size((60, 24))
    return max(32, cols)


def short_claude_model(name: str | None) -> str:
    if not name:
        return "unknown"
    s = name.strip()
    if s.lower().startswith("claude-"):
        s = s[7:]
    elif s.lower().startswith("claude "):
        s = s[7:]
    return s


# ---------------------------------------------------------------------------
# Claude Code data loading
# ---------------------------------------------------------------------------


def load_claude_model_catalog() -> dict[str, int]:
    """Load model id -> max_input_tokens from Claude's cached model catalog."""
    global _catalog_cache
    if not CLAUDE_MODEL_CATALOG_DIR.exists():
        return {}
    try:
        candidates = [
            p
            for p in CLAUDE_MODEL_CATALOG_DIR.glob("*-cc.json")
            if not p.name.endswith(".badges.json")
        ]
        if not candidates:
            return {}
        latest = max(candidates, key=lambda p: p.stat().st_mtime_ns)
        sig = (str(latest), latest.stat().st_mtime_ns)
        if _catalog_cache and _catalog_cache[0] == sig:
            return _catalog_cache[1]
        data = json.loads(latest.read_text(encoding="utf-8"))
        models = (((data.get("catalog") or {}).get("config") or {}).get("models")) or []
        mapping: dict[str, int] = {}
        for m in models:
            if not isinstance(m, dict):
                continue
            mid = m.get("id")
            max_in = (m.get("runtime") or {}).get("max_input_tokens")
            if isinstance(mid, str) and isinstance(max_in, (int, float)) and max_in > 0:
                mapping[mid] = int(max_in)
        _catalog_cache = (sig, mapping)
        return mapping
    except Exception:
        return {}


def infer_claude_max_ctx(model_id: str | None) -> int:
    catalog = load_claude_model_catalog()
    if model_id and model_id in catalog:
        return catalog[model_id]
    low = (model_id or "").lower()
    if "1m" in low or "-5-" in low or "-5." in low or "haiku-5-5" in low:
        return 1_000_000
    return 200_000


def load_latest_claude_session() -> dict[str, Any] | None:
    if not CLAUDE_SESSIONS_DIR.exists():
        return None
    sessions: list[dict[str, Any]] = []
    for p in CLAUDE_SESSIONS_DIR.glob("*.json"):
        data = load_json(p)
        if data and data.get("sessionId"):
            data["_alive"] = is_pid_alive(data.get("pid"))
            sessions.append(data)
    if not sessions:
        return None
    # Prefer alive sessions, then most recently updated
    sessions.sort(key=lambda s: (1 if s.get("_alive") else 0, float(s.get("updatedAt") or 0)), reverse=True)
    return sessions[0]


def find_claude_jsonl(session_id: str | None) -> Path | None:
    if not CLAUDE_PROJECTS_DIR.exists():
        return None
    if session_id:
        matches = glob.glob(str(CLAUDE_PROJECTS_DIR / "*" / f"{session_id}.jsonl"))
        if matches:
            return Path(matches[0])
    all_files = [Path(p) for p in glob.glob(str(CLAUDE_PROJECTS_DIR / "*" / "*.jsonl"))]
    if not all_files:
        return None
    return max(all_files, key=lambda p: p.stat().st_mtime_ns)


def parse_claude_jsonl(path: Path) -> dict[str, Any]:
    """Extract latest assistant usage and latest cost-state, cached by (mtime_ns, size)."""
    st = path.stat()
    sig = (st.st_mtime_ns, st.st_size)
    key = str(path)
    cached = _jsonl_cache.get(key)
    if cached and cached[0] == sig:
        return cached[1]

    last_model: str | None = None
    last_usage: dict[str, Any] | None = None
    last_usage_ts: float | None = None
    last_cost: dict[str, Any] | None = None

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"assistant"' not in line and '"cost-state"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                typ = obj.get("type")
                if typ == "assistant":
                    msg = obj.get("message") or {}
                    usage = msg.get("usage")
                    if isinstance(usage, dict):
                        last_usage = usage
                        if isinstance(msg.get("model"), str):
                            last_model = msg["model"]
                        ts = parse_timestamp_epoch(obj.get("timestamp"))
                        if ts is not None:
                            last_usage_ts = ts
                elif typ == "cost-state":
                    last_cost = obj
    except Exception:
        pass

    ctx_tokens: int | None = None
    if last_usage:
        ctx_tokens = (
            int(last_usage.get("input_tokens") or 0)
            + int(last_usage.get("cache_creation_input_tokens") or 0)
            + int(last_usage.get("cache_read_input_tokens") or 0)
        )

    total_cost_usd: float | None = None
    total_in_tok = 0
    total_out_tok = 0
    has_model_usage = False
    if last_cost:
        tc = last_cost.get("totalCostUSD")
        if isinstance(tc, (int, float)):
            total_cost_usd = float(tc)
        mu = last_cost.get("modelUsage")
        if isinstance(mu, dict):
            for entry in mu.values():
                if not isinstance(entry, dict):
                    continue
                has_model_usage = True
                total_in_tok += (
                    int(entry.get("inputTokens") or 0)
                    + int(entry.get("cacheReadInputTokens") or 0)
                    + int(entry.get("cacheCreationInputTokens") or 0)
                )
                total_out_tok += int(entry.get("outputTokens") or 0)

    info: dict[str, Any] = {
        "path": str(path),
        "session_id": path.stem,
        "mtime": st.st_mtime,
        "model": last_model,
        "ctx_tokens": ctx_tokens,
        "usage_ts": last_usage_ts,
        "total_cost_usd": total_cost_usd,
        "total_in_tok": total_in_tok if has_model_usage else None,
        "total_out_tok": total_out_tok if has_model_usage else None,
    }
    _jsonl_cache[key] = (sig, info)
    return info


def collect_claude_info() -> dict[str, Any]:
    state = load_json(CLAUDE_STATE_FILE)
    state_ts: float | None = None
    if state:
        state_ts = parse_timestamp_epoch(state.get("_captured_at"))
        if state_ts is None:
            try:
                state_ts = CLAUDE_STATE_FILE.stat().st_mtime
            except OSError:
                state_ts = None

    session = load_latest_claude_session()
    session_id = session.get("sessionId") if session else None
    jsonl_path = find_claude_jsonl(session_id)
    jsonl_info = parse_claude_jsonl(jsonl_path) if jsonl_path else None

    use_live = False
    if state:
        st_sid = state.get("session_id")
        jsonl_mtime = (jsonl_info or {}).get("mtime") or 0.0
        if session_id and st_sid == session_id:
            use_live = True
        elif (state_ts or 0.0) >= jsonl_mtime:
            use_live = True

    rate_limits = state.get("rate_limits") if state and isinstance(state.get("rate_limits"), dict) else None

    info: dict[str, Any] = {
        "source": "live" if use_live else ("session" if jsonl_info else "none"),
        "source_ts": state_ts if use_live else ((jsonl_info or {}).get("usage_ts") or (jsonl_info or {}).get("mtime")),
        "state_ts": state_ts,
        "model": None,
        "status": None,
        "session_name": None,
        "ctx_pct": None,
        "ctx_used": None,
        "ctx_max": None,
        "cost_usd": None,
        "total_in_tok": (jsonl_info or {}).get("total_in_tok"),
        "total_out_tok": (jsonl_info or {}).get("total_out_tok"),
        "rate_limits": rate_limits,
        "rate_limits_ts": state_ts if rate_limits else None,
        "alive": bool(session.get("_alive")) if session else False,
    }

    if session:
        if session.get("_alive") and session.get("status"):
            info["status"] = str(session["status"])
        elif not session.get("_alive"):
            info["status"] = "offline"
        if session.get("name"):
            info["session_name"] = str(session["name"])

    if use_live and state:
        model_obj = state.get("model") or {}
        if isinstance(model_obj, dict):
            info["model"] = short_claude_model(model_obj.get("display_name") or model_obj.get("id"))
        if state.get("session_name") and not info["session_name"]:
            info["session_name"] = str(state["session_name"])
        ctx_obj = state.get("context_window") or {}
        if isinstance(ctx_obj, dict):
            c_max = ctx_obj.get("context_window_size")
            c_pct = ctx_obj.get("used_percentage")
            cur = ctx_obj.get("current_usage")
            c_used: int | None = None
            if isinstance(cur, dict):
                c_used = (
                    int(cur.get("input_tokens") or 0)
                    + int(cur.get("cache_creation_input_tokens") or 0)
                    + int(cur.get("cache_read_input_tokens") or 0)
                )
            elif isinstance(c_pct, (int, float)) and isinstance(c_max, (int, float)) and c_max > 0:
                c_used = int(round((float(c_pct) / 100.0) * float(c_max)))
            if isinstance(c_max, (int, float)) and c_max > 0:
                info["ctx_max"] = int(c_max)
            info["ctx_used"] = c_used
            if isinstance(c_pct, (int, float)):
                info["ctx_pct"] = float(c_pct)
            elif c_used is not None and info["ctx_max"]:
                info["ctx_pct"] = (c_used / info["ctx_max"]) * 100.0
        cost_obj = state.get("cost") or {}
        if isinstance(cost_obj, dict) and isinstance(cost_obj.get("total_cost_usd"), (int, float)):
            info["cost_usd"] = float(cost_obj["total_cost_usd"])
        elif jsonl_info and jsonl_info.get("total_cost_usd") is not None:
            info["cost_usd"] = jsonl_info["total_cost_usd"]
    elif jsonl_info:
        raw_model = jsonl_info.get("model")
        info["model"] = short_claude_model(raw_model)
        c_max = infer_claude_max_ctx(raw_model)
        c_used = jsonl_info.get("ctx_tokens")
        info["ctx_max"] = c_max
        info["ctx_used"] = c_used
        if c_used is not None and c_max > 0:
            info["ctx_pct"] = (c_used / c_max) * 100.0
        info["cost_usd"] = jsonl_info.get("total_cost_usd")

    return info


# ---------------------------------------------------------------------------
# AGY (Antigravity) data loading & background usage fetch
# ---------------------------------------------------------------------------


def fetch_agy_usage() -> dict[str, Any] | None:
    """Run `agy usage --json` and atomically cache it in AGY_USAGE_FILE."""
    AGY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["agy", "usage", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout)
        if not isinstance(data, dict):
            return None
        tmp = AGY_USAGE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(AGY_USAGE_FILE)
        return data
    except Exception:
        return None


def collect_agy_info(usage_data: dict[str, Any] | None, usage_ts: float | None) -> dict[str, Any]:
    state = load_json(AGY_STATE_FILE)
    state_ts: float | None = None
    if AGY_STATE_FILE.exists():
        try:
            state_ts = AGY_STATE_FILE.stat().st_mtime
        except OSError:
            state_ts = None

    ctx_obj = (state or {}).get("context_window") or {}
    ctx_pct = ctx_obj.get("used_percentage") if isinstance(ctx_obj, dict) else None
    ctx_used: int | None = None
    ctx_max: int | None = None
    if isinstance(ctx_obj, dict):
        if isinstance(ctx_obj.get("context_window_size"), (int, float)):
            ctx_max = int(ctx_obj["context_window_size"])
        elif isinstance(ctx_obj.get("max_tokens"), (int, float)):
            ctx_max = int(ctx_obj["max_tokens"])
        used_raw = ctx_obj.get("total_input_tokens")
        if used_raw is None:
            used_raw = ctx_obj.get("used_tokens")
        if isinstance(used_raw, (int, float)):
            ctx_used = int(used_raw)
        if isinstance(ctx_pct, (int, float)):
            ctx_pct = float(ctx_pct)
        elif ctx_used is not None and ctx_max and ctx_max > 0:
            ctx_pct = (ctx_used / ctx_max) * 100.0
        else:
            ctx_pct = None

    # Parse buckets from usage.json first, falling back to state.json["quota"]
    buckets: list[dict[str, Any]] = []
    groups = (((usage_data or {}).get("command") or {}).get("data") or {}).get("groups") or []
    for g in groups:
        if not isinstance(g, dict):
            continue
        g_name = str(g.get("name") or "").strip()
        g_low = g_name.lower()
        prefix = "GEM" if "gemini" in g_low else "3P" if ("claude" in g_low or "gpt" in g_low) else g_name[:3].upper()
        for b in g.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            frac = b.get("remaining_fraction")
            if not isinstance(frac, (int, float)):
                continue
            win = str(b.get("window") or "").lower()
            w_label = "WK" if "week" in win else "5H" if ("5h" in win or "hour" in win) else "QT"
            buckets.append(
                {
                    "id": str(b.get("id") or f"{prefix}-{w_label}"),
                    "prefix": prefix,
                    "window": w_label,
                    "rem_pct": float(frac) * 100.0,
                    "reset_time": b.get("reset_time"),
                }
            )

    if not buckets and state and isinstance(state.get("quota"), dict):
        q = state["quota"]
        order = [
            ("gemini-weekly", "GEM", "WK"),
            ("gemini-5h", "GEM", "5H"),
            ("3p-weekly", "3P", "WK"),
            ("3p-5h", "3P", "5H"),
        ]
        for qid, prefix, w_label in order:
            b = q.get(qid)
            if not isinstance(b, dict):
                continue
            frac = b.get("remaining_fraction")
            if not isinstance(frac, (int, float)):
                continue
            buckets.append(
                {
                    "id": qid,
                    "prefix": prefix,
                    "window": w_label,
                    "rem_pct": float(frac) * 100.0,
                    "reset_time": b.get("reset_time"),
                }
            )

    model_obj = (state or {}).get("model") or {}
    model_name = model_obj.get("display_name") or model_obj.get("id") if isinstance(model_obj, dict) else None

    return {
        "has_state": state is not None,
        "state_ts": state_ts,
        "usage_ts": usage_ts,
        "model": str(model_name) if model_name else None,
        "agent_state": (state or {}).get("agent_state"),
        "plan_tier": (state or {}).get("plan_tier"),
        "ctx_pct": ctx_pct,
        "ctx_used": ctx_used,
        "ctx_max": ctx_max,
        "buckets": buckets,
    }


def build_agy_statusline(agy: dict[str, Any], width: int) -> str:
    """Replicate a compact AGY status line without writing to agy-statusline state."""
    parts: list[str] = []
    if agy["ctx_pct"] is not None:
        parts.append(f"CTX {round(agy['ctx_pct'])}%")
    for b in agy["buckets"]:
        rem = round(b["rem_pct"])
        tag = f"{b['prefix']}:{b['window']}"
        cd, expired = format_countdown(b["reset_time"])
        if cd and not expired:
            parts.append(f"{tag} {rem}%({cd})")
        else:
            parts.append(f"{tag} {rem}%")
    if not parts:
        return "no data yet"
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_bar_line(
    label: str,
    pct: float,
    bar_w: int,
    color: str,
    extra: str = "",
    max_width: int = 80,
) -> str:
    lbl = f"{label:<6}"
    pct_str = f"{round(pct):3d}%"
    line = f"{BOLD}{lbl}{RESET} {color}{make_bar(pct, bar_w)} {pct_str}{RESET}"
    if extra:
        line += f" {DIM}{extra}{RESET}"
    return truncate_visible(line, max_width)


def render(
    claude: dict[str, Any],
    agy: dict[str, Any],
    width: int,
    fetching: bool = False,
    fetch_failed: bool = False,
    interactive: bool = False,
) -> str:
    sep = f"{DIM}{'─' * width}{RESET}"
    narrow = width < 58
    bar_w = 10 if width < 46 else (12 if narrow else (16 if width < 76 else 20))
    lines: list[str] = []

    # Header
    now_str = dt.datetime.now().strftime("%H:%M:%S")
    title = "AI MONITOR · Claude+AGY" if narrow else "AI MONITOR · Claude Code + AGY"
    gap = max(1, width - len(title) - len(now_str))
    lines.append(truncate_visible(f"{BOLD}{CYAN}{title}{RESET}{' ' * gap}{DIM}{now_str}{RESET}", width))
    lines.append(sep)

    # ---- CLAUDE CODE ----
    src_tag = claude["source"]
    src_age = format_age(claude["source_ts"])
    header_right = f"{src_tag}" + (f" · {src_age}" if src_age and not narrow else "")
    gap = max(1, width - len("CLAUDE CODE") - len(header_right))
    lines.append(truncate_visible(f"{BOLD}{MAGENTA}CLAUDE CODE{RESET}{' ' * gap}{DIM}{header_right}{RESET}", width))

    meta_parts: list[str] = []
    if claude["model"]:
        meta_parts.append(claude["model"])
    if claude["status"]:
        meta_parts.append(claude["status"])
    if src_age and narrow:
        meta_parts.append(src_age)
    if meta_parts:
        lines.append(truncate_visible(f"{DIM}{' · '.join(meta_parts)}{RESET}", width))

    # Context Window
    if claude["ctx_pct"] is not None:
        pct = float(claude["ctx_pct"])
        tok_extra = ""
        if claude["ctx_used"] is not None and claude["ctx_max"]:
            tok_extra = f"{fmt_tokens(claude['ctx_used'])}/{fmt_tokens(claude['ctx_max'])}"
        if narrow:
            lines.append(render_bar_line("CTX", pct, bar_w, color_for_used(pct), "", width))
            if tok_extra:
                lines.append(truncate_visible(f"       {DIM}{tok_extra} tokens{RESET}", width))
        else:
            lines.append(render_bar_line("CTX", pct, bar_w, color_for_used(pct), tok_extra, width))
    else:
        lines.append(truncate_visible(f"{BOLD}{'CTX':<6}{RESET} {DIM}{'░' * bar_w}  --%  no session{RESET}", width))

    # Rate limits (5H, 7D, spend_limit)
    rl = claude["rate_limits"]
    rl_shown = False
    if isinstance(rl, dict):
        for key, label in (("five_hour", "5H"), ("seven_day", "7D")):
            win = rl.get(key)
            if not isinstance(win, dict):
                continue
            used = win.get("used_percentage")
            if not isinstance(used, (int, float)):
                continue
            rl_shown = True
            u_pct = float(used)
            left_pct = max(0.0, 100.0 - u_pct)
            cd, expired = format_countdown(win.get("resets_at"))
            if expired:
                extra = "reset (awaiting refresh)"
            elif narrow:
                extra = f"{cd}" if cd else ""
            else:
                extra = f"left {round(left_pct)}%" + (f" · rst {cd}" if cd else "")
            lines.append(render_bar_line(label, u_pct, bar_w, color_for_used(u_pct), extra, width))

        spend = rl.get("spend_limit")
        if isinstance(spend, dict):
            s_pct = spend.get("used_percentage")
            if isinstance(s_pct, (int, float)):
                rl_shown = True
                val = float(s_pct)
                used_usd = spend.get("used_usd")
                limit_usd = spend.get("limit_usd")
                if isinstance(used_usd, (int, float)) and isinstance(limit_usd, (int, float)):
                    extra = f"${used_usd:.2f}/${limit_usd:.2f}"
                else:
                    cd, _ = format_countdown(spend.get("resets_at"))
                    extra = f"rst {cd}" if cd else ""
                lines.append(render_bar_line("SPEND", val, bar_w, color_for_used(val), extra, width))

        if rl_shown and claude["source"] != "live" and claude["rate_limits_ts"]:
            age = format_age(claude["rate_limits_ts"])
            if age:
                lines.append(truncate_visible(f"{DIM}quota captured {age}{RESET}", width))

    if not rl_shown:
        msg = "5H/7D quota: waiting for next Claude turn"
        if narrow:
            msg = "5H/7D: waiting next turn"
        lines.append(truncate_visible(f"{DIM}{msg}{RESET}", width))

    # Session cost / cumulative tokens
    cost_parts: list[str] = []
    if claude["cost_usd"] is not None:
        cost_parts.append(f"${claude['cost_usd']:.2f}")
    if claude["total_in_tok"] is not None and claude["total_out_tok"] is not None:
        cost_parts.append(f"in {fmt_tokens(claude['total_in_tok'])} · out {fmt_tokens(claude['total_out_tok'])}")
    if cost_parts:
        lines.append(truncate_visible(f"{DIM}cost: {' · '.join(cost_parts)}{RESET}", width))

    lines.append(sep)

    # ---- AGY (ANTIGRAVITY) ----
    agy_right = "fetching..." if fetching else (format_age(agy["usage_ts"]) or ("offline" if fetch_failed else ""))
    agy_title = "AGY" if narrow else "AGY (ANTIGRAVITY)"
    gap = max(1, width - len(agy_title) - len(agy_right))
    lines.append(truncate_visible(f"{BOLD}{CYAN}{agy_title}{RESET}{' ' * gap}{DIM}{agy_right}{RESET}", width))

    agy_meta: list[str] = []
    if agy["model"]:
        agy_meta.append(agy["model"])
    if agy["agent_state"]:
        agy_meta.append(str(agy["agent_state"]))
    if agy["plan_tier"] and not narrow:
        agy_meta.append(str(agy["plan_tier"]))
    if agy_meta:
        lines.append(truncate_visible(f"{DIM}{' · '.join(agy_meta)}{RESET}", width))

    # Compact AGY Status Line summary (wrapped neatly)
    sl_text = build_agy_statusline(agy, width)
    prefix = "LINE  "
    wrap_w = max(12, width - len(prefix))
    wrapped = wrap_plain_words(sl_text, wrap_w)
    for idx, seg in enumerate(wrapped[:3]):
        if idx == 0:
            lines.append(truncate_visible(f"{BOLD}{prefix}{RESET}{seg}", width))
        else:
            lines.append(truncate_visible(f"{' ' * len(prefix)}{seg}", width))

    # AGY Context Window
    if agy["ctx_pct"] is not None:
        pct = float(agy["ctx_pct"])
        tok_extra = ""
        if agy["ctx_used"] is not None and agy["ctx_max"]:
            tok_extra = f"{fmt_tokens(agy['ctx_used'])}/{fmt_tokens(agy['ctx_max'])}"
        if narrow:
            lines.append(render_bar_line("CTX", pct, bar_w, color_for_used(pct), "", width))
            if tok_extra:
                lines.append(truncate_visible(f"       {DIM}{tok_extra} tokens{RESET}", width))
        else:
            lines.append(render_bar_line("CTX", pct, bar_w, color_for_used(pct), tok_extra, width))
    else:
        lines.append(truncate_visible(f"{BOLD}{'CTX':<6}{RESET} {DIM}{'░' * bar_w}  --%  no state{RESET}", width))

    # AGY Quota buckets (remaining % bar)
    buckets = agy["buckets"]
    if buckets:
        # Order: GEM 5H, GEM WK, 3P 5H, 3P WK, then any others
        rank = {("GEM", "5H"): 0, ("GEM", "WK"): 1, ("3P", "5H"): 2, ("3P", "WK"): 3}
        buckets_sorted = sorted(buckets, key=lambda b: (rank.get((b["prefix"], b["window"]), 9), b["id"]))
        for b in buckets_sorted:
            label = f"{b['prefix']} {b['window']}"
            rem = b["rem_pct"]
            used = max(0.0, 100.0 - rem)
            cd, expired = format_countdown(b["reset_time"])
            if narrow:
                extra = cd if (cd and not expired) else ("reset" if expired else "left")
            else:
                parts_e = [f"used {round(used)}%"]
                if cd and not expired:
                    parts_e.append(f"rst {cd}")
                elif expired:
                    parts_e.append("reset")
                extra = " · ".join(parts_e)
            lines.append(render_bar_line(label, rem, bar_w, color_for_remaining(rem), extra, width))
    else:
        msg = "quota: fetch failed" if fetch_failed else "quota: loading..."
        lines.append(truncate_visible(f"{DIM}{msg}{RESET}", width))

    if interactive:
        lines.append(sep)
        lines.append(truncate_visible(f"{DIM}[r] refresh  [q] quit{RESET}", width))

    return "\n".join(lines) + "\n"


def get_usage_cache() -> tuple[dict[str, Any] | None, float | None]:
    data = load_json(AGY_USAGE_FILE)
    ts: float | None = None
    if data and AGY_USAGE_FILE.exists():
        try:
            ts = AGY_USAGE_FILE.stat().st_mtime
        except OSError:
            ts = None
    return data, ts


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified Claude Code + AGY monitor for Termux")
    parser.add_argument("--once", action="store_true", help="Print a single snapshot and exit")
    parser.add_argument("--interval", type=float, default=2.0, help="Redraw interval in seconds")
    parser.add_argument("--no-fetch", action="store_true", help="Do not invoke `agy usage --json`")
    args = parser.parse_args()

    interval = max(0.5, args.interval)
    usage_data, usage_ts = get_usage_cache()
    fetch_failed = False

    if args.once:
        if not args.no_fetch:
            age = (time.time() - usage_ts) if usage_ts is not None else float("inf")
            if usage_data is None or age > AGY_ONCE_MAX_CACHE_AGE:
                fresh = fetch_agy_usage()
                if fresh is not None:
                    usage_data = fresh
                    usage_ts = time.time()
                else:
                    fetch_failed = usage_data is None
        claude = collect_claude_info()
        agy = collect_agy_info(usage_data, usage_ts)
        sys.stdout.write(render(claude, agy, get_term_width(), fetching=False, fetch_failed=fetch_failed, interactive=False))
        return 0

    # Interactive mode with non-blocking background thread for `agy usage --json`
    lock = threading.Lock()
    state = {
        "usage": usage_data,
        "usage_ts": usage_ts,
        "fetching": False,
        "failed": False,
        "last_attempt": usage_ts or 0.0,
    }
    stop_event = threading.Event()
    refresh_event = threading.Event()

    def usage_worker() -> None:
        while not stop_event.is_set():
            should_fetch = False
            if not args.no_fetch:
                with lock:
                    now = time.time()
                    if state["usage"] is None or (now - state["last_attempt"]) >= AGY_USAGE_REFRESH_INTERVAL:
                        should_fetch = True
                        state["fetching"] = True
                        state["last_attempt"] = now
            if should_fetch:
                fresh = fetch_agy_usage()
                with lock:
                    state["fetching"] = False
                    if fresh is not None:
                        state["usage"] = fresh
                        state["usage_ts"] = time.time()
                        state["failed"] = False
                    elif state["usage"] is None:
                        state["failed"] = True
            refresh_event.wait(timeout=1.0)
            refresh_event.clear()

    if not args.no_fetch:
        t = threading.Thread(target=usage_worker, daemon=True)
        t.start()

    running = True

    def handle_stop(_signum: int, _frame: Any) -> None:
        nonlocal running
        running = False
        stop_event.set()
        refresh_event.set()

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)

    old_tty = None
    is_tty = sys.stdin.isatty()
    if is_tty:
        try:
            old_tty = termios.tcgetattr(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
        except Exception:
            old_tty = None

    sys.stdout.write(HIDE_CURSOR)
    sys.stdout.flush()

    try:
        while running:
            with lock:
                u_data = state["usage"]
                u_ts = state["usage_ts"]
                fetching = bool(state["fetching"])
                failed = bool(state["failed"])
            claude = collect_claude_info()
            agy = collect_agy_info(u_data, u_ts)
            frame = render(claude, agy, get_term_width(), fetching=fetching, fetch_failed=failed, interactive=True)
            sys.stdout.write(CLEAR_HOME + frame)
            sys.stdout.flush()

            if is_tty:
                rlist, _, _ = select.select([sys.stdin], [], [], interval)
                if rlist:
                    ch = sys.stdin.read(1).lower()
                    if ch == "q":
                        break
                    if ch == "r" and not args.no_fetch:
                        with lock:
                            state["last_attempt"] = 0.0
                        refresh_event.set()
            else:
                time.sleep(interval)
    finally:
        stop_event.set()
        refresh_event.set()
        if old_tty is not None:
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_tty)
            except Exception:
                pass
        sys.stdout.write(SHOW_CURSOR)
        sys.stdout.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

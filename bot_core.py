#!/usr/bin/env python3
"""
=============================================================================
  GENERIC GOOGLE FORMS TELEGRAM BOT v2
=============================================================================
  Scrape ANY Google Form link → save map → configure answers → submit.
  No hardcoded forms. Fully dynamic.

  Commands:
    /addform <url> [name]  — Scrape & save form map
    /myforms               — List saved forms
    /forminfo <name>       — Show form details & fields
    /config <name>         — Show & edit saved answers (config)
    /setday1 <name> <date> — Set Day 1 start date (YYYY-MM-DD)
    /setanswer <name>      — Interactive answer setup via inline buttons
    /submit <name>         — Preview & submit form
    /deleteform <name>     — Delete a saved form
    /reload <name>         — Re-scrape form (update structure)
    /settz <timezone>      — Set timezone (WIB, Asia/Jakarta, UTC+7, etc.)
    /tz                    — Show current timezone & local time
    /cancel                — Cancel current operation

  Architecture:
    maps/    — Form structure (entry IDs, types, options) — one JSON per form
    configs/ — Saved answers per form — one JSON per form (separate from map)
    On submit: map + config are merged to build POST data.
    On /setanswer: answers are saved to BOTH map items AND config file.

  Runs on Termux (Android). Token from .env via python-dotenv.
=============================================================================
"""

import os
import re
import json
import random
import logging
import threading
import time
from datetime import date, datetime, timezone, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode
# NOTE: We do NOT use zoneinfo.ZoneInfo because Termux lacks the tzdata package.
# Instead, we use datetime.timezone with timedelta offsets (zero dependencies).

import requests
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ═══════════════════════════════════════════════════════════════════════════
#  LOGGING
# ═══════════════════════════════════════════════════════════════════════════
logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════════════
#  PATHS & CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════
# Use the script's own directory as BOT_DIR (plug-and-play: works from any location)
BOT_DIR = Path(__file__).resolve().parent
MAPS_DIR = BOT_DIR / "maps"
CONFIGS_DIR = BOT_DIR / "configs"
MAPS_DIR.mkdir(parents=True, exist_ok=True)
CONFIGS_DIR.mkdir(parents=True, exist_ok=True)

# ── Persistent Storage Backend ──────────────────────────────────────────────
# If SUPABASE_URL + SUPABASE_KEY env vars are set, uses Supabase PostgreSQL
# (survives cloud redeployments). Otherwise falls back to local filesystem.
from storage import get_storage, _sanitize_name as _storage_sanitize

TYPE_NAMES = {
    0: "text", 1: "paragraph", 2: "radio", 3: "dropdown",
    4: "checkbox", 5: "scale", 6: "image", 7: "grid",
    8: "section", 9: "date", 10: "time", 11: "datetime",
}

# Special auto-value markers
AUTO_STUDY_DAY = "__auto_study_day__"
AUTO_GRID = "__auto_grid__"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "id,en-US;q=0.7,en;q=0.3",
    "Origin": "https://docs.google.com",
    "Referer": "https://docs.google.com/",
}

FIELDS_PER_PAGE = 8
PREVIEW_FIELDS_PER_PAGE = 10  # v1-style preview pagination


# ═══════════════════════════════════════════════════════════════════════════
#  TIMEZONE MANAGEMENT (no zoneinfo/zonedata dependency — works on Termux)
# ═══════════════════════════════════════════════════════════════════════════
# TZ_FILE kept for reference; actual I/O goes through storage backend now
TZ_FILE = BOT_DIR / "timezone.json"

# Timezone aliases: name → (label, offset_hours, offset_minutes)
TZ_ALIASES = {
    "wib":        ("WIB (UTC+7)",    7,  0),
    "wita":       ("WITA (UTC+8)",   8,  0),
    "wit":        ("WIT (UTC+9)",    9,  0),
    "jkt":        ("WIB (UTC+7)",    7,  0),
    "jakarta":    ("WIB (UTC+7)",    7,  0),
    "indonesia":  ("WIB (UTC+7)",    7,  0),
    "id":         ("WIB (UTC+7)",    7,  0),
    "sg":         ("SGT (UTC+8)",    8,  0),
    "singapore":  ("SGT (UTC+8)",    8,  0),
    "my":         ("MYT (UTC+8)",    8,  0),
    "kolkata":    ("IST (UTC+5:30)", 5, 30),
    "pst":        ("PST (UTC-8)",   -8,  0),
    "est":        ("EST (UTC-5)",   -5,  0),
    "utc":        ("UTC",             0,  0),
    "gmt":        ("UTC",             0,  0),
}

# IANA name → (label, offset_hours, offset_minutes) for common zones
IANA_OFFSETS = {
    "asia/jakarta":      ("WIB (UTC+7)",    7,  0),
    "asia/makassar":     ("WITA (UTC+8)",   8,  0),
    "asia/jayapura":     ("WIT (UTC+9)",    9,  0),
    "asia/singapore":    ("SGT (UTC+8)",    8,  0),
    "asia/kuala_lumpur": ("MYT (UTC+8)",    8,  0),
    "asia/tokyo":        ("JST (UTC+9)",    9,  0),
    "asia/kolkata":      ("IST (UTC+5:30)", 5, 30),
    "asia/shanghai":     ("CST (UTC+8)",    8,  0),
    "asia/seoul":        ("KST (UTC+9)",    9,  0),
    "europe/london":     ("GMT (UTC+0)",    0,  0),
    "europe/paris":      ("CET (UTC+1)",    1,  0),
    "europe/berlin":     ("CET (UTC+1)",    1,  0),
    "america/new_york":  ("EST (UTC-5)",   -5,  0),
    "america/los_angeles": ("PST (UTC-8)", -8,  0),
    "america/chicago":   ("CST (UTC-6)",   -6,  0),
    "pacific/auckland":  ("NZST (UTC+12)", 12, 0),
    "australia/sydney":  ("AEST (UTC+10)", 10, 0),
    "utc":               ("UTC",            0,  0),
}

# Default offset for users who haven't configured timezone
# Set to UTC+7 (WIB) since the primary user is in Indonesia
DEFAULT_TZ_OFFSET_HOURS = 7
DEFAULT_TZ_OFFSET_MINUTES = 0


def _offset_to_tz(offset_h: int, offset_m: int = 0) -> timezone:
    """Convert offset hours/minutes to a datetime.timezone object."""
    return timezone(timedelta(hours=offset_h, minutes=offset_m))


def _save_tz(label: str, offset_h: int, offset_m: int) -> None:
    """Persist timezone setting (uses storage backend — Supabase or local file)."""
    try:
        get_storage().save_json("settings", "timezone", {
            "label": label,
            "offset_hours": offset_h,
            "offset_minutes": offset_m,
        })
    except Exception as e:
        logger.warning("Failed to save timezone: %s", e)


def _load_tz() -> Optional[dict]:
    """Load persisted timezone (uses storage backend — Supabase or local file)."""
    try:
        data = get_storage().load_json("settings", "timezone")
        if data and "offset_hours" in data:
            return data
    except Exception:
        pass
    return None


def _detect_system_tz_offset() -> tuple[int, int]:
    """Auto-detect system timezone offset (hours, minutes).

    Tries various methods to figure out the local UTC offset.
    Falls back to DEFAULT_TZ_OFFSET_HOURS if nothing works.
    """
    # Method 1: Check TZ env var — could be like "Asia/Jakarta" or ":Asia/Jakarta"
    tz_env = os.environ.get("TZ", "")
    if tz_env:
        # Try to resolve IANA name
        resolved = _resolve_tz_input(tz_env.lstrip(":"))
        if resolved:
            return resolved[1], resolved[2]

    # Method 2: Check /etc/timezone (Linux)
    try:
        etc_tz = Path("/etc/timezone").read_text().strip()
        if etc_tz:
            resolved = _resolve_tz_input(etc_tz)
            if resolved:
                return resolved[1], resolved[2]
    except Exception:
        pass

    # Method 3: Check /etc/localtime symlink
    try:
        localtime = Path("/etc/localtime")
        if localtime.is_symlink():
            parts = localtime.resolve().parts
            if "zoneinfo" in parts:
                idx = parts.index("zoneinfo")
                tz_name = "/".join(parts[idx + 1:])
                resolved = _resolve_tz_input(tz_name)
                if resolved:
                    return resolved[1], resolved[2]
    except Exception:
        pass

    # Method 4: Termux $PREFIX/etc/tz
    try:
        prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
        termux_tz = Path(prefix) / "etc" / "tz"
        if termux_tz.exists():
            tz_str = termux_tz.read_text().strip()
            if tz_str:
                resolved = _resolve_tz_input(tz_str)
                if resolved:
                    return resolved[1], resolved[2]
    except Exception:
        pass

    # Method 5: Compute local offset from system time vs UTC
    try:
        local_now = datetime.now()
        utc_now = datetime.utcnow()
        diff = local_now - utc_now
        total_seconds = int(diff.total_seconds())
        # Round to nearest 30 min
        total_minutes = round(total_seconds / 60 / 30) * 30
        offset_h = total_minutes // 60
        offset_m = abs(total_minutes) % 60
        return offset_h, offset_m
    except Exception:
        pass

    # Fallback: default offset (WIB = UTC+7)
    return DEFAULT_TZ_OFFSET_HOURS, DEFAULT_TZ_OFFSET_MINUTES


def _resolve_tz_input(tz_input: str) -> Optional[tuple[str, int, int]]:
    """Resolve a timezone input to (label, offset_hours, offset_minutes).

    Accepts: aliases (WIB, JKT), IANA names (Asia/Jakarta),
    or offset formats (UTC+7, +07:00, +7).
    Returns None if unresolvable.
    """
    tz_lower = tz_input.strip().lower()

    # Check aliases first
    if tz_lower in TZ_ALIASES:
        return TZ_ALIASES[tz_lower]

    # Check IANA name lookup
    if tz_lower in IANA_OFFSETS:
        return IANA_OFFSETS[tz_lower]

    # Try UTC+X format
    m = re.match(r"^(?:utc|gmt)([+-])(\d{1,2})(?::(\d{2}))?$", tz_lower)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = int(m.group(2))
        minutes = int(m.group(3)) if m.group(3) else 0
        oh = sign * hours
        om = sign * minutes
        label = f"UTC{'+' if oh >= 0 else ''}{oh}"
        if om:
            label += f":{abs(om):02d}"
        return (label, oh, om)

    # Try bare +X or -X format
    m = re.match(r"^([+-])(\d{1,2})(?::(\d{2}))?$", tz_input.strip())
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = int(m.group(2))
        minutes = int(m.group(3)) if m.group(3) else 0
        oh = sign * hours
        om = sign * minutes
        label = f"UTC{'+' if oh >= 0 else ''}{oh}"
        if om:
            label += f":{abs(om):02d}"
        return (label, oh, om)

    return None


def get_user_tz() -> timezone:
    """Get the user's timezone as a datetime.timezone object.

    Priority:
      1. Persisted timezone (set via /settz)
      2. System-detected timezone offset
      3. Fallback to DEFAULT offset (UTC+7 / WIB)
    """
    saved = _load_tz()
    if saved:
        return _offset_to_tz(saved["offset_hours"], saved.get("offset_minutes", 0))

    offset_h, offset_m = _detect_system_tz_offset()
    return _offset_to_tz(offset_h, offset_m)


def get_tz_label() -> str:
    """Get display label for current timezone."""
    saved = _load_tz()
    if saved:
        return saved.get("label", f"UTC+{saved['offset_hours']}")

    offset_h, offset_m = _detect_system_tz_offset()
    label = f"UTC{'+' if offset_h >= 0 else ''}{offset_h}"
    if offset_m:
        label += f":{offset_m:02d}"
    return label


def get_tz_display() -> str:
    """Get display string for current timezone (e.g., 'WIB (UTC+7)')."""
    return get_tz_label()


def today_user() -> date:
    """Get today's date in the user's timezone (NOT server/UTC)."""
    return datetime.now(get_user_tz()).date()


# ═══════════════════════════════════════════════════════════════════════════
#  STUDY DAY CALCULATION
# ═══════════════════════════════════════════════════════════════════════════
def calc_study_day(day1_start: str) -> int:
    """Calculate current study day from day1_start date string (YYYY-MM-DD).

    Uses the USER'S timezone (not server time) so that midnight is
    calculated correctly for the user's local time.
    """
    try:
        start = datetime.strptime(day1_start, "%Y-%m-%d").date()
    except ValueError:
        return 1
    delta = (today_user() - start).days + 1
    return max(1, min(9999, delta))


# ═══════════════════════════════════════════════════════════════════════════
#  FORM SCRAPER
# ═══════════════════════════════════════════════════════════════════════════
def _resolve_form_id(url_or_id: str) -> Optional[str]:
    """Extract form ID from URL, short link, or raw ID.

    Returns format: 'e/1FAIpQLS...' or None.
    """
    s = url_or_id.strip()

    # Already a full form ID with e/ prefix
    if re.match(r"^e/1FAIpQLS", s):
        return s

    # Already a bare form ID
    if re.match(r"^1FAIpQLS", s):
        return f"e/{s}"

    # Full Google Forms URL
    m = re.search(r"forms/d/((e/)?1FAIpQLS[^/?#]+)", s)
    if m:
        found = m.group(1)
        if not found.startswith("e/"):
            found = f"e/{found}"
        return found

    # Short URL — follow redirects
    try:
        resp = requests.get(
            s,
            headers=HEADERS,
            allow_redirects=True,
            timeout=20,
        )
        m = re.search(r"forms/d/((e/)?1FAIpQLS[^/?#]+)", resp.url)
        if not m:
            m = re.search(r"forms/d/((e/)?1FAIpQLS[^/?#]+)", resp.text)
        if m:
            found = m.group(1)
            if not found.startswith("e/"):
                found = f"e/{found}"
            return found
    except Exception as e:
        logger.error("Failed to resolve short URL: %s", e)

    return None


def scrape_form(url_or_id: str) -> Optional[dict]:
    """Scrape a Google Form. Returns a form_map dict or None."""
    form_id = _resolve_form_id(url_or_id)
    if not form_id:
        logger.error("Could not resolve form ID from: %s", url_or_id)
        return None

    view_url = f"https://docs.google.com/forms/d/{form_id}/viewform"
    try:
        resp = requests.get(view_url, headers=HEADERS, timeout=60)
        resp.raise_for_status()
    except Exception as e:
        logger.error("Failed to fetch form %s: %s", form_id, e)
        return None

    html = resp.text
    items = _parse_fb_load_data(html)
    if not items:
        logger.error("No items parsed from form %s", form_id)
        return None

    # Extract form title
    title_m = re.search(r"<title>(.*?)</title>", html)
    title = title_m.group(1).replace(" - Google Forms", "").strip() if title_m else "Untitled Form"

    return {
        "form_id": form_id,
        "title": title,
        "scraped_at": datetime.now().isoformat(),
        "day1_start": None,
        "items": items,
    }


def _clean_html(text: str) -> str:
    """Remove HTML tags and decode entities."""
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&#39;", "'").replace("&quot;", '"')
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _parse_fb_load_data(html: str) -> list[dict]:
    """Extract and parse FB_PUBLIC_LOAD_DATA_ from form HTML.

    Returns list of item dicts with keys:
        id, text, type, type_name, entries, options, grid_rows, grid_cols
    """
    match = re.search(
        r"var\s+FB_PUBLIC_LOAD_DATA_\s*=\s*(.+?);\s*</script>",
        html,
        re.DOTALL,
    )
    if not match:
        logger.error("FB_PUBLIC_LOAD_DATA_ not found in HTML")
        return []

    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as e:
        logger.error("Failed to parse FB_PUBLIC_LOAD_DATA_: %s", e)
        return []

    try:
        items_raw = data[1][1]
    except (IndexError, TypeError):
        logger.error("Unexpected FB_PUBLIC_LOAD_DATA_ structure")
        return []

    items: list[dict] = []
    for item in items_raw:
        if not isinstance(item, list) or len(item) < 5:
            continue

        qid = item[0] if isinstance(item[0], (int, float)) else 0
        raw_text = item[1] if isinstance(item[1], str) else ""
        qtype = item[3] if isinstance(item[3], (int, float)) else -1
        entry_info = item[4] if len(item) > 4 else None

        text = _clean_html(raw_text)
        entries: list[int] = []
        options: list[str] = []
        grid_rows: list[str] = []
        grid_cols: list[str] = []

        # ── Type-specific parsing ──────────────────────────────
        if qtype == 7:
            # Grid: each row has its own entry ID
            if entry_info and isinstance(entry_info, list):
                for row_idx, row in enumerate(entry_info):
                    if isinstance(row, list) and len(row) > 0:
                        eid = row[0]
                        if isinstance(eid, (int, float)):
                            entries.append(int(eid))
                        grid_rows.append(f"Row {row_idx + 1}")
                        # Extract column labels from first row only
                        if row_idx == 0 and len(row) > 1 and isinstance(row[1], list):
                            for col in row[1]:
                                if isinstance(col, list) and len(col) > 0:
                                    col_label = str(col[0]) if col[0] else ""
                                    if col_label:
                                        grid_cols.append(col_label)

        elif qtype in (0, 1):
            # Text / paragraph
            if entry_info and isinstance(entry_info, list):
                for e in entry_info:
                    if isinstance(e, list) and len(e) > 0:
                        eid = e[0]
                        if isinstance(eid, (int, float)):
                            entries.append(int(eid))

        elif qtype in (2, 3, 5):
            # Radio / dropdown / scale
            if entry_info and isinstance(entry_info, list):
                for e in entry_info:
                    if isinstance(e, list) and len(e) > 0:
                        eid = e[0]
                        if isinstance(eid, (int, float)):
                            entries.append(int(eid))
                        # Extract option labels
                        if len(e) > 1 and isinstance(e[1], list):
                            for opt in e[1]:
                                if isinstance(opt, list) and len(opt) > 0:
                                    opt_label = str(opt[0]) if opt[0] else ""
                                    if opt_label:
                                        options.append(opt_label)

        elif qtype == 4:
            # Checkbox
            if entry_info and isinstance(entry_info, list):
                for e in entry_info:
                    if isinstance(e, list) and len(e) > 0:
                        eid = e[0]
                        if isinstance(eid, (int, float)):
                            entries.append(int(eid))
                        if len(e) > 1 and isinstance(e[1], list):
                            for opt in e[1]:
                                if isinstance(opt, list) and len(opt) > 0:
                                    opt_label = str(opt[0]) if opt[0] else ""
                                    if opt_label:
                                        options.append(opt_label)

        elif qtype == 9:
            # Date
            if entry_info and isinstance(entry_info, list):
                for e in entry_info:
                    if isinstance(e, list) and len(e) > 0:
                        eid = e[0]
                        if isinstance(eid, (int, float)):
                            entries.append(int(eid))

        # Skip type 6 (image) and 8 (section header) — no entries

        type_name = TYPE_NAMES.get(qtype, f"unknown({qtype})")

        items.append({
            "id": int(qid),
            "text": text,
            "type": int(qtype),
            "type_name": type_name,
            "entries": entries,
            "options": options,
            "grid_rows": grid_rows,
            "grid_cols": grid_cols,
            "value": None,  # user-set answer (filled later)
        })

    logger.info("Parsed %d items from form", len(items))
    return items


# ═══════════════════════════════════════════════════════════════════════════
#  MAP MANAGER (uses storage backend — Supabase or local files)
# ═══════════════════════════════════════════════════════════════════════════
def _sanitize_name(name: str) -> str:
    """Sanitize name for use as filename / storage key."""
    return _storage_sanitize(name)


def save_map(name: str, form_map: dict) -> None:
    """Save form map (uses storage backend)."""
    get_storage().save_json("maps", name, form_map)


def load_map(name: str) -> Optional[dict]:
    """Load form map (uses storage backend)."""
    return get_storage().load_json("maps", name)


def list_maps() -> list[str]:
    """List all saved form map names."""
    return get_storage().list_names("maps")


def delete_map(name: str) -> bool:
    """Delete a form map. Returns True if deleted."""
    return get_storage().delete_json("maps", name)


def _find_map_fuzzy(name: str) -> Optional[str]:
    """Find a map name by fuzzy matching (case-insensitive, partial)."""
    name_lower = name.lower()
    all_names = list_maps()

    # Exact match
    if name_lower in [n.lower() for n in all_names]:
        for n in all_names:
            if n.lower() == name_lower:
                return n

    # Partial match
    for n in all_names:
        if name_lower in n.lower() or n.lower() in name_lower:
            return n

    return None


# ═══════════════════════════════════════════════════════════════════════════
#  CONFIG MANAGER (separate answer storage, uses storage backend)
# ═══════════════════════════════════════════════════════════════════════════
def save_config(name: str, config: dict) -> None:
    """Save answer config (uses storage backend)."""
    get_storage().save_json("configs", name, config)


def load_config(name: str) -> Optional[dict]:
    """Load answer config (uses storage backend)."""
    return get_storage().load_json("configs", name)


def list_configs() -> list[str]:
    """List all saved config names."""
    return get_storage().list_names("configs")


def delete_config(name: str) -> bool:
    """Delete a config. Returns True if deleted."""
    return get_storage().delete_json("configs", name)


def apply_config_to_map(name: str) -> Optional[dict]:
    """Load map + apply config answers to map items. Returns merged map.

    This is the core function that merges form structure with saved answers.
    Config answers (by entry ID) override map item values.
    """
    m = load_map(name)
    if not m:
        return None

    cfg = load_config(name)
    if not cfg:
        return m  # No config, return map as-is

    # Apply config day1_start if map doesn't have one
    if not m.get("day1_start") and cfg.get("day1_start"):
        m["day1_start"] = cfg["day1_start"]

    # Apply config answers to map items
    answers = cfg.get("answers", {})
    for item in m.get("items", []):
        for eid in item.get("entries", []):
            eid_str = str(eid)
            if eid_str in answers:
                item["value"] = answers[eid_str]

    return m


def save_answer_to_config(name: str, entry_id: int, value: Any) -> None:
    """Save a single answer to both the map item AND the config file."""
    # Update map
    m = load_map(name)
    if m:
        for item in m.get("items", []):
            if entry_id in item.get("entries", []):
                item["value"] = value
                break
        save_map(name, m)

    # Update config
    cfg = load_config(name)
    if not cfg:
        # Create new config
        cfg = {
            "form_name": name,
            "day1_start": m.get("day1_start") if m else None,
            "answers": {},
        }
    cfg["answers"][str(entry_id)] = value
    save_config(name, cfg)


# ═══════════════════════════════════════════════════════════════════════════
#  ANSWER BUILDER & SUBMITTER
# ═══════════════════════════════════════════════════════════════════════════
def build_post_data(form_map: dict) -> list[tuple[str, str]]:
    """Build POST data pairs from form_map with user answers.

    Uses the merged map (after apply_config_to_map) to build POST data.
    Returns list of (key, value) tuples for urlencode.
    """
    study_day = None
    if form_map.get("day1_start"):
        study_day = str(calc_study_day(form_map["day1_start"]))

    data: list[tuple[str, str]] = []
    grid_counter = 0

    for item in form_map.get("items", []):
        qtype = item["type"]
        entries = item.get("entries", [])
        value = item.get("value")

        # Skip non-input types
        if qtype in (6, 8) or not entries:
            continue

        # ── Grid handling ──
        if qtype == 7:
            grid_counter += 1
            if value is None:
                continue

            if isinstance(value, str) and value == AUTO_GRID:
                # Auto-fill: random 6-7 for each row
                for i, entry_id in enumerate(entries):
                    rng = random.Random(grid_counter * 137 + i)
                    score = rng.choice([6, 7])
                    data.append((f"entry.{entry_id}", str(score)))

            elif isinstance(value, dict):
                pattern = value.get("pattern", "auto_67")
                if pattern == "auto_67":
                    for i, entry_id in enumerate(entries):
                        rng = random.Random(grid_counter * 137 + i)
                        score = rng.choice([6, 7])
                        data.append((f"entry.{entry_id}", str(score)))
                elif pattern == "all":
                    fixed_val = str(value.get("value", 6))
                    for entry_id in entries:
                        data.append((f"entry.{entry_id}", fixed_val))
                elif pattern == "custom":
                    rows = value.get("rows", {})
                    for i, entry_id in enumerate(entries):
                        row_val = rows.get(str(i), "6")
                        data.append((f"entry.{entry_id}", str(row_val)))

            elif isinstance(value, (int, str)):
                # Single value for all rows
                for entry_id in entries:
                    data.append((f"entry.{entry_id}", str(value)))

            continue

        # ── Skip unset values ──
        if value is None:
            continue

        # ── Resolve auto-study-day ──
        if isinstance(value, str) and value == AUTO_STUDY_DAY:
            if study_day is None:
                logger.warning("auto_study_day set but no day1_start configured")
                continue
            value = study_day

        # ── Checkbox: multiple values for same entry ──
        if qtype == 4:
            entry_id = entries[0]
            if isinstance(value, list):
                for v in value:
                    data.append((f"entry.{entry_id}", str(v)))
            else:
                data.append((f"entry.{entry_id}", str(value)))
            continue

        # ── All other types: single entry, single value ──
        entry_id = entries[0]
        data.append((f"entry.{entry_id}", str(value)))

    return data


def submit_form(form_map: dict, dry_run: bool = False) -> tuple[bool, str]:
    """Submit form via HTTP POST. Returns (success, message)."""
    post_data = build_post_data(form_map)
    if not post_data:
        return False, "No answers configured. Use /setanswer first."

    form_id = form_map["form_id"]
    view_url = f"https://docs.google.com/forms/d/{form_id}/viewform"
    post_url = f"https://docs.google.com/forms/d/{form_id}/formResponse"

    session = requests.Session()
    session.headers.update(HEADERS)

    # Step 1: GET form to extract fbzx token
    try:
        resp = session.get(view_url, headers=HEADERS, timeout=60)
        resp.raise_for_status()
    except Exception as e:
        return False, f"Failed to load form page: {e}"

    # Extract fbzx
    fbzx_m = re.search(r'name="fbzx"\s+value="([^"]+)"', resp.text)
    if not fbzx_m:
        fbzx_m = re.search(r'"fbzx"\s*,\s*"([^"]+)"', resp.text)
    fbzx = fbzx_m.group(1) if fbzx_m else ""

    # Add fbzx and submit marker
    post_data.append(("fbzx", fbzx))
    post_data.append(("submit", "Kirim"))

    if dry_run:
        lines = [f"DRY RUN: Would submit {len(post_data) - 2} entries"]
        lines.append(f"Form: {form_id}")
        lines.append(f"fbzx: {fbzx}")
        for key, val in post_data[:25]:
            lines.append(f"  {key} = {val[:80]}")
        if len(post_data) > 25:
            lines.append(f"  ... and {len(post_data) - 25} more")
        return True, "\n".join(lines)

    # Step 2: POST
    try:
        resp = session.post(
            post_url,
            data=post_data,
            headers=HEADERS,
            allow_redirects=True,
            timeout=120,
        )
    except Exception as e:
        return False, f"POST failed: {e}"

    # Step 3: Check response
    body = resp.text
    if resp.status_code in (200, 302):
        if (
            "Terima kasih" in body
            or "Thank you" in body
            or "Your response has been recorded" in body
            or "Jawaban Anda telah dicatat" in body
        ):
            return True, f"Submitted {len(post_data) - 2} entries successfully!"
        if "formResponse" in resp.url or "closed" in body.lower():
            return True, f"POST sent ({len(post_data) - 2} entries). URL: {resp.url[:80]}"
        return True, f"POST sent (HTTP {resp.status_code}). Snippet: {body[:200]}"

    return False, f"Failed: HTTP {resp.status_code}. Body: {body[:300]}"


# ═══════════════════════════════════════════════════════════════════════════
#  DISPLAY HELPERS
# ═══════════════════════════════════════════════════════════════════════════
def _value_display(value: Any, max_len: int = 35) -> str:
    """Format a field value for display."""
    if value is None:
        return "(not set)"
    if isinstance(value, str):
        if value == AUTO_STUDY_DAY:
            return "auto(study_day)"
        if value == AUTO_GRID:
            return "auto(6-7)"
        return value[:max_len] + ("..." if len(value) > max_len else "")
    if isinstance(value, list):
        return ", ".join(str(v)[:20] for v in value[:3]) + (
            "..." if len(value) > 3 else ""
        )
    if isinstance(value, dict):
        pattern = value.get("pattern", "?")
        if pattern == "auto_67":
            return "grid:auto(6-7)"
        if pattern == "all":
            return f"grid:all={value.get('value', '?')}"
        if pattern == "custom":
            return "grid:custom"
        return f"grid:{pattern}"
    return str(value)[:max_len]


def _count_fillable(items: list[dict]) -> int:
    """Count how many items are fillable (have entries)."""
    return sum(1 for i in items if i["type"] not in (6, 8) and i.get("entries"))


def _count_filled(items: list[dict]) -> int:
    """Count how many fillable items have values set."""
    return sum(
        1
        for i in items
        if i["type"] not in (6, 8) and i.get("entries") and i.get("value") is not None
    )


# ═══════════════════════════════════════════════════════════════════════════
#  V1-STYLE FLOW: AUTO-DETECT + PREVIEW + EDIT + SUBMIT
# ═══════════════════════════════════════════════════════════════════════════
def _determine_available_forms() -> list[dict]:
    """Auto-detect which forms are available today based on study day.

    Returns list of dicts with keys: name, label, day_choice (optional).
    Uses each form's day1_start and the study day to decide availability.
    """
    forms = []
    for name in list_maps():
        m = apply_config_to_map(name)
        if not m:
            continue

        day1 = m.get("day1_start")
        title = m.get("title", name)

        if not day1:
            # No day1 set — still show the form but mark it
            forms.append({
                "name": name,
                "label": f"\u26a0 {name} (Day 1 not set)",
                "needs_day1": True,
            })
            continue

        study_day = calc_study_day(day1)

        # Auto-detect form type from title
        title_lower = title.lower()

        # Daily diary — always available
        if "diary" in title_lower or "harian" in title_lower or name.startswith("form1"):
            forms.append({
                "name": name,
                "label": f"\U0001f4dd {name} — Diary Day {study_day}",
                "day_choice": str(study_day),
            })
            continue

        # H7 evaluation — available on day 1 or day 7
        if "h7" in title_lower or "hari ke 7" in title_lower or name.startswith("form2"):
            if study_day == 1:
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H7 (Hari ke 1)",
                    "day_choice": "Hari ke 1",
                })
            elif study_day == 7:
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H7 (Hari ke 7)",
                    "day_choice": "Hari ke 7",
                })
            elif study_day > 7:
                # Still allow manual access after day 7
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H7 (pick day)",
                    "day_choice": "ask",
                })
            continue

        # H15 evaluation — available on day 14 or 15
        if "h15" in title_lower or "hari ke-15" in title_lower or name.startswith("form3"):
            if study_day == 14:
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H15 (Hari ke-14)",
                    "day_choice": "Hari ke-14",
                })
            elif study_day == 15:
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H15 (Hari ke-15)",
                    "day_choice": "Hari ke-15",
                })
            elif study_day > 15:
                forms.append({
                    "name": name,
                    "label": f"\U0001f4cb {name} — H15 (pick day)",
                    "day_choice": "ask",
                })
            continue

        # Generic form — always show
        forms.append({
            "name": name,
            "label": f"\U0001f4dd {name} — Day {study_day}",
            "day_choice": str(study_day),
        })

    return forms


def _build_preview_text(name: str, merged_map: dict) -> str:
    """Build a v1-style readable preview from a merged map.

    Shows each field's question text and current answer value.
    Grids are summarized (not shown row-by-row).
    Unset fields are highlighted with a warning.
    """
    title = merged_map.get("title", name)
    day1 = merged_map.get("day1_start")
    study_day = calc_study_day(day1) if day1 else None

    lines = [f"\U0001f4cb *Preview: {title}*"]
    if study_day:
        lines.append(f"\U0001f4c5 Study Day: {study_day} (tz: {get_tz_display()})")
    lines.append("")

    unset_count = 0
    for item in merged_map.get("items", []):
        qtype = item["type"]
        if qtype in (6, 8) or not item.get("entries"):
            continue

        text = item["text"][:60]
        val = item.get("value")

        if qtype == 7:
            # Grid — summarize
            if val is not None:
                val_str = _value_display(val)
                lines.append(f"  \U0001f532 {text}: {val_str}")
            else:
                lines.append(f"  \U0001f532 {text}: \u26a0 NOT SET")
                unset_count += 1
        else:
            if val is not None:
                val_str = _value_display(val, max_len=50)
                lines.append(f"  \u2022 {text}: {val_str}")
            else:
                lines.append(f"  \u2022 {text}: \u26a0 NOT SET")
                unset_count += 1

    # Summary
    fillable = _count_fillable(merged_map.get("items", []))
    filled = _count_filled(merged_map.get("items", []))
    lines.append("")
    if unset_count > 0:
        lines.append(f"\u26a0 {unset_count} field(s) not set — tap Edit to fill them")
    else:
        lines.append(f"\u2705 All {fillable} fields configured")

    return "\n".join(lines)


async def _handle_fill_flow(
    query, context: ContextTypes.DEFAULT_TYPE, name: str
) -> None:
    """V1-style fill flow: check prerequisites → auto-prompt unset → preview → submit.

    Auto-detects:
    - If day1_start not set → prompt inline to set it
    - If answers not set → auto-prompt user to fill them one by one
    - If all set → show preview with edit/submit options
    """
    # Step 1: Check if day1 is set (use merged map+config)
    m = apply_config_to_map(name)
    if not m:
        await query.edit_message_text(f"Form '{name}' not found.")
        return

    if not m.get("day1_start"):
        # Auto-detect: day1 not set → prompt user
        lines = [
            f"\u26a0 *Day 1 start date not set for '{name}'*\n",
            "This form needs a Day 1 date to calculate the study day.",
            "Please set it now:\n",
            "Type the date in YYYY-MM-DD format:",
            "e.g., `2026-06-11`\n",
            "Or use: /setday1 " + name + " 2026-06-11",
        ]
        context.user_data["pending_day1"] = name
        keyboard = [
            [InlineKeyboardButton("Skip (set later)", callback_data=f"fl:{name}:0")],
        ]
        await query.edit_message_text(
            "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # Step 2: Merge map + config and check for unset answers
    merged = apply_config_to_map(name)
    if not merged:
        await query.edit_message_text("Error loading form.")
        return

    # Find unset (fillable) fields
    unset_fields = []
    for idx, item in enumerate(merged.get("items", [])):
        if item["type"] in (6, 8) or not item.get("entries"):
            continue
        if item.get("value") is None:
            unset_fields.append((idx, item))

    # Step 3: Auto-prompt for unset answers if any
    if unset_fields:
        total_fillable = _count_fillable(merged.get("items", []))
        total_filled = total_fillable - len(unset_fields)
        lines = [
            f"\u26a0 *{len(unset_fields)} field(s) not set for '{name}'*\n",
            f"Progress: {total_filled}/{total_fillable} configured\n",
            "Let's set them one by one:\n",
        ]

        # List all unset fields
        for i, (idx, item) in enumerate(unset_fields):
            qtype = item["type"]
            type_hint = item.get("type_name", "?")
            lines.append(f"  {i + 1}. {item['text'][:60]} ({type_hint})")

        lines.append("")
        lines.append("Tap the first unset field to start:")

        # Build keyboard: buttons for each unset field + skip
        keyboard = []
        for i, (idx, item) in enumerate(unset_fields):
            label = f"\u26a0 {item['text'][:35]} ({item.get('type_name', '?')})"
            cb = f"sf:{name}:{idx}"
            keyboard.append([InlineKeyboardButton(label, callback_data=cb)])

        keyboard.append([
            InlineKeyboardButton("Skip — Preview anyway", callback_data=f"pv:{name}"),
        ])

        context.user_data["flow_mode"] = "v1"
        await query.edit_message_text(
            "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # Step 4: All set — show preview
    preview = _build_preview_text(name, merged)
    preview += "\n\n_You can edit fields or submit directly._"

    keyboard = [
        [InlineKeyboardButton("\u270f Edit Answers", callback_data=f"ed:{name}:0")],
        [InlineKeyboardButton("\U0001f50d Dry Run", callback_data=f"dr:{name}"),
         InlineKeyboardButton("\u2705 Submit", callback_data=f"cf:{name}")],
    ]
    await query.edit_message_text(
        preview, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def _handle_edit_flow(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, page: int
) -> None:
    """V1-style edit: show all fillable fields with values, click to change.

    This is different from v2's /setanswer — it shows ALL fields on one screen
    (paginated), highlighting which ones are NOT SET.
    """
    context.user_data["flow_mode"] = "v1"  # Track v1-style flow for Back button
    merged = apply_config_to_map(name)
    if not merged:
        await query.edit_message_text("Error loading form.")
        return

    # Collect fillable items
    fillable = []
    for idx, item in enumerate(merged.get("items", [])):
        if item["type"] in (6, 8) or not item.get("entries"):
            continue
        fillable.append(idx)

    total = len(fillable)
    total_pages = max(1, (total + PREVIEW_FIELDS_PER_PAGE - 1) // PREVIEW_FIELDS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    start = page * PREVIEW_FIELDS_PER_PAGE
    end = min(start + PREVIEW_FIELDS_PER_PAGE, total)

    filled = _count_filled(merged.get("items", []))
    fillable_count = _count_fillable(merged.get("items", []))

    lines = [
        f"\u270f *Edit: {name}* ({filled}/{fillable_count} set)",
        f"Page {page + 1}/{total_pages}\n",
    ]

    keyboard = []
    for i in range(start, end):
        idx = fillable[i]
        item = merged["items"][idx]
        val = item.get("value")
        val_str = "\u26a0 NOT SET" if val is None else _value_display(val, max_len=30)
        label = item["text"][:40]

        # Highlight unset fields
        if val is None:
            btn_label = f"\u26a0 {label}"
        else:
            btn_label = f"{label} = {val_str}"

        lines.append(f"{i + 1}. {label}")
        lines.append(f"   = {val_str}")

        cb = f"sf:{name}:{idx}"
        keyboard.append([InlineKeyboardButton(btn_label, callback_data=cb)])

    # Pagination
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("< Prev", callback_data=f"ed:{name}:{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Next >", callback_data=f"ed:{name}:{page + 1}"))
    if nav:
        keyboard.append(nav)

    # Action buttons
    keyboard.append([
        InlineKeyboardButton("\U0001f4cb Preview", callback_data=f"pv:{name}"),
        InlineKeyboardButton("\u2705 Submit", callback_data=f"cf:{name}"),
    ])
    keyboard.append([
        InlineKeyboardButton("Unset all grids", callback_data=f"ug:{name}"),
    ])

    reply_markup = InlineKeyboardMarkup(keyboard)
    text = "\n".join(lines)

    await query.edit_message_text(
        text, parse_mode="Markdown", reply_markup=reply_markup
    )


# ═══════════════════════════════════════════════════════════════════════════
#  TELEGRAM COMMAND HANDLERS
# ═══════════════════════════════════════════════════════════════════════════
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Welcome message."""
    tz_display = get_tz_display()
    today = today_user().strftime("%Y-%m-%d")

    # Check if timezone is unset — suggest /settz
    tz_warning = ""
    if not _load_tz():
        tz_warning = (
            "\n⚠ _Timezone not configured. If you're in Indonesia, use:_\n"
            "/settz WIB\n"
        )

    text = (
        "*Google Forms Bot v2*\n\n"
        "Scrape any Google Form, save it, configure answers, and submit.\n\n"
        f"Timezone: {tz_display}\n"
        f"Local date: {today}\n"
        f"{tz_warning}"
        "\n*Quick start:*\n"
        "/fill — Auto-detect & fill forms (v1-style)\n"
        "/myforms — List saved forms\n\n"
        "*Form management:*\n"
        "/addform <url> [name] — Scrape & save form\n"
        "/forminfo <name> — Show form details\n"
        "/deleteform <name> — Delete a form\n"
        "/reload <name> — Re-scrape form\n\n"
        "*Configuration:*\n"
        "/setday1 <name> <YYYY-MM-DD> — Set Day 1 date\n"
        "/setanswer <name> — Configure answers\n"
        "/config <name> — Show & edit saved answers\n"
        "/submit <name> — Preview & submit\n\n"
        "*Timezone:*\n"
        "/settz <timezone> — Set your timezone\n"
        "/tz — Show current timezone & local time\n\n"
        "/cancel — Cancel current operation"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def cmd_fill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """V1-style /fill: auto-detect available forms, show as inline buttons."""
    forms = _determine_available_forms()
    if not forms:
        await update.message.reply_text(
            "No saved forms yet. Use /addform to add one first."
        )
        return

    keyboard = []
    for f in forms:
        cb = f"fill:{f['name']}"
        keyboard.append([InlineKeyboardButton(f["label"], callback_data=cb)])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "Which form do you want to fill?",
        reply_markup=reply_markup,
    )


async def cmd_addform(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scrape a Google Form and save the map."""
    if not context.args:
        await update.message.reply_text(
            "Usage: /addform <google_form_url> [custom_name]\n\n"
            "Example:\n"
            "/addform https://docs.google.com/forms/d/e/1FAIpQLS... MyDiary"
        )
        return

    url = context.args[0]
    custom_name = " ".join(context.args[1:]) if len(context.args) > 1 else None

    msg = await update.message.reply_text("Scraping form... This may take a few seconds.")

    form_map = scrape_form(url)
    if not form_map:
        await msg.edit_text(
            "Failed to scrape form. Possible reasons:\n"
            "• Invalid URL or form ID\n"
            "• Google rate-limiting (try again later)\n"
            "• Form is private/restricted\n\n"
            "Make sure the URL points to a public Google Form."
        )
        return

    # Determine name
    name = custom_name or _sanitize_name(form_map["title"])
    if not name:
        name = f"form_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    save_map(name, form_map)

    fillable = _count_fillable(form_map["items"])
    grids = sum(1 for i in form_map["items"] if i["type"] == 7)
    sections = sum(1 for i in form_map["items"] if i["type"] == 8)

    text = (
        f"*Form saved: {name}*\n\n"
        f"Title: {form_map['title']}\n"
        f"Fillable fields: {fillable}\n"
        f"Grids: {grids}\n"
        f"Sections: {sections}\n\n"
        f"Next steps:\n"
        f"1. /setday1 {name} 2026-06-11\n"
        f"2. /setanswer {name}\n"
        f"3. /submit {name}"
    )
    await msg.edit_text(text, parse_mode="Markdown")


async def cmd_myforms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List all saved forms."""
    names = list_maps()
    if not names:
        await update.message.reply_text("No saved forms yet. Use /addform to add one.")
        return

    lines = [f"*Your saved forms:*\n(tz: {get_tz_display()})\n"]
    for name in names:
        m = apply_config_to_map(name)
        if not m:
            continue
        fillable = _count_fillable(m.get("items", []))
        filled = _count_filled(m.get("items", []))
        day1 = m.get("day1_start", "not set")
        day_info = f"Day 1: {day1}" if day1 else "Day 1: not set"
        if day1:
            try:
                today_day = calc_study_day(day1)
                day_info += f" (today = Day {today_day})"
            except Exception:
                pass
        lines.append(
            f"• *{name}*\n"
            f"  {m.get('title', '?')} | {filled}/{fillable} fields set | {day_info}"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_forminfo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show form details."""
    if not context.args:
        await update.message.reply_text("Usage: /forminfo <name>")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found. Use /myforms to list.")
        return

    m = apply_config_to_map(actual)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    lines = [
        f"*{m.get('title', actual)}*\n",
        f"Name: {actual}",
        f"Form ID: {m['form_id'][:30]}...",
        f"Scraped: {m.get('scraped_at', '?')[:19]}",
        f"Day 1: {m.get('day1_start') or 'not set'}",
        f"Timezone: {get_tz_display()}",
        "",
        "*Fields:*",
    ]

    for idx, item in enumerate(m.get("items", [])):
        qtype = item["type"]
        if qtype == 8:
            lines.append(f"  ── {item['text'][:60]} ──")
            continue
        if qtype == 6:
            continue
        entries = item.get("entries", [])
        if not entries:
            continue
        val = _value_display(item.get("value"))
        opts = ""
        if item.get("options"):
            opts = f" [{len(item['options'])} opts]"
        if qtype == 7:
            opts = f" [{len(entries)} rows x {len(item.get('grid_cols', []))} cols]"
        lines.append(f"  {idx + 1}. {item['text'][:55]} ({item['type_name']}{opts})")
        lines.append(f"     = {val}")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cmd_config(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show saved answers (config) for a form."""
    if not context.args:
        # Fast path: show all forms with config status — only read config files (skip full map load)
        names = list_maps()
        if not names:
            await update.message.reply_text("No saved forms yet. Use /addform to add one.")
            return
        lines = ["*Form configs:*\n"]
        for name in names:
            cfg = load_config(name)
            if cfg:
                ans_count = len(cfg.get("answers", {}))
                day1 = cfg.get("day1_start", "not set")
                lines.append(f"• *{name}*: {ans_count} answers saved, Day 1: {day1}")
            else:
                # Only load map if no config exists (to count fillable fields)
                m = load_map(name)
                fillable = _count_fillable(m.get("items", [])) if m else 0
                lines.append(f"• *{name}*: no config yet ({fillable} fields to fill)")
        lines.append("\nUse /config <name> to see details")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found. Use /myforms to list.")
        return

    # Load merged map (map + config) — single load, no redundant second read
    m = apply_config_to_map(actual)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    # Count answers directly from merged map (no extra I/O)
    fillable = _count_fillable(m.get("items", []))
    filled = _count_filled(m.get("items", []))

    # Count config entries from the already-merged data
    config_entry_count = sum(
        1 for item in m.get("items", [])
        if item["type"] not in (6, 8) and item.get("entries") and item.get("value") is not None
    )

    lines = [
        f"*Config: {actual}*\n",
        f"Title: {m.get('title', '?')}",
        f"Day 1: {m.get('day1_start') or 'not set'}",
        f"Answers: {filled}/{fillable} set\n",
        f"Config entries: {config_entry_count} saved\n",
    ]

    # Show filled answers (non-grid, limited display)
    shown = 0
    for idx, item in enumerate(m.get("items", [])):
        if item["type"] in (6, 8) or not item.get("entries"):
            continue
        if item["type"] == 7:
            continue  # Skip grids in config display
        val = item.get("value")
        if val is not None:
            val_str = _value_display(val, max_len=50)
            lines.append(f"  {item['text'][:50]}: {val_str}")
            shown += 1
            if shown >= 40:
                lines.append(f"  ... and more (use /forminfo {actual} for full list)")
                break

    # Grid summary
    grid_items = [i for i in m.get("items", []) if i["type"] == 7]
    if grid_items:
        grid_set = sum(1 for i in grid_items if i.get("value") is not None)
        lines.append(f"\n  Grids: {grid_set}/{len(grid_items)} configured")

    keyboard = [
        [InlineKeyboardButton("Edit Answers", callback_data=f"fl:{actual}:0")],
        [InlineKeyboardButton("Submit", callback_data=f"sb:{actual}")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=reply_markup
    )


async def cmd_setday1(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Set Day 1 start date for a form."""
    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: /setday1 <name> <YYYY-MM-DD>\n\n"
            "Example: /setday1 MyDiary 2026-06-11\n\n"
            f"Your timezone: {get_tz_display()}\n"
            f"Your local date: {today_user().strftime('%Y-%m-%d')}"
        )
        return

    name = context.args[0]
    date_str = context.args[1]

    # Validate date
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        await update.message.reply_text("Invalid date format. Use YYYY-MM-DD (e.g., 2026-06-11)")
        return

    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found. Use /myforms to list.")
        return

    m = load_map(actual)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    m["day1_start"] = date_str
    save_map(actual, m)

    # Also save day1_start to config
    cfg = load_config(actual)
    if cfg:
        cfg["day1_start"] = date_str
        save_config(actual, cfg)

    today_day = calc_study_day(date_str)
    await update.message.reply_text(
        f"Day 1 set to {date_str} for '{actual}'.\n"
        f"Today = Day {today_day} (using {get_tz_display()})"
    )


async def cmd_settz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Set timezone for day calculations."""
    if not context.args:
        # Show current tz and common options
        tz_display = get_tz_display()
        now_local = datetime.now(get_user_tz()).strftime("%Y-%m-%d %H:%M")
        await update.message.reply_text(
            f"*Set Timezone*\n\n"
            f"Current: {tz_display}\n"
            f"Local time now: {now_local}\n\n"
            "Usage: /settz <timezone>\n\n"
            "*Examples:*\n"
            "/settz WIB\n"
            "/settz WITA\n"
            "/settz WIT\n"
            "/settz Asia/Jakarta\n"
            "/settz UTC+7\n"
            "/settz +7\n\n"
            "*Common aliases:*\n"
            "WIB = Asia/Jakarta (UTC+7)\n"
            "WITA = Asia/Makassar (UTC+8)\n"
            "WIT = Asia/Jayapura (UTC+9)\n"
            "SG = Asia/Singapore\n"
            "UTC / GMT = UTC+0",
            parse_mode="Markdown"
        )
        return

    tz_input = " ".join(context.args)
    resolved = _resolve_tz_input(tz_input)

    if not resolved:
        await update.message.reply_text(
            f"Unknown timezone: '{tz_input}'\n\n"
            "Use alias (WIB, WITA, WIT), IANA name (Asia/Jakarta), "
            "or offset (UTC+7, +7).\n\n"
            "Use /settz with no args to see options."
        )
        return

    label, offset_h, offset_m = resolved
    _save_tz(label, offset_h, offset_m)
    tz_display = get_tz_display()
    now_local = datetime.now(get_user_tz()).strftime("%Y-%m-%d %H:%M")
    today = today_user().strftime("%Y-%m-%d")

    await update.message.reply_text(
        f"Timezone set to: {tz_display}\n"
        f"Local time now: {now_local}\n"
        f"Local date: {today}\n\n"
        "Day calculations now use your local midnight."
    )


async def cmd_tz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show current timezone and local time."""
    tz = get_user_tz()
    tz_display = get_tz_display()
    now_local = datetime.now(tz)
    today = today_user().strftime("%Y-%m-%d")

    # Also show UTC time for comparison
    now_utc = datetime.now(timezone.utc)

    await update.message.reply_text(
        f"*Timezone Info*\n\n"
        f"Your TZ: {tz_display}\n"
        f"Local time: {now_local.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Local date: {today}\n"
        f"UTC time: {now_utc.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        "Change with /settz <timezone>",
        parse_mode="Markdown"
    )


async def cmd_setanswer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start interactive answer setup."""
    if not context.args:
        await update.message.reply_text("Usage: /setanswer <name>")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found. Use /myforms to list.")
        return

    await _show_field_list(update, context, actual, page=0)


async def _show_field_list(
    update_or_query, context: ContextTypes.DEFAULT_TYPE, name: str, page: int
) -> None:
    """Show a paginated list of fields with [SET] buttons."""
    context.user_data["flow_mode"] = "v2"  # Track v2-style flow for Back button
    # Load merged map (map + config answers)
    m = apply_config_to_map(name)
    if not m:
        text = "Error loading form."
        if hasattr(update_or_query, "edit_message_text"):
            await update_or_query.edit_message_text(text)
        else:
            await update_or_query.message.reply_text(text)
        return

    # Collect fillable items
    fillable = []
    for idx, item in enumerate(m.get("items", [])):
        if item["type"] in (6, 8) or not item.get("entries"):
            continue
        fillable.append(idx)

    total = len(fillable)
    total_pages = max(1, (total + FIELDS_PER_PAGE - 1) // FIELDS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    start = page * FIELDS_PER_PAGE
    end = min(start + FIELDS_PER_PAGE, total)

    lines = [
        f"*Set answers: {name}* ({_count_filled(m['items'])}/{_count_fillable(m['items'])} set)",
        f"Page {page + 1}/{total_pages}\n",
    ]

    keyboard = []
    for i in range(start, end):
        idx = fillable[i]
        item = m["items"][idx]
        val = _value_display(item.get("value"), max_len=30)
        label = item["text"][:40]
        lines.append(f"{i + 1}. {label}")
        lines.append(f"   = {val}")

        cb = f"sf:{name}:{idx}"
        keyboard.append([InlineKeyboardButton(f"{i + 1}. {label} = {val}", callback_data=cb)])

    # Pagination
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("< Prev", callback_data=f"fl:{name}:{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Next >", callback_data=f"fl:{name}:{page + 1}"))
    if nav:
        keyboard.append(nav)

    # Action buttons
    keyboard.append([
        InlineKeyboardButton("Preview", callback_data=f"sp:{name}"),
        InlineKeyboardButton("Submit", callback_data=f"sb:{name}"),
    ])
    keyboard.append([
        InlineKeyboardButton("Unset all grids", callback_data=f"ug:{name}"),
    ])

    reply_markup = InlineKeyboardMarkup(keyboard)
    text = "\n".join(lines)

    if hasattr(update_or_query, "edit_message_text"):
        await update_or_query.edit_message_text(
            text, parse_mode="Markdown", reply_markup=reply_markup
        )
    else:
        await update_or_query.message.reply_text(
            text, parse_mode="Markdown", reply_markup=reply_markup
        )


async def cmd_submit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Preview and submit a form."""
    if not context.args:
        await update.message.reply_text("Usage: /submit <name>")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found.")
        return

    await _show_submit_preview(update, context, actual)


async def _show_submit_preview(
    update, context: ContextTypes.DEFAULT_TYPE, name: str
) -> None:
    """Show a preview of what will be submitted."""
    # Load merged map (map + config answers)
    m = apply_config_to_map(name)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    post_data = build_post_data(m)
    if not post_data:
        await update.message.reply_text(
            "No answers configured yet!\nUse /setanswer first."
        )
        return

    # Build preview
    lines = [f"*Submit preview: {name}*\n"]

    day_info = ""
    if m.get("day1_start"):
        today_day = calc_study_day(m["day1_start"])
        day_info = f"Study Day: {today_day} (tz: {get_tz_display()})\n"
    lines.append(f"{day_info}Entries: {len(post_data)}\n")

    # Show first 20 entries
    for key, val in post_data[:20]:
        lines.append(f"  {key} = {val[:60]}")
    if len(post_data) > 20:
        lines.append(f"  ... and {len(post_data) - 20} more")

    keyboard = [
        [
            InlineKeyboardButton("Dry Run", callback_data=f"dr:{name}"),
            InlineKeyboardButton("Submit!", callback_data=f"sc:{name}"),
        ],
        [InlineKeyboardButton("Cancel", callback_data=f"sx:{name}")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    if hasattr(update, "edit_message_text"):
        await update.edit_message_text(
            "\n".join(lines), parse_mode="Markdown", reply_markup=reply_markup
        )
    else:
        await update.message.reply_text(
            "\n".join(lines), parse_mode="Markdown", reply_markup=reply_markup
        )


async def cmd_deleteform(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delete a saved form."""
    if not context.args:
        await update.message.reply_text("Usage: /deleteform <name>")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found.")
        return

    if delete_map(actual):
        delete_config(actual)  # Also delete config
        await update.message.reply_text(f"Deleted form '{actual}' (map + config).")
    else:
        await update.message.reply_text(f"Could not delete '{actual}'.")


async def cmd_reload(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Re-scrape a form (update structure, keep answers)."""
    if not context.args:
        await update.message.reply_text("Usage: /reload <name>")
        return

    name = context.args[0]
    actual = _find_map_fuzzy(name)
    if not actual:
        await update.message.reply_text(f"Form '{name}' not found.")
        return

    m = load_map(actual)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    msg = await update.message.reply_text("Re-scraping form...")

    new_map = scrape_form(m["form_id"])
    if not new_map:
        await msg.edit_text("Failed to re-scrape. Try again later.")
        return

    # Preserve user answers: match by entry IDs
    old_entries = {}
    for item in m.get("items", []):
        for eid in item.get("entries", []):
            if item.get("value") is not None:
                old_entries[eid] = item["value"]

    for item in new_map.get("items", []):
        for eid in item.get("entries", []):
            if eid in old_entries:
                item["value"] = old_entries[eid]

    # Preserve day1_start
    new_map["day1_start"] = m.get("day1_start")

    save_map(actual, new_map)

    fillable = _count_fillable(new_map["items"])
    filled = _count_filled(new_map["items"])
    await msg.edit_text(
        f"Re-scraped '{actual}'.\n"
        f"Fields: {fillable}, Answers preserved: {filled}"
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cancel current operation."""
    context.user_data.pop("pending_text", None)
    context.user_data.pop("pending_checkbox", None)
    context.user_data.pop("pending_day1", None)
    await update.message.reply_text("Cancelled.")


# ═══════════════════════════════════════════════════════════════════════════
#  TELEGRAM CALLBACK HANDLER
# ═══════════════════════════════════════════════════════════════════════════
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline button callbacks."""
    query = update.callback_query
    await query.answer()

    data = query.data
    parts = data.split(":")

    if len(parts) < 2:
        await query.edit_message_text("Invalid callback.")
        return

    action = parts[0]

    # ── V1-style flow actions ──────────────────────────────────────────────
    if action == "fill":
        # /fill button: user picked a form → start v1-style fill flow
        name = parts[1]
        await _handle_fill_flow(query, context, name)

    elif action == "pv":
        # Preview button in v1-style edit flow
        name = parts[1]
        merged = apply_config_to_map(name)
        if not merged:
            await query.edit_message_text("Error loading form.")
            return
        preview = _build_preview_text(name, merged)
        preview += "\n\n_You can edit fields or submit directly._"
        keyboard = [
            [InlineKeyboardButton("\u270f Edit Answers", callback_data=f"ed:{name}:0")],
            [InlineKeyboardButton("\U0001f50d Dry Run", callback_data=f"dr:{name}"),
             InlineKeyboardButton("\u2705 Submit", callback_data=f"cf:{name}")],
        ]
        await query.edit_message_text(
            preview, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif action == "ed":
        # V1-style edit: show fields paginated with values
        name = parts[1]
        page = int(parts[2]) if len(parts) > 2 else 0
        await _handle_edit_flow(query, context, name, page)

    elif action == "cf":
        # V1-style confirm submit (two-click safety)
        name = parts[1]
        confirm_key = f"pending_confirm_{name}"
        if context.user_data.get(confirm_key):
            context.user_data[confirm_key] = False
            await _do_submit(query, context, name, dry_run=False)
        else:
            context.user_data[confirm_key] = True
            keyboard = [
                [InlineKeyboardButton("\u2705 Yes, Submit!", callback_data=f"cf:{name}")],
                [InlineKeyboardButton("\u274c Cancel", callback_data=f"pv:{name}")],
            ]
            await query.edit_message_text(
                "*Are you sure?* This will actually submit to Google Forms!",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(keyboard),
            )

    # ── Original v2 flow actions ───────────────────────────────────────────
    elif action == "fl":
        # Field list page navigation
        name = parts[1]
        page = int(parts[2]) if len(parts) > 2 else 0
        await _show_field_list(query, context, name, page)

    elif action == "sf":
        # Select field — show field details + input options
        name = parts[1]
        idx = int(parts[2])
        await _show_field_detail(query, context, name, idx)

    elif action == "rv":
        # Radio value selected
        name = parts[1]
        idx = int(parts[2])
        opt_idx = int(parts[3])
        await _set_radio_value(query, context, name, idx, opt_idx)

    elif action == "cv":
        # Checkbox toggle
        name = parts[1]
        idx = int(parts[2])
        opt_idx = int(parts[3])
        await _toggle_checkbox(query, context, name, idx, opt_idx)

    elif action == "cd":
        # Checkbox done
        name = parts[1]
        idx = int(parts[2])
        await _save_checkbox_done(query, context, name, idx)

    elif action == "gf":
        # Grid fill pattern
        name = parts[1]
        idx = int(parts[2])
        pattern = parts[3] if len(parts) > 3 else "auto_67"
        await _set_grid_pattern(query, context, name, idx, pattern)

    elif action == "av":
        # Auto value type
        name = parts[1]
        idx = int(parts[2])
        auto_type = parts[3] if len(parts) > 3 else "study_day"
        await _set_auto_value(query, context, name, idx, auto_type)

    elif action == "tx":
        # Text input requested
        name = parts[1]
        idx = int(parts[2])
        context.user_data["pending_text"] = {"name": name, "idx": idx}
        await query.edit_message_text(
            f"Type your answer for this field and send it as a message.\n"
            f"Use /cancel to cancel."
        )

    elif action == "clr":
        # Clear field value
        name = parts[1]
        idx = int(parts[2])
        await _clear_field(query, context, name, idx)

    elif action == "sp":
        # Submit preview
        name = parts[1]
        await _show_submit_preview(query, context, name)

    elif action == "sb":
        # Submit button (show preview)
        name = parts[1]
        await _show_submit_preview(query, context, name)

    elif action == "dr":
        # Dry run
        name = parts[1]
        await _do_submit(query, context, name, dry_run=True)

    elif action == "sc":
        # Submit confirm
        name = parts[1]
        confirm_key = f"pending_confirm_{name}"
        if context.user_data.get(confirm_key):
            context.user_data[confirm_key] = False
            await _do_submit(query, context, name, dry_run=False)
        else:
            context.user_data[confirm_key] = True
            keyboard = [
                [InlineKeyboardButton("YES, Submit!", callback_data=f"sc:{name}")],
                [InlineKeyboardButton("Cancel", callback_data=f"sf:{name}:0")],
            ]
            await query.edit_message_text(
                "*Are you sure?* This will actually submit to Google Forms!",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(keyboard),
            )

    elif action == "sx":
        # Submit cancel
        await query.edit_message_text("Submission cancelled.")

    elif action == "ug":
        # Unset all grids
        name = parts[1]
        m = load_map(name)
        if m:
            for item in m["items"]:
                if item["type"] == 7:
                    item["value"] = None
            save_map(name, m)
            # Also clear grids from config
            cfg = load_config(name)
            if cfg:
                for item in m["items"]:
                    if item["type"] == 7:
                        for eid in item.get("entries", []):
                            cfg.get("answers", {}).pop(str(eid), None)
                save_config(name, cfg)
        await _show_field_list(query, context, name, 0)

    else:
        await query.edit_message_text(f"Unknown action: {action}")


# ─── Field detail view ──────────────────────────────────────────────────
async def _show_field_detail(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int
) -> None:
    """Show details for a specific field with input options."""
    # Load merged map (map + config answers)
    m = apply_config_to_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    if idx >= len(m["items"]):
        await query.edit_message_text("Invalid field index.")
        return

    item = m["items"][idx]
    qtype = item["type"]
    current = _value_display(item.get("value"), max_len=50)

    lines = [
        f"*{item['text'][:80]}*",
        f"Type: {item['type_name']}",
        f"Entry IDs: {', '.join(str(e) for e in item.get('entries', []))}",
        f"Current: {current}",
        "",
    ]

    keyboard = []

    if qtype == 7:
        # Grid
        rows = len(item.get("entries", []))
        cols = item.get("grid_cols", [])
        lines.append(f"Grid: {rows} rows x {len(cols)} columns")
        if cols:
            lines.append(f"Columns: {', '.join(cols[:7])}")

        keyboard.append(
            [InlineKeyboardButton("Auto 6-7", callback_data=f"gf:{name}:{idx}:auto_67")]
        )
        # Fixed value options
        for v in [1, 2, 3, 4, 5, 6, 7]:
            keyboard.append(
                [InlineKeyboardButton(f"All = {v}", callback_data=f"gf:{name}:{idx}:all_{v}")]
            )

    elif qtype in (2, 3, 5):
        # Radio / dropdown / scale
        options = item.get("options", [])
        if options:
            lines.append("Options:")
            for i, opt in enumerate(options[:20]):
                lines.append(f"  {i + 1}. {opt}")
            # Show as buttons (up to 8 per row)
            row = []
            for i, opt in enumerate(options[:20]):
                label = opt[:20]
                row.append(InlineKeyboardButton(label, callback_data=f"rv:{name}:{idx}:{i}"))
                if len(row) == 3:
                    keyboard.append(row)
                    row = []
            if row:
                keyboard.append(row)

        # Auto option for radio/dropdown
        keyboard.append(
            [InlineKeyboardButton("Auto: Study Day", callback_data=f"av:{name}:{idx}:study_day")]
        )

    elif qtype == 4:
        # Checkbox
        options = item.get("options", [])
        if options:
            current_vals = item.get("value", [])
            if not isinstance(current_vals, list):
                current_vals = [current_vals] if current_vals else []
            context.user_data["pending_checkbox"] = {
                "name": name,
                "idx": idx,
                "selected": list(current_vals),
            }

            lines.append("Toggle options:")
            for i, opt in enumerate(options[:15]):
                is_sel = opt in current_vals
                marker = "X" if is_sel else " "
                lines.append(f"  [{marker}] {opt}")
                label = f"[{marker}] {opt[:25]}"
                keyboard.append(
                    [InlineKeyboardButton(label, callback_data=f"cv:{name}:{idx}:{i}")]
                )

            keyboard.append(
                [InlineKeyboardButton("Done", callback_data=f"cd:{name}:{idx}")]
            )

    elif qtype in (0, 1, 9):
        # Text / paragraph / date
        keyboard.append(
            [InlineKeyboardButton("Type answer", callback_data=f"tx:{name}:{idx}")]
        )
        if qtype != 9:
            keyboard.append(
                [InlineKeyboardButton("Auto: Study Day", callback_data=f"av:{name}:{idx}:study_day")]
            )

    # Common buttons
    keyboard.append(
        [InlineKeyboardButton("Clear", callback_data=f"clr:{name}:{idx}")]
    )
    # Smart Back button: return to v1-style edit or v2-style field list
    flow_mode = context.user_data.get("flow_mode", "v2")
    if flow_mode == "v1":
        keyboard.append(
            [InlineKeyboardButton("Back", callback_data=f"ed:{name}:0"),
             InlineKeyboardButton("Preview", callback_data=f"pv:{name}")]
        )
    else:
        keyboard.append(
            [InlineKeyboardButton("Back", callback_data=f"fl:{name}:0")]
        )

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=reply_markup
    )


# ─── Radio value ─────────────────────────────────────────────────────────
async def _set_radio_value(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int, opt_idx: int
) -> None:
    """Set a radio/dropdown/scale field value."""
    m = load_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    item = m["items"][idx]
    options = item.get("options", [])
    if opt_idx >= len(options):
        await query.edit_message_text("Invalid option index.")
        return

    item["value"] = options[opt_idx]
    save_map(name, m)

    # Save to config file too
    for eid in item.get("entries", []):
        save_answer_to_config(name, eid, options[opt_idx])

    # In v1 flow mode, auto-prompt next unset field instead of showing field detail
    if context.user_data.get("flow_mode") == "v1":
        await _prompt_next_unset_or_preview(query, context, name)
    else:
        await _show_field_detail(query, context, name, idx)


# ─── Checkbox toggle ────────────────────────────────────────────────────
async def _toggle_checkbox(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int, opt_idx: int
) -> None:
    """Toggle a checkbox option."""
    m = load_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    item = m["items"][idx]
    options = item.get("options", [])
    if opt_idx >= len(options):
        await query.edit_message_text("Invalid option index.")
        return

    # Get current selected list
    current_vals = item.get("value", [])
    if not isinstance(current_vals, list):
        current_vals = [current_vals] if current_vals else []

    opt = options[opt_idx]
    if opt in current_vals:
        current_vals.remove(opt)
    else:
        current_vals.append(opt)

    # Save intermediate state
    item["value"] = current_vals
    save_map(name, m)

    # Save to config file too
    for eid in item.get("entries", []):
        save_answer_to_config(name, eid, current_vals)

    context.user_data["pending_checkbox"] = {
        "name": name,
        "idx": idx,
        "selected": current_vals,
    }

    # Re-show field detail with updated state
    await _show_field_detail(query, context, name, idx)


# ─── Checkbox done ───────────────────────────────────────────────────────
async def _save_checkbox_done(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int
) -> None:
    """Finish checkbox selection and go to next step."""
    context.user_data.pop("pending_checkbox", None)
    # In v1 flow mode, auto-prompt next unset field
    if context.user_data.get("flow_mode") == "v1":
        await _prompt_next_unset_or_preview(query, context, name)
    else:
        await _show_field_list(query, context, name, page=0)


# ─── Grid pattern ────────────────────────────────────────────────────────
async def _set_grid_pattern(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int, pattern: str
) -> None:
    """Set grid fill pattern."""
    m = load_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    item = m["items"][idx]

    if pattern == "auto_67":
        item["value"] = AUTO_GRID
    elif pattern.startswith("all_"):
        fixed_val = pattern.replace("all_", "")
        item["value"] = {"pattern": "all", "value": int(fixed_val)}
    else:
        item["value"] = AUTO_GRID

    save_map(name, m)

    # Save to config file too (for grids, save the value for each entry/row)
    grid_value = item["value"]
    for eid in item.get("entries", []):
        save_answer_to_config(name, eid, grid_value)

    # In v1 flow mode, auto-prompt next unset field
    if context.user_data.get("flow_mode") == "v1":
        await _prompt_next_unset_or_preview(query, context, name)
    else:
        await _show_field_detail(query, context, name, idx)


# ─── Auto value ──────────────────────────────────────────────────────────
async def _set_auto_value(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int, auto_type: str
) -> None:
    """Set an auto-value marker."""
    m = load_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    item = m["items"][idx]

    if auto_type == "study_day":
        item["value"] = AUTO_STUDY_DAY
    else:
        item["value"] = f"__auto_{auto_type}__"

    save_map(name, m)

    # Save to config file too
    for eid in item.get("entries", []):
        save_answer_to_config(name, eid, item["value"])

    # In v1 flow mode, auto-prompt next unset field
    if context.user_data.get("flow_mode") == "v1":
        await _prompt_next_unset_or_preview(query, context, name)
    else:
        await _show_field_detail(query, context, name, idx)


# ─── Clear field ─────────────────────────────────────────────────────────
async def _clear_field(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, idx: int
) -> None:
    """Clear a field's value."""
    m = load_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    m["items"][idx]["value"] = None
    save_map(name, m)

    # Also clear from config
    item = m["items"][idx]
    for eid in item.get("entries", []):
        cfg = load_config(name)
        if cfg and str(eid) in cfg.get("answers", {}):
            del cfg["answers"][str(eid)]
            save_config(name, cfg)

    await _show_field_detail(query, context, name, idx)


async def _prompt_next_unset_or_preview(
    query, context: ContextTypes.DEFAULT_TYPE, name: str
) -> None:
    """After setting a field, auto-prompt the next unset field or show preview.

    This is the core auto-walkthrough logic:
    - If there are more unset fields → show the next one
    - If all set → show preview with submit option
    """
    merged = apply_config_to_map(name)
    if not merged:
        await query.edit_message_text("Error loading form.")
        return

    # Find next unset field
    unset_fields = []
    for idx, item in enumerate(merged.get("items", [])):
        if item["type"] in (6, 8) or not item.get("entries"):
            continue
        if item.get("value") is None:
            unset_fields.append((idx, item))

    if not unset_fields:
        # All set! Show preview
        preview = _build_preview_text(name, merged)
        preview += "\n\n✅ _All fields configured! Ready to submit._"

        keyboard = [
            [InlineKeyboardButton("\u270f Edit Answers", callback_data=f"ed:{name}:0")],
            [InlineKeyboardButton("\U0001f50d Dry Run", callback_data=f"dr:{name}"),
             InlineKeyboardButton("\u2705 Submit", callback_data=f"cf:{name}")],
        ]
        await query.edit_message_text(
            preview, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # Show next unset fields
    total_fillable = _count_fillable(merged.get("items", []))
    total_filled = total_fillable - len(unset_fields)
    lines = [
        f"\u26a0 *{len(unset_fields)} field(s) still not set*\n",
        f"Progress: {total_filled}/{total_fillable} configured\n",
        "Set the next field:\n",
    ]

    keyboard = []
    for i, (idx, item) in enumerate(unset_fields):
        label = f"\u26a0 {item['text'][:35]} ({item.get('type_name', '?')})"
        cb = f"sf:{name}:{idx}"
        keyboard.append([InlineKeyboardButton(label, callback_data=cb)])

    keyboard.append([
        InlineKeyboardButton("Skip — Preview anyway", callback_data=f"pv:{name}"),
    ])

    context.user_data["flow_mode"] = "v1"
    await query.edit_message_text(
        "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


# ─── Submit execution ────────────────────────────────────────────────────
async def _do_submit(
    query, context: ContextTypes.DEFAULT_TYPE, name: str, dry_run: bool = False
) -> None:
    """Execute form submission."""
    # Load merged map (map + config answers)
    m = apply_config_to_map(name)
    if not m:
        await query.edit_message_text("Error loading form.")
        return

    await query.edit_message_text(
        "Submitting..." if not dry_run else "Running dry run..."
    )

    try:
        success, msg = submit_form(m, dry_run=dry_run)
    except Exception as e:
        success = False
        msg = f"Error: {e}"

    status = "Success" if success else "Failed"
    text = f"*{status}*\n\n```\n{msg[:3500]}\n```"

    keyboard = []
    if dry_run and success:
        keyboard.append(
            [InlineKeyboardButton("Actually Submit", callback_data=f"sc:{name}")]
        )
    flow_mode = context.user_data.get("flow_mode", "v2")
    back_action = f"ed:{name}:0" if flow_mode == "v1" else f"fl:{name}:0"
    keyboard.append(
        [InlineKeyboardButton("Back to fields", callback_data=back_action)]
    )

    await query.edit_message_text(
        text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
    )


# ═══════════════════════════════════════════════════════════════════════════
#  TEXT INPUT HANDLER
# ═══════════════════════════════════════════════════════════════════════════
async def handle_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle text input when user is setting a text/paragraph field or day1 date."""
    # Check for pending day1 date input first (v1-style auto-prompt)
    pending_day1 = context.user_data.get("pending_day1")
    if pending_day1:
        context.user_data.pop("pending_day1", None)
        date_str = update.message.text.strip()

        # Validate date
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            await update.message.reply_text(
                "Invalid date format. Use YYYY-MM-DD (e.g., 2026-06-11)\n"
                "Try again or use /setday1"
            )
            context.user_data["pending_day1"] = pending_day1
            return

        name = pending_day1
        actual = _find_map_fuzzy(name)
        if actual:
            m = load_map(actual)
            if m:
                m["day1_start"] = date_str
                save_map(actual, m)
                cfg = load_config(actual)
                if cfg:
                    cfg["day1_start"] = date_str
                    save_config(actual, cfg)

                today_day = calc_study_day(date_str)
                await update.message.reply_text(
                    f"Day 1 set to {date_str} for '{actual}'.\n"
                    f"Today = Day {today_day} (using {get_tz_display()})"
                )
                # Continue to fill flow
                forms = _determine_available_forms()
                keyboard = []
                for f in forms:
                    cb = f"fill:{f['name']}"
                    keyboard.append([InlineKeyboardButton(f["label"], callback_data=cb)])
                await update.message.reply_text(
                    "Now pick a form to fill:",
                    reply_markup=InlineKeyboardMarkup(keyboard),
                )
                return

        await update.message.reply_text(f"Form '{name}' not found.")
        return

    # Regular text field input
    pending = context.user_data.get("pending_text")
    if not pending:
        return  # Not in text input mode

    name = pending["name"]
    idx = pending["idx"]
    new_value = update.message.text

    # Clear pending state
    context.user_data.pop("pending_text", None)

    m = load_map(name)
    if not m:
        await update.message.reply_text("Error loading form.")
        return

    if idx >= len(m["items"]):
        await update.message.reply_text("Invalid field index.")
        return

    m["items"][idx]["value"] = new_value
    save_map(name, m)

    # Save to config file too
    item = m["items"][idx]
    for eid in item.get("entries", []):
        save_answer_to_config(name, eid, new_value)

    await update.message.reply_text(
        f"Set: {item['text'][:50]}\n= {new_value[:80]}"
    )

    # In v1 flow mode, auto-prompt next unset field
    if context.user_data.get("flow_mode") == "v1":
        # Build a fake query-like object for the prompt function
        # Since this is a message handler, we send the prompt as a new message
        merged = apply_config_to_map(name)
        if merged:
            unset_fields = []
            for i, it in enumerate(merged.get("items", [])):
                if it["type"] in (6, 8) or not it.get("entries"):
                    continue
                if it.get("value") is None:
                    unset_fields.append((i, it))

            if not unset_fields:
                # All set! Show preview
                preview = _build_preview_text(name, merged)
                preview += "\n\n✅ _All fields configured! Ready to submit._"
                keyboard = [
                    [InlineKeyboardButton("\u270f Edit Answers", callback_data=f"ed:{name}:0")],
                    [InlineKeyboardButton("\U0001f50d Dry Run", callback_data=f"dr:{name}"),
                     InlineKeyboardButton("\u2705 Submit", callback_data=f"cf:{name}")],
                ]
                await update.message.reply_text(
                    preview, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
                )
            else:
                total_fillable = _count_fillable(merged.get("items", []))
                total_filled = total_fillable - len(unset_fields)
                lines = [
                    f"\u26a0 *{len(unset_fields)} field(s) still not set*\n",
                    f"Progress: {total_filled}/{total_fillable} configured\n",
                    "Set the next field:\n",
                ]
                keyboard = []
                for i, (fidx, it) in enumerate(unset_fields):
                    label = f"\u26a0 {it['text'][:35]} ({it.get('type_name', '?')})"
                    cb = f"sf:{name}:{fidx}"
                    keyboard.append([InlineKeyboardButton(label, callback_data=cb)])
                keyboard.append([
                    InlineKeyboardButton("Skip — Preview anyway", callback_data=f"pv:{name}"),
                ])
                await update.message.reply_text(
                    "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard)
                )
    else:
        # Show field list again (v2-style)
        await _show_field_list(update, context, name, page=0)


# ═══════════════════════════════════════════════════════════════════════════
#  KEEP-ALIVE HTTP SERVER (for cloud hosting — prevents Render from sleeping)
# ═══════════════════════════════════════════════════════════════════════════
# Render free tier spins down after 15 min of inactivity.
# This HTTP server responds to health checks AND self-pings every 14 minutes
# to keep the service alive 24/7.

KEEP_ALIVE_PORT = int(os.environ.get("PORT", 10000))
SELF_PING_INTERVAL = 14 * 60  # 14 minutes in seconds
BOT_START_TIME = datetime.now(timezone.utc)


class HealthCheckHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler for Render health checks and self-ping."""

    def do_GET(self):
        if self.path in ("/", "/health", "/healthz"):
            uptime = datetime.now(timezone.utc) - BOT_START_TIME
            uptime_str = f"{uptime.days}d {uptime.seconds // 3600}h {(uptime.seconds % 3600) // 60}m"
            tz_label = get_tz_display()
            local_date = today_user().strftime("%Y-%m-%d")
            num_forms = len(list_maps())

            body = (
                f"OK — Moisturizer Bot v2 (cloud)\n"
                f"Uptime: {uptime_str}\n"
                f"Timezone: {tz_label}\n"
                f"Local date: {local_date}\n"
                f"Forms loaded: {num_forms}\n"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body.encode())
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        # Suppress noisy HTTP request logs (only log every 100th request)
        if not hasattr(HealthCheckHandler, "_req_count"):
            HealthCheckHandler._req_count = 0
        HealthCheckHandler._req_count += 1
        if HealthCheckHandler._req_count % 100 == 1:
            logger.info("Health check: %s", format % args)


def _start_keep_alive_server():
    """Start the HTTP keep-alive server in a background thread."""
    server = HTTPServer(("0.0.0.0", KEEP_ALIVE_PORT), HealthCheckHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logger.info("Keep-alive HTTP server started on port %d", KEEP_ALIVE_PORT)


def _self_ping_loop():
    """Self-ping the service every 14 minutes to prevent Render from sleeping."""
    render_url = os.environ.get("RENDER_EXTERNAL_URL")
    if not render_url:
        logger.info("No RENDER_EXTERNAL_URL set — self-ping disabled (running locally?)")
        return

    ping_url = f"{render_url}/health"

    def _ping():
        while True:
            time.sleep(SELF_PING_INTERVAL)
            try:
                resp = requests.get(ping_url, timeout=30)
                logger.info("Self-ping: %s (status %d)", ping_url, resp.status_code)
            except Exception as e:
                logger.warning("Self-ping failed: %s", e)

    thread = threading.Thread(target=_ping, daemon=True)
    thread.start()
    logger.info("Self-ping started — pinging %s every %d min", ping_url, SELF_PING_INTERVAL // 60)


# ═══════════════════════════════════════════════════════════════════════════
#  VERCEL SERVERLESS ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════
# On Vercel there is no long-running process. Each Telegram update arrives as
# an HTTP POST to /api/webhook, which calls `get_application()` and then
# `app.process_update(update)`. The application is built ONCE per cold start
# (cached at module level) and re-used across warm invocations.

_application = None


def _build_application():
    """Build the Application with all handlers registered."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN not set. Add it in Vercel → Project → Settings → Environment Variables."
        )

    app = ApplicationBuilder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("fill", cmd_fill))
    app.add_handler(CommandHandler("addform", cmd_addform))
    app.add_handler(CommandHandler("myforms", cmd_myforms))
    app.add_handler(CommandHandler("forminfo", cmd_forminfo))
    app.add_handler(CommandHandler("config", cmd_config))
    app.add_handler(CommandHandler("setday1", cmd_setday1))
    app.add_handler(CommandHandler("setanswer", cmd_setanswer))
    app.add_handler(CommandHandler("submit", cmd_submit))
    app.add_handler(CommandHandler("deleteform", cmd_deleteform))
    app.add_handler(CommandHandler("reload", cmd_reload))
    app.add_handler(CommandHandler("settz", cmd_settz))
    app.add_handler(CommandHandler("tz", cmd_tz))
    app.add_handler(CommandHandler("cancel", cmd_cancel))

    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_input))

    return app


def get_application():
    """Return the singleton Application instance (built lazily on first call).

    NOTE: This only BUILDS the application. It does NOT initialize it.
    Callers that need to process updates must call `await app.initialize()`
    first (idempotent in python-telegram-bot v20+). The webhook handler
    takes care of this.
    """
    global _application
    if _application is None:
        # Try to load .env in case we're running locally with python-dotenv
        try:
            load_dotenv()
        except Exception:
            pass

        logger.info("Building Telegram Application (cold start)…")
        _application = _build_application()
        logger.info("Timezone: %s (local date: %s)", get_tz_display(), today_user().strftime("%Y-%m-%d"))
    return _application


# Track initialization state across warm invocations
_initialized = False


async def get_initialized_application():
    """Return the Application, ensuring it's been initialize()'d.

    python-telegram-bot v20+ requires `await app.initialize()` before
    `app.process_update()` can be called. We do this lazily on the first
    POST and cache the initialized state.
    """
    global _initialized
    app = get_application()
    if not _initialized:
        logger.info("Initializing Application (first request)…")
        await app.initialize()
        _initialized = True
        logger.info("Application initialized — ready to process updates")
    return app

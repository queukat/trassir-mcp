"""Formatting, timestamp conversion, bitmask decoding, and tree helpers for TRASSIR SDK data."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any


_CHANNEL_RIGHTS_BITS: tuple[tuple[int, str], ...] = (
    (1 << 0, "view_live"),
    (1 << 1, "view_archive"),
    (1 << 2, "minor_params_and_record"),
    (1 << 3, "major_params"),
    (1 << 8, "export_and_screenshot"),
    (1 << 9, "ptz"),
)

_LPR_FLAG_BITS: tuple[tuple[int, str], ...] = (
    (1 << 0, "LPR_UP"),
    (1 << 1, "LPR_DOWN"),
    (1 << 2, "LPR_BLACKLIST"),
    (1 << 3, "LPR_WHITELIST"),
    (1 << 4, "LPR_INFO"),
    (1 << 5, "LPR_EXT_DB_ERROR"),
    (1 << 6, "LPR_CORRECTED"),
)

_ARCHIVE_STATE_MAP: dict[str, str] = {
    "1": "stopped",
    "2": "playing",
    "4": "seeking",
    "8": "error",
    "10": "disks_busy",
}


def decode_channel_rights(rights: int | str | None) -> list[str]:
    """Decode TRASSIR 16-bit channel rights mask into human-readable labels."""
    if rights is None or rights == "":
        return []
    try:
        mask = int(rights)
    except (TypeError, ValueError):
        return []
    return [label for bit, label in _CHANNEL_RIGHTS_BITS if mask & bit]


def decode_lpr_flags(flags: int | str | None) -> dict[str, Any]:
    """Decode AutoTRASSIR LPR event flags bitmask."""
    if flags is None or flags == "":
        return {"raw": flags, "labels": [], "lane": None}
    try:
        mask = int(flags)
    except (TypeError, ValueError):
        return {"raw": flags, "labels": [], "lane": None}
    labels = [label for bit, label in _LPR_FLAG_BITS if mask & bit]
    lane_bits = (mask >> 29) & 0x3
    if lane_bits == 1:
        labels.append("LPR_FIRST_LANE")
    elif lane_bits == 2:
        labels.append("LPR_SECOND_LANE")
    elif lane_bits == 3:
        labels.append("LPR_THIRD_LANE")
    return {"raw": mask, "labels": labels, "lane": lane_bits or None}


def decode_archive_state(state: int | str | None) -> str:
    if state is None:
        return "unknown"
    return _ARCHIVE_STATE_MAP.get(str(state), f"unknown({state})")


def format_seconds_of_day(seconds: int | str) -> str:
    """Convert seconds from start of day (0..86400) to HH:MM:SS."""
    sec = max(0, int(seconds))
    hours, rem = divmod(sec, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_us_timestamp(ts: int | str | None) -> str | None:
    """Format a 16-digit TRASSIR microsecond timestamp (or 10-digit unix sec) as ISO string."""
    if ts is None or ts == "" or str(ts) == "0":
        return None
    try:
        val = int(ts)
    except (TypeError, ValueError):
        return str(ts)
    if val > 10_000_000_000_000:  # microseconds
        sec, us = divmod(val, 1_000_000)
        dt = datetime.fromtimestamp(sec, tz=timezone.utc).replace(tzinfo=None)
        return f"{dt.strftime('%Y-%m-%d %H:%M:%S')}.{us:06d}"
    if val > 10_000_000_000:  # milliseconds
        sec, ms = divmod(val, 1_000)
        dt = datetime.fromtimestamp(sec, tz=timezone.utc).replace(tzinfo=None)
        return f"{dt.strftime('%Y-%m-%d %H:%M:%S')}.{ms:03d}"
    dt = datetime.fromtimestamp(val, tz=timezone.utc).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse_timestamp_to_trassir(value: str | int | float | None) -> str:
    """Normalize flexible timestamp inputs to a TRASSIR-compatible string.

    Supports:
    - None / "" / "0" / "now" -> "0" (live/last saved frame)
    - "YYYY-MM-DD HH:MM:SS", "YYYY-MM-DDTHH:MM:SS"
    - "YYYYMMDD-HHMMSS", "YYYYMMDDTHHMMSS"
    - 10-digit Unix seconds or 16-digit TRASSIR microseconds
    """
    if value is None:
        return "0"
    if isinstance(value, (int, float)):
        num = int(value)
        return "0" if num <= 0 else str(num)

    text = str(value).strip()
    if not text or text.lower() in {"0", "now", "live", "latest"}:
        return "0"

    if re.fullmatch(r"\d{10}", text) or re.fullmatch(r"\d{16}", text):
        return text
    if re.fullmatch(r"\d{13}", text):
        return str(int(text) * 1000)
    if re.fullmatch(r"\d{8}[T-]\d{6}", text):
        return text
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}", text):
        return text

    # Fallback ISO parser (strips timezone offset without shifting server-local wall time
    # unless explicitly UTC 'Z' was passed; TRASSIR expects server-local wall time).
    cleaned = text.rstrip("Z")
    if "+" in cleaned and "T" in cleaned:
        cleaned = cleaned.split("+", 1)[0]
    dt = datetime.fromisoformat(cleaned)
    return dt.strftime("%Y%m%dT%H%M%S")


def parse_timestamp_to_us(value: str | int | float) -> int:
    """Convert ISO datetime, TRASSIR datetime, unix seconds, or microseconds into 16-digit us."""
    if isinstance(value, (int, float)):
        num = int(value)
        if num >= 10_000_000_000_000:
            return num
        if num >= 10_000_000_000:
            return num * 1000
        return num * 1_000_000

    text = str(value).strip()
    if re.fullmatch(r"\d{16}", text):
        return int(text)
    if re.fullmatch(r"\d{13}", text):
        return int(text) * 1000
    if re.fullmatch(r"\d{10}", text):
        return int(text) * 1_000_000

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y%m%dT%H%M%S",
        "%Y%m%d-%H%M%S",
    ):
        try:
            dt = datetime.strptime(text, fmt)
            return int(dt.timestamp() * 1_000_000)
        except ValueError:
            pass

    dt = datetime.fromisoformat(text)
    return int(dt.timestamp() * 1_000_000)


def parse_timestamp_to_export_str(value: str | int | float) -> str:
    """Format timestamp as 'YYYY-MM-DD HH:MM:SS' for local archive_export methods."""
    if isinstance(value, (int, float)) or re.fullmatch(r"\d{10,16}", str(value).strip()):
        us = parse_timestamp_to_us(value)
        dt = datetime.fromtimestamp(us / 1_000_000)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    text = str(value).strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y%m%dT%H%M%S",
        "%Y%m%d-%H%M%S",
    ):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M:%S")


def decode_hex_second_bitmap(hex_str: str, max_intervals: int = 200) -> dict[str, Any]:
    """Decode TRASSIR TimelineEvent / ActivityLevelEvent hex bitmap into time intervals.

    Each hex nibble represents 4 seconds (MSB-first within nibble in TRASSIR bitmaps).
    """
    if not hex_str:
        return {"total_active_seconds": 0, "interval_count": 0, "intervals": [], "truncated": False}

    intervals: list[dict[str, Any]] = []
    total_active = 0
    in_run = False
    run_start = 0

    sec = 0
    for ch in hex_str.strip():
        try:
            nibble = int(ch, 16)
        except ValueError:
            continue
        for bit_idx in (3, 2, 1, 0):
            active = bool(nibble & (1 << bit_idx))
            if active:
                total_active += 1
                if not in_run:
                    in_run = True
                    run_start = sec
            else:
                if in_run:
                    in_run = False
                    intervals.append(
                        {
                            "start": format_seconds_of_day(run_start),
                            "end": format_seconds_of_day(sec - 1),
                            "start_sec": run_start,
                            "end_sec": sec - 1,
                            "duration_sec": sec - run_start,
                        }
                    )
            sec += 1

    if in_run:
        intervals.append(
            {
                "start": format_seconds_of_day(run_start),
                "end": format_seconds_of_day(sec - 1),
                "start_sec": run_start,
                "end_sec": sec - 1,
                "duration_sec": sec - run_start,
            }
        )

    truncated = len(intervals) > max_intervals
    return {
        "total_active_seconds": total_active,
        "interval_count": len(intervals),
        "intervals": intervals[:max_intervals],
        "truncated": truncated,
    }


def decode_hex_activity_levels(hex_str: str, max_intervals: int = 200) -> dict[str, Any]:
    """Decode TRASSIR ActivityLevelEvent / SoundActivityLevelEvent nibble-per-second array.

    Each hex character represents 1 second (intensity 0..15) for recorded archive seconds.
    """
    if not hex_str:
        return {
            "total_seconds_recorded": 0,
            "total_active_seconds": 0,
            "interval_count": 0,
            "intervals": [],
            "truncated": False,
        }

    intervals: list[dict[str, Any]] = []
    total_active = 0
    in_run = False
    run_start = 0
    run_peak = 0
    sec = 0

    for ch in hex_str.strip():
        try:
            level = int(ch, 16)
        except ValueError:
            continue
        if level > 0:
            total_active += 1
            if not in_run:
                in_run = True
                run_start = sec
                run_peak = level
            elif level > run_peak:
                run_peak = level
        else:
            if in_run:
                in_run = False
                intervals.append(
                    {
                        "start": format_seconds_of_day(run_start),
                        "end": format_seconds_of_day(sec - 1),
                        "start_sec": run_start,
                        "end_sec": sec - 1,
                        "duration_sec": sec - run_start,
                        "peak_level": run_peak,
                    }
                )
        sec += 1

    if in_run:
        intervals.append(
            {
                "start": format_seconds_of_day(run_start),
                "end": format_seconds_of_day(sec - 1),
                "start_sec": run_start,
                "end_sec": sec - 1,
                "duration_sec": sec - run_start,
                "peak_level": run_peak,
            }
        )

    truncated = len(intervals) > max_intervals
    return {
        "total_seconds_recorded": sec,
        "total_active_seconds": total_active,
        "interval_count": len(intervals),
        "intervals": intervals[:max_intervals],
        "truncated": truncated,
    }


def filter_objects(
    objects: list[dict[str, Any]],
    *,
    search: str | None = None,
    class_filter: str | None = None,
    parent_guid: str | None = None,
    max_items: int = 200,
) -> dict[str, Any]:
    """Filter flat TRASSIR /objects/ list without blowing up LLM context."""
    q = (search or "").strip().lower()
    cls = (class_filter or "").strip().lower()
    parent = (parent_guid or "").strip()

    matched: list[dict[str, Any]] = []
    class_counts: dict[str, int] = {}

    for obj in objects:
        if not isinstance(obj, dict):
            continue
        obj_class = str(obj.get("class") or "")
        class_counts[obj_class] = class_counts.get(obj_class, 0) + 1

        if cls and obj_class.lower() != cls:
            continue
        if parent and str(obj.get("parent") or "") != parent:
            continue
        if q:
            haystack = " ".join(
                str(obj.get(k) or "") for k in ("name", "guid", "class", "parent")
            ).lower()
            if q not in haystack:
                continue
        matched.append(obj)

    truncated = len(matched) > max_items
    return {
        "total_objects": len(objects),
        "matched_count": len(matched),
        "returned_count": min(len(matched), max_items),
        "truncated": truncated,
        "class_counts": dict(sorted(class_counts.items())),
        "objects": matched[:max_items],
    }

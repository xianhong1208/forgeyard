"""Server-wide run windows: the hours in which work may start, `{"start": "HH:MM", "end": "HH:MM", "tz": "<time
zone>"}`, or None for any time. Two settings use them: batches' `batch.run_window` (1.6.6, forgeyard/gateway/batchfiles.py)
and training's `training.run_window` (1.8.1, #580, forgeyard/training/window.py). A window runs from its start
(included) to its end (left out) on its own clock, over midnight when the end is before the start.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_HHMM = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")


def check_run_window(value) -> Optional[str]:
    """Why `value` is not a run window ({"start": "HH:MM", "end": "HH:MM", "tz": a time zone name}, start and end
    different), or None. None itself (always) is fine."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"start", "end", "tz"}:
        return "run_window: {\"start\": \"HH:MM\", \"end\": \"HH:MM\", \"tz\": \"UTC\"}, or null for always"
    start, end, tz = value["start"], value["end"], value["tz"]
    if not all(isinstance(x, str) and _HHMM.fullmatch(x) for x in (start, end)):
        return "run_window: start and end as HH:MM, e.g. 20:00 and 08:00"
    if start == end:
        return "run_window: the start and the end must differ"
    try:
        if not isinstance(tz, str) or not tz or len(tz) > 64:
            raise ValueError
        ZoneInfo(tz)
    except (ValueError, ZoneInfoNotFoundError):
        return "run_window: tz must be a time zone name, e.g. Asia/Taipei or UTC"
    return None


def window_open(window: Optional[dict], now: datetime) -> bool:
    """Whether work may start at `now` (aware): always without a window; else from its start (included) to its end
    (left out), on the window's own clock, over midnight when the end is before the start."""
    if window is None:
        return True
    local = now.astimezone(ZoneInfo(window["tz"]))
    cur = local.hour * 60 + local.minute
    start, end = (int(window[k][:2]) * 60 + int(window[k][3:]) for k in ("start", "end"))
    return start <= cur < end if start < end else (cur >= start or cur < end)


def window_opened(window: Optional[dict], now: datetime) -> Optional[datetime]:
    """When the run window's current opening began (aware, on the window's clock), or None without a window and
    outside it. A batch wakes its asleep deployment at most once per opening (batches.Dispatcher._wake_once)."""
    if window is None or not window_open(window, now):
        return None
    local = now.astimezone(ZoneInfo(window["tz"]))
    start = local.replace(hour=int(window["start"][:2]), minute=int(window["start"][3:]), second=0, microsecond=0)
    return start if start <= local else start - timedelta(days=1)


def window_opens_at(window: Optional[dict], now: datetime) -> Optional[datetime]:
    """When the run window next opens (aware, on the window's clock) while it is closed at `now`; None without a
    window and inside it. The console says a waiting batch or training job waits for it."""
    if window is None or window_open(window, now):
        return None
    local = now.astimezone(ZoneInfo(window["tz"]))
    start = local.replace(hour=int(window["start"][:2]), minute=int(window["start"][3:]), second=0, microsecond=0)
    return start if start > local else start + timedelta(days=1)

"""Vergilius: what the operator is looking at on the dashboard map.

The dashboard pushes a small snapshot (view box, zoom, selected item, counts
in view) to ``POST /api/ai/view-state``; the agent reads it with the
``get_view_state`` channel command. Idea from upstream sb.grounding.v1
(8c3d404, 0402123, bdc760d), rebuilt small: no voice controller, no
freshness/health (Odysseus has them from /api/health). RAM only, never disk.
"""

from __future__ import annotations

import math
import re
import threading
import time
from typing import Any

STALE_AFTER_S = 120.0
MAX_BODY_BYTES = 4096
_MAX_COUNTS = 24
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")

_lock = threading.Lock()
_latest: dict[str, Any] | None = None
_latest_ts = 0.0


def _text(value: Any, limit: int) -> str:
    # Names come from AIS/ADS-B (chosen by strangers): one line, cut short.
    return _CONTROL.sub(" ", str(value or "")).strip()[:limit]


def _finite(value: Any, low: float, high: float) -> float:
    number = float(value)
    if not math.isfinite(number) or not (low <= number <= high):
        raise ValueError(f"value out of range: {value!r}")
    return number


def _mid_lng(west: float, east: float) -> float:
    if west > east:  # view across the antimeridian
        east += 360.0
    return ((west + east) / 2 + 180.0) % 360.0 - 180.0


def clean_snapshot(raw: Any) -> dict[str, Any]:
    """Validate a browser snapshot. Raises ValueError on anything malformed."""
    if not isinstance(raw, dict):
        raise ValueError("snapshot must be an object")
    view = raw.get("view")
    if not isinstance(view, dict):
        raise ValueError("view required")
    bounds = view.get("bounds")
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        raise ValueError("view.bounds must be [west, south, east, north]")
    west, east = (_finite(bounds[i], -540.0, 540.0) for i in (0, 2))
    south, north = (_finite(bounds[i], -90.0, 90.0) for i in (1, 3))
    if south > north:
        raise ValueError("view.bounds south > north")
    out: dict[str, Any] = {
        "view": {
            "bounds": [round(west, 4), round(south, 4), round(east, 4), round(north, 4)],
            "center": {"lat": round((south + north) / 2, 4), "lng": round(_mid_lng(west, east), 4)},
            "zoom": round(_finite(view.get("zoom", 0), 0.0, 24.0), 2),
            "scale_class": _text(view.get("scale_class"), 20),
        },
        "selection": None,
        "counts": {},
    }
    selection = raw.get("selection")
    if isinstance(selection, dict) and selection.get("id") not in (None, ""):
        out["selection"] = {
            "id": _text(selection.get("id"), 80),
            "type": _text(selection.get("type"), 30),
            "name": _text(selection.get("name"), 60),
        }
    counts = raw.get("counts")
    if counts is not None:
        if not isinstance(counts, dict) or len(counts) > _MAX_COUNTS:
            raise ValueError("counts must be an object with at most 24 keys")
        for key, value in counts.items():
            out["counts"][_text(key, 40)] = int(_finite(value, 0, 10_000_000))
    return out


def store_snapshot(snapshot: dict[str, Any]) -> None:
    global _latest, _latest_ts
    with _lock:
        _latest = snapshot
        _latest_ts = time.time()


def read_snapshot() -> dict[str, Any]:
    """Channel result for ``get_view_state``."""
    with _lock:
        snapshot, ts = _latest, _latest_ts
    if snapshot is None:
        return {"ok": False, "detail": "no dashboard open: the operator has not opened the map since the backend started"}
    try:
        from services.fetchers._store import active_layers

        layers_on = sorted(name for name, on in dict(active_layers).items() if on)
    except Exception:
        layers_on = []
    age = max(0.0, time.time() - ts)
    data = dict(snapshot)
    data["layers_on"] = layers_on
    data["age_s"] = round(age, 1)
    data["stale"] = age > STALE_AFTER_S
    return {"ok": True, "data": data}


def _reset_for_tests() -> None:
    global _latest, _latest_ts
    with _lock:
        _latest, _latest_ts = None, 0.0

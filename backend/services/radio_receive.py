"""Radio, tappa 1: solo ricezione. Ricevitori KiwiSDR pubblici vicino a un punto.

Legge l'elenco pubblico dei ricevitori (livello "kiwisdr", oppure la lista in cache di kiwisdr_fetcher quando
il livello e' spento). Qui non ci si collega a nessun ricevitore: si legge solo l'elenco. Le reti radio di una zona
(polizia, soccorso, ferrovie, ripetitori) sono in radio_networks; le frequenze note in radio_band_plan.
"""

from __future__ import annotations

import math
from typing import Any

from services.near_summary import _center, _clean

DEFAULT_RADIUS_KM = 300.0
MAX_RADIUS_KM = 5000.0
MAX_LIMIT = 20
FREE_SLOTS_NOTE = "free_slots is read from the public directory, refreshed once a day: a slot can be taken by now"


def _number(name: str, value: Any, default: float, low: float, high: float) -> float:
    """Un numero finito dentro [low, high]; vuoto vale `default`, testo o NaN sono un errore chiaro."""
    if value is None or value == "":
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return max(low, min(high, number))


def _directory() -> list[Any]:
    from services.telemetry import _unwrap_layer_items, get_latest_data_subset_refs

    nodes = _unwrap_layer_items(get_latest_data_subset_refs("kiwisdr").get("kiwisdr"), "kiwisdr")
    if nodes:
        return nodes
    try:  # livello spento: la lista del fetcher sta in cache (24 h, anche su disco)
        from services.kiwisdr_fetcher import fetch_kiwisdr_nodes

        return fetch_kiwisdr_nodes() or []
    except Exception:
        return []


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _band_khz(node: dict[str, Any]) -> list[float] | None:
    """Il campo bands dell'elenco e' "da-a" in Hz (es. "0-30000000")."""
    low, _, high = str(node.get("bands") or "").partition("-")
    try:
        return [float(low) / 1000.0, float(high) / 1000.0]
    except ValueError:
        return None


def _free_slots(node: dict[str, Any]) -> int | None:
    users_max = _int(node.get("users_max"))
    return max(0, users_max - _int(node.get("users"))) if users_max > 0 else None  # None: l'elenco non lo dice


def receivers_near(
    lat: Any,
    lng: Any,
    radius_km: Any = None,
    limit: Any = None,
    min_free_slots: Any = None,
    freq_khz: Any = None,
) -> dict[str, Any]:
    """I ricevitori KiwiSDR piu' vicini a un punto, con posti liberi e banda; distanze in km (haversine)."""
    from services.telemetry import _extract_coords, _haversine_km

    lat, lng = _center(lat, lng)
    radius = _number("radius_km", radius_km, DEFAULT_RADIUS_KM, 1.0, MAX_RADIUS_KM)
    limit = int(_number("limit", limit, 5, 1, MAX_LIMIT))
    need_free = int(_number("min_free_slots", min_free_slots, 1, 0, 64))
    freq = None if freq_khz in (None, "") else _number("freq_khz", freq_khz, 0.0, 0.0, 1e8)

    ranked: list[tuple[float, dict[str, Any]]] = []
    for node in _directory():
        if not isinstance(node, dict):
            continue
        nlat, nlng = _extract_coords(node)
        if nlat is not None and nlng is not None:
            ranked.append((_haversine_km(lat, lng, nlat, nlng), node))
    ranked.sort(key=lambda row: row[0])

    out: dict[str, Any] = {"center": [round(lat, 4), round(lng, 4)], "radius_km": radius, "receivers": []}
    if not ranked:
        out.update(count=0, in_radius=0, note="the receiver directory is empty or not loaded yet; try again in a minute")
        return out

    inside = [row for row in ranked if row[0] <= radius]
    full = off_band = undeclared = 0
    matched: list[tuple[float, dict[str, Any]]] = []
    for distance, node in inside:
        free = _free_slots(node)
        if free is not None and free < need_free:
            full += 1
            continue
        band = _band_khz(node)
        if freq is not None and band and not band[0] <= freq <= band[1]:
            off_band += 1
            continue
        if freq is not None and not band:
            undeclared += 1  # l'elenco non dichiara la banda: resta in lista, ma lo diciamo
        matched.append((distance, node))

    for distance, node in matched[:limit]:
        url = _clean(node.get("url"), 120)
        out["receivers"].append(
            {
                "name": _clean(node.get("name"), 60),
                "distance_km": round(distance, 1),
                "free_slots": _free_slots(node),
                "users": _int(node.get("users")),
                "users_max": _int(node.get("users_max")),
                "band_khz": _band_khz(node),
                "antenna": _clean(node.get("antenna"), 80),
                "location": _clean(node.get("location"), 60),
                "url": url if url.startswith(("http://", "https://")) else "",
                "lat": round(_extract_coords(node)[0], 4),
                "lng": round(_extract_coords(node)[1], 4),
            }
        )
    out.update(count=len(out["receivers"]), matched=len(matched), in_radius=len(inside), free_slots_note=FREE_SLOTS_NOTE)
    if undeclared:
        out["band_note"] = (
            f"{undeclared} of the {len(matched)} matched receivers do not declare their band (band_khz null): "
            f"kept in the list, but they may not cover {freq:g} kHz"
        )
    if not inside:
        distance, node = ranked[0]
        out["note"] = (
            f"no receiver within {radius:g} km; the nearest is {_clean(node.get('name'), 60)!r} at {distance:.0f} km "
            "(try a larger radius_km)"
        )
    elif not matched:
        out["note"] = (
            f"{len(inside)} receivers in range but none usable: {full} without {need_free} free slot(s), "
            f"{off_band} not covering {freq:g} kHz" if freq is not None else
            f"{len(inside)} receivers in range but all are full (need {need_free} free slot(s)); try min_free_slots 0"
        )
    return out

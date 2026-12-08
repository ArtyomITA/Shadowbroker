"""Cosa c'e' intorno a un punto, calcolato sul server su TUTTI gli elementi.

Due letture per il canale OpenClaw (Vergilius):
- near_summary: per ogni tipo (segnali mesh/APRS/JS8Call, ricevitori KiwiSDR, scanner, stazioni
  SatNOGS, TinyGS, PSK Reporter, telecamere, basi, centrali, blackout) quanti ce ne sono nel raggio,
  quanti in tutto e i piu' vicini in ordine di distanza. Le liste del canale tagliano prima di
  ordinare: qui si conta e si ordina tutto, poi si taglia.
- aggregate: dove sono concentrati (per agenzia, per cella di griglia con il nome del luogo).
"""

from __future__ import annotations

import heapq
import json
import math
import re
from collections import Counter
from typing import Any, Iterable, Iterator

CAP_CHARS = 1500
NAME_MAX = 30
# Un id e' una chiave da riusare (url del ricevitore, nome della centrale): non si taglia a 30, solo un tetto largo.
# Fanno eccezione le reti aperte, dove l'id e' testo di terzi.
ID_MAX = 120
_OPEN_KINDS = frozenset({"meshtastic", "aprs", "js8call", "psk_reporter"})
# Un grado di latitudine vale almeno 110.5 km: la fascia di latitudine non scarta mai un punto dentro il raggio.
_KM_PER_DEG_LAT = 110.5

# tipo -> (livello in latest_data, filtro sul campo "source" o None, campi per il nome, campi per l'id)
_LAYER_KINDS: dict[str, tuple[str, str | None, tuple[str, ...], tuple[str, ...]]] = {
    "meshtastic": ("sigint", "meshtastic", ("long_name", "short_name", "callsign"), ("callsign",)),
    "aprs": ("sigint", "aprs", ("callsign", "name"), ("callsign",)),
    "js8call": ("sigint", "js8call", ("callsign", "name"), ("callsign",)),
    "kiwisdr": ("kiwisdr", None, ("name", "location"), ("url", "name")),
    "scanners": ("scanners", None, ("name", "title", "system", "label"), ("id", "name")),
    "satnogs": ("satnogs_stations", None, ("name",), ("id", "name")),
    "tinygs": ("tinygs_satellites", None, ("name",), ("name",)),
    "psk_reporter": ("psk_reporter", None, ("callsign", "name"), ("callsign", "id")),
    "bases": ("military_bases", None, ("name",), ("name",)),
    "power_plants": ("power_plants", None, ("name",), ("name",)),
    "blackout": ("internet_outages", None, ("region_name", "country_name"), ("region_code",)),
}
KINDS = (*_LAYER_KINDS, "cameras")

Point = tuple[str, str, float, float]  # id, nome, lat, lng

# tipo -> (lista sorgente, sua lunghezza, punti): costruire i punti di 100mila elementi costava circa un secondo a chiamata.
_POINTS_CACHE: dict[str, tuple[Any, int, list[Point]]] = {}


def _clean(value: Any, limit: int = NAME_MAX) -> str:
    """Testo di una rete aperta (nomi dei nodi mesh): una riga, corto, senza caratteri di controllo."""
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(value or ""))).strip()
    return text[:limit]


def _first(item: dict[str, Any], fields: tuple[str, ...], limit: int = NAME_MAX) -> str:
    for field in fields:
        value = item.get(field)
        if value not in (None, ""):
            return _clean(value, limit)
    return ""


def _cached(kind: str, source: list[Any], build: Callable[[], list[Point]]) -> list[Point]:
    # shortcut: la chiave e' l'identita' e la lunghezza della lista sorgente. I fetcher sostituiscono le liste
    # (fetchers/_store.py), non le modificano: una modifica sul posto che tiene la stessa lunghezza non si vede.
    # Da cambiare con un contatore di versione se un fetcher comincia a modificare sul posto.
    hit = _POINTS_CACHE.get(kind)
    if hit and hit[0] is source and hit[1] == len(source):
        return hit[2]
    points = build()
    _POINTS_CACHE[kind] = (source, len(source), points)
    return points


def _layer_points(kind: str, snap: dict[str, Any]) -> list[Point]:
    from services.telemetry import _unwrap_layer_items

    layer, source, name_fields, id_fields = _LAYER_KINDS[kind]
    id_limit = NAME_MAX if kind in _OPEN_KINDS else ID_MAX
    items = _unwrap_layer_items(snap.get(layer), layer)
    return _cached(kind, items, lambda: _build_layer_points(items, source, name_fields, id_fields, id_limit))


def _build_layer_points(
    items: list[Any], source: str | None, name_fields: tuple[str, ...], id_fields: tuple[str, ...], id_limit: int
) -> list[Point]:
    from services.telemetry import _extract_coords

    out: list[Point] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if source and str(item.get("source") or "").lower() != source:
            continue
        lat, lng = _extract_coords(item)
        if lat is None or lng is None:
            out.append(("", "", math.nan, math.nan))  # c'e' ma senza posizione: conta nel totale
            continue
        out.append((_first(item, id_fields, id_limit), _first(item, name_fields), lat, lng))
    return out


def _camera_points() -> list[Point]:
    from services.cctv_pipeline import _camera_index, viewable_camera_points

    rows = _camera_index()  # alza RuntimeError finche' l'indice si carica; si sostituisce a ogni aggiornamento
    return _cached(
        "cameras",
        rows,
        lambda: [(cid, _clean(name), lat, lng) for cid, _agency, lat, lng, name in viewable_camera_points()],
    )


def _points(kind: str, snap: dict[str, Any]) -> list[Point]:
    return _camera_points() if kind == "cameras" else _layer_points(kind, snap)


def _parse_kinds(kinds: Any) -> tuple[str, ...]:
    if kinds in (None, "", []):
        return KINDS
    if isinstance(kinds, str):
        kinds = [k for k in re.split(r"[,\s]+", kinds) if k]
    wanted = tuple(dict.fromkeys(str(k).strip().lower() for k in kinds))
    unknown = [k for k in wanted if k not in KINDS]
    if unknown:
        raise ValueError(f"unknown kind {unknown[0]!r}, valid: {', '.join(KINDS)}")
    return wanted


def _center(lat: Any, lng: Any) -> tuple[float, float]:
    lat, lng = float(lat), float(lng)
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        raise ValueError("lat/lng out of range")
    return lat, lng


def _within(points: Iterable[Point], lat: float, lng: float, radius_km: float) -> Iterator[tuple[float, Point]]:
    from services.telemetry import _haversine_km

    band = radius_km / _KM_PER_DEG_LAT
    for point in points:
        if math.isnan(point[2]) or abs(point[2] - lat) > band:
            continue
        distance = _haversine_km(lat, lng, point[2], point[3])
        if distance <= radius_km:
            yield distance, point


def _render(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def near_summary(lat: Any, lng: Any, radius_km: Any = 50, kinds: Any = None, limit: Any = 3) -> dict[str, Any]:
    """Per ogni tipo: n nel raggio, of in tutto, near = i piu' vicini con id, nome e distance_km. Tetto CAP_CHARS caratteri."""
    from services.telemetry import _coerce_float, get_latest_data_subset_refs

    lat, lng = _center(lat, lng)
    radius = _coerce_float(radius_km)
    radius = max(1.0, min(5000.0, 50.0 if radius is None else radius))
    try:
        limit = max(0, min(10, int(limit)))
    except (TypeError, ValueError):
        limit = 3
    wanted = _parse_kinds(kinds)
    snap = get_latest_data_subset_refs(*{_LAYER_KINDS[k][0] for k in wanted if k in _LAYER_KINDS})

    found: dict[str, dict[str, Any]] = {}
    nearest: dict[str, list[tuple[float, Point]]] = {}
    empty: list[str] = []
    unavailable: dict[str, str] = {}
    for kind in wanted:
        try:
            points = _points(kind, snap)
        except RuntimeError as exc:  # indice delle telecamere ancora in caricamento
            unavailable[kind] = str(exc)
            continue
        if not points:
            empty.append(kind)
            continue
        hits = list(_within(points, lat, lng, radius))
        found[kind] = {"n": len(hits), "of": len(points)}
        nearest[kind] = heapq.nsmallest(10, hits, key=lambda hit: hit[0])

    def build(keep: int) -> dict[str, Any]:
        kinds_out = {}
        for kind, counts in found.items():
            entry = dict(counts)
            if keep and nearest[kind]:
                entry["near"] = [
                    {"id": p[0], "name": p[1], "distance_km": round(d, 1)} for d, p in nearest[kind][:keep]
                ]
            kinds_out[kind] = entry
        result: dict[str, Any] = {"center": [round(lat, 4), round(lng, 4)], "radius_km": radius, "kinds": kinds_out}
        if empty:
            result["no_data"] = empty
        if unavailable:
            result["unavailable"] = unavailable
        return result

    keep = limit
    result = build(keep)
    while keep > 0 and len(_render(result)) > CAP_CHARS:
        keep -= 1
        result = build(keep)
        result["near_cut_to"] = keep
    return result


def aggregate(kind: Any = "cameras", by: Any = "grid", cell_deg: Any = 2) -> dict[str, Any]:
    """Le 10 concentrazioni piu' grandi di un tipo: per agenzia (telecamere) o per cella di griglia con il luogo."""
    from services.telemetry import _coerce_float, get_latest_data_subset_refs

    kind = str(kind or "cameras").strip().lower()
    by = str(by or "grid").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}, valid: {', '.join(KINDS)}")
    if by not in ("grid", "agency"):
        raise ValueError("by must be 'grid' or 'agency'")
    if by == "agency" and kind != "cameras":
        raise ValueError("by='agency' only for kind='cameras'")

    if by == "agency":
        from services.cctv_pipeline import viewable_camera_points

        counts = Counter(agency or "(unknown)" for _id, agency, _lat, _lng, _name in viewable_camera_points())
        total = sum(counts.values())
        top = counts.most_common(10)
        return {
            "kind": kind,
            "by": by,
            "total": total,
            "groups": len(counts),
            "top": [{"agency": _clean(name), "n": n} for name, n in top],
            "other": total - sum(n for _name, n in top),
        }

    size = _coerce_float(cell_deg)
    size = max(0.5, min(30.0, 2.0 if size is None else size))
    snap = get_latest_data_subset_refs(*({_LAYER_KINDS[kind][0]} if kind in _LAYER_KINDS else set()))
    cells: dict[tuple[int, int], list[float]] = {}  # cella -> [n, somma lat, somma lng]
    for _id, _name, plat, plng in _points(kind, snap):
        if math.isnan(plat):
            continue
        key = (math.floor((plat + 90.0) / size), math.floor((plng + 180.0) / size))
        cell = cells.setdefault(key, [0, 0.0, 0.0])
        cell[0] += 1
        cell[1] += plat
        cell[2] += plng
    total = sum(int(c[0]) for c in cells.values())
    top_cells = heapq.nlargest(10, cells.values(), key=lambda c: c[0])
    out = []
    for n, slat, slng in top_cells:
        clat, clng = slat / n, slng / n
        out.append({"n": int(n), "center": [round(clat, 2), round(clng, 2)], "place": _place(clat, clng)})
    return {
        "kind": kind,
        "by": by,
        "cell_deg": size,
        "total": total,
        "cells": len(cells),
        "top": out,
        "other": total - sum(item["n"] for item in out),
    }


def _place(lat: float, lng: float) -> str:
    """Luogo dal geocoder locale (senza rete): 'Roma, Lazio, IT'."""
    from services.geocode import reverse_geocode

    try:
        return str(reverse_geocode(lat, lng, local_only=True).get("label") or "")
    except Exception:  # noqa: BLE001 - il luogo e' un di piu', il conteggio resta
        return ""

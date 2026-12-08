"""Italian emergency feeds: INGV earthquakes and MeteoAlarm Italy warnings.

Both write into layers that the USGS and NWS fetchers already feed (`earthquakes`,
`weather_alerts`), with the same item shape plus a `source` tag, so the map,
search_telemetry and osint_allerte read them with no change. Every fetcher swaps
only its own items: the USGS and NWS fetchers keep the tagged ones (see
earth_observation.py).
"""

import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from services.fetchers._store import _data_lock, _mark_fresh, latest_data
from services.fetchers.retry import with_retry
from services.network_utils import fetch_with_curl, outbound_user_agent

logger = logging.getLogger(__name__)

INGV_SOURCE = "INGV"
METEOALARM_SOURCE = "MeteoAlarm"
INGV_URL = "https://webservices.ingv.it/fdsnws/event/1/query"
METEOALARM_IT_URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-italy"
INGV_MIN_MAG = 2.0  # INGV logs thousands of M<2 events a month: not alert material

# MeteoAlarm Italy has no polygons, only the region name: a point per region.
# shortcut: approximate region centres, not borders; upgrade if the feed ever sends zones with geometry.
_REGION_CENTRES = {
    "abruzzo": (42.20, 13.85), "basilicata": (40.50, 16.10), "calabria": (39.00, 16.50),
    "campania": (40.85, 14.80), "emiliaeromagna": (44.55, 11.10), "emiliaromagna": (44.55, 11.10),
    "friuliveneziagiulia": (46.10, 13.15), "lazio": (41.90, 12.80), "liguria": (44.35, 8.80),
    "lombardia": (45.60, 9.90), "marche": (43.35, 13.10), "molise": (41.65, 14.65),
    "piemonte": (45.05, 7.90), "puglia": (41.00, 16.35), "sardegna": (40.05, 9.05),
    "sicilia": (37.55, 14.20), "toscana": (43.45, 11.10), "trentinoaltoadige": (46.40, 11.30),
    "umbria": (42.95, 12.55), "valledaosta": (45.75, 7.40), "veneto": (45.65, 11.90),
}
# Each region's box (south, west, north, east): an alert covers the whole region, not just its centre,
# so "an alert here" must also hold for a place far from the centre (Piacenza is in Emilia-Romagna).
# shortcut: boxes written by hand from the regions' known extents, rounded outward to 0.1 degree (about 10 km);
# a box is bigger than the region, so near a border the neighbour's alert can show too. Upgrade with real borders.
_REGION_BOUNDS = {
    "abruzzo": (41.6, 13.0, 42.9, 14.8), "basilicata": (39.8, 15.3, 41.2, 16.9),
    "calabria": (37.9, 15.6, 40.2, 17.3), "campania": (39.9, 13.7, 41.6, 15.9),
    "emiliaeromagna": (43.7, 9.2, 45.2, 12.8), "emiliaromagna": (43.7, 9.2, 45.2, 12.8),
    "friuliveneziagiulia": (45.5, 12.3, 46.7, 14.0), "lazio": (40.7, 11.4, 42.9, 13.9),
    "liguria": (43.7, 7.4, 44.7, 10.1), "lombardia": (44.6, 8.5, 46.7, 11.5),
    "marche": (42.6, 12.1, 44.0, 14.0), "molise": (41.3, 13.9, 42.1, 15.2),
    "piemonte": (44.0, 6.6, 46.5, 9.3), "puglia": (39.7, 14.9, 42.3, 18.6),
    "sardegna": (38.8, 8.1, 41.4, 9.9), "sicilia": (36.6, 12.0, 38.9, 15.7),
    "toscana": (42.2, 9.6, 44.5, 12.4), "trentinoaltoadige": (45.6, 10.3, 47.1, 12.5),
    "umbria": (42.3, 11.8, 43.7, 13.3), "valledaosta": (45.4, 6.8, 46.0, 8.0),
    "veneto": (44.7, 10.6, 46.7, 13.2),
}
_SEVERITY_LEVEL = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}


def own_items(items, source):
    """The items of `items` tagged with `source`."""
    return [x for x in items or [] if isinstance(x, dict) and x.get("source") == source]


def other_items(items, source):
    """The items of `items` NOT tagged with `source`."""
    return [x for x in items or [] if not (isinstance(x, dict) and x.get("source") == source)]


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _same_quake(a, b):
    """Same event seen by two networks: close in space and magnitude (the times are not compared)."""
    return (
        _num(a.get("mag")) and _num(b.get("mag")) and _num(a.get("lat")) and _num(a.get("lng"))
        and abs(a["lat"] - b["lat"]) <= 0.5 and abs(a["lng"] - b["lng"]) <= 0.5
        and abs(a["mag"] - b["mag"]) <= 0.8
    )


def merge_quakes(others, ingv):
    """INGV is the authority for Italy: an `others` (USGS) event matching an INGV one is dropped."""
    return [q for q in others if not any(_same_quake(q, i) for i in ingv)] + ingv


def parse_ingv(payload):
    """INGV FDSN event GeoJSON -> earthquake items (same keys as the USGS ones, plus time, depth, source)."""
    out = []
    for f in (payload or {}).get("features") or []:
        p = f.get("properties") or {}
        c = (f.get("geometry") or {}).get("coordinates") or []
        if p.get("type") != "earthquake" or p.get("eventId") is None:
            continue
        if len(c) < 2 or not _num(c[0]) or not _num(c[1]) or not _num(p.get("mag")):
            continue
        t = p.get("time")
        out.append(
            {
                "id": f"ingv-{p['eventId']}",
                "mag": p["mag"],
                "lat": c[1],
                "lng": c[0],
                "depth_km": c[2] if len(c) > 2 and _num(c[2]) else None,
                "place": p.get("place") or "",
                "time": (t if t.endswith("Z") else t + "Z") if isinstance(t, str) else None,  # INGV times are UTC
                "source": INGV_SOURCE,
            }
        )
    return out


def _region_key(name):
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower())


def _region_lookup(table, name):
    key = _region_key(name)
    return next((v for k, v in table.items() if key.startswith(k)), None)


def _region_centre(name):
    return _region_lookup(_REGION_CENTRES, name)


def _region_bounds(name):
    """The region's box as {south, west, north, east}, or None for an unknown region."""
    box = _region_lookup(_REGION_BOUNDS, name)
    return dict(zip(("south", "west", "north", "east"), box)) if box else None


def _parse_time(s):
    try:
        dt = datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _awareness(info):
    """(level 1-4, type) from the CAP parameters, e.g. '2; yellow; Moderate' and '1; Wind'."""
    params = {p.get("valueName"): str(p.get("value", "")) for p in info.get("parameter") or []}
    head = params.get("awareness_level", "").split(";")[0].strip()
    level = int(head) if head.isdigit() else _SEVERITY_LEVEL.get(str(info.get("severity", "")).lower(), 2)
    parts = params.get("awareness_type", "").split(";")
    return level, (parts[1].strip() if len(parts) > 1 else "")


def parse_meteoalarm(payload, now=None):
    """MeteoAlarm Italy JSON -> weather_alerts items: yellow or worse, not expired, one per region.

    Level 1 (green) means 'no special awareness' and makes up most of the feed: dropped.
    """
    now = now or datetime.now(timezone.utc)
    out = []
    for w in (payload or {}).get("warnings") or []:
        al = w.get("alert") or {}
        infos = al.get("info") or []
        if al.get("status") != "Actual" or al.get("msgType") == "Cancel" or not infos:
            continue
        info = next((i for i in infos if str(i.get("language", "")).lower().startswith("it")), infos[0])
        level, kind = _awareness(info)
        expires = _parse_time(info.get("expires"))
        if level < 2 or expires is None or expires <= now:
            continue
        for area in info.get("area") or []:
            name = area.get("areaDesc") or ""
            centre = _region_centre(name)
            if centre is None:
                logger.warning("MeteoAlarm Italy: area %r has no known position, skipped", name)
                continue
            out.append(
                {
                    "id": f"meteoalarm-{al.get('identifier', '')}-{_region_key(name)}",
                    "event": info.get("event", ""),
                    "severity": info.get("severity", "Unknown"),
                    "certainty": info.get("certainty", ""),
                    "urgency": info.get("urgency", ""),
                    "headline": info.get("headline", ""),
                    # the feed appends a long disclaimer ("not the official Protezione Civile alert"): cut it
                    "description": (info.get("description") or "").split("\n (DISCLAIMER")[0][:300],
                    "sender": info.get("senderName", ""),
                    "onset": info.get("onset", ""),
                    "expires": info.get("expires", ""),
                    "level": level,
                    "kind": kind,
                    "area": name,
                    "country": "IT",
                    "lat": centre[0],
                    "lng": centre[1],
                    # the whole region, so a proximity search finds the alert from any place inside it
                    "bounds": _region_bounds(name),
                    # a point, not a polygon: the feed has no borders; the map fill layer skips it
                    "geometry": {"type": "Point", "coordinates": [centre[1], centre[0]]},
                    "source": METEOALARM_SOURCE,
                }
            )
    return out


@with_retry(max_retries=1, base_delay=2)
def fetch_ingv_earthquakes():
    """Fetch the last 24 h of INGV earthquakes (M >= INGV_MIN_MAG) into the `earthquakes` layer."""
    from services.fetchers._store import is_any_active

    if not is_any_active("earthquakes"):
        return
    start = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S")
    url = f"{INGV_URL}?starttime={start}&minmag={INGV_MIN_MAG}&orderby=time&limit=200&format=geojson"
    try:
        response = fetch_with_curl(url, timeout=15, headers={"User-Agent": outbound_user_agent("ingv-earthquakes")})
        if response.status_code == 204:  # FDSN: no event in the window
            quakes = []
        elif response.status_code == 200:
            quakes = parse_ingv(response.json())
        else:
            logger.error(f"INGV earthquakes: HTTP {response.status_code}")
            return  # keep the last good items: the freshness stamp does not move
    except (ConnectionError, TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
        logger.error(f"Error fetching INGV earthquakes: {e}")
        return
    with _data_lock:
        latest_data["earthquakes"] = merge_quakes(other_items(latest_data.get("earthquakes"), INGV_SOURCE), quakes)
    _mark_fresh("earthquakes")
    logger.info(f"INGV earthquakes: {len(quakes)} in the last 24 h")


@with_retry(max_retries=1, base_delay=2)
def fetch_meteoalarm_italy():
    """Fetch the MeteoAlarm Italy warnings (yellow or worse) into the `weather_alerts` layer."""
    from services.fetchers._store import is_any_active

    if not is_any_active("weather_alerts"):
        return
    try:
        response = fetch_with_curl(
            METEOALARM_IT_URL, timeout=20, headers={"User-Agent": outbound_user_agent("meteoalarm-italy")}
        )
        if response.status_code != 200:
            logger.error(f"MeteoAlarm Italy: HTTP {response.status_code}")
            return
        warnings = parse_meteoalarm(response.json())
    except (ConnectionError, TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
        logger.error(f"Error fetching MeteoAlarm Italy: {e}")
        return
    with _data_lock:
        latest_data["weather_alerts"] = other_items(latest_data.get("weather_alerts"), METEOALARM_SOURCE) + warnings
    _mark_fresh("weather_alerts")
    logger.info(f"MeteoAlarm Italy: {len(warnings)} warnings (yellow or worse)")

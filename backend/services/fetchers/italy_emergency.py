"""Italian emergency feeds: INGV earthquakes, MeteoAlarm Italy warnings and the Protezione Civile bulletin.

Both write into layers that the USGS and NWS fetchers already feed (`earthquakes`,
`weather_alerts`), with the same item shape plus a `source` tag, so the map,
search_telemetry and osint_allerte read them with no change. Every fetcher swaps
only its own items: the USGS and NWS fetchers keep the tagged ones (see
earth_observation.py).
"""

import logging
import re
import unicodedata
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from services.fetchers._store import _data_lock, _mark_fresh, latest_data
from services.fetchers.retry import with_retry
from services.network_utils import fetch_with_curl, outbound_user_agent

logger = logging.getLogger(__name__)

INGV_SOURCE = "INGV"
METEOALARM_SOURCE = "MeteoAlarm"
DPC_SOURCE = "Protezione Civile"
DPC_REPO = "pcm-dpc/DPC-Bollettini-Criticita-Idrogeologica-Idraulica"  # CC BY 4.0: credit the DPC
DPC_RAW = f"https://raw.githubusercontent.com/{DPC_REPO}/master/files/"
DPC_API = f"https://api.github.com/repos/{DPC_REPO}"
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


# --- Protezione Civile (DPC): the national hydrogeological / hydraulic / thunderstorm bulletin -------------------
# One bulletin a day (about 14:00, more if corrected): a TopoJSON map for today and one for tomorrow, 150-190 alert
# zones with real borders, each zone with a level per risk. MeteoAlarm repeats the same alerts as a point per region.
_DPC_COLOUR = {2: "gialla", 3: "arancione", 4: "rossa"}
_DPC_SEVERITY = {2: "Moderate", 3: "Severe", 4: "Extreme"}  # same scale as the MeteoAlarm items
_DPC_RISKS = (
    ("Per rischio idrogeologico", "idrogeologico"),
    ("Per rischio idraulico", "idraulico"),
    ("Per rischio temporali", "temporali"),
)
_DPC_INDEX = re.compile(r"^(\d{8}_\d{4})\.json$")



def _dpc_level(text):
    """1-4 from a DPC level text ('Moderata / ALLERTA ARANCIONE'); 1 means no alert."""
    up = str(text or "").upper()
    return 4 if "ROSSA" in up else 3 if "ARANCIONE" in up else 2 if "GIALLA" in up else 1


def _topo_arcs(topo):
    """The TopoJSON arcs as lists of [lng, lat]: undo the quantisation (delta coding, scale, translate)."""
    tr = topo.get("transform")
    (sx, sy), (tx, ty) = (tr["scale"], tr["translate"]) if tr else ((1, 1), (0, 0))
    arcs = []
    for arc in topo.get("arcs") or []:
        x = y = 0
        pts = []
        for p in arc:
            x, y = (x + p[0], y + p[1]) if tr else (p[0], p[1])
            pts.append([round(x * sx + tx, 4), round(y * sy + ty, 4)])
        arcs.append(pts)
    return arcs


def _topo_ring(arcs, ids):
    """A ring from its arc indexes (a negative index is the arc ~i walked backwards); arcs share their end points."""
    ring = []
    for i in ids:
        pts = arcs[i] if i >= 0 else arcs[~i][::-1]
        ring += pts[1:] if ring else pts
    return ring


def _topo_geometry(arcs, g):
    if g.get("type") == "Polygon":
        return {"type": "Polygon", "coordinates": [_topo_ring(arcs, r) for r in g["arcs"]]}
    if g.get("type") == "MultiPolygon":
        return {"type": "MultiPolygon", "coordinates": [[_topo_ring(arcs, r) for r in poly] for poly in g["arcs"]]}
    return None


def _geometry_box(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    pts = [p for poly in polys for ring in poly for p in ring]
    lngs, lats = [p[0] for p in pts], [p[1] for p in pts]
    return {"south": min(lats), "west": min(lngs), "north": max(lats), "east": max(lngs)}


def parse_dpc(topo, valid, bulletin_id):
    """One DPC bulletin map (TopoJSON, one day) -> weather_alerts items: zones at yellow alert or worse.

    `valid` is the date the map is for, in Italy. Raises ValueError when the map has no zones at all
    (a format change must be loud: a green day still lists every zone).
    """
    zones = [g for obj in (topo or {}).get("objects", {}).values() for g in obj.get("geometries") or []]
    if not zones:
        raise ValueError(f"DPC bulletin {bulletin_id}: no zones in the map")
    arcs = _topo_arcs(topo)
    rome = ZoneInfo("Europe/Rome")  # here, not at import: a missing tz database must not take INGV down with it
    onset = datetime.combine(valid, time(0), tzinfo=rome)
    expires = datetime.combine(valid + timedelta(days=1), time(0), tzinfo=rome)
    out = []
    for g in zones:
        props = g.get("properties") or {}
        levels = {name: _dpc_level(props.get(key)) for key, name in _DPC_RISKS}
        top = max(levels.values())
        if top < 2:
            continue
        try:
            geom = _topo_geometry(arcs, g)
            box = _geometry_box(geom) if geom else None
        except (IndexError, KeyError, TypeError, ValueError):
            box = None
        name = str(props.get("Nome zona") or "")
        if box is None:
            logger.warning("DPC bulletin %s: zone %r has no usable border, skipped", bulletin_id, name)
            continue
        risks = [r for r, lv in levels.items() if lv == top]
        event = f"Allerta {_DPC_COLOUR[top]}: {', '.join(risks)}"
        towns = props.get("Comuni")
        towns = ", ".join(map(str, towns)) if isinstance(towns, list) else str(towns or "")
        per_risk = "; ".join(f"{r} {_DPC_COLOUR[lv]}" for r, lv in levels.items() if lv > 1)
        out.append(
            {
                "id": f"dpc-{valid:%Y%m%d}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}",
                "event": event,
                "severity": _DPC_SEVERITY[top],
                "certainty": "",
                "urgency": "",
                "headline": f"{event} (zona {name})",
                "description": f"Protezione Civile, {valid:%Y-%m-%d}, zona {name}. {per_risk}. Comuni: {towns}"[:300],
                "sender": "Dipartimento della Protezione Civile",
                "onset": onset.isoformat(),
                "expires": expires.isoformat(),
                "level": top,
                "kind": ", ".join(risks),
                "area": name,
                "country": "IT",
                # shortcut: the box centre can fall outside a bent zone; the map draws the real border
                "lat": round((box["south"] + box["north"]) / 2, 4),
                "lng": round((box["west"] + box["east"]) / 2, 4),
                # shortcut: the box is bigger than a bent zone, so a place just outside can count as inside
                "bounds": box,
                "geometry": geom,
                "source": DPC_SOURCE,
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


_dpc = {"sha": None, "id": None, "alerts": []}  # last commit seen, last bulletin read, its alert items


def _dpc_get(url):
    """One GET on the DPC repo (raw file or GitHub API): the parsed JSON, ValueError when the answer is not a 200."""
    response = fetch_with_curl(url, timeout=30, headers={"User-Agent": outbound_user_agent("dpc-bulletin")})
    if response.status_code != 200:
        raise ValueError(f"DPC bulletin: HTTP {response.status_code} for {url}")
    return response.json()


def _dpc_load():
    """Read the newest bulletin into _dpc when the repo moved since the last look (one small call to know)."""
    sha = _dpc_get(f"{DPC_API}/commits?per_page=1")[0]["sha"]
    if sha == _dpc["sha"]:
        return
    ids = sorted(m.group(1) for e in _dpc_get(f"{DPC_API}/git/trees/master:files")["tree"] if (m := _DPC_INDEX.match(e["path"])))
    if not ids:
        raise ValueError("DPC bulletin: no bulletin in the repo listing")
    if ids[-1] != _dpc["id"]:
        bulletin_id = ids[-1]
        index = _dpc_get(f"{DPC_RAW}{bulletin_id}.json")
        first = datetime.strptime(bulletin_id[:8], "%Y%m%d").date()
        alerts, maps = [], 0
        for n, day in enumerate(("today", "tomorrow")):
            url = str((index.get(day) or {}).get("topo_json") or "")
            if not url.startswith(DPC_RAW):  # only the DPC repo is read, whatever the index says
                logger.warning("DPC bulletin %s: no %s map in the index", bulletin_id, day)
                continue
            alerts += parse_dpc(_dpc_get(url), first + timedelta(days=n), bulletin_id)
            maps += 1
        if not maps:
            raise ValueError(f"DPC bulletin {bulletin_id}: the index names no map")
        _dpc.update(id=bulletin_id, alerts=alerts)
    _dpc["sha"] = sha  # only after the bulletin is read: a half-published repo is looked at again


@with_retry(max_retries=1, base_delay=2)
def fetch_dpc_bulletin():
    """Fetch the Protezione Civile alert zones (yellow or worse, today and tomorrow) into the `weather_alerts` layer."""
    from services.fetchers._store import is_any_active

    if not is_any_active("weather_alerts"):
        return
    try:
        _dpc_load()
    except (ConnectionError, TimeoutError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        logger.error(f"Error fetching the DPC bulletin: {e}")
        return  # keep the last good items: the freshness stamp does not move
    now = datetime.now(timezone.utc)
    alerts = [a for a in _dpc["alerts"] if (_parse_time(a["expires"]) or now) > now]  # yesterday's "tomorrow" is today's
    with _data_lock:
        latest_data["weather_alerts"] = other_items(latest_data.get("weather_alerts"), DPC_SOURCE) + alerts
    _mark_fresh("weather_alerts")
    logger.info(f"DPC bulletin {_dpc['id']}: {len(alerts)} alert zones (yellow or worse)")

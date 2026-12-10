"""T37: Italian emergency feeds (INGV earthquakes, MeteoAlarm Italy, Protezione Civile bulletin), mocked: no network."""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from services.fetchers import earth_observation, italy_emergency as ie
from services.fetchers._store import latest_data

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- helpers
def _feature(event_id="1", mag=3.1, coords=(13.4, 42.3, 9.0), kind="earthquake", time="2026-12-08T10:15:00.000000", place="2 km N of X (AQ)"):
    return {
        "type": "Feature",
        "properties": {"eventId": event_id, "mag": mag, "type": kind, "time": time, "place": place},
        "geometry": {"type": "Point", "coordinates": list(coords)},
    }


def _info(lang, level, kind, severity, expires, event, headline, area_names, onset="2026-12-08T08:00:00+01:00", description="Temporali forti.\n (DISCLAIMER: not the official alert)"):
    return {
        "language": lang,
        "event": event,
        "headline": headline,
        "severity": severity,
        "certainty": "Likely",
        "urgency": "Future",
        "onset": onset,
        "expires": expires,
        "description": description,
        "senderName": "Italian Air Force National Meteorological Service",
        "parameter": [
            {"valueName": "awareness_level", "value": level},
            {"valueName": "awareness_type", "value": kind},
        ],
        "area": [{"areaDesc": a} for a in area_names],
    }


def _warning(ident="IT.1", level="2; yellow; Moderate", kind="3; Thunderstorms", severity="Moderate", areas=("Lombardia",), expires="2026-12-09T23:59:00+01:00", status="Actual", msg_type="Alert", langs=("en-GB", "it-IT")):
    infos = [
        _info(
            lang, level, kind, severity, expires,
            event="Yellow Thunderstorm Warning" if lang.startswith("en") else "Allerta gialla temporali",
            headline=f"EN headline {ident}" if lang.startswith("en") else f"IT headline {ident}",
            area_names=areas,
        )
        for lang in langs
    ]
    return {"alert": {"identifier": ident, "status": status, "msgType": msg_type, "info": infos}, "uuid": ident}


# ---------------------------------------------------------------- INGV parser
def test_parse_ingv_item_shape():
    items = ie.parse_ingv({"features": [_feature("42", 3.4, (13.1, 42.7, 11.5))]})
    assert items == [
        {
            "id": "ingv-42", "mag": 3.4, "lat": 42.7, "lng": 13.1, "depth_km": 11.5,
            "place": "2 km N of X (AQ)", "time": "2026-12-08T10:15:00.000000Z", "source": "INGV",
        }
    ]


def test_parse_ingv_time_already_zulu_is_kept():
    items = ie.parse_ingv({"features": [_feature(time="2026-12-08T10:15:00Z")]})
    assert items[0]["time"] == "2026-12-08T10:15:00Z"


def test_parse_ingv_skips_blasts_and_incomplete_events():
    feats = [
        _feature("1", kind="quarry blast"),
        _feature("2", mag=None),
        _feature("3", coords=(13.0,)),
        _feature("4", coords=("x", "y", 1)),
        {"properties": {"type": "earthquake", "mag": 3.0}, "geometry": {"coordinates": [1, 2]}},  # no eventId
        _feature("5", mag=2.2),
    ]
    assert [i["id"] for i in ie.parse_ingv({"features": feats})] == ["ingv-5"]


def test_parse_ingv_depth_missing_and_empty_payloads():
    assert ie.parse_ingv({"features": [_feature(coords=(13.0, 42.0))]})[0]["depth_km"] is None
    assert ie.parse_ingv(None) == []
    assert ie.parse_ingv({}) == []
    assert ie.parse_ingv({"features": None}) == []


# ---------------------------------------------------------------- merge
def test_merge_drops_usgs_twin_of_an_ingv_event():
    ingv = [{"id": "ingv-1", "mag": 3.5, "lat": 42.5, "lng": 13.5, "source": "INGV"}]
    usgs = [
        {"id": "us-near", "mag": 3.9, "lat": 42.6, "lng": 13.4},   # same event, slightly different solution
        {"id": "us-far", "mag": 3.5, "lat": 36.0, "lng": 140.0},   # elsewhere
        {"id": "us-bigger", "mag": 5.5, "lat": 42.5, "lng": 13.5},  # close but a different (much bigger) quake
    ]
    merged = ie.merge_quakes(usgs, ingv)
    assert [q["id"] for q in merged] == ["us-far", "us-bigger", "ingv-1"]


def test_merge_keeps_items_without_numbers():
    ingv = [{"id": "ingv-1", "mag": 3.5, "lat": 42.5, "lng": 13.5, "source": "INGV"}]
    weird = [{"id": "w1", "mag": None, "lat": 42.5, "lng": 13.5}, {"id": "w2"}]
    assert [q["id"] for q in ie.merge_quakes(weird, ingv)] == ["w1", "w2", "ingv-1"]


def test_own_and_other_items_tolerate_junk():
    items = [{"id": 1, "source": "INGV"}, {"id": 2}, "x", None]
    assert ie.own_items(items, "INGV") == [{"id": 1, "source": "INGV"}]
    assert ie.other_items(items, "INGV") == [{"id": 2}, "x", None]
    assert ie.own_items(None, "INGV") == [] and ie.other_items(None, "INGV") == []


# ---------------------------------------------------------------- MeteoAlarm parser
def test_parse_meteoalarm_item_shape_and_italian_text_preferred():
    out = ie.parse_meteoalarm({"warnings": [_warning("IT.1", areas=("Lombardia", "Veneto"))]}, now=NOW)
    assert [o["area"] for o in out] == ["Lombardia", "Veneto"]
    o = out[0]
    assert o["id"] == "meteoalarm-IT.1-lombardia"
    assert o["event"] == "Allerta gialla temporali" and o["headline"] == "IT headline IT.1"
    assert (o["severity"], o["certainty"], o["urgency"]) == ("Moderate", "Likely", "Future")
    assert (o["level"], o["kind"], o["country"], o["source"]) == (2, "Thunderstorms", "IT", "MeteoAlarm")
    assert o["expires"] == "2026-12-09T23:59:00+01:00" and o["sender"].startswith("Italian Air Force")
    assert (o["lat"], o["lng"]) == (45.60, 9.90)
    assert o["geometry"] == {"type": "Point", "coordinates": [9.90, 45.60]}
    assert "DISCLAIMER" not in o["description"] and o["description"] == "Temporali forti."


def test_parse_meteoalarm_falls_back_to_first_language():
    out = ie.parse_meteoalarm({"warnings": [_warning(langs=("en-GB",))]}, now=NOW)
    assert out[0]["headline"].startswith("EN headline")


def test_parse_meteoalarm_drops_green_expired_cancelled_and_test():
    ws = [
        _warning("green", level="1; green; Minor", severity="Minor"),
        _warning("old", expires="2026-12-08T10:00:00+01:00"),  # 09:00 UTC, before NOW
        _warning("cancel", msg_type="Cancel"),
        _warning("test", status="Test"),
        _warning("noexp", expires=None),
        _warning("ok", level="3; orange; Severe", severity="Severe"),
    ]
    out = ie.parse_meteoalarm({"warnings": ws}, now=NOW)
    assert [o["id"] for o in out] == ["meteoalarm-ok-lombardia"] and out[0]["level"] == 3


def test_parse_meteoalarm_level_from_severity_when_parameter_missing():
    w = _warning(severity="Severe")
    for info in w["alert"]["info"]:
        info["parameter"] = []
    assert ie.parse_meteoalarm({"warnings": [w]}, now=NOW)[0]["level"] == 3
    w = _warning(severity="Minor")
    for info in w["alert"]["info"]:
        info["parameter"] = []
    assert ie.parse_meteoalarm({"warnings": [w]}, now=NOW) == []  # minor = green: dropped


def test_parse_meteoalarm_regions_with_accents_and_spelling_variants():
    names = ("Emilia-Romagna", "Friuli-Venezia Giulia", "Valle d'Aosta / Vallée d'Aoste", "Trentino-Alto Adige", "Sardegna")
    out = ie.parse_meteoalarm({"warnings": [_warning(areas=names)]}, now=NOW)
    assert len(out) == len(names)
    assert len({o["id"] for o in out}) == len(names)
    assert ie._region_centre("Emilia Romagna") == ie._region_centre("Emilia-Romagna") is not None


def test_parse_meteoalarm_unknown_area_is_skipped(caplog):
    with caplog.at_level("WARNING"):
        out = ie.parse_meteoalarm({"warnings": [_warning(areas=("Atlantide", "Lazio"))]}, now=NOW)
    assert [o["area"] for o in out] == ["Lazio"]
    assert "Atlantide" in caplog.text


def test_parse_meteoalarm_naive_expiry_is_utc():
    w = _warning(expires="2026-12-08T13:00:00")  # naive, after NOW (12:00 UTC)
    assert len(ie.parse_meteoalarm({"warnings": [w]}, now=NOW)) == 1
    w = _warning(expires="2026-12-08T11:00:00")
    assert ie.parse_meteoalarm({"warnings": [w]}, now=NOW) == []


@pytest.mark.parametrize("payload", [None, {}, {"warnings": None}, {"warnings": [{}]}, {"warnings": [{"alert": {"info": []}}]}])
def test_parse_meteoalarm_empty_and_malformed(payload):
    assert ie.parse_meteoalarm(payload, now=NOW) == []


# ---------------------------------------------------------------- region boxes (T37, LEAD #915 a)
# (region key, place, lat, lng): towns near the edges of each region, so a box that is too small shows up
_PLACES = [
    ("abruzzo", "L'Aquila", 42.35, 13.40), ("abruzzo", "Vasto", 42.12, 14.71), ("abruzzo", "Teramo", 42.66, 13.70),
    ("basilicata", "Maratea", 39.99, 15.71), ("basilicata", "Matera", 40.67, 16.60), ("basilicata", "Potenza", 40.64, 15.80),
    ("calabria", "Reggio Calabria", 38.11, 15.65), ("calabria", "Crotone", 39.08, 17.13), ("calabria", "Castrovillari", 39.81, 16.20),
    ("campania", "Sapri", 40.07, 15.63), ("campania", "Napoli", 40.85, 14.27), ("campania", "Capri", 40.55, 14.24),
    ("emiliaromagna", "Piacenza", 45.05, 9.70), ("emiliaromagna", "Rimini", 44.06, 12.57), ("emiliaromagna", "Bologna", 44.49, 11.34),
    ("friuliveneziagiulia", "Trieste", 45.65, 13.78), ("friuliveneziagiulia", "Tarvisio", 46.50, 13.58), ("friuliveneziagiulia", "Pordenone", 45.96, 12.66),
    ("lazio", "Viterbo", 42.42, 12.11), ("lazio", "Gaeta", 41.21, 13.57), ("lazio", "Ponza", 40.90, 12.96),
    ("liguria", "Ventimiglia", 43.79, 7.61), ("liguria", "La Spezia", 44.10, 9.82), ("liguria", "Genova", 44.41, 8.93),
    ("lombardia", "Livigno", 46.54, 10.14), ("lombardia", "Mantova", 45.16, 10.79), ("lombardia", "Milano", 45.46, 9.19),
    ("marche", "Ascoli Piceno", 42.85, 13.58), ("marche", "Pesaro", 43.91, 12.91), ("marche", "Ancona", 43.62, 13.52),
    ("molise", "Termoli", 42.00, 14.99), ("molise", "Isernia", 41.59, 14.23), ("molise", "Campobasso", 41.56, 14.66),
    ("piemonte", "Domodossola", 46.12, 8.29), ("piemonte", "Cuneo", 44.38, 7.54), ("piemonte", "Torino", 45.07, 7.69),
    ("puglia", "Santa Maria di Leuca", 39.80, 18.36), ("puglia", "Vieste", 41.88, 16.18), ("puglia", "Foggia", 41.46, 15.54),
    ("sardegna", "Santa Teresa Gallura", 41.24, 9.19), ("sardegna", "Carloforte", 39.15, 8.31), ("sardegna", "Cagliari", 39.22, 9.12),
    ("sicilia", "Messina", 38.19, 15.55), ("sicilia", "Capo Passero", 36.69, 15.14), ("sicilia", "Trapani", 38.02, 12.51),
    ("toscana", "Massa", 44.04, 10.14), ("toscana", "Portoferraio", 42.81, 10.33), ("toscana", "Aulla", 44.20, 9.97),
    ("trentinoaltoadige", "Brennero", 47.00, 11.50), ("trentinoaltoadige", "Riva del Garda", 45.89, 10.84), ("trentinoaltoadige", "San Candido", 46.73, 12.28),
    ("umbria", "Orvieto", 42.72, 12.11), ("umbria", "Norcia", 42.79, 13.09), ("umbria", "Gubbio", 43.35, 12.58),
    ("valledaosta", "Courmayeur", 45.80, 6.97), ("valledaosta", "Aosta", 45.74, 7.32), ("valledaosta", "Pont-Saint-Martin", 45.60, 7.80),
    ("veneto", "Cortina d'Ampezzo", 46.54, 12.14), ("veneto", "Rovigo", 45.07, 11.79), ("veneto", "Verona", 45.44, 10.99),
]


def test_region_tables_agree_and_each_box_holds_its_centre():
    assert set(ie._REGION_BOUNDS) == set(ie._REGION_CENTRES)
    for key, (south, west, north, east) in ie._REGION_BOUNDS.items():
        lat, lng = ie._REGION_CENTRES[key]
        assert south < lat < north and west < lng < east, key
        assert 0.3 < north - south < 3 and 0.3 < east - west < 4, key  # a region, not a country or a point
    # "Emilia-Romagna" and "Emilia e Romagna" are two spellings of one region
    assert ie._REGION_BOUNDS["emiliaeromagna"] == ie._REGION_BOUNDS["emiliaromagna"]
    assert ie._REGION_CENTRES["emiliaeromagna"] == ie._REGION_CENTRES["emiliaromagna"]


@pytest.mark.parametrize("key,place,lat,lng", _PLACES)
def test_region_box_holds_known_places(key, place, lat, lng):
    b = ie._region_bounds(key)
    assert b["south"] <= lat <= b["north"] and b["west"] <= lng <= b["east"], place


def test_region_bounds_unknown_region_and_spelling_variants():
    assert ie._region_bounds("Atlantide") is None
    assert ie._region_bounds("Emilia Romagna") == ie._region_bounds("Emilia-Romagna")
    assert set(ie._region_bounds("Lazio")) == {"south", "west", "north", "east"}


def test_parse_meteoalarm_items_carry_the_region_box():
    out = ie.parse_meteoalarm({"warnings": [_warning(areas=("Emilia-Romagna", "Sardegna"))]}, now=NOW)
    assert [o["bounds"] for o in out] == [
        {"south": 43.7, "west": 9.2, "north": 45.2, "east": 12.8},
        {"south": 38.8, "west": 8.1, "north": 41.4, "east": 9.9},
    ]


def _near(lat, lng, radius_km):
    from services.telemetry import _nearby_items_from_layers

    return _nearby_items_from_layers(lat=lat, lng=lng, radius_km=radius_km, layers=("weather_alerts",), limit_per_layer=5)


def test_area_alert_is_found_from_far_inside_the_region_with_a_small_radius(layers):
    from services.telemetry import _haversine_km

    latest_data["weather_alerts"] = ie.parse_meteoalarm({"warnings": [_warning(areas=("Emilia-Romagna",))]}, now=NOW)
    centre = latest_data["weather_alerts"][0]
    piacenza = (45.05, 9.70)
    # the old rule (distance from the centre) loses it: Piacenza is far from the region centre
    assert _haversine_km(*piacenza, centre["lat"], centre["lng"]) > 100
    found = _near(*piacenza, 30)
    assert [x["id"] for x in found["weather_alerts"]] == [centre["id"]]
    assert found["weather_alerts"][0]["distance_km"] == 0
    # a far corner on the other side, still inside the region
    assert _near(44.06, 12.57, 10)["weather_alerts"][0]["id"] == centre["id"]


def test_area_alert_outside_the_box_is_measured_to_the_edge(layers):
    latest_data["weather_alerts"] = ie.parse_meteoalarm({"warnings": [_warning(areas=("Emilia-Romagna",))]}, now=NOW)
    milano = (45.46, 9.19)  # just north-west of the box, about 29 km from its corner
    assert _near(*milano, 10) == {}
    found = _near(*milano, 50)["weather_alerts"][0]
    assert 20 < found["distance_km"] < 40
    assert _near(41.9, 12.5, 50) == {}  # Rome is 200 km from it
    # west and east of the box, inside its latitudes: the distance is to the edge, not zero
    assert _near(45.07, 7.69, 50) == {}  # Torino, 1.5 degrees west of the box
    assert 100 < _near(45.07, 7.69, 150)["weather_alerts"][0]["distance_km"] < 135
    assert _near(44.5, 13.5, 30) == {}  # 0.7 degrees east of it
    assert 45 < _near(44.5, 13.5, 80)["weather_alerts"][0]["distance_km"] < 65


def test_items_without_a_box_still_use_the_point(layers):
    latest_data["weather_alerts"] = [
        {"id": "nws-1", "event": "Tornado Warning", "lat": 35.0, "lng": -97.0},
        {"id": "bad-1", "event": "x", "lat": 35.0, "lng": -97.0, "bounds": {"south": 1}},
        {"id": "bad-2", "event": "x", "lat": 35.0, "lng": -97.0, "bounds": {"south": 40, "west": 0, "north": 30, "east": 1}},
    ]
    assert [x["id"] for x in _near(35.1, -97.0, 30)["weather_alerts"]] == ["nws-1", "bad-1", "bad-2"]
    assert _near(45.0, 9.0, 30) == {}


# ---------------------------------------------------------------- fetchers (mocked network)
@pytest.fixture
def layers(monkeypatch):
    """Isolated earthquakes / weather_alerts layers; freshness stamps recorded, gate open."""
    saved = {k: latest_data.get(k) for k in ("earthquakes", "weather_alerts")}
    stamps = []
    monkeypatch.setattr("services.fetchers._store.is_any_active", lambda *a: True)
    monkeypatch.setattr(ie, "_mark_fresh", lambda *a, **k: stamps.append(a))
    monkeypatch.setattr(earth_observation, "_mark_fresh", lambda *a, **k: stamps.append(a))
    latest_data["earthquakes"] = []
    latest_data["weather_alerts"] = []
    yield stamps
    latest_data.update(saved)


def _resp(status=200, payload=None):
    return SimpleNamespace(status_code=status, json=lambda: payload, text="")


def test_ingv_fetch_writes_layer_with_source_tag_and_request_shape(monkeypatch, layers):
    seen = {}

    def fake(url, timeout=30, headers=None):
        seen.update(url=url, headers=headers or {})
        return _resp(200, {"features": [_feature("7", 3.0, (12.5, 41.9, 8.0))]})

    monkeypatch.setattr(ie, "fetch_with_curl", fake)
    latest_data["earthquakes"] = [{"id": "us-far", "mag": 5.0, "lat": 0.0, "lng": 0.0, "place": "far"}]
    ie.fetch_ingv_earthquakes()
    assert [q["id"] for q in latest_data["earthquakes"]] == ["us-far", "ingv-7"]
    assert latest_data["earthquakes"][1]["source"] == "INGV"
    assert seen["url"].startswith(ie.INGV_URL + "?") and "format=geojson" in seen["url"]
    assert f"minmag={ie.INGV_MIN_MAG}" in seen["url"] and "starttime=" in seen["url"]
    assert "ingv-earthquakes" in seen["headers"]["User-Agent"]
    assert layers == [("earthquakes",)]


def test_ingv_fetch_204_clears_only_ingv_items(monkeypatch, layers):
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(204))
    latest_data["earthquakes"] = [
        {"id": "us1", "mag": 5.0, "lat": 0.0, "lng": 0.0},
        {"id": "ingv-old", "mag": 2.1, "lat": 42.0, "lng": 13.0, "source": "INGV"},
    ]
    ie.fetch_ingv_earthquakes()
    assert [q["id"] for q in latest_data["earthquakes"]] == ["us1"]


def test_ingv_fetch_failure_leaves_layer_and_stamp_alone(monkeypatch, layers):
    before = [{"id": "ingv-old", "mag": 2.1, "lat": 42.0, "lng": 13.0, "source": "INGV"}]
    latest_data["earthquakes"] = list(before)
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(500))
    ie.fetch_ingv_earthquakes()
    assert latest_data["earthquakes"] == before and layers == []

    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(ie, "fetch_with_curl", boom)
    ie.fetch_ingv_earthquakes()
    assert latest_data["earthquakes"] == before and layers == []


def test_ingv_fetch_skipped_when_layer_off(monkeypatch, layers):
    monkeypatch.setattr("services.fetchers._store.is_any_active", lambda *a: False)
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: pytest.fail("network call with the layer off"))
    ie.fetch_ingv_earthquakes()
    ie.fetch_meteoalarm_italy()


def test_ingv_replaces_a_usgs_twin_and_usgs_refresh_keeps_ingv(monkeypatch, layers):
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(200, {"features": [_feature("9", 3.5, (13.5, 42.5, 10))]}))
    latest_data["earthquakes"] = [{"id": "us-twin", "mag": 3.8, "lat": 42.6, "lng": 13.4, "place": "Italy"}]
    ie.fetch_ingv_earthquakes()
    assert [q["id"] for q in latest_data["earthquakes"]] == ["ingv-9"]

    usgs = {
        "features": [
            {"id": "us-twin2", "properties": {"mag": 3.7, "place": "Italy"}, "geometry": {"coordinates": [13.45, 42.55, 9]}},
            {"id": "us-japan", "properties": {"mag": 6.0, "place": "Japan"}, "geometry": {"coordinates": [140.0, 36.0, 30]}},
        ]
    }
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, usgs))
    earth_observation.fetch_earthquakes()
    ids = [q["id"] for q in latest_data["earthquakes"]]
    assert ids == ["us-japan", "ingv-9"]  # INGV item survives the USGS refresh; the twin is not duplicated
    assert [q["source"] for q in latest_data["earthquakes"]] == ["usgs", "INGV"]  # every quake names its network


def test_usgs_refresh_without_ingv_items_is_unchanged(monkeypatch, layers):
    usgs = {"features": [{"id": "a", "properties": {"mag": 3.0, "place": "p"}, "geometry": {"coordinates": [1.0, 2.0, 3]}}]}
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, usgs))
    earth_observation.fetch_earthquakes()
    assert latest_data["earthquakes"] == [
        {"id": "a", "mag": 3.0, "lat": 2.0, "lng": 1.0, "place": "p", "time": None, "source": "usgs"}
    ]


def test_usgs_quake_time_is_iso_utc_like_ingv(monkeypatch, layers):
    def feature(fid, t):
        props = {"mag": 3.0, "place": "p"}
        if t != "absent":
            props["time"] = t
        return {"id": fid, "properties": props, "geometry": {"coordinates": [1.0, 2.0, 3]}}

    usgs = {"features": [feature("ok", 1765200000000), feature("none", None), feature("junk", "ieri"),
                         feature("huge", 10**30), feature("absent", "absent"), feature("bool", True)]}
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, usgs))
    earth_observation.fetch_earthquakes()
    times = {q["id"]: q["time"] for q in latest_data["earthquakes"]}
    assert times == {"ok": "2025-12-08T13:20:00Z", "none": None, "junk": None, "huge": None, "absent": None, "bool": None}


def _future(days=1):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def test_meteoalarm_fetch_writes_layer_and_keeps_nws_items(monkeypatch, layers):
    seen = {}

    def fake(url, timeout=30, headers=None):
        seen.update(url=url, headers=headers or {})
        return _resp(200, {"warnings": [_warning("IT.9", expires=_future()), _warning("g", level="1; green; Minor", severity="Minor", expires=_future())]})

    monkeypatch.setattr(ie, "fetch_with_curl", fake)
    latest_data["weather_alerts"] = [{"id": "nws-1", "event": "Tornado Warning", "geometry": {"type": "Polygon", "coordinates": []}}]
    ie.fetch_meteoalarm_italy()
    assert [a["id"] for a in latest_data["weather_alerts"]] == ["nws-1", "meteoalarm-IT.9-lombardia"]
    assert seen["url"] == ie.METEOALARM_IT_URL and "meteoalarm-italy" in seen["headers"]["User-Agent"]
    assert layers == [("weather_alerts",)]

    # second refresh replaces only the MeteoAlarm items, no duplication
    ie.fetch_meteoalarm_italy()
    assert [a["id"] for a in latest_data["weather_alerts"]] == ["nws-1", "meteoalarm-IT.9-lombardia"]


def test_meteoalarm_fetch_failure_leaves_layer_alone(monkeypatch, layers):
    before = [{"id": "meteoalarm-x", "source": "MeteoAlarm"}]
    latest_data["weather_alerts"] = list(before)
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(503))
    ie.fetch_meteoalarm_italy()
    assert latest_data["weather_alerts"] == before and layers == []

    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: (_ for _ in ()).throw(ValueError("bad json"))))
    ie.fetch_meteoalarm_italy()
    assert latest_data["weather_alerts"] == before and layers == []


def test_nws_refresh_keeps_meteoalarm_items(monkeypatch, layers):
    nws = {"features": [{"properties": {"id": "nws-2", "event": "Flood Warning", "severity": "Severe"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]}
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, nws))
    latest_data["weather_alerts"] = [
        {"id": "nws-old", "event": "old"},
        {"id": "meteoalarm-k", "source": "MeteoAlarm", "lat": 45.0, "lng": 9.0},
    ]
    earth_observation.fetch_weather_alerts()
    assert [a["id"] for a in latest_data["weather_alerts"]] == ["nws-2", "meteoalarm-k"]


def test_nws_failure_still_keeps_meteoalarm_items(monkeypatch, layers):
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(500))
    latest_data["weather_alerts"] = [{"id": "meteoalarm-k", "source": "MeteoAlarm"}, {"id": "nws-old"}]
    earth_observation.fetch_weather_alerts()
    assert [a["id"] for a in latest_data["weather_alerts"]] == ["meteoalarm-k"]


# ---------------------------------------------------------------- wiring
def test_collectors_are_wired_in_the_scheduler():
    from services import data_fetcher

    slow = inspect.getsource(data_fetcher.update_slow_data).split('_run_tasks("slow-tier"', 1)[0]
    assert "fetch_ingv_earthquakes" in slow
    assert "fetch_weather_alerts" not in slow  # NWS alerts keep their own job (test_perf_safe_optimizations)
    src = inspect.getsource(data_fetcher)
    assert 'fetch_meteoalarm_italy, "fetch_meteoalarm_italy"' in src and 'id="meteoalarm_italy"' in src


def test_registry_credits_both_sources():
    from services.api_settings import API_REGISTRY

    ids = {a["id"]: a for a in API_REGISTRY}
    assert ids["ingv_earthquakes"]["env_key"] is None and ids["meteoalarm_italy"]["env_key"] is None


# ---------------------------------------------------------------- Protezione Civile bulletin (T37 / punto 8)
def _topo(transform=True):
    """Two squares sharing one edge (zone A west, zone B east), a MultiPolygon of both, and two broken zones.

    Quantised with scale 0.5 and translate (10, 40): A = lng 10-11, B = lng 11-12, lat 40-41. B walks the shared arc backwards.
    """
    props_a = {"Nome zona": "Zona A", "Comuni": ["Alfa", "Beta"], "Per rischio idrogeologico": "Moderata / ALLERTA ARANCIONE",
               "Per rischio idraulico": "Ordinaria / ALLERTA GIALLA", "Per rischio temporali": "Assenza di fenomeni significativi prevedibili / NESSUNA ALLERTA"}
    green = "Assenza di fenomeni significativi prevedibili / NESSUNA ALLERTA"
    props_b = {"Nome zona": "Zona B", "Comuni": ["Gamma"], "Per rischio idrogeologico": green, "Per rischio idraulico": green, "Per rischio temporali": green}
    props_c = {"Nome zona": "Zona C", "Comuni": [], "Per rischio idrogeologico": green, "Per rischio idraulico": green, "Per rischio temporali": "Elevata / ALLERTA ROSSA"}
    yellow = dict(props_c, **{"Per rischio temporali": "Ordinaria / ALLERTA GIALLA"})
    return {
        "type": "Topology",
        "transform": {"scale": [0.5, 0.5], "translate": [10, 40]},
        "arcs": [
            [[2, 0], [0, 2]],  # 0: shared edge (11,40) -> (11,41)
            [[2, 2], [-2, 0], [0, -2], [2, 0]],  # 1: (11,41) round A's other sides to (11,40)
            [[2, 0], [2, 0], [0, 2], [-2, 0]],  # 2: (11,40) round B's other sides to (11,41)
        ],
        "objects": {"zones": {"type": "GeometryCollection", "geometries": [
            {"type": "Polygon", "arcs": [[0, 1]], "properties": props_a},
            {"type": "Polygon", "arcs": [[-1, 2]], "properties": props_b},
            {"type": "MultiPolygon", "arcs": [[[0, 1]], [[-1, 2]]], "properties": props_c},
            {"type": "Point", "properties": dict(yellow, **{"Nome zona": "Zona D"})},
            {"type": "Polygon", "arcs": [[9]], "properties": dict(yellow, **{"Nome zona": "Zona E"})},
        ]}},
    }


VALID = datetime(2026, 12, 9).date()


def test_dpc_level_reads_the_colour_word():
    assert [ie._dpc_level(t) for t in (
        "Elevata / ALLERTA ROSSA", "Moderata / ALLERTA ARANCIONE", "Ordinaria / ALLERTA GIALLA",
        "Moderata per rischio idraulico / ALLERTA ARANCIONE", "Assenza di fenomeni significativi prevedibili / NESSUNA ALLERTA", "", None, 7,
        "ALLERTA ARANCIONE, poi ALLERTA ROSSA",  # two colour words in one text: the worst one counts
    )] == [4, 3, 2, 3, 1, 1, 1, 1, 4]


def test_topojson_decode_shared_edge_and_reversed_arc():
    topo = _topo()
    arcs = ie._topo_arcs(topo)
    assert arcs[0] == [[11.0, 40.0], [11.0, 41.0]]
    geoms = topo["objects"]["zones"]["geometries"]
    assert ie._topo_geometry(arcs, geoms[0])["coordinates"] == [[[11, 40], [11, 41], [10, 41], [10, 40], [11, 40]]]
    assert ie._topo_geometry(arcs, geoms[1])["coordinates"] == [[[11, 41], [11, 40], [12, 40], [12, 41], [11, 41]]]
    multi = ie._topo_geometry(arcs, geoms[2])
    assert multi["type"] == "MultiPolygon" and len(multi["coordinates"]) == 2
    assert ie._topo_geometry(arcs, geoms[3]) is None


def test_topojson_without_transform_is_absolute():
    topo = {"arcs": [[[10, 40], [11, 40], [11, 41], [10, 40]]], "objects": {}}
    assert ie._topo_arcs(topo) == [[[10, 40], [11, 40], [11, 41], [10, 40]]]


def test_parse_dpc_item_shape_and_only_alert_zones(caplog):
    out = ie.parse_dpc(_topo(), VALID, "20261209_1412")
    assert [o["id"] for o in out] == ["dpc-20261209-zona-a", "dpc-20261209-zona-c"]  # B is green; D and E have no border
    a, c = out
    assert a["event"] == "Allerta arancione: idrogeologico" and a["kind"] == "idrogeologico" and a["level"] == 3
    assert a["severity"] == "Severe" and a["source"] == ie.DPC_SOURCE and a["country"] == "IT" and a["area"] == "Zona A"
    assert a["headline"] == "Allerta arancione: idrogeologico (zona Zona A)"
    assert a["description"] == "Protezione Civile, 2026-12-09, zona Zona A. idrogeologico arancione; idraulico gialla. Comuni: Alfa, Beta"
    assert a["sender"] == "Dipartimento della Protezione Civile"
    assert a["bounds"] == {"south": 40.0, "west": 10.0, "north": 41.0, "east": 11.0} and (a["lat"], a["lng"]) == (40.5, 10.5)
    assert a["geometry"]["type"] == "Polygon" and a["geometry"]["coordinates"][0][0] == [11, 40]
    assert (a["onset"], a["expires"]) == ("2026-12-09T00:00:00+01:00", "2026-12-10T00:00:00+01:00")
    assert c["severity"] == "Extreme" and c["level"] == 4 and c["geometry"]["type"] == "MultiPolygon"
    assert c["bounds"] == {"south": 40.0, "west": 10.0, "north": 41.0, "east": 12.0}
    assert "Zona D" in caplog.text and "Zona E" in caplog.text  # the two broken zones are named, not silently dropped


def test_parse_dpc_lists_every_risk_at_the_top_level_and_cuts_the_description():
    topo = _topo()
    zone = topo["objects"]["zones"]["geometries"][0]
    zone["properties"].update({"Per rischio idraulico": "Moderata / ALLERTA ARANCIONE", "Comuni": [f"Comune{n}" for n in range(200)]})
    a = ie.parse_dpc(topo, VALID, "x")[0]
    assert a["kind"] == "idrogeologico, idraulico" and a["event"] == "Allerta arancione: idrogeologico, idraulico"
    assert len(a["description"]) == 300 and a["description"].startswith("Protezione Civile, 2026-12-09, zona Zona A. idrogeologico arancione; idraulico arancione. Comuni: Comune0, ")


def test_parse_dpc_expiry_follows_the_clock_change():
    out = ie.parse_dpc(_topo(), datetime(2026, 3, 29).date(), "x")[0]  # Italy moves to summer time that night
    assert (out["onset"], out["expires"]) == ("2026-03-29T00:00:00+01:00", "2026-03-30T00:00:00+02:00")


def test_parse_dpc_green_day_is_empty_but_a_map_without_zones_is_an_error():
    topo = _topo()
    topo["objects"]["zones"]["geometries"] = topo["objects"]["zones"]["geometries"][1:2]
    assert ie.parse_dpc(topo, VALID, "x") == []
    for bad in (None, {}, {"objects": {}}, {"objects": {"z": {"geometries": []}}}):
        with pytest.raises(ValueError):
            ie.parse_dpc(bad, VALID, "x")


def test_dpc_zone_is_found_from_inside_its_box_with_a_small_radius(layers):
    latest_data["weather_alerts"] = ie.parse_dpc(_topo(), VALID, "x")
    found = _near(40.9, 10.1, 5)["weather_alerts"]
    assert [x["id"] for x in found] == ["dpc-20261209-zona-a", "dpc-20261209-zona-c"] and found[0]["distance_km"] == 0
    assert _near(45.0, 9.0, 5) == {}


# ---- fetcher (mocked network)
TODAY = datetime.now(ZoneInfo("Europe/Rome")).date()
BID = f"{TODAY:%Y%m%d}_1412"


@pytest.fixture
def dpc(monkeypatch, layers):
    """A fake DPC repo behind fetch_with_curl: the calls made, the repo state to change, a clean module state."""
    saved = dict(ie._dpc)
    ie._dpc.update(sha=None, id=None, alerts=[])
    repo = {"sha": "s1", "id": BID, "calls": [], "down": set(), "tomorrow": f"{ie.DPC_RAW}topojson/{BID}_tomorrow.json"}

    def fake(url, timeout=30, headers=None):
        repo["calls"].append(url)
        repo["ua"] = (headers or {}).get("User-Agent", "")
        if any(d in url for d in repo["down"]):
            return _resp(404)
        if url.endswith("/commits?per_page=1"):
            return _resp(200, [{"sha": repo["sha"]}])
        if url.endswith("/git/trees/master:files"):
            return _resp(200, {"tree": [{"path": "20200101_1530.json"}, {"path": repo["id"] + ".json"}, {"path": "topojson"}, {"path": "Legenda BCR vert.jpg"}], "truncated": False})
        if url == f"{ie.DPC_RAW}{repo['id']}.json":
            return _resp(200, {"type": "first", "today": {"topo_json": f"{ie.DPC_RAW}topojson/{repo['id']}_today.json"}, "tomorrow": {"topo_json": repo["tomorrow"]}})
        if url.startswith(ie.DPC_RAW + "topojson/"):
            return _resp(200, _topo())
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(ie, "fetch_with_curl", fake)
    yield repo
    ie._dpc.clear()
    ie._dpc.update(saved)


def _ids():
    return [a["id"] for a in latest_data["weather_alerts"]]


def test_dpc_fetch_reads_today_and_tomorrow_and_keeps_the_other_sources(dpc, layers):
    latest_data["weather_alerts"] = [{"id": "nws-1", "event": "Tornado Warning"}, {"id": "meteoalarm-k", "source": "MeteoAlarm"}]
    ie.fetch_dpc_bulletin()
    tomorrow = TODAY + timedelta(days=1)
    assert _ids() == ["nws-1", "meteoalarm-k", f"dpc-{TODAY:%Y%m%d}-zona-a", f"dpc-{TODAY:%Y%m%d}-zona-c", f"dpc-{tomorrow:%Y%m%d}-zona-a", f"dpc-{tomorrow:%Y%m%d}-zona-c"]
    assert [u.rsplit("/", 1)[-1] for u in dpc["calls"]] == ["commits?per_page=1", "master:files", f"{BID}.json", f"{BID}_today.json", f"{BID}_tomorrow.json"]
    assert "dpc-bulletin" in dpc["ua"] and layers == [("weather_alerts",)]


def test_dpc_fetch_looks_at_the_maps_only_when_the_repo_moved(dpc, layers):
    ie.fetch_dpc_bulletin()
    before = _ids()
    dpc["calls"].clear()
    ie.fetch_dpc_bulletin()  # nothing new: one small call, same items, stamp still moves
    assert [u.rsplit("/", 1)[-1] for u in dpc["calls"]] == ["commits?per_page=1"] and _ids() == before and len(layers) == 2
    dpc["calls"].clear()
    dpc["sha"] = "s2"  # a commit that is not a new bulletin (a preview picture): listing read, no map
    ie.fetch_dpc_bulletin()
    assert [u.rsplit("/", 1)[-1] for u in dpc["calls"]] == ["commits?per_page=1", "master:files"] and _ids() == before
    dpc["calls"].clear()
    dpc["id"], dpc["sha"] = f"{TODAY:%Y%m%d}_1600", "s3"  # a corrected bulletin: read again
    ie.fetch_dpc_bulletin()
    assert len(dpc["calls"]) == 5 and ie._dpc["id"] == f"{TODAY:%Y%m%d}_1600"


def test_dpc_fetch_failure_keeps_the_layer_and_looks_again_next_time(dpc, layers):
    before = [{"id": "dpc-old", "source": ie.DPC_SOURCE, "expires": "2999-01-01T00:00:00+00:00"}]
    latest_data["weather_alerts"] = list(before)
    for down in ("commits", "master:files", f"{BID}.json", f"{BID}_tomorrow.json"):
        dpc["down"] = {down}
        ie.fetch_dpc_bulletin()
        assert latest_data["weather_alerts"] == before and layers == [] and ie._dpc["sha"] is None
    dpc["down"] = set()
    ie.fetch_dpc_bulletin()  # the half-published repo is complete now
    assert len(latest_data["weather_alerts"]) == 4 and ie._dpc["sha"] == "s1" and layers == [("weather_alerts",)]


def test_dpc_fetch_takes_the_newest_bulletin_whatever_the_listing_order(dpc, layers, monkeypatch):
    real = ie.fetch_with_curl
    tree = _resp(200, {"tree": [{"path": f"{BID}.json"}, {"path": "20200101_1530.json"}]})  # newest first
    monkeypatch.setattr(ie, "fetch_with_curl", lambda url, **k: tree if url.endswith("/git/trees/master:files") else real(url, **k))
    ie.fetch_dpc_bulletin()
    assert ie._dpc["id"] == BID and len(_ids()) == 4


def test_dpc_fetch_an_answer_that_is_not_a_200_is_refused_even_with_a_valid_body(dpc, layers, monkeypatch, caplog):
    monkeypatch.setattr(ie, "fetch_with_curl", lambda url, **k: _resp(403, [{"sha": "s9"}]))
    ie.fetch_dpc_bulletin()
    assert "HTTP 403" in caplog.text and ie._dpc["sha"] is None and layers == []


def test_dpc_fetch_ignores_a_map_outside_the_dpc_repo(dpc, layers):
    dpc["tomorrow"] = "https://example.invalid/evil.json"
    ie.fetch_dpc_bulletin()
    assert not any("example.invalid" in u for u in dpc["calls"])
    assert _ids() == [f"dpc-{TODAY:%Y%m%d}-zona-a", f"dpc-{TODAY:%Y%m%d}-zona-c"]


def test_dpc_fetch_with_no_map_in_the_index_is_an_error(dpc, layers, monkeypatch):
    real = ie.fetch_with_curl
    monkeypatch.setattr(ie, "fetch_with_curl", lambda url, **k: _resp(200, {"today": {}}) if url.endswith(f"{BID}.json") else real(url, **k))
    ie.fetch_dpc_bulletin()
    assert latest_data["weather_alerts"] == [] and layers == [] and ie._dpc["id"] is None


def test_dpc_fetch_drops_what_has_expired_without_a_new_bulletin(dpc, layers):
    ie.fetch_dpc_bulletin()
    for a in ie._dpc["alerts"]:
        if a["id"].startswith(f"dpc-{TODAY:%Y%m%d}"):
            a["expires"] = "2020-01-01T00:00:00+01:00"  # yesterday's map: tomorrow's date has come
    ie.fetch_dpc_bulletin()
    assert all(i.startswith(f"dpc-{(TODAY + timedelta(days=1)):%Y%m%d}") for i in _ids()) and len(_ids()) == 2


def test_dpc_fetch_green_bulletin_clears_old_dpc_items_only(dpc, layers, monkeypatch):
    latest_data["weather_alerts"] = [{"id": "nws-1"}, {"id": "dpc-old", "source": ie.DPC_SOURCE}]
    monkeypatch.setattr(ie, "parse_dpc", lambda *a: [])
    ie.fetch_dpc_bulletin()
    assert _ids() == ["nws-1"] and layers == [("weather_alerts",)]


def test_dpc_fetch_skipped_when_layer_off(monkeypatch, dpc):
    monkeypatch.setattr("services.fetchers._store.is_any_active", lambda *a: False)
    ie.fetch_dpc_bulletin()
    assert dpc["calls"] == []


def test_dpc_fetch_survives_a_payload_of_the_wrong_shape(dpc, layers, monkeypatch):
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(200, ["not", "a", "dict"]))
    ie.fetch_dpc_bulletin()
    assert latest_data["weather_alerts"] == [] and layers == []


def test_nws_refresh_keeps_dpc_items(monkeypatch, layers):
    nws = {"features": [{"properties": {"id": "nws-2", "event": "Flood Warning", "severity": "Severe"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}]}
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, nws))
    latest_data["weather_alerts"] = [{"id": "nws-old"}, {"id": "dpc-k", "source": ie.DPC_SOURCE}, {"id": "meteoalarm-k", "source": "MeteoAlarm"}]
    earth_observation.fetch_weather_alerts()
    assert _ids() == ["nws-2", "meteoalarm-k", "dpc-k"]
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(500))
    earth_observation.fetch_weather_alerts()
    assert _ids() == ["meteoalarm-k", "dpc-k"]


def test_meteoalarm_refresh_keeps_dpc_items(monkeypatch, layers):
    monkeypatch.setattr(ie, "fetch_with_curl", lambda *a, **k: _resp(200, {"warnings": [_warning("IT.9", expires=_future())]}))
    latest_data["weather_alerts"] = [{"id": "dpc-k", "source": ie.DPC_SOURCE}]
    ie.fetch_meteoalarm_italy()
    assert _ids() == ["dpc-k", "meteoalarm-IT.9-lombardia"]


def test_dpc_is_wired_in_the_scheduler_and_the_registry():
    from services import data_fetcher
    from services.api_settings import API_REGISTRY

    src = inspect.getsource(data_fetcher)
    assert 'fetch_dpc_bulletin, "fetch_dpc_bulletin"' in src and 'id="dpc_bulletin"' in src
    entry = {a["id"]: a for a in API_REGISTRY}["dpc_bulletin"]
    assert entry["env_key"] is None and "CC BY 4.0" in entry["description"] and "pcm-dpc" in entry["url"]

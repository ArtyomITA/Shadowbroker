"""T37: Italian emergency feeds (INGV earthquakes, MeteoAlarm Italy), mocked: no network."""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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


def test_usgs_refresh_without_ingv_items_is_unchanged(monkeypatch, layers):
    usgs = {"features": [{"id": "a", "properties": {"mag": 3.0, "place": "p"}, "geometry": {"coordinates": [1.0, 2.0, 3]}}]}
    monkeypatch.setattr(earth_observation, "fetch_with_curl", lambda *a, **k: _resp(200, usgs))
    earth_observation.fetch_earthquakes()
    assert latest_data["earthquakes"] == [{"id": "a", "mag": 3.0, "lat": 2.0, "lng": 1.0, "place": "p"}]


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

"""brief_area: compact, context:false (CONTRATTI-COMANDI.md, difetto 8: 12900 caratteri su 14100 sono livelli del mondo intero)."""

import json

import pytest

from services.openclaw_channel import _dispatch_command


@pytest.fixture
def telemetry(monkeypatch):
    import services.telemetry as telemetry

    calls = []
    slice_ = {
        "version": 4, "layer_versions": {"earthquakes": 3}, "changed": True,
        "layers": {"earthquakes": [{"id": "q1", "mag": 5.0, "lat": -17.1496, "lng": -172.6446, "place": "Tonga"}]},
        "requested_layers": ["earthquakes"], "missing_layers": [], "available_layers": ["x"] * 40,
        "truncated": {"earthquakes": 39},
    }

    def fake_slice(**kwargs):
        calls.append(kwargs)
        return slice_

    monkeypatch.setattr(telemetry, "entities_near", lambda **kw: {
        "results": [{"id": "s1", "label": "", "lat": 50.123456, "lng": 30.654321, "note": None}], "version": 4, "truncated": False})
    monkeypatch.setattr(telemetry, "search_news", lambda **kw: {
        "results": [{"source_layer": "news", "title": "T", "summary": "", "link": "https://example.org/a"}], "version": 4, "truncated": False})
    monkeypatch.setattr(telemetry, "get_layer_slice", fake_slice)
    return {"slice": slice_, "calls": calls}


def _brief(**extra):
    return _dispatch_command("brief_area", {"lat": 50.45, "lng": 30.52, "query": "kyiv", **extra})


def test_default_answer_is_unchanged(telemetry):
    out = _brief()
    assert "format" not in out
    data = out["data"]
    assert list(data) == ["center", "radius_km", "nearby", "topic_news", "context_layers"]
    assert data["context_layers"] is telemetry["slice"]
    assert data["nearby"]["results"][0]["label"] == "" and data["nearby"]["results"][0]["note"] is None
    assert telemetry["calls"][0]["limit_per_layer"] == 10


def test_compact_drops_bookkeeping_and_empty_fields(telemetry):
    out = _brief(compact=True)
    assert out["format"] == "compressed_v1"
    data = out["data"]
    assert data["nearby"]["results"] == [{"id": "s1", "lat": 50.123, "lng": 30.654}]
    assert data["topic_news"]["results"][0] == {"source_layer": "news", "title": "T", "link": "https://example.org/a"}
    context = data["context_layers"]
    assert not {"available_layers", "layer_versions", "requested_layers"} & set(context)
    assert set(context) == {"version", "changed", "layers", "missing_layers", "truncated"}
    assert context["layers"]["earthquakes"][0]["mag"] == 5.0
    assert "available_layers" in telemetry["slice"]  # il dato condiviso non viene toccato


def test_context_false_leaves_the_world_layers_out(telemetry):
    out = _brief(context=False)
    assert "context_layers" not in out["data"] and telemetry["calls"] == []
    assert out["data"]["center"] == {"lat": 50.45, "lng": 30.52}
    compact = _brief(context=False, compact=True)
    assert set(compact["data"]) == {"center", "radius_km", "nearby", "topic_news"}
    assert len(json.dumps(compact)) < 400


@pytest.mark.parametrize("value", ["false", "no", "0", 0])
def test_context_off_spellings(telemetry, value):
    assert "context_layers" not in _brief(context=value)["data"]


def test_context_true_and_context_limit(telemetry):
    out = _brief(context=True, context_limit=3)
    assert "context_layers" in out["data"] and telemetry["calls"][0]["limit_per_layer"] == 3


def test_lat_lng_still_required(telemetry):
    assert _dispatch_command("brief_area", {"lat": 50.45}) == {"ok": False, "detail": "lat and lng required"}

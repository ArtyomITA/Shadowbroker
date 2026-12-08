"""search_telemetry compatto (CONTRATTI-COMANDI.md, difetto 6: il compatto costava quanto il pieno)."""

import json

import pytest

from services.openclaw_channel import _dispatch_command


def _hit(i):
    return {
        "source_layer": "cctv", "group": "surveillance", "label": f"SR 900 at MP {i}: Boeing Access Rd",
        "summary": "NULL", "type": "NULL", "id": f"WSDOT-{i}", "score": 270, "matched_tokens": ["boeing"],
        "confidence": 0.99, "lat": 47.5123456, "lng": -122.2812345, "time": "",
    }


@pytest.fixture
def full(monkeypatch):
    import services.telemetry as telemetry

    hits = [_hit(i) for i in range(3)]
    payload = {
        "results": hits,
        "groups": [{"group": "surveillance", "count": 3, "results": [dict(h) for h in hits]}],
        "version": 9,
        "truncated": True,
        "searched_layers": [f"layer{i}" for i in range(38)],
    }
    monkeypatch.setattr(telemetry, "search_telemetry", lambda **kwargs: payload)
    return payload


def _ask(**extra):
    return _dispatch_command("search_telemetry", {"query": "Boeing", "confirm_expensive": True, **extra})


def test_full_answer_is_unchanged(full):
    out = _ask()
    assert out == {"ok": True, "data": full}


def test_compact_drops_groups_searched_layers_and_null_text(full):
    out = _ask(compact=True)
    assert out["format"] == "compressed_v1"
    data = out["data"]
    assert set(data) == {"results", "version", "truncated"}
    assert len(data["results"]) == 3
    hit = data["results"][0]
    assert "summary" not in hit and "type" not in hit and "time" not in hit
    assert hit["group"] == "surveillance" and hit["id"] == "WSDOT-0" and hit["label"].startswith("SR 900")
    assert (hit["lat"], hit["lng"]) == (47.512, -122.281)
    assert len(json.dumps(out)) < len(json.dumps({"data": full})) * 0.6


def test_compact_keeps_a_real_summary_and_a_real_type(full):
    full["results"][1]["summary"] = "Boeing Field camera"
    full["results"][1]["type"] = "camera"
    hit = _ask(compact=True)["data"]["results"][1]
    assert (hit["summary"], hit["type"]) == ("Boeing Field camera", "camera")


def test_format_compact_works_like_compact_true(full):
    assert _ask(format="compact") == _ask(compact=True)


def test_compact_with_no_results(monkeypatch):
    import services.telemetry as telemetry

    monkeypatch.setattr(
        telemetry, "search_telemetry",
        lambda **kwargs: {"results": [], "version": 1, "truncated": False, "searched_layers": ["a"]},
    )
    assert _ask(compact=True)["data"] == {"results": [], "version": 1, "truncated": False}


def test_without_confirmation_the_gate_still_blocks(full):
    out = _dispatch_command("search_telemetry", {"query": "Boeing", "compact": True})
    assert out["ok"] is False and out["code"] == "expensive_command_blocked"

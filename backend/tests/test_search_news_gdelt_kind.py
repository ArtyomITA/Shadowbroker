"""search_news: le voci GDELT sono luoghi, non notizie (CONTRATTI-COMANDI.md, difetto 7)."""

import pytest

from services.openclaw_channel import _dispatch_command


@pytest.fixture
def store(monkeypatch):
    import services.telemetry as telemetry

    snap = {
        "news": [{"title": "Ukraine talks resume", "summary": "Delegations met", "source": "Reuters",
                  "link": "https://example.org/a", "lat": 50.45, "lng": 30.52, "risk_score": 3}],
        "gdelt": [{"properties": {"name": "Kyiv, Kyyiv, Misto, Ukraine", "count": 77},
                   "geometry": {"type": "Point", "coordinates": [30.5167, 50.4333]}}],
        "crowdthreat": [], "liveuamap": [], "frontlines": [], "telegram_osint": [],
    }
    monkeypatch.setattr(telemetry, "get_latest_data_subset_refs", lambda *names: snap)
    monkeypatch.setattr(telemetry, "get_data_version", lambda: 5)
    return snap


def _results(**args):
    out = _dispatch_command("search_news", {"query": "ukraine", **args})
    return out, out["data"]["results"]


def test_gdelt_entry_is_marked_as_a_place(store):
    _, results = _results()
    by_layer = {r["source_layer"]: r for r in results}
    assert by_layer["gdelt"]["kind"] == "place"
    assert by_layer["gdelt"]["risk_score"] == 77 and by_layer["gdelt"]["link"] == ""
    assert "kind" not in by_layer["news"]


def test_compact_keeps_kind_and_the_real_news_link(store):
    out, results = _results(compact=True)
    assert out["format"] == "compressed_v1"
    by_layer = {r["source_layer"]: r for r in results}
    assert by_layer["gdelt"]["kind"] == "place" and "link" not in by_layer["gdelt"] and "summary" not in by_layer["gdelt"]
    assert by_layer["news"]["link"] == "https://example.org/a" and by_layer["news"]["summary"] == "Delegations met"


def test_gdelt_can_still_be_left_out(store):
    _, results = _results(include_gdelt=False)
    assert [r["source_layer"] for r in results] == ["news"]

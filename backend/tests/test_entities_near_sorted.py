"""Vergilius, Fable S4: entities_near ordina tutto quello che sta nel raggio e solo dopo taglia."""

import services.telemetry as telemetry
from services.fetchers._store import latest_data


def test_entities_near_returns_the_nearest_and_says_when_it_cut(monkeypatch):
    monkeypatch.setattr(telemetry, "get_data_version", lambda: 7)
    monkeypatch.setitem(latest_data, "tracked_flights", [
        {"callsign": f"FAR{i}", "lat": 41.9 + 0.5 - i * 0.05, "lng": 12.5} for i in range(5)
    ] + [{"callsign": "NEAREST", "lat": 41.9, "lng": 12.5}])  # il piu' vicino e' l'ultimo della lista
    out = telemetry.entities_near(lat=41.9, lng=12.5, radius_km=200, entity_types=["tracked"], limit=2)
    assert [r["label"] for r in out["results"]] == ["NEAREST", "FAR4"]
    assert out["truncated"] is True and out["total_in_radius"] == 6
    full = telemetry.entities_near(lat=41.9, lng=12.5, radius_km=200, entity_types=["tracked"], limit=25)
    assert full["truncated"] is False and full["total_in_radius"] == 6 and len(full["results"]) == 6

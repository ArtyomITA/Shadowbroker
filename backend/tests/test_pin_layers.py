"""SB_PIN_LAYERS: a pinned layer ignores a dashboard request to switch it off."""
from __future__ import annotations

from services.fetchers._store import _data_lock, active_layers


def test_pinned_layer_stays_on(client, monkeypatch):
    monkeypatch.setenv("SB_PIN_LAYERS", "earthquakes, weather_alerts")
    with _data_lock:
        active_layers["earthquakes"] = True
        active_layers["volcanoes"] = True
    r = client.post("/api/layers", json={"layers": {"earthquakes": False, "volcanoes": False}})
    assert r.status_code == 200
    assert active_layers["earthquakes"] is True  # pinned: refused
    assert active_layers["volcanoes"] is False  # not pinned: applied
    with _data_lock:
        active_layers["volcanoes"] = True

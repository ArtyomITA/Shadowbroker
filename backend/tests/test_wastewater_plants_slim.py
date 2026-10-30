from services.fetchers import wastewater as ww

PLANTS = [
    {
        "id": "p1",
        "name": "Plant One",
        "site_name": "Site One",
        "city": "Rome",
        "state": "LZ",
        "country": "IT",
        "sewershed_pop": 1200,
        "point": {"type": "Point", "coordinates": [12.5, 41.9, 0]},
        "samples_blob": [{"x": list(range(50))} for _ in range(20)],
    },
    {"uuid": "u2", "name": "Plant Two", "point": {"coordinates": [-0.1, 51.5]}, "extra": {"a": 1}},
    {"id": "nopoint", "name": "No point"},
    {"id": "short", "point": {"coordinates": [1.0]}},
    {"id": "nullpoint", "point": None},
]


class _Resp:
    status_code = 200

    def json(self):
        return {"plants": PLANTS}


def _run(monkeypatch):
    monkeypatch.setattr(ww, "_plants_cache", [])
    monkeypatch.setattr(ww, "_plants_cache_ts", 0)
    monkeypatch.setitem(ww.latest_data, "wastewater", [])
    monkeypatch.setattr(ww, "_mark_fresh", lambda *a, **k: None)
    monkeypatch.setattr(ww, "fetch_with_curl", lambda *a, **k: _Resp())
    monkeypatch.setattr(ww, "_fetch_plant_latest", lambda pid: None)
    monkeypatch.setattr("services.fetchers._store.is_any_active", lambda *a, **k: True)
    ww.fetch_wastewater.__wrapped__() if hasattr(ww.fetch_wastewater, "__wrapped__") else ww.fetch_wastewater()
    return ww.latest_data["wastewater"]


def test_cache_keeps_only_used_fields_and_all_plants(monkeypatch):
    nodes = _run(monkeypatch)
    assert len(ww._plants_cache) == len(PLANTS)
    assert "samples_blob" not in ww._plants_cache[0] and "extra" not in ww._plants_cache[1]
    assert ww._plants_cache[0]["point"]["coordinates"] == [12.5, 41.9]
    assert [n["id"] for n in nodes] == ["p1", "u2"]


def test_node_fields_same_as_full_plant(monkeypatch):
    p1 = _run(monkeypatch)[0]
    assert (p1["name"], p1["site_name"], p1["city"], p1["state"], p1["country"], p1["population"]) == (
        "Plant One", "Site One", "Rome", "LZ", "IT", 1200)
    assert (p1["lat"], p1["lng"]) == (41.9, 12.5)
    u2 = ww.latest_data["wastewater"][1]
    assert (u2["country"], u2["population"], u2["lat"], u2["lng"]) == ("US", None, 51.5, -0.1)

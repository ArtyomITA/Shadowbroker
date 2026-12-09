"""Top GT alerts ranking and coordinate filtering."""

from __future__ import annotations

from analytics.gt_alerts import parse_heatmap_alerts, top_gt_alerts


def test_parse_heatmap_filters_invalid_coords() -> None:
    heatmap = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "region": "ukraine",
                    "risk": 0.55,
                    "conflict": 0.62,
                    "financial": 0.15,
                    "unrest": 0.2,
                },
                "geometry": {"type": "Point", "coordinates": [31.0, 48.0]},
            },
            {
                "type": "Feature",
                "properties": {"region": "no_coords", "risk": 0.9},
                "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
            },
            {
                "type": "Feature",
                "properties": {"region": "global", "risk": 0.99},
                "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
            },
        ],
    }
    alerts, plotted = parse_heatmap_alerts(heatmap, limit=5)
    assert plotted == 1
    assert len(alerts) == 1
    assert alerts[0]["region"] == "ukraine"
    assert alerts[0]["lat"] == 48.0
    assert alerts[0]["lng"] == 31.0


def _ranked_heatmap(n: int) -> dict:
    """n regions, region r1 the riskiest ... rN the least."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"region": f"r{i}", "risk": round(1.0 - i / 10, 2)},
                "geometry": {"type": "Point", "coordinates": [10.0 + i, 40.0 + i]},
            }
            for i in range(1, n + 1)
        ],
    }


def _with_engine(monkeypatch, heatmap: dict) -> None:
    import threading

    class Engine:
        _lock = threading.Lock()
        _regions = {"x": 1}

        def get_risk_heatmap(self):
            return heatmap

    monkeypatch.setattr("analytics.gt_alerts.get_gt_engine", lambda: Engine())


def test_offset_gives_the_next_ranked_alerts_in_the_same_order() -> None:
    heatmap = _ranked_heatmap(5)
    first, plotted = parse_heatmap_alerts(heatmap, limit=2)
    second, _ = parse_heatmap_alerts(heatmap, limit=2, offset=2)
    last, _ = parse_heatmap_alerts(heatmap, limit=2, offset=4)
    assert plotted == 5
    assert [a["region"] for a in first + second + last] == ["r1", "r2", "r3", "r4", "r5"]
    assert parse_heatmap_alerts(heatmap, limit=2, offset=-3)[0] == first
    assert parse_heatmap_alerts(heatmap, limit=2, offset=99)[0] == []


def test_top_alerts_says_how_many_are_left_out_and_how_to_get_them(monkeypatch) -> None:
    _with_engine(monkeypatch, _ranked_heatmap(5))
    page = top_gt_alerts(limit=2)
    assert [a["region"] for a in page["alerts"]] == ["r1", "r2"]
    assert (page["offset"], page["shown"], page["left_out"], page["plotted_regions"]) == (0, 2, 3, 5)
    assert "3 more ranked region(s) are not shown" in page["note"] and "offset=2" in page["note"]
    page = top_gt_alerts(limit=2, offset=2)
    assert [a["region"] for a in page["alerts"]] == ["r3", "r4"]
    assert (page["offset"], page["shown"], page["left_out"]) == (2, 2, 1)
    assert "1 more ranked region(s) are not shown" in page["note"] and "offset=4" in page["note"]
    page = top_gt_alerts(limit=2, offset=4)
    assert [a["region"] for a in page["alerts"]] == ["r5"]
    assert (page["shown"], page["left_out"]) == (1, 0)
    assert "not shown" not in page["note"]
    page = top_gt_alerts(limit=2, offset=99)
    assert (page["alerts"], page["shown"], page["left_out"]) == ([], 0, 0)
    assert top_gt_alerts(limit=2, offset=-4)["offset"] == 0
    everything = top_gt_alerts(limit=25)
    assert (everything["shown"], everything["left_out"]) == (5, 0) and "not shown" not in everything["note"]


def test_region_label_formats_coordinates() -> None:
    from analytics.gt_alerts import _region_label

    assert "48.00" in _region_label("48.00,31.17")
    assert _region_label("ukraine") == "ukraine"


def test_top_gt_alerts_disabled(monkeypatch) -> None:
    monkeypatch.delenv("GT_ANALYTICS_ENABLED", raising=False)
    from analytics.integration import reset_gt_engine

    reset_gt_engine()
    report = top_gt_alerts(limit=3)
    assert report["alerts"] == []



def test_http_alerts_route_passes_the_offset_it_promises(monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import analytics as route

    asked = []
    monkeypatch.setattr(route, "gt_analytics_enabled", lambda: True)
    monkeypatch.setattr(route, "top_gt_alerts", lambda **kw: asked.append(kw) or {"alerts": [], "offset": kw["offset"]})
    app = FastAPI()
    app.state.limiter = route.limiter
    app.include_router(route.router)
    client = TestClient(app)
    out = client.get("/api/analytics/alerts", params={"limit": 3, "offset": 3}).json()
    assert asked[-1] == {"limit": 3, "offset": 3} and out["offset"] == 3 and out["enabled"] is True
    client.get("/api/analytics/alerts", params={"limit": 99, "offset": -4})
    assert asked[-1] == {"limit": 25, "offset": 0}  # i tetti di prima restano: 25 per pagina, offset mai negativo
    client.get("/api/analytics/alerts")
    assert asked[-1] == {"limit": 8, "offset": 0}

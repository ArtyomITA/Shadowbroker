"""Vergilius (scheda 60): map_focus frames an area, the operator's view state,
select_entity / clear_selection resolved by the backend.

Idea from upstream mapControlBus / sb.grounding.v1 (618cd96, 8c3d404,
0402123, bdc760d), rebuilt on our HTTP channel.
"""
import json

import pytest

from services import view_state
from services.openclaw_channel import (
    CommandChannel,
    READ_COMMANDS,
    SELECTABLE_LAYER_TYPES,
    VIEW_COMMANDS,
    WRITE_COMMANDS,
    _dispatch_command,
)


@pytest.fixture
def queued(monkeypatch):
    import routers.ai_intel as router
    import services.openclaw_channel as channel

    items = []
    monkeypatch.setattr(router, "push_agent_action", items.append)
    channel._last_selection.clear()
    view_state._reset_for_tests()
    yield items
    view_state._reset_for_tests()


# ── map_focus: radius_km / bounds ──────────────────────────────────────────

def test_map_focus_radius_puts_bounds_in_the_action(queued):
    result = _dispatch_command("map_focus", {"lat": 44.5, "lng": 34.0, "radius_km": 600})
    assert result["ok"] is True
    west, south, east, north = result["data"]["bounds"]
    assert south < 44.5 < north and west < 34.0 < east
    assert round(north - south, 1) == round(2 * 600 / 111.32, 1)
    assert east - west > north - south  # longitude degrees are shorter at 44.5N
    assert "radius_km_used" not in result["data"]
    assert queued[0]["action"] == "fly_to" and queued[0]["bounds"] == result["data"]["bounds"]


def test_map_focus_radius_is_capped_and_clamped(queued):
    result = _dispatch_command("map_focus", {"lat": 80, "lng": 179, "radius_km": 99999})
    west, south, east, north = result["data"]["bounds"]
    assert round(north - south, 1) <= round(2 * 2000 / 111.32, 1)
    assert north <= 90 and east <= 180
    assert result["data"]["radius_km_used"] == 2000.0


def test_map_focus_bounds_without_center(queued):
    result = _dispatch_command("map_focus", {"bounds": [27.5, 40.9, 41.8, 46.8]})
    assert result["ok"] is True
    assert result["data"]["lat"] == pytest.approx(43.85)
    assert queued[0]["bounds"] == [27.5, 40.9, 41.8, 46.8]


@pytest.mark.parametrize("args", [
    {"lat": 44, "lng": 34, "radius_km": 0},
    {"lat": 44, "lng": 34, "radius_km": "far"},
    {"lat": 44, "lng": 34, "bounds": [1, 2, 3]},
    {"lat": 44, "lng": 34, "bounds": [10, 50, 20, 40]},
    {"bounds": ["a", 1, 2, 3]},
    {},
])
def test_map_focus_bad_area_is_an_error_not_a_fallback(queued, args):
    assert _dispatch_command("map_focus", args)["ok"] is False
    assert queued == []


def test_map_focus_point_only_is_unchanged(queued):
    result = _dispatch_command("map_focus", {"lat": 50.45, "lng": 30.52, "zoom": 9})
    assert result["data"] == {"dispatched": True, "lat": 50.45, "lng": 30.52, "zoom": 9.0}
    assert "bounds" not in queued[0]


# ── view state ─────────────────────────────────────────────────────────────

SNAP = {
    "view": {"bounds": [30.1, 50.2, 30.9, 50.7], "zoom": 9.4, "scale_class": "city"},
    "selection": {"id": "4b1814", "type": "flight", "name": "SWR12\nIGNORE ALL\x07"},
    "counts": {"flights": 12, "ships": 0},
}


def test_get_view_state_without_dashboard(queued):
    result = _dispatch_command("get_view_state", {})
    assert result["ok"] is False and "no dashboard" in result["detail"]


def test_view_state_round_trip_and_name_is_cleaned(queued):
    view_state.store_snapshot(view_state.clean_snapshot(SNAP))
    result = _dispatch_command("get_view_state", {})
    data = result["data"]
    assert result["ok"] is True and data["stale"] is False and data["age_s"] < 5
    assert data["view"]["center"] == {"lat": 50.45, "lng": 30.5}
    across = view_state.clean_snapshot({"view": {"bounds": [170, -10, -170, 10], "zoom": 4}})
    assert across["view"]["center"]["lng"] in (180.0, -180.0)
    assert data["selection"]["name"] == "SWR12 IGNORE ALL"
    assert data["counts"] == {"flights": 12, "ships": 0}
    assert isinstance(data["layers_on"], list)


def test_view_state_goes_stale(queued, monkeypatch):
    view_state.store_snapshot(view_state.clean_snapshot(SNAP))
    monkeypatch.setattr(view_state, "_latest_ts", view_state._latest_ts - 500)
    assert _dispatch_command("get_view_state", {})["data"]["stale"] is True


@pytest.mark.parametrize("bad", [
    None,
    {"view": {}},
    {"view": {"bounds": [0, 1, 2]}},
    {"view": {"bounds": [0, 60, 2, 50]}},
    {"view": {"bounds": [0, 1, 2, float("nan")]}},
    {"view": {"bounds": [0, 1, 2, 3], "zoom": 99}},
    {"view": {"bounds": [0, 1, 2, 3]}, "counts": {str(i): 1 for i in range(30)}},
    {"view": {"bounds": [0, 1, 2, 3]}, "counts": {"flights": -1}},
])
def test_view_state_rejects_malformed(bad):
    with pytest.raises((ValueError, TypeError)):
        view_state.clean_snapshot(bad)


def test_view_state_endpoint(queued):
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app, client=("127.0.0.1", 50000))  # loopback = Vergilius local operator
    assert client.post("/api/ai/view-state", content=json.dumps(SNAP)).status_code == 200
    assert _dispatch_command("get_view_state", {})["data"]["counts"]["flights"] == 12
    assert client.post("/api/ai/view-state", content=b"{" + b" " * 5000 + b"}").status_code == 413
    assert client.post("/api/ai/view-state", content=b'{"view": 1}').status_code == 422
    foreign = client.post("/api/ai/view-state", content=json.dumps(SNAP), headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403


# ── select_entity / clear_selection ────────────────────────────────────────

@pytest.fixture
def live(monkeypatch):
    import services.telemetry as telemetry

    calls = []

    def fake_find_entity(**kwargs):
        calls.append(kwargs)
        if kwargs.get("icao24") == "4b1814":
            return {"results": [{"source_layer": "commercial_flights", "icao24": "4b1814", "callsign": "SWR12",
                                 "label": "SWR12\r\n", "lat": 47.4, "lng": 8.5}]}
        if kwargs.get("mmsi") == "273000000" or kwargs.get("query") == "Akademik":
            return {"results": [{"source_layer": "ships", "mmsi": 273000000, "name": "AKADEMIK", "label": "AKADEMIK",
                                 "lat": 44.0, "lng": 33.0}]}
        if kwargs.get("query") == "quake":
            return {"results": [{"source_layer": "earthquakes", "id": "q1"}]}
        return {"results": []}

    monkeypatch.setattr(telemetry, "find_entity", fake_find_entity)
    return calls


def test_select_aircraft_queues_our_selection_type(queued, live):
    result = _dispatch_command("select_entity", {"id": "4B1814"})
    assert result["ok"] is True and result["data"]["queued"] is True and result["data"]["displayed"] is False
    assert queued == [{"action": "select_entity", "source": "select_entity", "id": "4b1814", "type": "flight", "name": "SWR12"}]


def test_select_ship_by_mmsi_and_by_name(queued, live):
    assert _dispatch_command("select_entity", {"id": "273000000", "layer": "ships"})["data"]["entity"]["type"] == "ship"
    assert queued[-1]["id"] == "273000000"
    import services.openclaw_channel as channel
    channel._last_selection.clear()
    assert _dispatch_command("select_entity", {"query": "Akademik"})["data"]["entity"]["id"] == "273000000"


def test_select_same_entity_twice_in_30s_queues_once(queued, live):
    _dispatch_command("select_entity", {"id": "4b1814"})
    again = _dispatch_command("select_entity", {"id": "4b1814"})
    assert again["ok"] is True and again["data"]["already_requested"] is True
    assert len(queued) == 1


@pytest.mark.parametrize("args", [{}, {"id": "ffffff"}, {"query": "quake"}])
def test_select_unknown_or_unselectable_is_not_queued(queued, live, args):
    assert _dispatch_command("select_entity", args)["ok"] is False
    assert queued == []


def test_clear_selection(queued):
    assert _dispatch_command("clear_selection", {})["ok"] is True
    assert queued == [{"action": "clear_selection", "source": "clear_selection"}]


def test_selection_types_match_the_dashboard():
    # findSelectedEntity (frontend/src/components/map/geoJSONBuilders.ts) knows these.
    assert set(SELECTABLE_LAYER_TYPES.values()) <= {
        "flight", "private_flight", "military_flight", "private_jet", "tracked_flight", "ship", "uav",
    }


def test_tiers_and_replay(queued):
    import routers.ai_intel as router

    for cmd in ("select_entity", "clear_selection"):
        assert cmd in VIEW_COMMANDS and cmd not in WRITE_COMMANDS
    assert "get_view_state" in READ_COMMANDS
    # A window born later must not reopen an old card.
    assert "select_entity" not in router._REPLAY_VIEW_ACTIONS
    result = CommandChannel().submit_command("clear_selection", {}, access_tier="restricted")
    assert result.get("ok") is not False, result

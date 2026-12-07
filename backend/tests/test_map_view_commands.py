"""Vergilius (scheda 60): map_focus frames an area, the operator's view state,
select_entity / clear_selection resolved by the backend.

Idea from upstream mapControlBus / sb.grounding.v1 (618cd96, 8c3d404,
0402123, bdc760d), rebuilt on our HTTP channel.
"""

import pytest

from services.openclaw_channel import (
    _dispatch_command,
)


@pytest.fixture
def queued(monkeypatch):
    import routers.ai_intel as router

    items = []
    monkeypatch.setattr(router, "push_agent_action", items.append)
    yield items


# ── map_focus: radius_km / bounds ──────────────────────────────────────────

def test_map_focus_radius_puts_bounds_in_the_action(queued):
    result = _dispatch_command("map_focus", {"lat": 44.5, "lng": 34.0, "radius_km": 600})
    assert result["ok"] is True
    west, south, east, north = result["data"]["bounds"]
    assert south < 44.5 < north and west < 34.0 < east
    assert round(north - south, 1) == round(2 * 600 / 111.32, 1)
    assert east - west > north - south  # longitude degrees are shorter at 44.5N
    assert queued[0]["action"] == "fly_to" and queued[0]["bounds"] == result["data"]["bounds"]


def test_map_focus_radius_is_capped_and_clamped(queued):
    result = _dispatch_command("map_focus", {"lat": 80, "lng": 179, "radius_km": 99999})
    west, south, east, north = result["data"]["bounds"]
    assert round(north - south, 1) <= round(2 * 2000 / 111.32, 1)
    assert north <= 90 and east <= 180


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

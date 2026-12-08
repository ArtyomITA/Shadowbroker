"""get_prediction_markets: an empty list must say whether the collection is off or just empty."""

from __future__ import annotations

from unittest.mock import patch

from services.openclaw_channel import _dispatch_command

_ITEM = {
    "title": "Will X happen by June?",
    "polymarket_pct": 40.0,
    "kalshi_pct": 44.0,
    "consensus_pct": 42.0,
    "delta_pct": 1.5,
    "volume": 1000.0,
    "category": "Politics",
    "sources": [{"name": "POLY", "pct": 40.0}, {"name": "KALSHI", "pct": 44.0}],
    "outcomes": [],
}


def _read(slow, enabled):
    with patch("services.telemetry.get_cached_slow_telemetry_refs", return_value=slow), patch(
        "services.prediction_markets_settings.prediction_markets_fetch_enabled", return_value=enabled
    ):
        return _dispatch_command("get_prediction_markets", {})


def test_off_and_empty_says_off():
    for slow in ({"prediction_markets": []}, {}, None):
        result = _read(slow, False)
        assert result["ok"] is True and result["data"] == []
        assert result["enabled"] is False
        assert "switched off by the operator" in result["note"]


def test_on_and_empty_says_empty_not_off():
    result = _read({"prediction_markets": []}, True)
    assert result["data"] == [] and result["enabled"] is True
    assert result["note"] == "prediction markets are loaded but empty"


def test_with_markets_the_list_is_untouched_and_has_no_note():
    for enabled in (True, False):  # a stale list after switching off still shows what is there
        result = _read({"prediction_markets": [_ITEM]}, enabled)
        assert result["data"] == [_ITEM]
        assert result["enabled"] is enabled
        assert "note" not in result

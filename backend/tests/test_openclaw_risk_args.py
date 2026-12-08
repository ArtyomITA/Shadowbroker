"""Risk commands of the channel: bad numbers get a plain answer, top alerts are bounded, disabled says why."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from analytics.integration import reset_gt_engine
from services.openclaw_channel import _dispatch_command


@pytest.fixture
def gt_on(monkeypatch):
    monkeypatch.setenv("GT_ANALYTICS_ENABLED", "true")
    reset_gt_engine()
    yield
    reset_gt_engine()


def _backtest(args):
    report = MagicMock()
    report.to_dict.return_value = {"accuracy": 1.0, "cases": [{"id": 1}]}
    with patch("analytics.backtest.run_historical_backtest", return_value=report) as run:
        return _dispatch_command("gt_backtest", args), run


def test_backtest_text_instead_of_a_number_is_a_plain_error(gt_on):
    for key in ("alert_threshold", "target_confidence"):
        for bad in ("abc", [0.2], {"a": 1}):
            result, run = _backtest({key: bad})
            assert result == {"ok": False, "detail": f"{key} must be a number"}
            run.assert_not_called()


def test_backtest_numbers_outside_zero_one_are_refused(gt_on):
    for key in ("alert_threshold", "target_confidence"):
        for bad in (5, -0.1, 1.01, "7", float("nan")):
            result, run = _backtest({key: bad})
            assert result == {"ok": False, "detail": f"{key} must be between 0 and 1"}, (key, bad)
            run.assert_not_called()


def test_backtest_good_numbers_still_reach_the_engine(gt_on):
    result, run = _backtest({"alert_threshold": "0.3", "target_confidence": 0.9})
    assert result["ok"] is True and result["data"]["recommended_alert_threshold"] == 0.3
    assert run.call_args.kwargs["alert_threshold"] == 0.3
    assert run.call_args.kwargs["target_confidence"] == 0.9
    for edge in (0, 1, 0.0, 1.0):
        assert _backtest({"alert_threshold": edge})[0]["ok"] is True
    result, run = _backtest({})
    assert result["ok"] is True and run.call_args.kwargs["target_confidence"] == 0.95
    assert "cases" not in result["data"]


def test_top_alerts_limit_is_bounded_like_the_http_route(gt_on):
    for asked, used in ((100000, 25), (26, 25), (25, 25), (3, 3), (0, 1), (-5, 1), ("x", 8), (None, 8)):
        args = {} if asked is None else {"limit": asked}
        with patch("analytics.gt_alerts.top_gt_alerts", return_value={"alerts": []}) as top:
            result = _dispatch_command("gt_top_alerts", args)
        assert result["ok"] is True and result["data"]["enabled"] is True
        assert top.call_args.kwargs["limit"] == used, (asked, used)


def test_top_alerts_offset_reaches_the_ranking_and_bad_values_mean_the_first_page(gt_on):
    for asked, used in ((7, 7), ("12", 12), (0, 0), (-5, 0), ("x", 0), (None, 0), ([1], 0), (float("inf"), 0)):
        args = {} if asked is None else {"offset": asked}
        with patch("analytics.gt_alerts.top_gt_alerts", return_value={"alerts": []}) as top:
            result = _dispatch_command("gt_top_alerts", args)
        assert result["ok"] is True
        assert top.call_args.kwargs["offset"] == used, (asked, used)
    with patch("analytics.gt_alerts.top_gt_alerts", return_value={"alerts": []}) as top:
        _dispatch_command("gt_top_alerts", {"limit": 3, "offset": 6})
    assert top.call_args.kwargs == {"limit": 3, "offset": 6}


def test_risk_heatmap_disabled_says_why(monkeypatch):
    monkeypatch.delenv("GT_ANALYTICS_ENABLED", raising=False)
    reset_gt_engine()
    data = _dispatch_command("gt_risk_heatmap", {})["data"]
    assert data["enabled"] is False and data["features"] == [] and data["clusters"] == []
    assert "GT_ANALYTICS_ENABLED" in data["message"]

"""gt_risk_heatmap con `top` e `compact` (CONTRATTI-COMANDI.md, difetto 9: il pieno pesa 171289 caratteri)."""

import json

import pytest

from services.openclaw_channel import _dispatch_command


def _feature(i, risk):
    return {
        "type": "Feature",
        "properties": {"region": f"r{i}", "risk": risk, "financial": 0.1, "unrest": 0.2, "conflict": 0.3,
                       "contagion": 0.15, "updates": 1, "day_scores": [0.1, 0.2, 0.3]},
        "geometry": {"type": "Point", "coordinates": [10.123456 + i, 20.654321]},
    }


@pytest.fixture
def heatmap(monkeypatch):
    monkeypatch.setenv("GT_ANALYTICS_ENABLED", "true")
    from services.fetchers import _store

    features = [_feature(i, round(0.01 * (i % 50) + 0.0001 * i, 4)) for i in range(500)]
    payload = {"enabled": True, "regions": 500, "clusters": [{"cluster_id": 0}],
               "heatmap": {"type": "FeatureCollection", "features": features, "micro_window_days": 3}}
    monkeypatch.setattr(_store, "get_latest_data_subset_refs", lambda *names: {"gt_risk": payload})
    return payload


def test_without_arguments_the_answer_is_still_the_full_one(heatmap):
    out = _dispatch_command("gt_risk_heatmap", {})
    assert out == {"ok": True, "data": heatmap}
    assert len(out["data"]["heatmap"]["features"]) == 500


def test_top_keeps_the_riskiest_regions_highest_first(heatmap):
    out = _dispatch_command("gt_risk_heatmap", {"top": 5})
    hm = out["data"]["heatmap"]
    risks = [f["properties"]["risk"] for f in hm["features"]]
    assert len(risks) == 5 and risks == sorted(risks, reverse=True)
    assert risks[0] == max(f["properties"]["risk"] for f in heatmap["heatmap"]["features"])
    assert (hm["shown"], hm["of"], hm["micro_window_days"]) == (5, 500, 3)
    assert "day_scores" in hm["features"][0]["properties"] and "format" not in out
    assert len(heatmap["heatmap"]["features"]) == 500  # il dato condiviso non viene toccato


def test_compact_defaults_to_ten_flat_regions_and_is_small(heatmap):
    out = _dispatch_command("gt_risk_heatmap", {"compact": True})
    assert out["format"] == "compressed_v1"
    features = out["data"]["heatmap"]["features"]
    assert len(features) == 10
    assert set(features[0]) == {"region", "risk", "conflict", "unrest", "financial", "contagion", "lat", "lng"}
    assert (features[0]["lat"], features[0]["lng"]) == (20.654, features[0]["lng"]) and features[0]["lng"] == round(features[0]["lng"], 3)
    assert len(json.dumps(out)) < 2000 < len(json.dumps({"data": heatmap}))
    assert out["data"]["clusters"] == [{"cluster_id": 0}]


def test_compact_with_top(heatmap):
    out = _dispatch_command("gt_risk_heatmap", {"compact": True, "top": 3})
    assert len(out["data"]["heatmap"]["features"]) == 3


@pytest.mark.parametrize("top, kept", [(0, 1), (-4, 1), (9999, 500), ("7", 7)])
def test_top_is_kept_between_1_and_500(heatmap, top, kept):
    assert len(_dispatch_command("gt_risk_heatmap", {"top": top})["data"]["heatmap"]["features"]) == kept


def test_top_must_be_a_number(heatmap):
    assert _dispatch_command("gt_risk_heatmap", {"top": "tanti"}) == {"ok": False, "detail": "top must be an integer"}

"""show_sentinel dice la verita': senza chiavi Copernicus il pannello mostra sempre il colore vero.

LEAD #772 (VERIFICA #765): il modello non deve promettere NDVI, falsi colori o umidita'.
"""

import pytest

from services.openclaw_channel import _dispatch_command


@pytest.fixture()
def pushed(monkeypatch):
    out: list[dict] = []
    monkeypatch.setattr("routers.ai_intel.push_agent_action", out.append)
    return out


def _keys(monkeypatch, on: bool):
    for name in ("SENTINEL_CLIENT_ID", "SENTINEL_CLIENT_SECRET"):
        if on:
            monkeypatch.setenv(name, "test-" + name.lower())
        else:
            monkeypatch.delenv(name, raising=False)


def test_without_keys_every_preset_becomes_true_color_and_the_note_says_so(monkeypatch, pushed):
    _keys(monkeypatch, False)
    res = _dispatch_command("show_sentinel", {"lat": 35.69, "lng": 51.39, "preset": "ndvi"})
    assert res["ok"] is True
    data = res["data"]
    assert data["preset"] == "TRUE-COLOR"
    assert "No Copernicus keys" in data["note"] and "not NDVI" in data["note"] and "true color" in data["note"]
    assert pushed[-1]["preset"] == "TRUE-COLOR" and pushed[-1]["source"] == "sentinel_hub"


def test_without_keys_and_without_preset_the_note_does_not_mention_a_preset(monkeypatch, pushed):
    _keys(monkeypatch, False)
    data = _dispatch_command("show_sentinel", {"lat": 1, "lng": 2})["data"]
    assert data["preset"] == "TRUE-COLOR"
    assert ", not " not in data["note"]


def test_with_keys_the_requested_preset_goes_through(monkeypatch, pushed):
    _keys(monkeypatch, True)
    data = _dispatch_command("show_sentinel", {"lat": 35.69, "lng": 51.39, "preset": "ndvi"})["data"]
    assert data["preset"] == "NDVI"
    assert "NDVI" in data["note"] and "Copernicus keys are set" in data["note"]
    assert pushed[-1]["preset"] == "NDVI"


def test_unknown_preset_and_bad_position_keep_their_old_answers(monkeypatch, pushed):
    _keys(monkeypatch, True)
    assert _dispatch_command("show_sentinel", {"lat": 1, "lng": 2, "preset": "xx"})["data"]["preset"] == "TRUE-COLOR"
    assert _dispatch_command("show_sentinel", {"lat": 1})["ok"] is False
    assert _dispatch_command("show_sentinel", {"lat": "a", "lng": 2})["ok"] is False


def _walk(node, name):
    if isinstance(node, dict):
        if node.get("name") == name:
            yield node
        for key, value in node.items():
            if key == name and isinstance(value, dict):
                yield value
            yield from _walk(value, name)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, name)


@pytest.mark.parametrize("path", ["/api/ai/tools", "/api/ai/capabilities"])
def test_the_tool_lists_do_not_offer_presets(client, path):
    r = client.get(path)
    assert r.status_code == 200
    entries = list(_walk(r.json(), "show_sentinel"))
    assert entries, "show_sentinel missing from " + path
    for entry in entries:
        params = entry.get("parameters") or entry.get("args") or {}
        assert "preset" not in params
        assert "FALSE-COLOR" not in str(entry) and "MOISTURE-INDEX" not in str(entry)
        assert "true color" in str(entry)

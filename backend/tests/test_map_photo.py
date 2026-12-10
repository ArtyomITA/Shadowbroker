"""Vergilius D7a: map_photo, la foto della mappa del cruscotto per il modello.

Tutto con prove finte: nessun cruscotto, nessuna rete. Il cruscotto e' simulato da un filo che chiama deliver().
"""
import base64
import json
import threading
import time

import pytest

from services import map_photo, view_state
from services.openclaw_channel import (
    VIEW_COMMANDS,
    WRITE_COMMANDS,
    _dispatch_command,
    allowed_commands,
)

JPEG_HEAD = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"fake-jpeg-body" * 4
JPEG_B64 = base64.b64encode(JPEG_HEAD).decode("ascii")
SNAP = {"view": {"bounds": [10, 40, 14, 44], "zoom": 6}, "counts": {"flights": 3}}


@pytest.fixture
def queued(monkeypatch):
    import routers.ai_intel as router

    items = []
    monkeypatch.setattr(router, "push_agent_action", items.append)
    view_state._reset_for_tests()
    map_photo._reset_for_tests()
    yield items
    view_state._reset_for_tests()
    map_photo._reset_for_tests()


def _open_dashboard():
    view_state.store_snapshot(view_state.clean_snapshot(SNAP))


def _answer_later(items, **kw):
    """Simula il cruscotto: appena l'azione e' in coda, consegna."""
    def run():
        for _ in range(200):
            if items:
                rid = items[0]["request_id"]
                map_photo.deliver(rid, **kw)
                return
            time.sleep(0.01)
    t = threading.Thread(target=run)
    t.start()
    return t


def test_is_a_view_command_not_a_write_one_and_not_replayed():
    assert "map_photo" in VIEW_COMMANDS and "map_photo" not in WRITE_COMMANDS
    from routers.ai_intel import _REPLAY_VIEW_ACTIONS

    assert "map_photo" not in _REPLAY_VIEW_ACTIONS
    assert "map_photo" in allowed_commands("restricted") and "map_photo" in allowed_commands("full")


def test_latency_tier_is_long_enough_for_the_round_trip():
    from services.openclaw_routing import LATENCY_TIER_MS

    assert LATENCY_TIER_MS["map_photo"] >= 10000


def test_no_dashboard_fails_fast_and_pushes_nothing(queued):
    result = _dispatch_command("map_photo", {})
    assert result["ok"] is False and "no dashboard open" in result["detail"]
    assert queued == []


def test_stale_dashboard_fails_fast(queued, monkeypatch):
    _open_dashboard()
    monkeypatch.setattr(view_state, "_latest_ts", view_state._latest_ts - 500)
    result = _dispatch_command("map_photo", {})
    assert result["ok"] is False and "no dashboard open" in result["detail"] and queued == []


def test_round_trip_gives_the_picture_and_the_view(queued):
    _open_dashboard()
    t = _answer_later(queued, image_base64=JPEG_B64, width=1280, height=720)
    result = _dispatch_command("map_photo", {})
    t.join()
    assert result["ok"] is True
    data = result["data"]
    assert queued[0]["action"] == "map_photo" and queued[0]["source"] == "map_photo"
    assert data["image"]["mime"] == "image/jpeg" and data["image"]["base64"] == JPEG_B64
    assert data["image"]["width"] == 1280 and data["image"]["height"] == 720 and data["image"]["bytes"] == len(JPEG_HEAD)
    assert data["view"]["bounds"] == [10, 40, 14, 44] and data["view"]["zoom"] == 6
    assert "NOT in the picture" in data["image_note"]
    assert map_photo._pending == {}  # closed and forgotten


def test_dashboard_error_becomes_a_failure_not_a_description(queued):
    _open_dashboard()
    t = _answer_later(queued, error="the map is not ready")
    result = _dispatch_command("map_photo", {})
    t.join()
    assert result["ok"] is False and "could not photograph" in result["detail"] and "not ready" in result["detail"]


def test_timeout_says_the_tab_may_be_hidden(queued):
    _open_dashboard()
    result = map_photo.map_photo(queued.append, wait_s=0.05)
    assert result["ok"] is False and "did not send" in result["detail"] and "hidden" in result["detail"]
    assert map_photo._pending == {}


def test_too_many_pending_asks_to_retry(queued):
    for _ in range(3):
        map_photo.begin()
    _open_dashboard()
    result = _dispatch_command("map_photo", {})
    assert result["ok"] is False and "try again" in result["detail"] and queued == []


def test_a_request_closes_once(queued):
    rid = map_photo.begin()
    assert map_photo.deliver(rid, image_base64=JPEG_B64, width=100, height=50) == {"ok": True}
    with pytest.raises(LookupError):
        map_photo.deliver(rid, image_base64=JPEG_B64, width=100, height=50)


def test_unknown_or_expired_request_is_refused(queued):
    with pytest.raises(LookupError):
        map_photo.deliver("A" * 16, image_base64=JPEG_B64, width=100, height=50)
    rid = map_photo.begin()
    map_photo._pending[rid]["ts"] -= 500
    with pytest.raises(LookupError):
        map_photo.deliver(rid, image_base64=JPEG_B64, width=100, height=50)


@pytest.mark.parametrize("kw", [
    {"image_base64": None, "width": 10, "height": 10},
    {"image_base64": "not base64!!", "width": 10, "height": 10},
    {"image_base64": base64.b64encode(b"<svg onload=1>").decode(), "width": 10, "height": 10},   # non e' un JPEG
    {"image_base64": JPEG_B64, "width": 0, "height": 10},
    {"image_base64": JPEG_B64, "width": 10, "height": 99999},
    {"image_base64": JPEG_B64, "width": "x", "height": 10},
    {"image_base64": base64.b64encode(JPEG_HEAD + b"0" * (map_photo.MAX_BYTES + 1)).decode(), "width": 10, "height": 10},
])
def test_deliver_rejects_malformed_and_keeps_the_request_open(queued, kw):
    rid = map_photo.begin()
    with pytest.raises(ValueError):
        map_photo.deliver(rid, **kw)
    assert map_photo._pending[rid]["result"] is None  # un cattivo invio non chiude la richiesta


def test_bad_request_id_is_a_value_error():
    for bad in (None, "", "short", "has space in id!!", "x" * 80):
        with pytest.raises(ValueError):
            map_photo.deliver(bad, image_base64=JPEG_B64, width=10, height=10)


def test_error_text_is_cleaned_and_short(queued):
    rid = map_photo.begin()
    map_photo.deliver(rid, error="boom\n\x00" + "x" * 500)
    result = map_photo._pending[rid]["result"]
    assert len(result["error"]) <= 120 and "\n" not in result["error"] and "\x00" not in result["error"]


def test_endpoint(queued):
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app, client=("127.0.0.1", 50000))  # loopback = operatore locale di Vergilius
    rid = map_photo.begin()
    body = json.dumps({"request_id": rid, "image_base64": JPEG_B64, "width": 640, "height": 360})
    assert client.post("/api/ai/map-photo", content=body).status_code == 200
    assert client.post("/api/ai/map-photo", content=body).status_code == 409          # seconda finestra: gia' chiusa
    assert client.post("/api/ai/map-photo", content=b'{"request_id": "A1b2C3d4E5f6G7h8", "error": "x"}').status_code == 409
    assert client.post("/api/ai/map-photo", content=b"[1]").status_code == 422
    assert client.post("/api/ai/map-photo", content=b"{not json").status_code == 422
    assert client.post("/api/ai/map-photo", content=b'{"request_id": "A1b2C3d4E5f6G7h8", "image_base64": "@@"}').status_code == 422
    big = b'{"request_id": "A1b2C3d4E5f6G7h8", "image_base64": "' + b"A" * (map_photo.MAX_BODY_BYTES + 10) + b'"}'
    assert client.post("/api/ai/map-photo", content=big).status_code == 413
    foreign = client.post("/api/ai/map-photo", content=body, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403


def test_manifest_says_what_stays_out_and_that_an_error_means_not_seen():
    import routers.ai_intel as ai_intel
    import inspect

    src = inspect.getsource(ai_intel)
    assert '"name": "map_photo"' in src and "panels, cards, popups and HTML markers are not" in src
    assert "you have not seen the map" in src and '"map_photo": {' in src

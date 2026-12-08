"""inject_data mode "clear": la strada del ritorno (CONTRATTI-COMANDI.md, difetto 16)."""

import pytest

from services.openclaw_channel import _dispatch_command


@pytest.fixture
def layers(monkeypatch):
    from services.fetchers import _store

    monkeypatch.setattr(_store, "bump_data_version", lambda: None)
    monkeypatch.setitem(_store.latest_data, "ships", [{"id": "native-ship"}, {"id": "mine", "_injected": True}])
    monkeypatch.setitem(_store.latest_data, "cctv", [{"id": "mine2", "_injected": True}, {"id": "mine3", "_injected": True}])
    monkeypatch.setitem(_store.latest_data, "flights", [{"id": "plane", "_injected": True}])  # non e' un livello iniettabile
    return _store.latest_data


def test_clear_removes_only_the_injected_items_of_one_layer(layers):
    out = _dispatch_command("inject_data", {"layer": "ships", "mode": "clear"})
    assert out == {"ok": True, "data": {"ok": True, "layer": "ships", "removed": 1, "mode": "clear"}}
    assert layers["ships"] == [{"id": "native-ship"}]
    assert len(layers["cctv"]) == 2


def test_clear_without_layer_goes_through_every_injectable_layer(layers):
    out = _dispatch_command("inject_data", {"mode": "CLEAR"})
    assert out["data"]["layer"] == "all" and out["data"]["removed"] == 3
    assert layers["ships"] == [{"id": "native-ship"}] and layers["cctv"] == []
    assert layers["flights"] == [{"id": "plane", "_injected": True}]


def test_clear_refuses_a_layer_that_cannot_be_injected(layers):
    out = _dispatch_command("inject_data", {"layer": "flights", "mode": "clear"})
    assert out == {"ok": False, "detail": "layer 'flights' not injectable"}
    assert layers["flights"] == [{"id": "plane", "_injected": True}]


def test_clear_twice_removes_nothing_the_second_time(layers):
    _dispatch_command("inject_data", {"layer": "cctv", "mode": "clear"})
    assert _dispatch_command("inject_data", {"layer": "cctv", "mode": "clear"})["data"]["removed"] == 0


def test_inject_and_clear_round_trip(layers):
    before = list(layers["ships"])
    added = _dispatch_command("inject_data", {"layer": "ships", "items": [{"lat": 1, "lng": 2, "name": "X"}]})
    assert added["data"]["injected"] == 1 and len(layers["ships"]) == 3
    _dispatch_command("inject_data", {"layer": "ships", "mode": "clear"})
    assert layers["ships"] == [{"id": "native-ship"}] and before[0] in layers["ships"]


def test_the_other_modes_and_their_errors_are_unchanged(layers):
    assert _dispatch_command("inject_data", {"layer": "ships"}) == {"ok": False, "detail": "layer and items required"}
    assert _dispatch_command("inject_data", {"layer": "ships", "items": [{"a": 1}], "mode": "x"}) == {
        "ok": False, "detail": "mode must be 'append' or 'replace'"}
    assert _dispatch_command("inject_data", {"layer": "nope", "items": [{"a": 1}]}) == {
        "ok": False, "detail": "layer 'nope' not injectable"}

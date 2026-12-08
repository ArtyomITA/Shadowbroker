"""place_pin, delete_pin e delete_layer dicono la verita' (CONTRATTI-COMANDI.md, difetto 15).

Prima: un pin senza coordinate finiva a 0,0 con ok:true; delete_layer su un id che non c'e' rispondeva
ok:true con pins_removed:0 (e 0 vale anche per un livello vuoto); delete_pin su un id finto rispondeva ok:true data:false.
"""

import pytest

from services import ai_pin_store
from services.openclaw_channel import _dispatch_command


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch, tmp_path):
    monkeypatch.setattr(ai_pin_store, "_pins", [])
    monkeypatch.setattr(ai_pin_store, "_layers", [])
    monkeypatch.setattr(ai_pin_store, "_PERSIST_FILE", str(tmp_path / "pin_layers.json"))
    monkeypatch.setattr(ai_pin_store, "_PERSIST_DIR", str(tmp_path))


@pytest.mark.parametrize("args, detail", [
    ({"label": "x"}, "lat and lng required"),
    ({"lat": 10, "label": "x"}, "lat and lng required"),
    ({"lat": "dove", "lng": 5, "label": "x"}, "lat/lng must be numbers"),
    ({"lat": 91, "lng": 5, "label": "x"}, "lat/lng out of range"),
    ({"lat": 10, "lng": -181, "label": "x"}, "lat/lng out of range"),
])
def test_place_pin_refuses_a_missing_or_bad_position(args, detail):
    out = _dispatch_command("place_pin", args)
    assert out == {"ok": False, "detail": detail}
    assert ai_pin_store.get_pins(limit=10) == []


def test_place_pin_accepts_zero_zero_when_it_is_asked_for():
    out = _dispatch_command("place_pin", {"lat": 0, "lng": "0", "label": "Golfo di Guinea"})
    assert out["ok"] is True and (out["data"]["lat"], out["data"]["lng"]) == (0.0, 0.0)


def test_delete_pin_unknown_id_is_an_error_and_a_real_one_works():
    pin = _dispatch_command("place_pin", {"lat": 45, "lng": 9, "label": "Milano"})["data"]
    assert _dispatch_command("delete_pin", {"id": "nonesiste"}) == {"ok": False, "detail": "pin 'nonesiste' not found"}
    assert _dispatch_command("delete_pin", {"id": pin["id"]}) == {"ok": True, "data": True}
    assert _dispatch_command("delete_pin", {"id": pin["id"]})["ok"] is False  # gia' cancellato


def test_delete_layer_unknown_id_is_an_error_an_empty_layer_is_not():
    assert _dispatch_command("delete_layer", {"layer_id": "nonesiste"}) == {
        "ok": False, "detail": "layer 'nonesiste' not found"}
    layer = _dispatch_command("create_layer", {"name": "vuoto"})["data"]
    assert _dispatch_command("delete_layer", {"id": layer["id"]}) == {
        "ok": True, "data": {"layer_id": layer["id"], "pins_removed": 0}}
    full = _dispatch_command("create_layer", {"name": "con pin"})["data"]
    _dispatch_command("place_pin", {"lat": 1, "lng": 2, "label": "a", "layer_id": full["id"]})
    assert _dispatch_command("delete_layer", {"id": full["id"]})["data"]["pins_removed"] == 1

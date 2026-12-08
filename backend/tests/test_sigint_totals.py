"""Vergilius, Fable S4: get_sigint_totals leggeva la chiave sbagliata e rispondeva sempre zero."""

from services.fetchers._store import latest_data
from services.openclaw_channel import _dispatch_command


def test_get_sigint_totals_reads_the_real_key(monkeypatch):
    monkeypatch.setitem(latest_data, "sigint_totals", {"total": 9, "meshtastic": 5, "aprs": 3, "js8call": 1})
    out = _dispatch_command("get_sigint_totals", {})
    assert out["ok"] and out["data"]["total"] == 9 and out["data"]["aprs"] == 3


def test_get_sigint_totals_fails_cleanly_when_not_loaded(monkeypatch):
    monkeypatch.setitem(latest_data, "sigint_totals", None)
    out = _dispatch_command("get_sigint_totals", {})
    assert out["ok"] is False and "not loaded" in out["detail"]

"""D7a: tune_sdr (sintonia richiesta). Nessun ricevitore vero, nessuna rete: l'elenco e il piano sono finti.

Cosa si prova: ogni frequenza fino a 30 MHz si sintonizza (anche fuori piano, anche reti private); sopra 30 MHz non si
chiede niente; l'esito dice "richiesto" e mai "ascolto"; il comando e' view-only (nessun livello `full`); non si
apre nulla da solo; la nuova azione non viene riproposta a una finestra appena nata.
"""

import pytest

from services import radio_band_plan as bp
from services import radio_smeter as sm
from services import radio_tune as rt

NODE = {"name": "Roma 1", "url": "http://kiwi.example.org:8073", "bands": "0-30000000", "users": 1, "users_max": 4,
        "lat": 41.9, "lon": 12.5, "antenna": "random wire", "location": "Roma, IT", "extra": "x"}
NARROW = {"name": "Basso", "url": "http://low.example.org:8073", "bands": "1000000-2000000", "lat": 1.0, "lon": 2.0}

PLAN = [
    {"id": "wwv_10", "category": "time_signal", "rete": "pubblica", "name": "WWV", "freqs_khz": [10000], "mode": "am", "what": "x", "source": "s"},
    {"id": "sar_2182", "category": "distress", "rete": "privata", "name": "2182", "freqs_khz": [2182], "mode": "usb", "what": "x", "source": "s"},
    {"id": "cw_20m", "category": "amateur", "rete": "pubblica", "name": "CW", "range_khz": [14000, 14070], "mode": "cw", "what": "x", "source": "s"},
]


@pytest.fixture(autouse=True)
def _finti(monkeypatch):
    monkeypatch.setattr(sm, "_directory", lambda: [NODE, NARROW, "junk", None])
    monkeypatch.setattr(rt, "load_plan", lambda: PLAN)


def test_kiwi_f_is_khz_then_mode_as_the_kiwisdr_parser_reads_it():
    assert rt.kiwi_f(7021.3, "cw") == "7021.3cw"
    assert rt.kiwi_f(10000.0, "am") == "10000am"
    assert rt.kiwi_f(77.5, "usb") == "77.5usb"
    assert rt.kiwi_f(14070.123456, "cwn") == "14070.123cwn"


def test_a_plan_frequency_is_requested_with_everything_the_dashboard_needs():
    out = rt.tune("http://kiwi.example.org:8073", 10000)
    assert out["requested"] is True and out["listening"] is False
    assert out["receiver"] == "Roma 1" and out["url"] == "http://kiwi.example.org:8073"
    assert out["f"] == "10000am" and out["mode"] == "am" and out["freq_khz"] == 10000.0
    assert out["rete"] == "pubblica" and out["in_plan"] is True and "plan_note" not in out
    act = out["action"]
    assert act["action"] == "tune_sdr" and act["f"] == "10000am" and act["mode"] == "am"
    assert act["sdr"]["url"] == "http://kiwi.example.org:8073" and act["sdr"]["lat"] == 41.9
    assert "extra" not in act["sdr"]  # solo i campi del ricevitore che il cruscotto conosce


def test_the_answer_says_requested_never_listening():
    note = rt.tune("Roma 1", 10000)["note"].lower()
    assert "not listening" in note and "press" in note and "listen" in note
    assert "you are listening" not in note and "now listening" not in note


def test_a_private_network_is_tuned_and_says_so():
    out = rt.tune("Roma 1", 2182)
    assert out["requested"] is True and out["rete"] == "privata" and "responsabilita" in out["rete_note"]
    assert out["mode"] == "usb"  # il modo del piano, non uno a caso


def test_off_plan_up_to_30_mhz_tunes_with_rete_non_classificata_and_the_note():
    out = rt.tune("Roma 1", 7777.5, "usb")
    assert out["requested"] is True and out["in_plan"] is False
    assert out["rete"] == "non classificata" and "responsabilita" in out["rete_note"]
    assert "non e' nel piano" in out["plan_note"]
    assert out["f"] == "7777.5usb"


def test_exactly_30_mhz_is_still_tuned():
    assert rt.tune("Roma 1", 30000)["requested"] is True


@pytest.mark.parametrize("khz", [30000.5, 121500, 156800, 243000, 406000])
def test_above_30_mhz_nothing_is_requested_and_no_receiver_is_needed(khz):
    out = rt.tune(None, khz)  # nemmeno il ricevitore serve: la risposta e' la stessa
    assert out["requested"] is False and out["reason"] == "above_kiwisdr_range"
    assert "VHF/UHF" in out["note"] and "action" not in out and out["receiver"] is None


def test_the_receiver_must_be_in_the_public_directory():
    for bad in ("http://kiwi.example.org:9999", "http://127.0.0.1:8073", "Milano", "", None, 5):
        with pytest.raises(ValueError):
            rt.tune(bad, 10000)


def test_a_receiver_that_does_not_cover_the_frequency_is_refused_with_the_way_out():
    with pytest.raises(ValueError, match="radio_receivers_near"):
        rt.tune("Basso", 10000)  # il ricevitore copre 1-2 MHz


@pytest.mark.parametrize("khz", [None, "", True, "abc", -5, 0, float("inf"), float("nan")])
def test_bad_frequencies_are_refused(khz):
    with pytest.raises(ValueError):
        rt.tune("Roma 1", khz)


def test_an_unknown_mode_is_refused_and_the_valid_ones_are_listed():
    with pytest.raises(ValueError, match="valid"):
        rt.tune("Roma 1", 10000, "ssb-turbo")


# ------------------------------------------------------------------ il canale (openclaw_channel)


@pytest.fixture
def canale(monkeypatch):
    from routers import ai_intel
    from services import openclaw_channel as ch

    spinte = []
    monkeypatch.setattr(ai_intel, "push_agent_action", lambda a: spinte.append(a) or len(spinte))
    return ch, spinte


def test_tune_sdr_is_a_view_command_so_no_full_tier_is_needed(canale):
    ch, _ = canale
    assert "tune_sdr" in ch.VIEW_COMMANDS and "tune_sdr" not in ch.WRITE_COMMANDS
    assert "tune_sdr" in ch.allowed_commands("restricted") and "tune_sdr" in ch.allowed_commands("full")


def test_the_channel_pushes_one_action_and_the_model_gets_requested_not_the_action(canale):
    ch, spinte = canale
    res = ch._dispatch_command("tune_sdr", {"receiver": "Roma 1", "freq_khz": 7021.3, "mode": "cw"})
    assert res["ok"] is True and res["data"]["requested"] is True and res["data"]["listening"] is False
    assert "action" not in res["data"] and res["data"]["delivery"] == "best_effort_dashboard_poll"
    assert len(spinte) == 1 and spinte[0]["action"] == "tune_sdr" and spinte[0]["f"] == "7021.3cw"
    assert spinte[0]["sdr"]["name"] == "Roma 1"


def test_nothing_is_pushed_above_30_mhz_and_nothing_is_opened(canale, monkeypatch):
    ch, spinte = canale
    res = ch._dispatch_command("tune_sdr", {"freq_khz": 156800})
    assert res["ok"] is True and res["data"]["requested"] is False and spinte == []
    assert "delivery" not in res["data"]


def test_bad_arguments_and_the_off_switch_are_answers_not_pushes(canale, monkeypatch):
    ch, spinte = canale
    assert ch._dispatch_command("tune_sdr", {"receiver": "Roma 1"})["ok"] is False
    assert ch._dispatch_command("tune_sdr", {"receiver": "Mars", "freq_khz": 10000})["ok"] is False
    monkeypatch.setenv("RADIO_SMETER_ENABLED", "0")
    off = ch._dispatch_command("tune_sdr", {"receiver": "Roma 1", "freq_khz": 10000})
    assert off["ok"] is False and "switched off" in off["detail"] and spinte == []


def test_tuning_never_connects_to_anything_and_never_reads_the_consent(canale, monkeypatch):
    ch, spinte = canale

    def boom(*a, **k):
        raise AssertionError("tune_sdr must not connect to a receiver")

    monkeypatch.setattr(sm, "_open_ws", boom)
    monkeypatch.setattr(sm, "resolve_public", boom)
    monkeypatch.setattr(sm.socket, "create_connection", boom)
    monkeypatch.setattr(sm.socket, "getaddrinfo", boom)
    assert ch._dispatch_command("tune_sdr", {"receiver": "Roma 1", "freq_khz": 2182})["data"]["requested"] is True
    assert len(spinte) == 1


def test_the_new_action_is_not_replayed_to_a_new_window():
    from routers import ai_intel

    assert "tune_sdr" not in ai_intel._REPLAY_VIEW_ACTIONS


def test_the_descriptions_name_the_real_button_and_do_not_glue_sentences():
    """The model reads these texts: the button is TUNE IN (not LISTEN) and two adjacent strings keep their space."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    ai = (root / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert "LISTEN" not in ai and "LISTEN" not in (root / "services" / "openclaw_channel.py").read_text(encoding="utf-8")
    assert "presses TUNE IN there, with the KiwiSDR consent as always. \"" in ai
    assert "TUNE IN" in rt.LISTEN_NOTE and "LISTEN " not in rt.LISTEN_NOTE.replace("not listening", "")
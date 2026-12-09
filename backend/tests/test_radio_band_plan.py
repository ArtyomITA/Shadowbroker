"""radio_band_plan (D4 tappa 1): frequenze da ascoltare, ognuna con fonte e campo `rete` (pubblica o privata).

Nessun rifiuto: polizia, soccorso ed emergenza si possono chiedere e ascoltare (solo ricezione, mai trasmettere).
"""

import json

import pytest

from services import radio_band_plan as bp

KIWI_MODES = {"am", "amn", "usb", "lsb", "cw", "cwn", "nbfm", "iq", "sam"}
PRIVATE_NOTE = "rete privata di servizio: l'ascolto e' a responsabilita' dell'utente"  # le parole esatte di Adrian
PRIVATE_CATEGORIES = {"distress", "emergency_services"}


def ids(result):
    return [e["id"] for e in result["entries"]]


def test_shipped_plan_is_valid():
    plan = bp.load_plan()
    assert len(plan) >= 25
    assert len({e["id"] for e in plan}) == len(plan)
    assert {e["category"] for e in plan} == set(bp.CATEGORIES)
    for e in plan:
        assert e["source"].startswith("https://"), e["id"]
        assert all(u.startswith("https://") for u in e.get("sources_more", [])), e["id"]
        assert e["name"] and e["what"], e["id"]
        assert ("freqs_khz" in e) != ("range_khz" in e), e["id"]  # una forma sola
        freqs = e.get("freqs_khz") or e["range_khz"]
        assert all(isinstance(f, (int, float)) and f > 0 for f in freqs), e["id"]
        if "range_khz" in e:
            assert e["range_khz"][0] < e["range_khz"][1], e["id"]
        if "mode" in e:  # il modo c'e' solo dove una fonte lo dice; altrimenti la lettura usa "am"
            assert e["mode"] in KIWI_MODES, e["id"]
        # ogni voce dichiara la rete, e le categorie di soccorso sono le uniche private
        assert e["rete"] in ("pubblica", "privata"), e["id"]
        assert (e["rete"] == "privata") == (e["category"] in PRIVATE_CATEGORIES), e["id"]


def test_there_is_no_refusal_left():
    for name in ("Refused", "refused_topic", "refused_freq", "REFUSAL", "_DISTRESS_KHZ"):
        assert not hasattr(bp, name), name


def test_no_filter_returns_everything_with_counts():
    out = bp.band_plan()
    assert out["count"] == out["total"] == len(bp.load_plan())
    assert out["categories"] == list(bp.CATEGORIES)
    assert "listening only" in out["note"] and "never transmits" in out["note"]
    assert "not_in_plan" not in out


@pytest.mark.parametrize("category", bp.CATEGORIES)
def test_each_category_has_entries_and_only_its_own(category):
    out = bp.band_plan(category=category)
    assert out["count"] >= 1
    assert {e["category"] for e in out["entries"]} == {category}
    assert out["total"] == len(bp.load_plan())  # il totale non dipende dal filtro


@pytest.mark.parametrize("text", ["Time Signal", " time-signal ", "TIME_SIGNAL"])
def test_category_spelling_is_forgiven(text):
    assert ids(bp.band_plan(category=text)) == ids(bp.band_plan(category="time_signal"))
    assert ids(bp.band_plan(category="time_signal")) == ["wwv_time", "rwm_time", "dcf77_time", "msf_time"]


def test_unknown_category_lists_the_valid_ones():
    with pytest.raises(ValueError) as exc:
        bp.band_plan(category="pirates")
    assert "'pirates'" in str(exc.value) and "maritime_weather" in str(exc.value) and "emergency_services" in str(exc.value)
    with pytest.raises(ValueError, match="must be text"):
        bp.band_plan(category=7)
    assert bp.band_plan(category="")["count"] == bp.band_plan()["count"]


@pytest.mark.parametrize(
    "text",
    ["police", "Polizia", "carabinieri", "fire", "vigili del fuoco", "Vigili", "ambulance", "ambulanza", "118", "112", "EMS"],
)
def test_police_fire_and_ambulance_words_are_understood_and_say_what_is_not_in_the_plan(text):
    out = bp.band_plan(category=text)
    assert ids(out) == ["sar_hf_aero"] and out["count"] == 1  # le frequenze nazionali non ci sono: si dice
    assert bp.NATIONAL_NOTE in out["note"] and "national and licensed per area" in out["note"]


@pytest.mark.parametrize("text", ["emergency", "emergenza", "rescue", "soccorso", "SAR", "search and rescue"])
def test_emergency_words_give_distress_and_rescue(text):
    out = bp.band_plan(category=text)
    assert {e["category"] for e in out["entries"]} == PRIVATE_CATEGORIES
    assert out["count"] == len(bp.band_plan(category="distress")["entries"]) + len(bp.band_plan(category="emergency_services")["entries"])
    assert bp.NATIONAL_NOTE not in out["note"]


def test_mayday_gives_only_distress():
    out = bp.band_plan(category="mayday")
    assert {e["category"] for e in out["entries"]} == {"distress"} and out["count"] >= 8


def test_freq_filter_matches_ranges_and_channels():
    assert set(ids(bp.band_plan(freq_khz=14100))) == {"ham_20m", "ncdxf_beacons"}
    assert ids(bp.band_plan(freq_khz=14100, category="beacon")) == ["ncdxf_beacons"]
    assert ids(bp.band_plan(freq_khz=77.5)) == ["dcf77_time"]
    assert ids(bp.band_plan(freq_khz=518)) == ["navtex_518"]
    assert ids(bp.band_plan(freq_khz=5505)) == ["volmet_europe"]
    assert ids(bp.band_plan(freq_khz=1000)) == ["mw_broadcast"]


def test_distress_frequencies_are_in_the_plan_with_their_source():
    assert ids(bp.band_plan(freq_khz=2182)) == ["distress_hf_voice"]
    assert ids(bp.band_plan(freq_khz=2187.5)) == ["distress_hf_dsc"]
    assert ids(bp.band_plan(freq_khz=2174.5)) == ["distress_hf_nbdp"]
    assert ids(bp.band_plan(freq_khz=500)) == ["distress_mf_500"]
    assert ids(bp.band_plan(freq_khz=156800)) == ["distress_vhf_marine"]
    assert ids(bp.band_plan(freq_khz=121500)) == ["distress_air_121_5"]
    assert ids(bp.band_plan(freq_khz=243000)) == ["distress_air_243"]
    assert ids(bp.band_plan(freq_khz=406050)) == ["distress_beacon_406"]
    assert ids(bp.band_plan(freq_khz=3023)) == ids(bp.band_plan(freq_khz=5680)) == ["sar_hf_aero"]
    one = bp.band_plan(freq_khz=2182)["entries"][0]
    assert one["source"] == "https://www.law.cornell.edu/cfr/text/47/80.1077" and one["category"] == "distress"


def test_2182_does_not_claim_a_silence_period_that_is_no_longer_required():
    # REVISORE #1114 N1: la fonte (en.wikipedia.org/wiki/2182_kHz) dice che dopo il GMDSS il silenzio non e' piu' richiesto
    what = ids_to_entries(bp.band_plan(category="distress"))["distress_hf_voice"]["what"]
    assert "strictly kept" not in what and "no longer" in what and "before GMDSS" in what


def ids_to_entries(result):
    return {e["id"]: e for e in result["entries"]}


@pytest.mark.parametrize("khz", [121500, 156800, 156525, 243000, 406050, 406000, 406100])
def test_above_30_mhz_the_plan_says_a_kiwisdr_cannot_receive_it(khz):
    entry = bp.band_plan(freq_khz=khz)["entries"][0]
    assert entry["kiwisdr"] is False
    assert entry["receiver_note"] == "not receivable by a KiwiSDR (0-30 MHz): a VHF/UHF receiver is needed"


@pytest.mark.parametrize("khz", [500, 2182, 3023, 14100, 77.5, 10000])
def test_below_30_mhz_a_kiwisdr_can_receive_it(khz):
    for entry in bp.band_plan(freq_khz=khz)["entries"]:
        assert entry["kiwisdr"] is True and "receiver_note" not in entry


def test_kiwisdr_range_edge():
    assert bp.kiwisdr_receivable({"freqs_khz": [30000]}) is True
    assert bp.kiwisdr_receivable({"freqs_khz": [30000.1]}) is False
    assert bp.kiwisdr_receivable({"range_khz": [29000, 30000]}) is True
    assert bp.kiwisdr_receivable({"range_khz": [29000, 30001]}) is False
    assert bp.kiwisdr_receivable({"freqs_khz": [1000, 40000]}) is False  # basta un canale sopra i 30 MHz
    assert bp.kiwisdr_receivable({"freqs_khz": [40000, 1000]}) is False
    assert bp.kiwisdr_receivable({}) is True  # voce senza frequenze: non c'e' nulla che superi il limite


def test_freq_filter_edges():
    assert "ham_80m" in ids(bp.band_plan(freq_khz=3800))  # estremo incluso
    assert "ham_80m" in ids(bp.band_plan(freq_khz=3500))
    assert "ham_80m" not in ids(bp.band_plan(freq_khz=3800.01))
    assert "ham_80m" not in ids(bp.band_plan(freq_khz=3499.99))
    assert "ncdxf_beacons" in ids(bp.band_plan(freq_khz=14100.5))  # tolleranza mezzo kHz, estremo incluso
    assert "ncdxf_beacons" in ids(bp.band_plan(freq_khz=14099.5))
    assert "ncdxf_beacons" not in ids(bp.band_plan(freq_khz=14100.6))
    assert "ncdxf_beacons" not in ids(bp.band_plan(freq_khz=14099.4))


def test_freq_filter_with_nothing_found_says_so_and_that_the_plan_is_not_a_limit():
    out = bp.band_plan(freq_khz=12345)
    assert out["entries"] == [] and out["count"] == 0 and out["total"] == len(bp.load_plan())
    assert out["note"].startswith("no entry in the plan covers that") and out["not_in_plan"] is True
    assert "not a limit" in out["note"] and "non classificata" in out["note"]
    both = bp.band_plan(freq_khz=14100, category="broadcast")
    assert both["count"] == 0 and "no entry" in both["note"]


def test_freq_text_number_and_empty():
    assert ids(bp.band_plan(freq_khz="14100")) == ids(bp.band_plan(freq_khz=14100))
    assert bp.band_plan(freq_khz="")["count"] == bp.band_plan(freq_khz=None)["count"] == bp.band_plan()["count"]


@pytest.mark.parametrize("bad", ["ten", float("nan"), float("inf"), 0, -5, True, False])
def test_bad_freq_is_a_clear_error(bad):
    with pytest.raises(ValueError, match="freq_khz"):
        bp.band_plan(freq_khz=bad)


# ------------------------------------------------------------------ il campo `rete`


def test_every_entry_of_every_answer_carries_rete_and_the_note_only_when_it_is_not_public():
    for entry in bp.band_plan()["entries"]:
        assert entry["rete"] in ("pubblica", "privata")
        if entry["rete"] == "privata":
            assert entry["rete_note"] == PRIVATE_NOTE, entry["id"]  # le parole esatte, senza altro
        else:
            assert "rete_note" not in entry, entry["id"]
    assert bp.band_plan(freq_khz=10000)["entries"][0]["rete"] == "pubblica"
    assert bp.band_plan(freq_khz=2182)["entries"][0]["rete"] == "privata"
    assert bp.RETE_NOTES["privata"] == PRIVATE_NOTE


def test_an_entry_without_a_valid_rete_is_unclassified_never_public(tmp_path, monkeypatch):
    base = {"category": "beacon", "mode": "cw", "freqs_khz": [100], "name": "n", "what": "w", "source": "https://x"}
    entries = [
        {**base, "id": "public", "rete": "pubblica"},
        {**base, "id": "private", "rete": "privata"},
        {**base, "id": "missing"},
        {**base, "id": "typo", "rete": "pubblico"},
        {**base, "id": "none", "rete": None},
        {**base, "id": "number", "rete": 5},
    ]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", path)
    by_id = {e["id"]: e for e in bp.band_plan()["entries"]}
    assert by_id["public"]["rete"] == "pubblica" and "rete_note" not in by_id["public"]
    assert by_id["private"]["rete"] == "privata" and by_id["private"]["rete_note"] == PRIVATE_NOTE
    for entry_id in ("missing", "typo", "none", "number"):
        assert by_id[entry_id]["rete"] == "non classificata", entry_id
        assert by_id[entry_id]["rete_note"] == bp.RETE_NOTES["non classificata"], entry_id
    assert "non classificata" in bp.RETE_NOTES["non classificata"] and "responsabilita'" in bp.RETE_NOTES["non classificata"]


def test_combined_rete_takes_the_most_delicate():
    pub, priv, none = {"rete": "pubblica"}, {"rete": "privata"}, {}
    assert bp.combined_rete([pub]) == "pubblica"
    assert bp.combined_rete([pub, priv]) == bp.combined_rete([priv, pub]) == "privata"
    assert bp.combined_rete([pub, none]) == "non classificata"
    assert bp.combined_rete([none, priv]) == "privata"
    assert bp.combined_rete([]) == "non classificata"
    assert bp.rete_fields("pubblica") == {"rete": "pubblica"}
    assert bp.rete_fields("privata") == {"rete": "privata", "rete_note": PRIVATE_NOTE}


def test_result_is_a_copy():
    first = bp.band_plan(category="beacon")
    first["entries"][0]["freqs_khz"].append(99999)
    first["entries"][0]["name"] = "changed"
    again = bp.band_plan(category="beacon")
    assert 99999 not in again["entries"][0]["freqs_khz"] and again["entries"][0]["name"] != "changed"


def test_unreadable_file_is_an_error_not_an_empty_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "PLAN_PATH", tmp_path / "missing.json")
    with pytest.raises(RuntimeError, match="unreadable"):
        bp.band_plan()
    broken = tmp_path / "broken.json"
    broken.write_text("{nope", encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", broken)
    with pytest.raises(RuntimeError, match="unreadable"):
        bp.band_plan()
    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"entries": "x"}), encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", wrong)
    with pytest.raises(RuntimeError, match="not a list"):
        bp.band_plan()
    nolist = tmp_path / "nolist.json"
    nolist.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", nolist)
    with pytest.raises(RuntimeError, match="unreadable"):
        bp.band_plan()


REFERENCE_FREQS = {  # kHz, from the sources named in the plan: a typo in the data must fail here
    "wwv_time": [2500, 5000, 10000, 15000, 20000, 25000],
    "rwm_time": [4996, 9996, 14996],
    "dcf77_time": [77.5],
    "msf_time": [60],
    "navtex_518": [518],
    "navtex_490": [490],
    "ncdxf_beacons": [14100, 18110, 21150, 24930, 28200],
    "volmet_europe": [3413, 5505, 8957, 13264],
    "volmet_northamerica": [3485, 6604, 10051, 13270],
    "ham_ft8": [3573, 7074, 10136, 14074, 18100, 21074, 24915, 28074],
    # 47 CFR 80.1077 (maritime distress) e 47 CFR 87.173 (aeronautica)
    "distress_hf_voice": [2182, 4125, 6215, 8291, 12290, 16420],
    "distress_hf_dsc": [2187.5, 4207.5, 6312, 8414.5, 12577, 16804.5],
    "distress_hf_nbdp": [2174.5, 4177.5, 6268, 8376.5, 12520, 16695],
    "distress_mf_500": [500],
    "distress_vhf_marine": [156525, 156800],
    "distress_air_121_5": [121500],
    "distress_air_243": [243000],
    "sar_hf_aero": [3023, 5680],
}
REFERENCE_RANGES = {
    "lw_broadcast": [148.5, 283.5], "mw_broadcast": [526.5, 1606.5], "sw_49m": [5900, 6200], "sw_41m": [7200, 7450],
    "sw_31m": [9400, 9900], "sw_25m": [11600, 12100], "sw_19m": [15100, 15800], "ham_80m": [3500, 3800],
    "ham_40m": [7000, 7200], "ham_20m": [14000, 14350], "ham_10m": [28000, 29700],
    "distress_beacon_406": [406000, 406100],
}


def test_reference_frequencies_are_exact():
    by_id = {e["id"]: e for e in bp.band_plan()["entries"]}
    for entry_id, freqs in REFERENCE_FREQS.items():
        assert by_id[entry_id]["freqs_khz"] == freqs, entry_id
    for entry_id, bounds in REFERENCE_RANGES.items():
        assert by_id[entry_id]["range_khz"] == bounds, entry_id
    assert by_id["navtex_490"]["category"] == by_id["navtex_518"]["category"] == "maritime_weather"
    assert by_id["dcf77_time"]["category"] == "time_signal"
    assert by_id["sar_hf_aero"]["category"] == "emergency_services"
    for entry_id in REFERENCE_FREQS.keys() | REFERENCE_RANGES.keys():
        assert by_id[entry_id]["category"] in PRIVATE_CATEGORIES or by_id[entry_id]["rete"] == "pubblica", entry_id


def test_malformed_range_is_not_a_crash_and_not_a_match(tmp_path, monkeypatch):
    base = {"category": "beacon", "mode": "cw", "name": "n", "what": "w", "source": "https://x"}
    entries = [
        {**base, "id": "one", "range_khz": [100]},
        {**base, "id": "three", "range_khz": [100, 200, 300]},
        {**base, "id": "text", "range_khz": "100-200"},
        {**base, "id": "fallback", "range_khz": [100], "freqs_khz": [150]},
    ]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", path)
    assert ids(bp.band_plan(freq_khz=150)) == ["fallback"]
    assert ids(bp.band_plan(freq_khz=100)) == []


def test_entries_that_are_not_objects_are_skipped(tmp_path, monkeypatch):
    good = {"id": "a", "category": "beacon", "freqs_khz": [100], "mode": "cw", "name": "n", "what": "w", "source": "https://x"}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"entries": [good, "junk", 5, None]}), encoding="utf-8")
    monkeypatch.setattr(bp, "PLAN_PATH", path)
    out = bp.band_plan()
    assert out["total"] == 1 and ids(out) == ["a"]


def test_manifest_lists_radio_band_plan():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert len(re.findall(r'"name": "radio_band_plan"', text)) == 1  # voce lunga del manifesto
    assert len(re.findall(r'"radio_band_plan": \{', text)) == 1  # voce corta del catalogo comandi
    entry = text[text.index('"name": "radio_band_plan"'):][:3000]
    assert "refused" not in entry.lower() and "public bands only" not in entry
    for word in ("distress", "emergency_services", "rete (pubblica|privata|non classificata)", "rete_note?", "kiwisdr", "receiver_note", "not_in_plan"):
        assert word in entry, word
    short = text[text.index('"radio_band_plan": {'):][:900]
    assert "distress|emergency_services" in short and "rete" in short


def test_channel_command(tmp_path, monkeypatch):
    from services.openclaw_channel import READ_COMMANDS, WRITE_COMMANDS, _dispatch_command
    from services.openclaw_routing import LATENCY_TIER_MS

    assert "radio_band_plan" in READ_COMMANDS and "radio_band_plan" not in WRITE_COMMANDS
    assert "radio_band_plan" in LATENCY_TIER_MS
    everything = _dispatch_command("radio_band_plan", {})
    assert everything["ok"] and everything["data"]["count"] == everything["data"]["total"] > 25
    one = _dispatch_command("radio_band_plan", {"freq_khz": 10000})
    assert one["ok"] and ids(one["data"]) == ["wwv_time"] and one["data"]["entries"][0]["rete"] == "pubblica"
    cat = _dispatch_command("radio_band_plan", {"category": "aero_weather"})
    assert cat["ok"] and set(ids(cat["data"])) == {"volmet_europe", "volmet_northamerica"}
    nothing = _dispatch_command("radio_band_plan", {"freq_khz": 13000})
    assert nothing["ok"] and nothing["data"]["count"] == 0 and "no entry in the plan" in nothing["data"]["note"]
    # nessun rifiuto: polizia, emergenza, soccorso si chiedono come ogni altra categoria
    for args in ({"category": "police"}, {"category": "emergenza"}, {"freq_khz": 2182}, {"freq_khz": "121500"}):
        asked = _dispatch_command("radio_band_plan", args)
        assert asked["ok"] is True and asked["data"]["count"] >= 1, args
    private = _dispatch_command("radio_band_plan", {"freq_khz": 2182})["data"]["entries"][0]
    assert private["rete"] == "privata" and private["rete_note"] == PRIVATE_NOTE
    vhf = _dispatch_command("radio_band_plan", {"freq_khz": "121500"})["data"]["entries"][0]
    assert vhf["kiwisdr"] is False and "VHF/UHF receiver is needed" in vhf["receiver_note"]
    bad = _dispatch_command("radio_band_plan", {"category": "tv"})
    assert bad["ok"] is False and bad["detail"].startswith("bad arguments: unknown category")
    assert _dispatch_command("radio_band_plan", {"freq_khz": "tanto"})["detail"] == "bad arguments: freq_khz must be a number"
    monkeypatch.setattr(bp, "PLAN_PATH", tmp_path / "missing.json")
    gone = _dispatch_command("radio_band_plan", {})
    assert gone["ok"] is False and gone["detail"].startswith("radio band plan unreadable")

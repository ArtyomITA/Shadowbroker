"""radio_band_plan (D4 tappa 1): frequenze da ascoltare, ognuna con fonte e campo `rete` (pubblica o privata).

Nessun rifiuto: polizia, soccorso ed emergenza si possono chiedere e ascoltare (solo ricezione, mai trasmettere).
"""

import json

import pytest

from services import radio_band_plan as bp

KIWI_MODES = {"am", "amn", "usb", "lsb", "cw", "cwn", "nbfm", "iq", "sam"}
PRIVATE_NOTE = "rete privata di servizio: l'ascolto e' a responsabilita' dell'utente"  # le parole esatte di Adrian
PRIVATE_CATEGORIES = {"distress", "emergency_services"}
EIBI = "https://www.eibispace.de/dx/sked-b26.csv"
IARU = "https://www.irts.ie/dnloads/IARU-R1-Bandplan-HF-2020.pdf"
CB_SOURCE = "https://en.wikipedia.org/wiki/Citizens_band_radio"


def ids(result):
    return [e["id"] for e in result["entries"]]


def every_entry(**kwargs):
    """Tutte le voci che corrispondono, pagina dopo pagina (una risposta ne porta al massimo 100)."""
    out, offset = [], 0
    for _ in range(20):  # un limite: se la paginazione si rompe il test fallisce, non si pianta
        page = bp.band_plan(limit=100, offset=offset, **kwargs)
        out += page["entries"]
        if not page["omitted"]:
            return out
        offset = page["next_offset"]
    raise AssertionError("paging never ends")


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
        # ogni voce dichiara la rete; soccorso ed emergenza sono sempre private; fuori da quelle, private solo le radio di servizio
        assert e["rete"] in ("pubblica", "privata"), e["id"]
        if e["category"] in PRIVATE_CATEGORIES:
            assert e["rete"] == "privata", e["id"]
        if e["rete"] == "privata":
            assert e["category"] in PRIVATE_CATEGORIES or e["id"].startswith(("eibi_coast_", "eibi_aeradio_")), e["id"]
        if e["id"].startswith("eibi_"):  # voci dal file EiBi: la fonte lo dice, gli orari ci sono, il modo non si inventa
            assert e["source"] == EIBI and "EiBi" in e["source_note"] and e["times_utc"], e["id"]
            assert "mode" not in e and set(map(float, e["times_utc"])) <= set(map(float, e["freqs_khz"])), e["id"]
            assert all(len(times) <= 7 for times in e["times_utc"].values()), e["id"]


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
    assert ids(bp.band_plan(category="time_signal"))[:4] == ["wwv_time", "rwm_time", "dcf77_time", "msf_time"]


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
    # REVISORE #1114 N2: nessuna voce che sembri di polizia (il SAR aeronautico non lo e'): vuoto, detto, e dove stanno le altre
    assert out["entries"] == [] and out["count"] == 0 and out["national"] is True and out["not_in_plan"] is True
    assert bp.NATIONAL_NOTE in out["note"] and "national and licensed per area" in out["note"]
    assert "category=distress (8 entries listed)" in out["note"] and "category=emergency_services (1 listed)" in out["note"]
    assert ids(bp.band_plan(category=text, freq_khz=3023)) == ["sar_hf_aero"]  # una frequenza chiesta per nome si trova


@pytest.mark.parametrize(
    "text",
    ["pompieri", "Guardia Costiera", "coast guard", "protezione civile", "civil-protection", "polizia locale", "sheriff", "guardia di finanza"],
)
def test_more_national_service_words_are_understood(text):
    out = bp.band_plan(category=text)
    assert out["entries"] == [] and out["national"] is True and bp.NATIONAL_NOTE in out["note"]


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
    seen = every_entry()
    assert len(seen) == len(bp.load_plan())
    for entry in seen:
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
    by_id = {e["id"]: e for e in every_entry()}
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


# ------------------------------------------------------------------ pezzo B: CB, CW, radiodiffusione estera, servizi, pagine


IARU_CW = {  # IARU Region 1 HF band plan 2020, segmenti CW (Morse) delle bande radioamatori
    "cw_2200m": [135.7, 137.8], "cw_630m": [472, 475], "cw_160m": [1810, 1838], "cw_80m": [3500, 3570],
    "cw_40m": [7000, 7040], "cw_30m": [10100, 10130], "cw_20m": [14000, 14070], "cw_17m": [18068, 18095],
    "cw_15m": [21000, 21070], "cw_12m": [24890, 24915], "cw_10m": [28000, 28070],
}


def test_every_eibi_entry_cites_the_readme_that_allows_the_use():
    eibi = [e for e in every_entry() if e["id"].startswith("eibi_")]
    assert len(eibi) == 97
    for e in eibi:  # la licenza dichiarata e' quella che il readme dice, con l'indirizzo dove si legge
        assert "eibispace.de/dx/README.TXT" in e["source_note"] and "free to download, use, copy or distribute" in e["source_note"], e["id"]


def test_cw_20m_reaches_the_qrp_centre_of_activity_up_to_14070():
    # nel PDF IARU R1 2020 la riga 14060-14070 e' CW (centro QRP a 14060): la voce non si ferma a 14060
    for khz in (14000, 14055, 14060, 14065, 14070):
        assert "cw_20m" in ids(bp.band_plan(freq_khz=khz)), khz
    assert "cw_20m" not in ids(bp.band_plan(freq_khz=14071))
    what = next(e for e in every_entry(category="amateur") if e["id"] == "cw_20m")["what"]
    assert "14060 kHz CW QRP centre of activity" in what and "14055 kHz QRS" in what


def test_cb_has_forty_channels_and_the_channels_the_source_names():
    by_id = {e["id"]: e for e in every_entry(category="cb")}
    assert set(by_id) == {"cb_27mhz", "cb_channel_9", "cb_channel_19", "cb_italy_channel_5"}
    channels = by_id["cb_27mhz"]["freqs_khz"]
    assert len(channels) == 40 and channels[0] == 26965 and channels[-1] == 27405 and channels == sorted(channels)
    assert (channels[8], channels[18], channels[4]) == (27065, 27185, 27015)  # canali 9, 19 e 5
    assert by_id["cb_channel_9"]["freqs_khz"] == [27065] and by_id["cb_channel_19"]["freqs_khz"] == [27185]
    assert by_id["cb_italy_channel_5"]["freqs_khz"] == [27015] and "Italy" in by_id["cb_italy_channel_5"]["what"]
    for entry in by_id.values():  # ogni voce: fonte, AM, rete pubblica, un KiwiSDR la riceve
        assert entry["source"] == CB_SOURCE and entry["mode"] == "am" and entry["rete"] == "pubblica" and entry["kiwisdr"], entry["id"]
    # le frasi sui canali dicono per quali paesi la fonte lo afferma, non "ovunque"
    assert "USA" in by_id["cb_channel_9"]["what"] and "UK" in by_id["cb_channel_19"]["what"]


@pytest.mark.parametrize("text", ["cb", "CB", "citizens band", "truckers", "camionisti", "27mhz"])
def test_cb_and_trucker_words_give_the_cb_category(text):
    assert ids(bp.band_plan(category=text)) == ids(bp.band_plan(category="cb"))
    assert bp.band_plan(category=text)["count"] == 4 and bp.NATIONAL_NOTE not in bp.band_plan(category=text)["note"]


def test_cb_channel_lookup_by_frequency():
    assert ids(bp.band_plan(freq_khz=27185)) == ["cb_27mhz", "cb_channel_19"]
    assert ids(bp.band_plan(freq_khz=27065)) == ["cb_27mhz", "cb_channel_9"]
    assert ids(bp.band_plan(freq_khz=27015)) == ["cb_27mhz", "cb_italy_channel_5"]
    assert ids(bp.band_plan(freq_khz=26965)) == ["cb_27mhz"]
    assert ids(bp.band_plan(freq_khz=27410)) == []  # sopra il canale 40


def test_cw_segments_follow_the_iaru_plan_and_are_cw():
    by_id = {e["id"]: e for e in every_entry(category="amateur")}
    for entry_id, bounds in IARU_CW.items():
        entry = by_id[entry_id]
        assert entry["range_khz"] == bounds and entry["mode"] == "cw" and entry["rete"] == "pubblica", entry_id
        assert entry["source"] == IARU and entry["source_note"] and "CW" in entry["name"], entry_id
    assert ids(bp.band_plan(freq_khz=7030)) == ["ham_40m", "cw_40m"]  # la banda larga e il suo segmento Morse
    assert ids(bp.band_plan(freq_khz=7100)) == ["ham_40m"]


def test_eibi_entries_cover_foreign_broadcast_time_signals_weather_and_service_radio():
    seen = every_entry()
    by_kind = {}
    for entry in seen:
        if entry["id"].startswith("eibi_"):
            by_kind.setdefault(entry["id"].split("_")[1], []).append(entry)
    assert len(by_kind["sw"]) >= 40 and len(by_kind["mw"]) >= 5 and len(by_kind["ts"]) >= 8
    assert len(by_kind["wx"]) >= 8 and len(by_kind["coast"]) >= 4 and len(by_kind["aeradio"]) == 1 and len(by_kind["volmet"]) == 1
    assert {e["category"] for e in by_kind["sw"] + by_kind["mw"]} == {"broadcast"}
    assert {e["category"] for e in by_kind["ts"]} == {"time_signal"} and {e["category"] for e in by_kind["volmet"]} == {"aero_weather"}
    assert {e["category"] for e in by_kind["wx"] + by_kind["coast"] + by_kind["aeradio"]} == {"utility"}
    assert {e["rete"] for e in by_kind["sw"] + by_kind["mw"] + by_kind["ts"] + by_kind["wx"]} == {"pubblica"}
    assert {e["rete"] for e in by_kind["coast"] + by_kind["aeradio"]} == {"privata"}  # radio di servizio: nota di responsabilita'
    assert all(e["rete_note"] == PRIVATE_NOTE for e in by_kind["coast"] + by_kind["aeradio"])
    # cio' che il piano lascia fuori di proposito (numeri, militari, non identificati) non c'e', e il piano lo dice
    names = " ".join(e["name"] for e in seen)
    for word in ("Numbers", "The Pip", "Stalingrad", "French Navy", "DIGITAL"):
        assert word not in names, word
    plan_note = json.loads(bp.PLAN_PATH.read_text(encoding="utf-8"))["note"]
    assert "number stations" in plan_note and "military" in plan_note and "unidentified" in plan_note


def test_time_signals_of_10000_khz_are_all_listed_with_their_sources():
    entries = bp.band_plan(freq_khz=10000, category="time_signal")["entries"]
    assert ids({"entries": entries})[0] == "wwv_time" and len(entries) >= 3
    assert all(e["rete"] == "pubblica" and e["source"].startswith("https://") for e in entries)
    assert any(e["id"] == "eibi_ts_wwvh_hawaii_f_ann" for e in entries)


def test_utility_words_and_category():
    out = bp.band_plan(category="utility", limit=100)
    assert out["count"] == 18 and {e["category"] for e in out["entries"]} == {"utility"}
    assert ids(bp.band_plan(category="coast radio", limit=100)) == ids(out)
    assert {e["rete"] for e in out["entries"]} == {"pubblica", "privata"}


def test_the_plan_is_paged_and_says_what_is_left_out():
    first = bp.band_plan()
    assert first["shown"] == len(first["entries"]) == bp.DEFAULT_LIMIT == 30
    assert first["omitted"] == first["count"] - 30 > 0 and first["next_offset"] == 30
    assert f"{first['omitted']} more entries match" in first["note"] and "offset=30" in first["note"]
    second = bp.band_plan(offset=first["next_offset"])
    assert set(ids(first)).isdisjoint(ids(second)) and second["count"] == first["count"]
    # le pagine, insieme, sono il piano intero senza buchi ne' doppioni
    pages, offset = [], 0
    for _ in range(20):
        page = bp.band_plan(limit=45, offset=offset)
        pages += ids(page)
        if not page["omitted"]:
            assert "next_offset" not in page and "more entries match" not in page["note"]
            break
        offset = page["next_offset"]
    else:
        raise AssertionError("paging never ends")
    assert pages == [e["id"] for e in bp.load_plan()] and len(pages) == len(set(pages))
    # tutto in una pagina: niente omessi, niente invito a chiedere altro
    whole = bp.band_plan(category="distress")
    assert whole["omitted"] == 0 and "next_offset" not in whole and "more entries match" not in whole["note"]


def test_offset_past_the_end_says_so_and_is_not_an_empty_plan():
    out = bp.band_plan(category="distress", offset=50)
    assert out["entries"] == [] and out["count"] == 8 and out["omitted"] == 0 and "not_in_plan" not in out
    assert "offset 50 is past the last of the 8 matching entries" in out["note"]


@pytest.mark.parametrize("name,bad", [("limit", 0), ("limit", 101), ("limit", -1), ("limit", "x"), ("limit", 2.5), ("limit", True), ("offset", -1), ("offset", "x"), ("offset", 1.5), ("offset", False)])
def test_limit_and_offset_must_be_whole_numbers_in_range(name, bad):
    with pytest.raises(ValueError, match=name):
        bp.band_plan(**{name: bad})


def test_limit_and_offset_accept_numbers_as_text_and_empty():
    assert ids(bp.band_plan(limit="3", offset="1")) == ids(bp.band_plan(limit=4))[1:]
    assert bp.band_plan(limit="", offset=None)["shown"] == 30
    assert bp.band_plan(limit=100)["shown"] == 100 and bp.band_plan(limit=1)["shown"] == 1


def test_manifest_lists_radio_band_plan():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert len(re.findall(r'"name": "radio_band_plan"', text)) == 1  # voce lunga del manifesto
    assert len(re.findall(r'"radio_band_plan": \{', text)) == 1  # voce corta del catalogo comandi
    start = text.index('"name": "radio_band_plan"')
    entry = text[start:text.index('"name": "radio_smeter"', start)]  # solo la voce di radio_band_plan
    assert "refused" not in entry.lower() and "public bands only" not in entry
    for word in ("distress", "emergency_services", "rete (pubblica|privata|non classificata)", "rete_note?", "kiwisdr", "receiver_note", "not_in_plan",
                 "cb or utility", "CW (Morse)", "foreign stations", "30 (limit up to 100)",
                 '"limit": {"type": "int"', '"offset": {"type": "int"', "omitted (matched but not in this answer)", "next_offset? (ask again from here)"):
        assert word in entry, word
    short = text[text.index('"radio_band_plan": {'):][:1400]
    assert "distress|emergency_services|cb|utility" in short and "rete" in short and '"limit": "int' in short and '"offset"' in short


def test_channel_command(tmp_path, monkeypatch):
    from services.openclaw_channel import READ_COMMANDS, WRITE_COMMANDS, _dispatch_command
    from services.openclaw_routing import LATENCY_TIER_MS

    assert "radio_band_plan" in READ_COMMANDS and "radio_band_plan" not in WRITE_COMMANDS
    assert "radio_band_plan" in LATENCY_TIER_MS
    everything = _dispatch_command("radio_band_plan", {})
    assert everything["ok"] and everything["data"]["count"] == everything["data"]["total"] > 25
    one = _dispatch_command("radio_band_plan", {"freq_khz": 10000})
    assert one["ok"] and ids(one["data"])[0] == "wwv_time" and one["data"]["entries"][0]["rete"] == "pubblica"
    assert one["data"]["count"] == len(ids(one["data"])) > 1  # 10000 kHz: anche altri segnali orari (fonte EiBi)
    paged = _dispatch_command("radio_band_plan", {"category": "broadcast", "limit": "5", "offset": 2})
    assert paged["ok"] and paged["data"]["shown"] == 5 and paged["data"]["next_offset"] == 7
    assert paged["data"]["omitted"] == paged["data"]["count"] - 7 > 0
    assert ids(paged["data"]) == ids(bp.band_plan(category="broadcast", limit=7))[2:]
    assert _dispatch_command("radio_band_plan", {"limit": 0})["detail"] == "bad arguments: limit must be between 1 and 100"
    cat = _dispatch_command("radio_band_plan", {"category": "aero_weather"})
    assert cat["ok"] and set(ids(cat["data"])) == {"volmet_europe", "volmet_northamerica", "eibi_volmet_raf_volmet_military_1"}
    nothing = _dispatch_command("radio_band_plan", {"freq_khz": 13000})
    assert nothing["ok"] and nothing["data"]["count"] == 0 and "no entry in the plan" in nothing["data"]["note"]
    # nessun rifiuto: polizia, emergenza, soccorso si chiedono come ogni altra categoria
    for args in ({"category": "emergenza"}, {"freq_khz": 2182}, {"freq_khz": "121500"}):
        asked = _dispatch_command("radio_band_plan", args)
        assert asked["ok"] is True and asked["data"]["count"] >= 1, args
    police = _dispatch_command("radio_band_plan", {"category": "police"})
    assert police["ok"] is True and police["data"]["entries"] == [] and police["data"]["national"] is True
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

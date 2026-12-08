"""radio_band_plan (D4 tappa 1): frequenze pubbliche da ascoltare; polizia, soccorsi ed emergenze rifiutati."""

import json

import pytest

from services import radio_band_plan as bp

KIWI_MODES = {"am", "amn", "usb", "lsb", "cw", "cwn", "nbfm", "iq", "sam"}


def ids(result):
    return [e["id"] for e in result["entries"]]


def test_shipped_plan_is_valid():
    plan = bp.load_plan()
    assert 15 <= len(plan) <= 25
    assert len({e["id"] for e in plan}) == len(plan)
    assert {e["category"] for e in plan} == set(bp.CATEGORIES)
    for e in plan:
        assert e["source"].startswith("https://"), e["id"]
        assert e["mode"] in KIWI_MODES, e["id"]
        assert e["name"] and e["what"], e["id"]
        assert ("freqs_khz" in e) != ("range_khz" in e), e["id"]  # una forma sola
        freqs = e.get("freqs_khz") or e["range_khz"]
        assert all(isinstance(f, (int, float)) and 0 < f <= 30000 for f in freqs), e["id"]  # KiwiSDR: 0-30 MHz
        if "range_khz" in e:
            assert e["range_khz"][0] < e["range_khz"][1], e["id"]
        assert not bp.refused_topic(e["name"] + " " + e["what"]), e["id"]


def test_plan_has_no_distress_frequency():
    for e in bp.load_plan():
        for centre, half in bp._DISTRESS_KHZ:
            assert not bp.covers(e, centre), (e["id"], centre)
            for f in e.get("freqs_khz") or []:
                assert abs(f - centre) > half, (e["id"], f)


def test_no_filter_returns_everything_with_counts():
    out = bp.band_plan()
    assert out["count"] == out["total"] == len(bp.load_plan())
    assert out["categories"] == list(bp.CATEGORIES)
    assert "public bands only" in out["note"]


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
    assert not isinstance(exc.value, bp.Refused)
    assert "'pirates'" in str(exc.value) and "maritime_weather" in str(exc.value)
    with pytest.raises(ValueError, match="must be text"):
        bp.band_plan(category=7)
    assert bp.band_plan(category="")["count"] == bp.band_plan()["count"]


@pytest.mark.parametrize(
    "text",
    ["police", "Polizia di Stato", "carabinieri", "emergency services", "emergenza", "search and rescue", "SAR",
     "soccorso alpino", "distress", "mayday", "fire brigade", "vigili del fuoco", "ambulance", "118", "112",
     "scanner", "OpenMHz"],
)
def test_police_and_emergency_categories_are_refused(text):
    with pytest.raises(bp.Refused) as exc:
        bp.band_plan(category=text)
    assert "out of scope" in str(exc.value)
    assert isinstance(exc.value, ValueError)


@pytest.mark.parametrize("text", ["time signal", "broadcast", "aero_weather", "fireworks", "sarcasm", "tsar", "ems2", "farmacia"])
def test_ordinary_words_are_not_refused(text):
    assert not bp.refused_topic(text)


def test_refused_topic_ignores_non_text():
    assert bp.refused_topic(None) is False and bp.refused_topic(112) is False


@pytest.mark.parametrize("khz", [500, 500.9, 2182, 2182.9, 4125, 4208.5, 8291, 16804.5, 121500, 121520, 156800, 243000, 406000, 406090])
def test_distress_frequencies_are_refused(khz):
    with pytest.raises(bp.Refused, match="distress frequency"):
        bp.band_plan(freq_khz=khz)
    assert bp.refused_freq(khz)


@pytest.mark.parametrize("khz", [518, 490, 4209.5, 4208.6, 2184.0, 121400, 156700, 406200, 14100])
def test_neighbours_of_distress_frequencies_are_not_refused(khz):
    assert bp.refused_freq(khz) is None


def test_freq_filter_matches_ranges_and_channels():
    assert set(ids(bp.band_plan(freq_khz=14100))) == {"ham_20m", "ncdxf_beacons"}
    assert ids(bp.band_plan(freq_khz=14100, category="beacon")) == ["ncdxf_beacons"]
    assert ids(bp.band_plan(freq_khz=77.5)) == ["dcf77_time"]
    assert ids(bp.band_plan(freq_khz=518)) == ["navtex_518"]
    assert ids(bp.band_plan(freq_khz=5505)) == ["volmet_europe"]
    assert ids(bp.band_plan(freq_khz=1000)) == ["mw_broadcast"]


def test_freq_filter_edges():
    assert "ham_80m" in ids(bp.band_plan(freq_khz=3800))  # estremo incluso
    assert "ham_80m" in ids(bp.band_plan(freq_khz=3500))
    assert "ham_80m" not in ids(bp.band_plan(freq_khz=3800.01))
    assert "ham_80m" not in ids(bp.band_plan(freq_khz=3499.99))
    assert "ncdxf_beacons" in ids(bp.band_plan(freq_khz=14100.5))  # tolleranza mezzo kHz, estremo incluso
    assert "ncdxf_beacons" in ids(bp.band_plan(freq_khz=14099.5))
    assert "ncdxf_beacons" not in ids(bp.band_plan(freq_khz=14100.6))
    assert "ncdxf_beacons" not in ids(bp.band_plan(freq_khz=14099.4))


def test_freq_filter_with_nothing_found_says_so():
    out = bp.band_plan(freq_khz=12345)
    assert out["entries"] == [] and out["count"] == 0 and out["total"] == len(bp.load_plan())
    assert out["note"].startswith("no entry in the plan covers that")
    both = bp.band_plan(freq_khz=14100, category="broadcast")
    assert both["count"] == 0 and "no entry" in both["note"]


def test_freq_text_number_and_empty():
    assert ids(bp.band_plan(freq_khz="14100")) == ids(bp.band_plan(freq_khz=14100))
    assert bp.band_plan(freq_khz="")["count"] == bp.band_plan(freq_khz=None)["count"] == bp.band_plan()["count"]


@pytest.mark.parametrize("bad", ["ten", float("nan"), float("inf"), 0, -5, True, False])
def test_bad_freq_is_a_clear_error(bad):
    with pytest.raises(ValueError, match="freq_khz"):
        bp.band_plan(freq_khz=bad)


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
}
REFERENCE_RANGES = {
    "lw_broadcast": [148.5, 283.5], "mw_broadcast": [526.5, 1606.5], "sw_49m": [5900, 6200], "sw_41m": [7200, 7450],
    "sw_31m": [9400, 9900], "sw_25m": [11600, 12100], "sw_19m": [15100, 15800], "ham_80m": [3500, 3800],
    "ham_40m": [7000, 7200], "ham_20m": [14000, 14350], "ham_10m": [28000, 29700],
}


def test_reference_frequencies_are_exact():
    by_id = {e["id"]: e for e in bp.band_plan()["entries"]}
    for entry_id, freqs in REFERENCE_FREQS.items():
        assert by_id[entry_id]["freqs_khz"] == freqs, entry_id
    for entry_id, bounds in REFERENCE_RANGES.items():
        assert by_id[entry_id]["range_khz"] == bounds, entry_id
    assert by_id["navtex_490"]["category"] == by_id["navtex_518"]["category"] == "maritime_weather"
    assert by_id["dcf77_time"]["category"] == "time_signal"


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


def test_channel_command(tmp_path, monkeypatch):
    from services.openclaw_channel import READ_COMMANDS, WRITE_COMMANDS, _dispatch_command
    from services.openclaw_routing import LATENCY_TIER_MS

    assert "radio_band_plan" in READ_COMMANDS and "radio_band_plan" not in WRITE_COMMANDS
    assert "radio_band_plan" in LATENCY_TIER_MS
    everything = _dispatch_command("radio_band_plan", {})
    assert everything["ok"] and everything["data"]["count"] == everything["data"]["total"] > 15
    one = _dispatch_command("radio_band_plan", {"freq_khz": 10000})
    assert one["ok"] and ids(one["data"]) == ["wwv_time"]
    cat = _dispatch_command("radio_band_plan", {"category": "aero_weather"})
    assert cat["ok"] and set(ids(cat["data"])) == {"volmet_europe", "volmet_northamerica"}
    nothing = _dispatch_command("radio_band_plan", {"freq_khz": 13000})
    assert nothing["ok"] and nothing["data"]["count"] == 0 and "no entry in the plan" in nothing["data"]["note"]
    # fuori perimetro: rifiutato con un motivo che comincia per "refused", non un "argomenti sbagliati"
    for args in ({"category": "police"}, {"category": "emergenza"}, {"freq_khz": 2182}, {"freq_khz": "121500"}):
        refused = _dispatch_command("radio_band_plan", args)
        assert refused["ok"] is False and refused["detail"].startswith("refused: "), args
    bad = _dispatch_command("radio_band_plan", {"category": "tv"})
    assert bad["ok"] is False and bad["detail"].startswith("bad arguments: unknown category")
    assert _dispatch_command("radio_band_plan", {"freq_khz": "tanto"})["detail"] == "bad arguments: freq_khz must be a number"
    monkeypatch.setattr(bp, "PLAN_PATH", tmp_path / "missing.json")
    gone = _dispatch_command("radio_band_plan", {})
    assert gone["ok"] is False and gone["detail"].startswith("radio band plan unreadable")

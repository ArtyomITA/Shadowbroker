"""radio_networks_near (D4 tappa 1, T42): le reti radio di una zona da fonti aperte. Nessun test esce in rete:
`requests.get` e' finto, le risposte sono quelle vere (Overpass Berlino/Roma, RadioID, Nominatim) accorciate."""

import json
import threading
import time

import pytest
import requests

from services import radio_band_plan as bp
from services import radio_networks as rn

PRIVATE_NOTE = "rete privata di servizio: l'ascolto e' a responsabilita' dell'utente"
OVERPASS = "overpass-api.de"
NOMINATIM = "nominatim.openstreetmap.org"
RADIOID = "radioid.net"


class Resp:
    def __init__(self, data=None, code=200, raw=None):
        self.status_code = code
        self.content = raw if raw is not None else json.dumps(data).encode()


def node(i, lat, lon, **tags):
    return {"type": "node", "id": i, "lat": lat, "lon": lon, "tags": tags}


ELEMENTS = [
    node(1, 52.50, 13.40, **{"communication:bos": "yes", "operator": "Polizei Berlin"}),
    node(2, 52.51, 13.41, **{"communication:bos": "yes", "operator": "Polizei Berlin"}),
    node(3, 52.60, 13.50, **{"communication:bos": "yes", "operator": "Berliner Feuerwehr"}),
    node(4, 52.52, 13.42, **{"communication:bos": "no", "operator": "Nessuno"}),
    node(5, 52.53, 13.30, **{"communication:gsm-r": "yes", "operator": "DB InfraGO"}),
    node(6, 52.54, 13.31, **{"communication:gsm-r": "yes", "communication:emergency": "yes", "operator": "DB InfraGO"}),
    node(7, 52.55, 13.20, **{"communication:pmr": "yes"}),
    node(8, 52.56, 13.10, **{"communication:aeronautical": "yes", "operator": "Flughafen"}),
    {"type": "way", "id": 9, "center": {"lat": 52.57, "lon": 13.12},
     "tags": {"communication:amateur_radio:repeater": "fm", "communication:amateur_radio:repeater:frequency_out": "145.6125",
              "communication:amateur_radio:callsign": "DB0AAA", "communication:amateur_radio:repeater:modulation": "FM"}},
    {"type": "relation", "id": 10, "tags": {"communication:gsm-r": "yes", "operator": "Senza punto"}},  # niente centro: niente distanza
]
OVERPASS_ANSWER = {"elements": ELEMENTS, "osm3s": {"timestamp_osm_base": "2026-12-09T20:10:05Z"}}
NOMINATIM_ANSWER = {"address": {"city": "Berlin", "country": "Germany"}, "namedetails": {"name": "Berlin"}}
RADIOID_ANSWER = {"count": 2, "results": [
    {"callsign": "DB0DMR", "frequency": "439.50000", "offset": "-7.6000", "city": "Berlin", "state": "Berlin", "identity_id": 262001,
     "color_code": 1, "ipsc_network": "BrandMeister", "status": "Operational"},
    {"callsign": "DB0XYZ", "frequency": "438.82500", "offset": "-7.6000", "city": "Berlin", "state": "Berlin", "identity_id": 262002,
     "color_code": 1, "ipsc_network": "", "status": "Operational"},
]}


class Net:
    """requests.get finto: una risposta per fonte, tutte le chiamate registrate."""

    def __init__(self):
        self.calls = []
        self.answers = {OVERPASS: Resp(OVERPASS_ANSWER), NOMINATIM: Resp(NOMINATIM_ANSWER), RADIOID: Resp(RADIOID_ANSWER)}

    def __call__(self, url, params=None, **kw):
        self.calls.append((url, dict(params or {}), kw))
        answer = next(a for host, a in self.answers.items() if host in url)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def count(self, host):
        return sum(1 for url, _, _ in self.calls if host in url)


@pytest.fixture
def net(monkeypatch, tmp_path):
    n = Net()
    monkeypatch.setattr(rn.requests, "get", n)
    monkeypatch.setattr(rn.time, "sleep", lambda s: None)
    monkeypatch.delenv(rn.SOURCES_ENV, raising=False)
    monkeypatch.setenv("RADIO_DATI_DIR", str(tmp_path / "radio_dati"))  # mai i file veri della macchina
    for d in (rn._cache, rn._last_call, rn._cooldown):
        d.clear()
    return n


def by_id(out):
    return {n["id"]: n for n in out["networks"]}


# ------------------------------------------------------------------ la risposta piena

def test_full_answer_has_networks_rete_source_and_dates(net):
    out = rn.networks_near(52.52, 13.405, 20)
    assert out["complete"] is True and [s["name"] for s in out["sources"]] == ["osm", "radioid"] and all(s["ok"] for s in out["sources"])
    osm = out["sources"][0]
    assert osm["data_date"] == "2026-12-09T20:10:05Z" and "ODbL" in osm["licence"] and osm["retrieved_at"].endswith("Z")
    nets = by_id(out)
    bos = nets["osm:bos:Polizei Berlin"]
    assert bos["rete"] == "privata" and bos["rete_note"] == PRIVATE_NOTE and bos["category"] == "public_safety"
    assert bos["sites"] == 2 and bos["system"] == "TETRA" and bos["digital"] is True and bos["encrypted"] is True
    assert bos["source"] == "osm" and bos["source_url"].startswith("https://www.openstreetmap.org/node/") and bos["facts_source"].startswith("https://de.wikipedia.org/")
    assert "Germany" in bos["facts_note"] or "German" in bos["facts_note"]
    assert bos["distance_km"] == min(n["distance_km"] for n in [bos]) and bos["distance_km"] < 3
    assert "osm:bos:Nessuno" not in nets  # communication:bos=no non e' una rete
    gsmr = nets["osm:gsm_r:DB InfraGO"]
    assert gsmr["category"] == "railways" and gsmr["system"] == "GSM-R" and gsmr["digital"] is True and gsmr["encrypted"] is None and gsmr["sites"] == 2
    assert "876-880" in gsmr["band"] and gsmr["rete"] == "privata"
    # un traliccio con due tag e' in entrambe le reti, ciascuna con il suo conteggio
    assert nets["osm:emergency:DB InfraGO"]["sites"] == 1 and nets["osm:emergency:DB InfraGO"]["category"] == "public_safety"
    assert nets["osm:pmr:unspecified"]["category"] == "companies" and "operator" not in nets["osm:pmr:unspecified"]
    assert nets["osm:aeronautical:Flughafen"]["category"] == "airports"
    rep = nets["osm:way/9"]
    assert rep["kind"] == "amateur_repeater" and rep["rete"] == "pubblica" and "rete_note" not in rep
    assert rep["frequency_mhz"] == 145.6125 and rep["digital"] is False and rep["encrypted"] is None
    assert nets["osm:gsm_r:Senza punto"]["sites"] == 1 and "distance_km" not in nets["osm:gsm_r:Senza punto"]
    dmr = nets["radioid:262001:439.50000"]
    assert dmr["system"] == "DMR" and dmr["digital"] is True and dmr["rete"] == "pubblica" and dmr["frequency_mhz"] == 439.5
    assert dmr["color_code"] == 1 and dmr["network"] == "BrandMeister" and "network" not in nets["radioid:262002:438.82500"]
    assert all(n["works_now"] is None for n in out["networks"])  # mai inventato
    assert "null" in out["works_now_note"] and "KiwiSDR" in out["works_now_note"]
    assert "licence registers" in out["not_covered"] and "radio_band_plan" in out["not_covered"]
    assert out["count"] == out["shown"] == len(out["networks"]) == out["total_before_filters"] and out["omitted"] == 0
    assert "note" not in out  # niente da segnalare: risposta completa
    # i vicini prima, quelli senza punto o senza posizione dopo
    d = [n["distance_km"] for n in out["networks"] if "distance_km" in n]
    assert d == sorted(d) and out["networks"][-1]["id"].startswith("radioid:") or out["networks"][-1]["id"] == "osm:gsm_r:Senza punto"


def test_calls_are_polite_and_keyless(net):
    rn.networks_near(52.52, 13.405, 20)
    assert {c[2]["headers"]["User-Agent"] for c in net.calls} == {"Vergilius-research/1.0 (read-only, low rate)"}
    assert all(c[2]["allow_redirects"] is False and c[2]["timeout"] <= 20 for c in net.calls)
    assert not any("key" in k.lower() or "token" in k.lower() for _, p, _ in net.calls for k in p)
    assert net.count(OVERPASS) == 1 and net.count(NOMINATIM) == 1 and net.count(RADIOID) == 1  # "Berlin" locale e inglese sono uguali: una richiesta
    query = next(p["data"] for url, p, _ in net.calls if OVERPASS in url)
    assert "around:20000,52.52,13.405" in query and f"out tags center {rn.OSM_ELEMENT_CAP}" in query
    for tag in ("communication:bos", "communication:gsm-r", "communication:emergency", "communication:pmr", "communication:aeronautical", rn.REPEATER_TAG):
        assert f'["{tag}"]' in query
    radioid = next(p for url, p, _ in net.calls if RADIOID in url)
    assert radioid == {"city": "Berlin", "country": "Germany"}


def test_roma_asks_radioid_with_the_local_and_the_english_name(net):
    net.answers[NOMINATIM] = Resp({"address": {"city": "Rome", "country": "Italy"}, "namedetails": {"name": "Roma"}})
    net.answers[RADIOID] = Resp({"results": [{"callsign": "IR0UAJ", "frequency": "430.72500", "city": "ROMA", "state": "Lazio", "identity_id": 1, "color_code": 1}]})
    out = rn.networks_near(41.9, 12.5, 15, rete="pubblica")
    assert [p["city"] for url, p, _ in net.calls if RADIOID in url] == ["Roma", "Rome"]
    assert out["sources"][1]["queried_cities"] == ["Roma", "Rome"]
    assert [n["id"] for n in out["networks"] if n["source"] == "radioid"] == ["radioid:1:430.72500"]  # lo stesso ponte da due richieste: uno solo


# ------------------------------------------------------------------ filtri

@pytest.mark.parametrize("word,expected", [("police", "public_safety"), ("Vigili del fuoco", "public_safety"), ("fire", "public_safety"), ("civil-protection", "public_safety"),
                                           ("ferrovie", "railways"), ("GSM-R", "railways"), ("airport", "airports"), ("business", "companies"),
                                           ("radioamatori", "amateur"), ("port", "ports"), ("taxi", "transport"), ("sicurezza", "security"), ("", None), (None, None)])
def test_category_words(word, expected):
    assert rn._category(word) == expected


def test_bad_arguments_are_clear_errors(net):
    for kw, text in [({"category": "gelati"}, "category must be one of"), ({"rete": "segreta"}, "rete must be"), ({"digital": "forse"}, "digital must be true or false"),
                     ({"encrypted": "boh"}, "encrypted must be true or false"), ({"radius_km": "tanto"}, "radius_km"), ({"limit": "x"}, "limit")]:
        with pytest.raises(ValueError, match=text):
            rn.networks_near(52.5, 13.4, **kw)
    with pytest.raises(ValueError):
        rn.networks_near("nord", 13.4)
    assert net.calls == []  # niente rete se gli argomenti sono sbagliati
    assert rn.networks_near(52.5, 13.4, radius_km=9999)["radius_km"] == rn.MAX_RADIUS_KM


def test_filter_rete_and_category(net):
    pub = rn.networks_near(52.52, 13.405, 20, rete="pubblica")
    assert pub["count"] == 3 and {n["rete"] for n in pub["networks"]} == {"pubblica"} and pub["total_before_filters"] > pub["count"]
    assert rn.networks_near(52.52, 13.405, 20, rete="private")["count"] == pub["total_before_filters"] - 3
    assert rn.networks_near(52.52, 13.405, 20, rete="non classificata")["networks"] == []
    police = rn.networks_near(52.52, 13.405, 20, category="police")
    assert {n["category"] for n in police["networks"]} == {"public_safety"} and police["count"] == 3  # 2 BOS + emergency
    assert "note" not in police
    ports = rn.networks_near(52.52, 13.405, 20, category="ports")
    assert ports["networks"] == [] and "no source in this command lists category ports" in ports["note"]
    assert "no network in these sources" not in ports["note"]


def test_filter_digital_leaves_out_unknown_and_says_how_many(net):
    dig = rn.networks_near(52.52, 13.405, 20, digital=True)
    assert all(n["digital"] is True for n in dig["networks"])
    assert "3 networks have no `digital` information" in dig["note"]  # emergenza, PMR, aeronautica: la fonte non dice il sistema
    ana = rn.networks_near(52.52, 13.405, 20, digital="analog")
    assert [n["id"] for n in ana["networks"]] == ["osm:way/9"]


def test_filter_encrypted_only_where_the_source_says(net):
    enc = rn.networks_near(52.52, 13.405, 20, encrypted=True)
    assert {n["id"] for n in enc["networks"]} == {"osm:bos:Polizei Berlin", "osm:bos:Berliner Feuerwehr"}
    assert all(n["encrypted"] is True and n["facts_source"] for n in enc["networks"])
    assert "networks have no `encrypted` information in their source" in enc["note"]
    assert rn.networks_near(52.52, 13.405, 20, encrypted=False)["networks"] == []  # nessuna fonte dice "non cifrata"


# ------------------------------------------------------------------ a pagine

def test_paging_says_what_is_left(net):
    first = rn.networks_near(52.52, 13.405, 20, limit=4)
    assert first["shown"] == 4 and first["omitted"] == first["count"] - 4 > 0 and first["next_offset"] == 4
    assert f"{first['omitted']} more networks match" in first["note"] and "offset=4" in first["note"]
    rest = rn.networks_near(52.52, 13.405, 20, limit=50, offset=first["next_offset"])
    assert first["shown"] + rest["shown"] == first["count"] and rest["omitted"] == 0 and "next_offset" not in rest
    assert not {n["id"] for n in first["networks"]} & {n["id"] for n in rest["networks"]}
    past = rn.networks_near(52.52, 13.405, 20, offset=500)
    assert past["networks"] == [] and "ask from offset=0" in past["note"]


def test_limit_is_capped(net):
    net.answers[OVERPASS] = Resp({"elements": [node(i, 52.5, 13.4, **{"communication:pmr": "yes", "operator": f"Azienda {i}"}) for i in range(rn.MAX_LIMIT + 10)], "osm3s": {}})
    out = rn.networks_near(52.52, 13.405, 20, limit=999)
    assert out["shown"] == rn.MAX_LIMIT and out["count"] == rn.MAX_LIMIT + 10 + 2 and out["omitted"] == 12 and out["next_offset"] == rn.MAX_LIMIT


# ------------------------------------------------------------------ una fonte che non risponde: errore dichiarato, mai zona vuota

@pytest.mark.parametrize("failure,reason", [
    (requests.Timeout("t"), "timeout"), (requests.ConnectionError("c"), "unreachable"), (Resp(code=502, raw=b"<html>busy</html>"), "busy"),
    (Resp(code=429, raw=b""), "busy"), (Resp(code=403, raw=b"no"), "refused"), (Resp(code=301, raw=b""), "refused"),
    (Resp(raw=b"<html><body>Please wait, checking your browser</body></html>"), "bad_answer"), (Resp(raw=b"x" * (rn.MAX_BYTES + 1)), "too_big"),
    (ZeroDivisionError("bug"), "error"),
])
def test_overpass_that_does_not_answer_is_an_error_not_an_empty_zone(net, failure, reason):
    net.answers[OVERPASS] = failure
    out = rn.networks_near(52.52, 13.405, 20)
    osm = out["sources"][0]
    assert osm["ok"] is False and osm["reason"] == reason and osm["note"] and out["complete"] is False
    assert "INCOMPLETE" in out["note"] and "NOT an empty zone" in out["note"] and "osm did not answer" in out["note"]
    assert {n["source"] for n in out["networks"]} == {"radioid"}  # l'altra fonte risponde lo stesso
    assert out["sources"][1]["ok"] is True and "status" not in out
    if reason == "bad_answer":
        assert "checking your browser" in osm["note"]


def test_no_source_answers(net):
    net.answers[OVERPASS] = requests.Timeout("t")
    net.answers[NOMINATIM] = requests.ConnectionError("c")
    out = rn.networks_near(41.9, 12.5, 15)
    assert out["networks"] == [] and out["count"] == 0 and out["complete"] is False and out["status"] == "no_source_answered"
    assert [s["ok"] for s in out["sources"]] == [False, False] and out["sources"][1]["reason"] == "unreachable"
    assert "city name for the point could not be read" in out["sources"][1]["note"]
    assert "no network in these sources" not in out["note"] and "INCOMPLETE" in out["note"]


def test_failed_source_rests_and_good_answers_are_cached(net):
    net.answers[OVERPASS] = Resp(code=502, raw=b"")
    rn.networks_near(52.52, 13.405, 20)
    again = rn.networks_near(52.52, 13.405, 20)
    assert net.count(OVERPASS) == 1  # dopo l'errore la fonte riposa
    assert again["sources"][0]["reason"] == "cooling_down" and "not asked again" in again["sources"][0]["note"]
    rn._cooldown.clear()
    net.answers[OVERPASS] = Resp(OVERPASS_ANSWER)
    ok = rn.networks_near(52.52, 13.405, 20)
    assert ok["complete"] is True and net.count(OVERPASS) == 2
    rn.networks_near(52.52, 13.405, 20, category="police")  # stessa zona: dalla cache, nessuna richiesta
    assert net.count(OVERPASS) == 2 and net.count(RADIOID) == 1 and net.count(NOMINATIM) == 1


def test_one_read_at_a_time_per_source(net):
    assert rn._busy["osm"].acquire(blocking=False)
    try:
        out = rn.networks_near(52.52, 13.405, 20)
    finally:
        rn._busy["osm"].release()
    assert out["sources"][0]["reason"] == "busy" and "another read of osm is in progress" in out["sources"][0]["note"]
    assert net.count(OVERPASS) == 0 and rn._cooldown.get("osm") is None  # non e' un errore della fonte: nessun riposo


def test_pause_between_requests_to_the_same_source(net, monkeypatch):
    slept = []
    monkeypatch.setattr(rn.time, "sleep", slept.append)
    rn.networks_near(52.52, 13.405, 20)
    assert slept == []  # la prima richiesta a ogni fonte parte subito
    net.answers[RADIOID] = Resp({"results": []})
    rn.networks_near(48.85, 2.35, 20)  # zona diversa, subito dopo: pausa prima di richiamare le fonti
    assert slept and max(slept) <= max(rn.MIN_GAP_S.values()) and net.count(OVERPASS) == 2


def test_worst_case_fits_the_channel_timeout():
    from services.openclaw_channel import COMMAND_TIMEOUT

    osm = rn.MIN_GAP_S["osm"] + rn.OVERPASS_CLIENT_S
    radioid = rn.MIN_GAP_S["nominatim"] + rn.NOMINATIM_CLIENT_S + 2 * (rn.MIN_GAP_S["radioid"] + rn.RADIOID_CLIENT_S)
    assert max(osm, radioid) < COMMAND_TIMEOUT - 3  # le due fonti vanno in parallelo
    assert rn.COMMAND_BUDGET_S <= COMMAND_TIMEOUT - 3  # il tetto vero: requests conta connessione e lettura a parte, la somma non basta


def test_hung_source_does_not_hold_the_command(net, monkeypatch):
    """RA12/RA13: una fonte che non finisce non puo' far scadere il comando (30 s): si consegna quello che c'e', INCOMPLETE."""
    release = threading.Event()

    def hung(*args):
        release.wait(10)
        return [], {"name": "osm", "ok": True, "elements": 0}

    monkeypatch.setattr(rn, "_osm_networks", hung)
    monkeypatch.setattr(rn, "COMMAND_BUDGET_S", 0.5)
    start = time.perf_counter()
    out = rn.networks_near(52.52, 13.405, 20)
    took = time.perf_counter() - start
    release.set()
    assert took < 3.0
    osm = next(s for s in out["sources"] if s["name"] == "osm")
    assert osm["ok"] is False and osm["reason"] == "timeout" and "NOT empty" in osm["note"]
    assert out["complete"] is False and "INCOMPLETE" in out["note"] and "osm did not answer" in out["note"]
    assert any(n["source"] == "radioid" for n in out["networks"])  # RadioID aveva risposto: le sue righe ci sono


def test_osm_query_cut_is_declared(net):
    net.answers[OVERPASS] = Resp({"elements": [node(i, 52.5, 13.4, **{"communication:pmr": "yes"}) for i in range(rn.OSM_ELEMENT_CAP)], "osm3s": {}})
    out = rn.networks_near(52.52, 13.405, 20)
    assert out["sources"][0]["cut"] is True and "was cut at" in out["note"] and out["sources"][0]["data_date"] is None


def test_empty_zone_is_said_only_when_every_source_answered(net):
    net.answers[OVERPASS] = Resp({"elements": [], "osm3s": {}})
    net.answers[RADIOID] = Resp({"results": []})
    out = rn.networks_near(52.52, 13.405, 20)
    assert out["networks"] == [] and out["complete"] is True and "no network in these sources for this zone" in out["note"]
    assert "volunteers" in out["note"] and "amateur repeaters only" in out["note"]


def test_a_row_is_a_group_not_a_network_and_the_answer_says_so(net):
    out = rn.networks_near(52.52, 13.405, 20)
    assert "count` is rows, not distinct networks" in out["rows_note"] and "operator" in out["rows_note"]
    assert rn.networks_near(52.52, 13.405, 20, category="police")["rows_note"] == out["rows_note"]  # sempre, anche filtrata


def test_empty_zone_is_said_also_with_a_filter(net):
    net.answers[OVERPASS] = Resp({"elements": [], "osm3s": {}})
    net.answers[RADIOID] = Resp({"results": []})
    out = rn.networks_near(52.52, 13.405, 20, category="polizia")  # il caso piu' probabile: la polizia vicino a una citta' mappata male
    assert out["networks"] == [] and out["complete"] is True and "no network in these sources for this zone" in out["note"]
    assert "0 networks match the filters" not in out["note"]  # la zona e' vuota prima dei filtri: non e' colpa dei filtri


def test_a_source_that_failed_never_gets_the_empty_zone_sentence(net):
    net.answers[OVERPASS] = Resp(code=502, raw=b"")
    net.answers[RADIOID] = Resp({"results": []})
    out = rn.networks_near(52.52, 13.405, 20, category="polizia")
    assert out["complete"] is False and out["note"].startswith("INCOMPLETE") and "no network in these sources" not in out["note"]


def test_filters_that_match_nothing_say_how_many_there_are_without_them(net):
    out = rn.networks_near(52.52, 13.405, 20, rete="non classificata")
    assert out["networks"] == [] and out["count"] == 0 and out["total_before_filters"] > 0
    assert f"0 networks match the filters you asked for, but the zone has {out['total_before_filters']} before the filters" in out["note"]
    assert "no network in these sources for this zone" not in out["note"]


def test_a_clamped_radius_is_said(net):
    assert "radius_km was limited to 50 km" in rn.networks_near(52.52, 13.405, radius_km=9999)["note"]
    assert "limited" not in rn.networks_near(52.52, 13.405, radius_km=30).get("note", "")
    assert "limited" not in rn.networks_near(52.52, 13.405).get("note", "")


def test_a_radius_raised_to_the_minimum_is_said_and_a_boolean_is_refused(net):
    for asked in (0, -3, 0.5):
        out = rn.networks_near(52.52, 13.405, radius_km=asked)
        assert out["radius_km"] == 1.0 and "radius_km was raised to 1 km" in out["note"]
    assert "raised" not in rn.networks_near(52.52, 13.405, radius_km=1).get("note", "")
    assert "raised" not in rn.networks_near(52.52, 13.405).get("note", "")
    with pytest.raises(ValueError, match="radius_km must be a number"):
        rn.networks_near(52.52, 13.405, radius_km=True)


def test_expired_cache_entries_are_dropped_when_a_new_one_is_stored(net):
    rn._cache[("osm", "old", ())] = (0.0, ({}, 0.0))  # scaduta da sempre
    rn._cache[("osm", "fresh", ())] = (rn.time.monotonic() + 1000, ({}, 0.0))
    rn.networks_near(52.52, 13.405, 20)
    assert ("osm", "old", ()) not in rn._cache and ("osm", "fresh", ()) in rn._cache and len(rn._cache) == 4  # la fresca + osm, nominatim, radioid (Berlino: un solo nome di citta')


# ------------------------------------------------------------------ i registri nazionali (T43)

def _at(net, city, country):
    net.answers[NOMINATIM] = Resp({"address": {"city": city, "country": country}, "namedetails": {"name": city}})


def test_a_country_without_a_register_gets_the_plain_not_covered_text(net):
    out = rn.networks_near(52.52, 13.405, 20)  # Berlino: Germania, nessun registro nel passo Radio
    assert out["not_covered"] == rn.NOT_COVERED
    assert out["sources"][1]["country"] == "Germany"


def test_the_register_of_the_points_country_is_named_with_link_weight_licence_and_the_wizard(net):
    _at(net, "London", "United Kingdom")
    nc = rn.networks_near(51.5, -0.12, 20)["not_covered"]
    assert nc.startswith(rn.NOT_COVERED + " | missing ofcom_wtr") and "static.ofcom.org.uk" in nc and "MB" in nc and "licence:" in nc
    assert "Radio step of the start page" in nc
    assert "ised_tafl" not in nc and "fcc_uls" not in nc  # i registri di altri paesi non c'entrano


def test_a_register_on_disk_that_the_command_reads_gets_no_line_and_one_it_does_not_read_is_said(net, tmp_path):
    folder = tmp_path / "radio_dati"
    folder.mkdir()
    (folder / "fcc-uls-l_LMpriv.zip").write_bytes(b"x")
    _at(net, "New York", "United States")
    nc = rn.networks_near(40.71, -74.0, 20)["not_covered"]
    assert "fcc_uls_lmpriv is on disk" not in nc and "missing fcc_uls_lmpriv" not in nc and "missing fcc_uls_lmcomm" in nc  # letto: nessuna riga
    from services import radio_dati
    items = [dict(i, read_by=[]) if i["id"] == "fcc_uls_lmpriv" else i for i in radio_dati.load_registry()]
    lines = radio_dati.register_lines("United States", items, folder)
    assert "fcc_uls_lmpriv is on disk but radio_networks_near does not read it yet" in lines and not any("missing fcc_uls_lmpriv" in x for x in lines)


def test_when_the_country_is_unknown_every_register_is_named_with_its_country(net):
    net.answers[NOMINATIM] = requests.ConnectionError("c")
    out = rn.networks_near(52.52, 13.405, 20)
    assert out["complete"] is False
    nc = out["not_covered"]
    for rid in ("ofcom_wtr", "ised_tafl", "fcc_uls_lmpriv", "fcc_uls_lmcomm"):
        assert f"missing {rid}" in nc
    assert "United Kingdom: missing ofcom_wtr" in nc and "Canada: missing ised_tafl" in nc and "United States: missing fcc_uls_lmpriv" in nc


def test_an_unreadable_registry_is_said_and_the_command_still_answers(net, monkeypatch):
    from services import radio_dati

    def boom(country):
        raise ValueError("registry broken")

    monkeypatch.setattr(radio_dati, "register_lines", boom)
    out = rn.networks_near(52.52, 13.405, 20)
    assert out["count"] > 0 and out["not_covered"].startswith(rn.NOT_COVERED) and "could not be read" in out["not_covered"]


def test_point_without_a_city_skips_radioid_but_says_so(net):
    net.answers[NOMINATIM] = Resp({"address": {"country": "Italy"}})
    out = rn.networks_near(46.5, 7.0, 20)
    assert out["sources"][1]["ok"] is True and "no city name" in out["sources"][1]["skipped"] and net.count(RADIOID) == 0


def test_sources_can_be_switched_off(net, monkeypatch):
    monkeypatch.setenv(rn.SOURCES_ENV, "osm")
    out = rn.networks_near(52.52, 13.405, 20)
    assert [s["name"] for s in out["sources"]] == ["osm"] and net.count(RADIOID) == 0 and net.count(NOMINATIM) == 0
    monkeypatch.setenv(rn.SOURCES_ENV, "")
    with pytest.raises(RuntimeError, match="radio_networks_near is off"):
        rn.networks_near(52.52, 13.405, 20)


# ------------------------------------------------------------------ pezzi piccoli

@pytest.mark.parametrize("text,mhz", [("145.6125", 145.6125), ("145,6125 MHz", 145.6125), ("145612.5", 145.6125), ("145612500", 145.6125), ("145612500 Hz", 145.6125),
                                      ("145612.5 kHz", 145.6125), ("27.185", 27.185), ("0.5", None), ("5000", 5.0), ("1000", None), ("abc", None), ("", None), (None, None), ("9999", 9.999), ("99999999999", None), ("1.8 MHz", 1.8), ("1.79 MHz", None), ("1300 MHz", 1300.0), ("1300.1 MHz", None), ("1800 kHz", 1.8)])
def test_frequency_tags(text, mhz):
    assert rn._mhz(text) == mhz


@pytest.mark.parametrize("text,digital", [("FM", False), ("AM", False), ("11K2F3E", False), ("7K60FXE", None), ("8K10F1E", True), ("12K5F7W", True), ("DMR", None), ("", None)])
def test_designator_says_digital_only_when_it_is_clear(text, digital):
    assert rn._digital_from_designator(text) is digital


# ------------------------------------------------------------------ fatti fissati, limiti e casi di bordo (mutazioni sopravvissute)

def test_kind_facts_are_pinned_with_their_sources(net):
    nets = by_id(rn.networks_near(52.52, 13.405, 20))
    assert nets["osm:bos:Polizei Berlin"]["band"] == "380-385 MHz uplink, 390-395 MHz downlink (Germany)"
    assert nets["osm:gsm_r:DB InfraGO"]["band"].startswith("876-880 MHz uplink, 921-925 MHz downlink")
    assert nets["osm:gsm_r:DB InfraGO"]["facts_source"] == "https://en.wikipedia.org/wiki/GSM-R"
    assert nets["osm:aeronautical:Flughafen"]["facts_source"] == "https://en.wikipedia.org/wiki/Airband"


def test_group_distance_and_link_are_the_nearest_site(net):
    # due tralicci Polizei Berlin: il piu' vicino a (52.52, 13.405) e' il nodo 2; distanza, punto e link sono i suoi
    bos = by_id(rn.networks_near(52.52, 13.405, 20))["osm:bos:Polizei Berlin"]
    assert bos["source_url"] == "https://www.openstreetmap.org/node/2" and (bos["lat"], bos["lng"]) == (52.51, 13.41)
    from services.telemetry import _haversine_km

    assert bos["distance_km"] == round(_haversine_km(52.52, 13.405, 52.51, 13.41), 1)


def test_bos_tag_values_tetra_and_y_count_and_uppercase_too(net):
    net.answers[OVERPASS] = Resp({"elements": [
        node(1, 52.5, 13.4, **{"communication:bos": "tetra", "operator": "Uno"}),
        node(2, 52.5, 13.4, **{"communication:bos": "Y", "operator": "Due"}),
        node(3, 52.5, 13.4, **{"communication:bos": "YES", "operator": "Tre"}),
        node(4, 52.5, 13.4, **{"communication:bos": "forse", "operator": "Quattro"})], "osm3s": {}})
    ids = {n["id"] for n in rn.networks_near(52.5, 13.4, 5)["networks"] if n["source"] == "osm"}
    assert ids == {"osm:bos:Uno", "osm:bos:Due", "osm:bos:Tre"}


def test_the_overpass_query_uses_nodes_ways_relations_and_a_server_timeout(net):
    rn.networks_near(52.52, 13.405, 20)
    query = next(p["data"] for url, p, _ in net.calls if OVERPASS in url)
    assert query.startswith(f"[out:json][timeout:{rn.OVERPASS_SERVER_S}];(") and rn.OVERPASS_SERVER_S < rn.OVERPASS_CLIENT_S
    assert 'nwr(around:20000,52.52,13.405)["communication:bos"];' in query  # nwr = nodi, vie e relazioni (le vie sono tralicci mappati come aree)


def test_operator_falls_back_to_the_communication_operator_tag(net):
    net.answers[OVERPASS] = Resp({"elements": [node(1, 52.5, 13.4, **{"communication:pmr": "yes", "communication:operator": "Funk GmbH"})], "osm3s": {}})
    out = rn.networks_near(52.5, 13.4, 5)
    pmr = by_id(out)["osm:pmr:Funk GmbH"]
    assert pmr["operator"] == "Funk GmbH"


def test_an_amateur_repeater_tag_saying_no_is_not_a_repeater(net):
    net.answers[OVERPASS] = Resp({"elements": [node(1, 52.5, 13.4, **{"communication:amateur_radio:repeater": "no"}),
                                               node(2, 52.5, 13.4, **{"communication:amateur_radio:repeater": "fm"})], "osm3s": {}})
    ids = {n["id"] for n in rn.networks_near(52.5, 13.4, 5)["networks"] if n["source"] == "osm"}
    assert ids == {"osm:node/2"}


def test_a_way_is_placed_by_its_centre_and_has_a_distance(net):
    rep = by_id(rn.networks_near(52.52, 13.405, 20))["osm:way/9"]
    assert (rep["lat"], rep["lng"]) == (52.57, 13.12) and rep["distance_km"] > 15


def test_digital_is_kept_in_the_answer_when_unknown_but_the_key_is_there(net):
    emergency = by_id(rn.networks_near(52.52, 13.405, 20))["osm:emergency:DB InfraGO"]
    assert "digital" in emergency and emergency["digital"] is None and "encrypted" in emergency and emergency["encrypted"] is None


def test_the_same_repeater_id_on_two_frequencies_is_two_networks(net):
    net.answers[RADIOID] = Resp({"results": [
        {"callsign": "DB0DMR", "frequency": "439.50000", "city": "Berlin", "identity_id": 262001, "color_code": 1},
        {"callsign": "DB0DMR", "frequency": "145.60000", "city": "Berlin", "identity_id": 262001, "color_code": 1},
        {"callsign": "DB0DMR", "frequency": "439.50000", "city": "Berlin", "identity_id": 262001, "color_code": 1}]})  # l'ultima e' un doppione vero
    ids = sorted(n["id"] for n in rn.networks_near(52.52, 13.405, 20)["networks"] if n["source"] == "radioid")
    assert ids == ["radioid:262001:145.60000", "radioid:262001:439.50000"]  # due frequenze dello stesso ponte restano due; il doppione e' uno


def test_limits_and_defaults_are_the_documented_numbers(net):
    assert (rn.DEFAULT_RADIUS_KM, rn.MAX_RADIUS_KM, rn.DEFAULT_LIMIT, rn.MAX_LIMIT) == (15.0, 50.0, 20, 50)
    assert rn.networks_near(52.5, 13.4, radius_km=0)["radius_km"] == 1.0 and rn.networks_near(52.5, 13.4, radius_km=0.2)["radius_km"] == 1.0
    assert rn.networks_near(52.5, 13.4, radius_km=9999)["radius_km"] == 50.0 and rn.networks_near(52.5, 13.4)["radius_km"] == 15.0
    rn._cache.clear()  # le risposte di prima sono in cache: qui serve una zona con 80 reti
    net.answers[OVERPASS] = Resp({"elements": [node(i, 52.5, 13.4, **{"communication:pmr": "yes", "operator": f"Azienda {i}"}) for i in range(80)], "osm3s": {}})
    assert rn.networks_near(52.5, 13.4)["shown"] == 20  # senza limit: 20
    assert rn.networks_near(52.5, 13.4, limit=999)["shown"] == 50  # il tetto e' 50
    assert rn.networks_near(52.5, 13.4, limit=0)["shown"] == 1


def test_only_known_sources_are_enabled(monkeypatch):
    monkeypatch.setenv(rn.SOURCES_ENV, "OSM, foo ,nominatim,radioid")
    assert rn.enabled_sources() == ["osm", "radioid"]
    monkeypatch.setenv(rn.SOURCES_ENV, "foo,nominatim")
    assert rn.enabled_sources() == []


@pytest.mark.parametrize("category", ["ports", "utilities", "transport", "security", "cb", "broadcast"])
def test_every_category_without_a_source_says_so(net, category):
    out = rn.networks_near(52.52, 13.405, 20, category=category)
    assert out["networks"] == [] and f"no source in this command lists category {category}" in out["note"]


@pytest.mark.parametrize("word,value", [("no", False), ("NO", False), ("false", False), ("0", False), ("yes", True), ("1", True), ("true", True), (True, True), (False, False)])
def test_flag_words(word, value):
    assert rn._flag("digital", word) is value


def test_the_osm_pause_is_five_seconds(net, monkeypatch):
    assert rn.MIN_GAP_S == {"osm": 5.0, "radioid": 3.0, "nominatim": 1.1}
    slept = []
    monkeypatch.setattr(rn.time, "sleep", slept.append)
    rn.networks_near(52.52, 13.405, 20)
    rn.networks_near(48.85, 2.35, 20)
    assert max(slept) > 4.5  # la seconda richiesta a Overpass aspetta quasi tutti i 5 s


# ------------------------------------------------------------------ il canale e il manifesto

def test_channel_command(net, monkeypatch):
    from services import openclaw_channel as ch
    from services.openclaw_channel import READ_COMMANDS, WRITE_COMMANDS, _dispatch_command
    from services.openclaw_routing import LATENCY_TIER_MS

    assert "radio_networks_near" in READ_COMMANDS and "radio_networks_near" not in WRITE_COMMANDS
    assert LATENCY_TIER_MS["radio_networks_near"] == 15000
    ok = _dispatch_command("radio_networks_near", {"lat": 52.52, "lng": 13.405, "radius_km": 20, "category": "police", "rete": "privata", "limit": 2})
    assert ok["ok"] is True and ok["data"]["shown"] == 2 and ok["data"]["omitted"] == 1 and all(n["rete"] == "privata" for n in ok["data"]["networks"])
    assert _dispatch_command("radio_networks_near", {"lat": 52.5})["detail"] == "lat and lng required"
    for args in ({"lat": 52.5, "lng": 13.4, "category": "gelati"}, {"lat": "nord", "lng": 13.4}, {"lat": 52.5, "lng": 13.4, "digital": "forse"}):
        bad = _dispatch_command("radio_networks_near", args)
        assert bad["ok"] is False and bad["detail"].startswith("bad arguments: "), (args, bad)
    # una fonte che non risponde e' un DATO (ok true, complete false), non un errore del canale
    rn._cooldown.clear(); rn._cache.clear()
    net.answers[OVERPASS] = requests.Timeout("t")
    down = _dispatch_command("radio_networks_near", {"lat": 52.52, "lng": 13.405})
    assert down["ok"] is True and down["data"]["complete"] is False and down["data"]["sources"][0]["reason"] == "timeout"
    monkeypatch.setenv(rn.SOURCES_ENV, "")
    off = _dispatch_command("radio_networks_near", {"lat": 52.5, "lng": 13.4})
    assert off["ok"] is False and off["detail"].startswith("radio_networks_near is off")


def test_manifest_lists_radio_networks_near_and_no_stale_refusal():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert len(re.findall(r'"name": "radio_networks_near"', text)) == 1 and len(re.findall(r'"radio_networks_near": \{', text)) == 1
    entry = text[text.index('"name": "radio_networks_near"'):][:7000]
    assert "does NOT mean an empty zone" in entry and "complete (false when a source did not answer)" in entry and "works_now (null)" in entry
    assert "reason (timeout, busy, unreachable, refused, bad_answer, too_big, cooling_down, no_place, error)" in entry
    for name in ("rete", "category", "digital", "encrypted", "limit", "offset", "radius_km"):
        assert f'"{name}": {{"type"' in entry
    assert "out of scope" not in text and "restano fuori dal perimetro" not in (root / "services" / "radio_receive.py").read_text(encoding="utf-8")


def test_national_words_point_to_the_networks_command():
    out = bp.band_plan(category="polizia")
    assert "radio_networks_near" in out["note"] and "radio_networks_near" in bp.NATIONAL_NOTE

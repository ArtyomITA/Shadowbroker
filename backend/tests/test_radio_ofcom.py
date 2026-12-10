"""radio_networks_near + registro Ofcom (T45): le licenze di una zona del Regno Unito lette dal file su disco.
Nessuna rete e nessun file vero: un CSV finto con l'intestazione vera (43 colonne) in una cartella temporanea."""

import csv
import json
import os
import threading
import time

import pytest

from services import radio_band_plan as bp
from services import radio_dati
from services import radio_networks as rn
from services import radio_ofcom

HEADER = ['Licence Number', 'License Issue Date', 'SID_LAT_N_S', 'SID_LAT_DEG', 'SID_LAT_MIN', 'SID_LAT_SEC', 'SID_LONG_E_W', 'SID_LONG_DEG',
          'SID_LONG_MIN', 'SID_LONG_SEC', 'NGR', 'Frequency (Hz)', 'Station Type', 'Channel Width (Hz)', 'Height Above Sea Level', 'Antenna ERP',
          'Antenna ERP Unit', 'Antenna ERP Type', 'Antenna Type', 'Antenna Gain', 'Antenna AZIMUTH', 'Horizontal Elements', 'Vertical Elements',
          'Antenna Height', 'Antenna Location', 'EFL_UPPER_LOWER', 'Antenna Direction', 'Antenna Elevation', 'Antenna Polarisation', 'Antenna Name',
          'Feeding Loss', 'Fade Margin', 'Emission Code', 'Licencee Surname', 'Licencee First Name', 'Licencee Company', 'Status', 'Tradeable',
          'Publishable', 'Product Code', 'Product Description', 'Latitude(Deg)', 'Longitude(Deg)']
LONDON = (51.5074, -0.1278)
BERLIN = (52.52, 13.405)
FILE = "ofcom-WTR.csv"


def line(licence, lat="51.5080", lng="-0.1280", hz="456725000", kind="T", product="BR Tech Assigned", company="Acme Taxis Limited", surname="-",
         emission="8K30F1W", width="12500", erp="4", erp_unit="W", erp_type="E", publishable="Yes"):
    row = {name: "-" for name in HEADER}
    row.update({"Licence Number": licence, "Frequency (Hz)": hz, "Station Type": kind, "Channel Width (Hz)": width, "Antenna ERP": erp,
                "Antenna ERP Unit": erp_unit, "Antenna ERP Type": erp_type, "Emission Code": emission, "Licencee Surname": surname,
                "Licencee Company": company, "Publishable": publishable, "Status": "Live", "Product Description": product,
                "Latitude(Deg)": lat, "Longitude(Deg)": lng})
    return [row[name] for name in HEADER]


def write_csv(folder, rows, header=HEADER):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / FILE
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


@pytest.fixture
def folder(monkeypatch, tmp_path):
    d = tmp_path / "radio_dati"
    monkeypatch.setenv("RADIO_DATI_DIR", str(d))
    monkeypatch.setenv(rn.SOURCES_ENV, "ofcom")  # niente rete: solo il file
    radio_ofcom._cache.clear()
    return d


def ask(lat=LONDON[0], lng=LONDON[1], radius=5, **kw):
    return rn.networks_near(lat, lng, radius, **kw)


def by_id(out):
    return {n["id"]: n for n in out["networks"]}


def test_licence_row_has_sites_frequencies_and_the_register_class(folder):
    write_csv(folder, [
        line("100/1", kind="T", hz="456725000"), line("100/1", kind="R", hz="461725000"),
        line("100/1", lat="51.5100", lng="-0.1300", kind="T", hz="456725000"),  # second site of the same licence
    ])
    out = ask()
    assert out["complete"] is True and [s["name"] for s in out["sources"]] == ["ofcom"] and out["count"] == 1
    n = out["networks"][0]
    assert n["id"] == "ofcom:100/1" and n["kind"] == "ofcom_licence" and n["category"] == "companies" and n["operator"] == "Acme Taxis Limited"
    assert n["rete"] == "privata" and n["sites"] == 2 and n["transmit_mhz"] == [456.725] and n["receive_mhz"] == [461.725]
    assert n["channel_khz"] == [12.5] and n["emission"] == ["8K30F1W"] and n["digital"] is True and n["erp_w_max"] == 4.0
    assert n["distance_km"] < 0.2 and n["works_now"] is None and n["source"] == "ofcom"
    meta = out["sources"][0]
    assert meta["ok"] is True and meta["elements"] == 1 and "Open Government Licence v3.0" in meta["licence"] and meta["file_saved"]


def test_rete_is_never_public_and_ports_are_not_classified(folder):
    assert all(rete != bp.RETE_PUBLIC for _, rete in rn.OFCOM_PRODUCTS.values())
    write_csv(folder, [line("1/1", product="AIS", company="Port Authority", kind="R", hz="-", emission="-"),
                       line("2/1", product="Fixed Links", company="Telco Plc", hz="71250000000", emission="250MD7W", width="250000000"),
                       line("3/1", product="Scanning Telemetry", company="Water Plc")])
    nets = by_id(ask())
    assert nets["ofcom:1/1"]["category"] == "ports" and nets["ofcom:1/1"]["rete"] == "non classificata"
    assert nets["ofcom:2/1"]["rete"] == "privata" and "category" not in nets["ofcom:2/1"] and nets["ofcom:2/1"]["transmit_mhz"] == [71250.0]
    assert nets["ofcom:3/1"]["rete"] == "non classificata" and nets["ofcom:3/1"]["product"] == "Scanning Telemetry"


def test_natural_persons_are_counted_and_never_listed(folder):
    write_csv(folder, [
        line("10/1", surname="Smith", company="-"),                                   # cognome: persona
        line("11/1", company="Mr John Brown"),                                         # titolo, nessuna parola da ente: persona
        line("12/1", company="Sir Robert McAlpine Limited"),                           # titolo ma ditta: resta
        line("13/1", company="Lady Lumley's School"),                                  # titolo ma ente: resta
        line("14/1", company="Acme Taxis Limited", publishable="No"),                  # il registro non lo da' per pubblicabile
        line("15/1", company="Acme Taxis Limited"),
        line("16/1", surname="Smith", company="-", lat="53.0", lng="-3.0"),            # fuori zona: non si conta
    ])
    out = ask()
    assert sorted(by_id(out)) == ["ofcom:12/1", "ofcom:13/1", "ofcom:15/1"]
    assert out["sources"][0]["private_hidden"] == 3
    assert "3 licences of private individuals" in out["note"] and "not listed" in out["note"]
    dump = json.dumps(out)
    assert "Smith" not in dump and "John Brown" not in dump and "ofcom:10/1" not in dump and "ofcom:14/1" not in dump


def test_a_person_row_after_the_firm_rows_takes_the_whole_licence_out(folder):
    write_csv(folder, [line("20/1", company="Mrs Jane Doe", kind="T"), line("20/1", company="Mrs Jane Doe", kind="R", hz="461725000")])
    out = ask()
    assert out["count"] == 0 and out["sources"][0]["private_hidden"] == 1 and out["complete"] is True


def test_radius_and_rows_without_coordinates(folder):
    write_csv(folder, [line("30/1", lat="51.5080", lng="-0.1280"), line("31/1", lat="51.60", lng="-0.1278"),  # 11 km a nord
                       line("32/1", lat="-", lng="-"), line("33/1", lat="", lng="")])
    near = ask(radius=5)
    assert sorted(by_id(near)) == ["ofcom:30/1"] and near["sources"][0]["register_rows_without_coordinates"] == 2
    assert "2 rows of the Ofcom register have no coordinates" in near["note"]
    wide = ask(radius=15)
    assert sorted(by_id(wide)) == ["ofcom:30/1", "ofcom:31/1"] and wide["networks"][0]["id"] == "ofcom:30/1"  # il piu' vicino per primo


def test_the_source_runs_only_for_a_point_in_the_united_kingdom(folder):
    write_csv(folder, [line("40/1")])
    assert [s["name"] for s in ask()["sources"]] == ["ofcom"]
    # Berlino: nessuna voce "ofcom" in sources e nessun errore per il file mancante di un altro paese
    out = rn.networks_near(BERLIN[0], BERLIN[1], 5)
    assert [s["name"] for s in out["sources"]] == [] and out["count"] == 0
    assert not rn._in_ofcom_box(52.52, 13.405) and rn._in_ofcom_box(55.95, -3.19) and rn._in_ofcom_box(54.6, -5.9)  # Edimburgo, Belfast


def test_file_missing_in_a_uk_zone_is_incomplete_not_empty(folder):
    out = ask()
    s = out["sources"][0]
    assert s["ok"] is False and s["reason"] == "not_on_disk" and out["complete"] is False and out["status"] == "no_source_answered"
    assert "INCOMPLETE" in out["note"] and "NOT an empty zone" in out["note"] and "ofcom did not answer" in out["note"]
    assert "Ofcom" in out["not_covered"] and "radio_networks_near does not read it yet" not in out["not_covered"]


def test_partial_download_does_not_count_as_the_file(folder):
    folder.mkdir(parents=True)
    (folder / (FILE + ".part")).write_bytes(b"x" * 100)
    assert radio_dati.item_file("ofcom_wtr") is None and ask()["sources"][0]["reason"] == "not_on_disk"


def test_wrong_file_is_a_stated_error(folder):
    write_csv(folder, [["a", "b"]], header=["Licence Number", "Frequency (Hz)"])
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "bad_format" and "not the Ofcom register" in s["note"]


def test_unreadable_file_is_a_stated_error(folder, monkeypatch):
    write_csv(folder, [line("50/1")])

    def boom(*a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(radio_ofcom, "open", boom, raising=False)
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "unreadable"


def test_broken_registry_does_not_take_the_command_down(folder, monkeypatch):
    def boom(*a, **k):
        raise ValueError("registry broken")

    monkeypatch.setattr(radio_dati, "load_registry", boom)
    out = ask()
    assert out["sources"][0]["reason"] == "registry_unreadable" and out["complete"] is False


def test_frequency_lists_are_capped_and_say_so(folder):
    rows = [line("60/1", hz=str(450000000 + 12500 * i)) for i in range(rn.FREQ_CAP + 5)]
    write_csv(folder, rows)
    out = ask()
    n = out["networks"][0]
    assert len(n["transmit_mhz"]) == rn.FREQ_CAP and n["frequencies_more"] == 5 and n["transmit_mhz"] == sorted(n["transmit_mhz"])
    assert f"first {rn.FREQ_CAP} frequencies" in out["note"] and "frequencies_more" in out["note"]
    clean = ask(radius=5, category="companies")
    assert clean["networks"][0]["frequencies_more"] == 5


def test_digital_comes_from_the_emission_code_only_when_it_is_clear(folder):
    write_csv(folder, [line("70/1", emission="8K30F1W"), line("71/1", emission="16K0F3E"), line("72/1", emission="-"),
                       line("73/1", emission="8K30F1W", kind="T", hz="456725000"), line("73/1", emission="16K0F3E", kind="R", hz="461725000")])
    nets = by_id(ask())
    assert nets["ofcom:70/1"]["digital"] is True and nets["ofcom:71/1"]["digital"] is False
    assert nets["ofcom:72/1"]["digital"] is None and nets["ofcom:73/1"]["digital"] is None  # mixed or absent: not guessed
    assert ask(digital=True)["count"] == 1 and "no `digital` information" in ask(digital=True)["note"]


def test_erp_only_when_it_is_watts_effective(folder):
    write_csv(folder, [line("80/1", erp="10", erp_unit="W", erp_type="E"), line("81/1", erp="10", erp_unit="dBW", erp_type="E"),
                       line("82/1", erp="10", erp_unit="W", erp_type="I")])
    nets = by_id(ask())
    assert nets["ofcom:80/1"]["erp_w_max"] == 10.0 and "erp_w_max" not in nets["ofcom:81/1"] and "erp_w_max" not in nets["ofcom:82/1"]


def test_ports_note_goes_away_only_when_ofcom_answered(folder):
    write_csv(folder, [line("90/1", product="AIS", company="Harbour Board", kind="R")])
    ok = ask(category="ports")
    assert ok["count"] == 1 and "no source in this command lists category ports" not in (ok.get("note") or "")
    still = ask(category="utilities")
    assert "no source in this command lists category utilities" in still["note"]
    (folder / FILE).unlink()
    down = ask(category="ports")
    assert "no source in this command lists category ports" in down["note"] and down["sources"][0]["ok"] is False


def test_the_file_is_read_once_per_zone_and_again_when_it_changes(folder, monkeypatch):
    path = write_csv(folder, [line("95/1")])
    real, calls = radio_ofcom.csv.reader, []
    monkeypatch.setattr(radio_ofcom.csv, "reader", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    ask()
    ask()
    assert len(calls) == 1
    ask(radius=6)
    assert len(calls) == 2  # another zone
    write_csv(folder, [line("95/1"), line("96/1")])
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert ask()["count"] == 2 and len(calls) == 3


def test_registry_knows_that_the_command_reads_the_file(folder):
    item = next(i for i in radio_dati.load_registry() if i["id"] == "ofcom_wtr")
    assert item["read_by"] == ["radio_networks_near"] and "Open Government Licence v3.0" in item["licence"]
    assert "personal data" in item["licence"] and "dati personali" in item["licence_it"]
    assert radio_dati.item_file("nope") is None and radio_dati.item_file("ofcom_wtr") is None
    write_csv(folder, [line("97/1")])
    assert radio_dati.item_file("ofcom_wtr") == folder / FILE
    assert "does not read it yet" not in radio_dati.register_lines("United Kingdom")


def test_the_manifest_tells_the_model_about_the_ofcom_rows():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    entry = text[text.index('"name": "radio_networks_near"'):][:7000]
    for word in ("Ofcom licence register", "private individuals", "private_probable_hidden", "not_on_disk", "frequencies_more", "register_rows_without_coordinates", "transmit_mhz"):
        assert word in entry, word

def test_a_licence_is_hidden_whatever_the_order_of_its_rows(folder):
    write_csv(folder, [
        line("21/1", company="Acme Taxis Limited", kind="T"), line("21/1", company="Acme Taxis Limited", kind="R", hz="461725000", publishable="No"),
        line("22/1", company="Acme Taxis Limited", publishable="No"), line("22/1", company="Acme Taxis Limited", kind="R", hz="461725000"),
        line("23/1", company="Acme Taxis Limited"),
    ])
    out = ask()
    assert sorted(by_id(out)) == ["ofcom:23/1"] and out["sources"][0]["private_hidden"] == 2


def test_the_radius_is_a_circle_and_east_west_is_scaled_by_latitude(folder):
    # 4,5 km a nord e 4,5 km a est di un punto a 55 N: nel rettangolo di prefiltro ma a 6,4 km, fuori da un raggio di 5
    write_csv(folder, [line("26/1", lat="55.0405", lng="-2.9295"),   # in diagonale, a circa 6,4 km
                       line("27/1", lat="55.0", lng="-2.925")])     # a est, circa 4,8 km: dentro (a 55 N un grado di longitudine sono 63 km)
    out = rn.networks_near(55.0, -3.0, 5)
    assert sorted(by_id(out)) == ["ofcom:27/1"]


def test_coordinates_that_are_not_numbers_are_unplaced_rows(folder):
    write_csv(folder, [line("28/1", lat="nan", lng="nan"), line("29/1", lat="inf", lng="0"), line("29/2")])
    out = ask()
    assert sorted(by_id(out)) == ["ofcom:29/2"] and out["sources"][0]["register_rows_without_coordinates"] == 2


def test_a_short_row_does_not_stop_the_reading(folder):
    path = write_csv(folder, [line("34/1")])
    with open(path, "a", encoding="utf-8", newline="") as handle:
        handle.write("35/1,2025-01-01" + chr(13) + chr(10))
    write = line("36/1")
    with open(path, "a", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow(write)
    assert sorted(by_id(ask())) == ["ofcom:34/1", "ofcom:36/1"]


def test_zero_blank_and_dash_values_are_not_frequencies_or_emissions(folder):
    write_csv(folder, [line("37/1", hz="0", emission="-"), line("37/1", kind="R", hz="-", emission="-"), line("37/1", kind="T", hz="456725000", emission="8K30F1W")])
    n = ask()["networks"][0]
    assert n["transmit_mhz"] == [456.725] and "receive_mhz" not in n and n["emission"] == ["8K30F1W"]
    write_csv(folder, [line("38/1", hz="0", emission="-")])
    only_zero = ask()["networks"][0]
    assert "transmit_mhz" not in only_zero and "emission" not in only_zero and only_zero.get("digital") is None


def test_the_highest_erp_of_a_licence_wins(folder):
    write_csv(folder, [line("39/1", erp="2"), line("39/1", erp="40", hz="456737500"), line("39/1", erp="7", hz="456750000")])
    assert ask()["networks"][0]["erp_w_max"] == 40.0


def test_the_operator_name_is_cleaned_and_cut(folder):
    write_csv(folder, [line("41/1", company="Acme"+chr(7)+" Taxis " + "X" * 200 + " Limited")])
    operator = ask()["networks"][0]["operator"]
    assert len(operator) <= 80 and chr(7) not in operator and operator.startswith("Acme")


def test_the_scan_cache_stays_small(folder):
    write_csv(folder, [line("42/1")])
    for i in range(radio_ofcom.CACHE_MAX + 6):
        ask(radius=1 + i * 0.1)
    assert len(radio_ofcom._cache) <= radio_ofcom.CACHE_MAX

# --- T45, P1 di REVISORE #1242: nomi di persona scritti come ragione sociale (nessun cognome, nessun titolo) ---
PERSON_SHAPED = ["David Hingley", "Iftikhar Amin", "Jackie Moores", "Rashid Khan", "Salman Mahmood"]  # i primi casi del file vero


@pytest.mark.parametrize("name", PERSON_SHAPED)
def test_a_holder_name_with_the_shape_of_a_person_is_hidden_and_counted_as_probable(folder, name):
    write_csv(folder, [line("50/1", company=name), line("51/1", company="Acme Taxis Limited")])
    out = ask()
    assert sorted(by_id(out)) == ["ofcom:51/1"]
    meta = out["sources"][0]
    assert meta["private_hidden"] == 1 and meta["private_probable_hidden"] == 1
    assert "hidden only because the holder name looks like a person's" in out["note"] and "some real organisations may be among them" in out["note"]
    assert name not in json.dumps(out) and "never listed" not in out["note"]


@pytest.mark.parametrize("name", ["Lancashire Constabulary", "Associated British Ports", "Royal National Lifeboat Institution", "National Coastwatch Institution",
                                  "Belfast Harbour Commissioners", "Ashton Central Mosque", "Met Office", "Tampnet As", "Dundee Ice Arena"])
def test_an_organisation_word_keeps_a_licence_listed_even_when_it_is_all_letters(folder, name):
    write_csv(folder, [line("52/1", company=name)])
    out = ask()
    assert sorted(by_id(out)) == ["ofcom:52/1"] and out["sources"][0]["private_probable_hidden"] == 0 and "private individuals" not in (out.get("note") or "")


def test_a_surname_or_a_title_is_sure_and_is_not_counted_as_probable(folder):
    write_csv(folder, [line("53/1", surname="Smith", company="-"), line("54/1", company="Mrs Jane Doe"), line("55/1", company="Rashid Khan")])
    meta = ask()["sources"][0]
    assert meta["private_hidden"] == 3 and meta["private_probable_hidden"] == 1


def test_a_sure_row_makes_the_whole_licence_sure_whatever_the_order(folder):
    write_csv(folder, [line("56/1", company="Rashid Khan"), line("56/1", company="Rashid Khan", surname="Khan", kind="R", hz="461725000"),
                       line("57/1", company="Rashid Khan", surname="Khan"), line("57/1", company="Rashid Khan", kind="R", hz="461725000"),
                       line("58/1", company="Rashid Khan"), line("58/1", company="Rashid Khan", kind="R", hz="461725000")])
    out = ask()
    assert out["count"] == 0 and out["sources"][0]["private_hidden"] == 3 and out["sources"][0]["private_probable_hidden"] == 1


def test_a_probable_row_hides_the_licence_even_if_another_row_looks_like_a_firm(folder):
    write_csv(folder, [line("59/1", company="Acme Taxis Limited"), line("59/1", company="Rashid Khan", kind="R", hz="461725000")])
    out = ask()
    assert out["count"] == 0 and out["sources"][0]["private_probable_hidden"] == 1


def test_a_firm_row_after_a_probable_row_does_not_bring_the_licence_back(folder):
    write_csv(folder, [line("59/2", company="Rashid Khan"), line("59/2", company="Acme Taxis Limited", kind="R", hz="461725000")])
    out = ask()
    assert out["count"] == 0 and out["sources"][0]["private_hidden"] == 1 and out["sources"][0]["private_probable_hidden"] == 1


def test_a_row_the_register_marks_not_publishable_is_sure_not_probable(folder):
    write_csv(folder, [line("59/3", company="Acme Taxis Limited", publishable="No")])
    meta = ask()["sources"][0]
    assert meta["private_hidden"] == 1 and meta["private_probable_hidden"] == 0
    note = ask()["note"]
    assert "1 licences of private individuals" in note and "hidden only because" not in note  # nessuna nascosta per la sola forma: la frase del rischio non c'e'


def test_the_coverage_says_uk_only_when_the_point_is_not_in_the_united_kingdom(folder, monkeypatch):
    monkeypatch.setenv(rn.SOURCES_ENV, "ofcom,radioid")
    write_csv(folder, [line("60/1", lat="53.3500", lng="-6.2600")])  # Dublino: dentro il rettangolo del registro, fuori dal Regno Unito
    for country, uk_only in (("Ireland", True), ("United Kingdom", False), (None, False)):
        monkeypatch.setattr(rn, "_radioid_networks", lambda lat, lng, c=country: ([], {"name": "radioid", "ok": True, "elements": 0, "country": c}))
        meta = next(s for s in rn.networks_near(53.35, -6.26, 5)["sources"] if s["name"] == "ofcom")
        assert meta["coverage"].startswith("UK licences only: the point is in Ireland") is (uk_only and country == "Ireland")
        assert ("UK licences only" in meta["coverage"]) is uk_only


def test_the_licence_text_says_the_data_gov_uk_record_is_a_2017_snapshot():
    assert "2017 snapshot" in rn.OFCOM_LICENCE
    item = next(i for i in radio_dati.load_registry() if i["id"] == rn.OFCOM_ID)
    assert "2017" in item["licence"] and "2017" in item["licence_it"]


def _hold_reader(module, monkeypatch):
    """Il lettore del registro resta fermo finche' il test non apre il cancello; conta quante letture sono partite."""
    gate, started, real = threading.Event(), [], module.read_zone

    def held(*args, **kwargs):
        started.append(1)
        assert gate.wait(20), "il cancello non e' stato aperto"
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "read_zone", held)
    return gate, started


def _wait_background_idle():
    end = time.monotonic() + 10
    while rn._bg and time.monotonic() < end:
        time.sleep(0.02)
    assert not rn._bg


def test_a_zone_read_over_its_time_goes_on_in_the_background_and_the_next_question_has_it(folder, monkeypatch):
    write_csv(folder, [line("100/1"), line("100/2", lat="51.5090")])
    radio_ofcom._cache.clear()
    gate, started = _hold_reader(radio_ofcom, monkeypatch)
    monkeypatch.setattr(rn, "REGISTER_READ_S", 0.2)
    out = ask(radius=6)
    s = out["sources"][0]
    assert s["ok"] is False and s["reason"] == "timeout" and out["complete"] is False and out["count"] == 0
    assert "INCOMPLETE" in out["note"] and "NOT empty" in s["note"] and "in the background" in s["note"]
    again_while_held = ask(radius=6)  # la stessa domanda mentre la lettura e' in corso si unisce a lei, non ne parte un'altra
    assert again_while_held["complete"] is False and len(started) == 1
    gate.set()
    _wait_background_idle()
    monkeypatch.setattr(rn, "REGISTER_READ_S", 14.0)
    again = ask(radius=6)
    assert again["complete"] is True and again["count"] == 2  # la lettura finita in sottofondo risponde intera
    assert radio_ofcom._cache  # la lettura finita in sottofondo e' nella cache del lettore, non buttata


def test_a_scan_that_runs_over_its_time_in_the_middle_raises_and_caches_nothing(folder, monkeypatch):
    import time as real
    import types

    path = write_csv(folder, [line(f"{i}/1") for i in range(5)])
    radio_ofcom._cache.clear()
    calls = []

    def monotonic():
        calls.append(1)
        return 0.0 if len(calls) == 1 else 1000.0

    monkeypatch.setattr(radio_ofcom, "time", types.SimpleNamespace(monotonic=monotonic, strftime=real.strftime, gmtime=real.gmtime))
    with pytest.raises(radio_ofcom.ReadTooLong):
        radio_ofcom.read_zone(path, LONDON[0], LONDON[1], 5, 10.0)
    assert not radio_ofcom._cache

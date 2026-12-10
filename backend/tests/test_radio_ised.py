"""radio_networks_near + registro ISED Canada (T45): i titolari di una zona del Canada letti dal file su disco tramite l'indice.
Nessuna rete e nessun file vero: uno zip finto con righe a 61 colonne (come il vero) in una cartella temporanea."""

import csv
import io
import json
import os
import sqlite3
import threading
import time
import zipfile
from contextlib import closing

import pytest

from services import radio_dati
from services import radio_ised
from services import radio_networks as rn
from services.radio_persons import PERSON_RULE

MEMBER = "TAFL_LandMobile-LTAF_MobileTerrestre.csv"
FILE = "ised-TAFL_LandMobile.zip"
TORONTO = (43.6532, -79.3832)
BERLIN = (52.52, 13.405)


def line(account, lat="43.6540", lng="-79.3840", mhz="151.1", fn="TX", name="Acme Taxi Inc.", status="G", ad="A", bw="12.5", em="11K0F3E",
         erp="10", call="", prov="ON", sub="300", radius=""):
    row = [""] * 61
    row[0], row[1], row[9], row[10], row[11], row[14] = fn, mhz, ad, bw, em, erp
    row[33], row[39], row[40], row[41], row[45] = call, prov, lat, lng, radius
    row[47], row[49], row[51], row[53], row[54] = f"{account}-001", sub, status, account, name
    return row


def write_zip(folder, rows, member=MEMBER):
    folder.mkdir(parents=True, exist_ok=True)
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    path = folder / FILE
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member, text.getvalue().encode("utf-8-sig"))
    return path


def wait_index():
    for t in threading.enumerate():
        if t.name == "ised-index":
            t.join(20)


@pytest.fixture
def folder(monkeypatch, tmp_path):
    d = tmp_path / "radio_dati"
    monkeypatch.setenv("RADIO_DATI_DIR", str(d))
    monkeypatch.setenv(rn.SOURCES_ENV, "ised")  # niente rete: solo il file
    wait_index()  # nessun indice di un altro test ancora in costruzione
    radio_ised._state.clear()
    yield d
    wait_index()


def ask(lat=TORONTO[0], lng=TORONTO[1], radius=5, **kw):
    return rn.networks_near(lat, lng, radius, **kw)


def ready(lat=TORONTO[0], lng=TORONTO[1], radius=5, **kw):
    """La prima domanda fa partire l'indice; si aspetta e si richiede."""
    first = ask(lat, lng, radius, **kw)
    wait_index()
    return first, ask(lat, lng, radius, **kw)


def by_id(out):
    return {n["id"]: n for n in out["networks"]}


def test_first_question_says_the_index_is_building_then_the_zone_answers(folder):
    write_zip(folder, [line("100")])
    first, out = ready()
    s = first["sources"][0]
    assert s["ok"] is False and s["reason"] == "index_building" and first["complete"] is False and first["count"] == 0
    assert "INCOMPLETE" in first["note"] and "NOT an empty zone" in first["note"] and "being built" in first["note"]
    assert out["complete"] is True and out["count"] == 1 and out["sources"][0]["ok"] is True


def test_licensee_row_has_sites_frequencies_and_the_register_class(folder):
    write_zip(folder, [line("100", fn="TX", mhz="151.1", call="CGO704"), line("100", fn="RX", mhz="156.2"),
                       line("100", lat="43.6560", lng="-79.3870", fn="TX", mhz="151.1")])  # secondo sito dello stesso titolare
    _, out = ready()
    n = out["networks"][0]
    assert n["id"] == "ised:100" and n["kind"] == "ised_licence" and n["category"] == "companies" and "category_basis" not in n
    assert n["operator"] == "Acme Taxi Inc." and n["rete"] == "privata" and n["sites"] == 2 and n["province"] == "ON"
    assert n["transmit_mhz"] == [151.1] and n["receive_mhz"] == [156.2] and n["channel_khz"] == [12.5] and n["emission"] == ["11K0F3E"]
    assert n["digital"] is False and n["erp_w_max"] == 10.0 and n["callsigns"] == ["CGO704"] and n["product"] == "land mobile: base-mobile"
    assert n["distance_km"] < 0.2 and n["works_now"] is None and n["source"] == "ised" and "open.canada.ca" in n["source_url"]
    meta = out["sources"][0]
    assert meta["elements"] == 1 and "Open Government Licence - Canada" in meta["licence"] and meta["file_saved"] and meta["index_built"]


def test_only_licences_in_force_are_read_and_the_rest_is_counted(folder):
    write_zip(folder, [line("1", status="G"), line("2", status="11"), line("3", status="C"), line("4", status="M"), line("5", status=""), line("6", status="G", lat="10", lng="10")])
    _, out = ready()
    assert sorted(by_id(out)) == ["ised:1", "ised:2"]
    assert out["sources"][0]["register_rows_not_in_force"] == 3


def test_rete_is_private_and_safety_comes_from_the_name_only(folder):
    write_zip(folder, [line("10", name="Ontario Provincial Police"), line("11", name="Ville de Montr�al Service de s�curit� incendie"),
                       line("12", name="Hydro One Networks Inc."), line("13", name="Regina Public Library"),
                       line("14", name="S�ret� du Qu�bec"), line("15", name="Volunteer Fire Department of Sooke")])
    _, out = ready()
    nets = by_id(out)
    assert nets["ised:10"]["category"] == "public_safety" and nets["ised:10"]["category_basis"] == "licensee name"
    assert nets["ised:14"]["category"] == "public_safety" and nets["ised:15"]["category"] == "public_safety"
    assert nets["ised:11"]["category"] == "public_safety"  # "incendie" basta, anche con le lettere accentate perse del file
    assert nets["ised:12"]["category"] == "companies" and nets["ised:13"]["category"] == "companies"
    assert all(n["rete"] == "privata" and "rete_note" in n for n in nets.values())
    only = ask(category="public_safety")
    assert sorted(by_id(only)) == ["ised:10", "ised:11", "ised:14", "ised:15"]


@pytest.mark.parametrize("name,person", [
    ("Paul Dubois", True), ("RICHARD CLARENCE KRIKKE", True), ("BLOUIN-DEMERS, GABRIEL", True), ("Paquet, Denis", True),
    ("ROBERT W. EDWARDS", True), ("�ric Boisvert", True), ("DOUGLAS ALLAN PERRY DBA WRANGLER MILLWRIGHTING", True),
    ("Regina Public Library", False), ("Valley Drive-In Theatre", False), ("Ontario Provincial Police", False), ("City of Toronto", False),
    ("Le Capitole de Qu�bec inc.", False), ("Hydro One", False), ("Corp of the District of Saanich", False), ("Bearcom Canada Corp.", False),
    ("1234 Ontario Ltd.", False), ("Smith & Sons", False), ("Madonna", False), ("", False), ("-", False), ("A B C D E", False),
    # le societa' con o/a, c/o o con una sigla (Ltee, ULC, L.P.) non sono persone: nel file vero erano migliaia di righe nascoste cosi'
    ("Bonavista Energy Corporation O/A Tourmaline Oil", False), ("LNG CANADA c/o Shell Canada Limited", False), ("Kruger Kamloops Pulp L.P.", False),
    ("Barrette-Chapais Lt\u00e9e", False), ("CARGILL LIMIT\u00c9E", False), ("Municipalit\ufffd de Blue Sea", False),
    ("Administration portuaire de Montr\u00e9al", False), ("R\u00e9gie incendie Bellechasse-Sud", False), ("PGI Processing ULC", False),
    ("Bill Edmundson DBA Up Sign", True), ("MARTIN KNUTSON OBO TATRA VENTURES LTD", True),
])
def test_the_person_heuristic(name, person):
    assert radio_ised.is_person(name) is person


def test_natural_persons_are_counted_and_never_listed_or_stored(folder):
    write_zip(folder, [line("20", name="John Brown"), line("20", name="John Brown", fn="RX", mhz="156.0"), line("21", name="Paquet, Denis"),
                       line("22", name="Acme Taxi Inc."), line("23", name="Jane Smith", lat="43.6932", lng="-79.3432")])  # l'ultima e' nel rettangolo ma a 5,5 km: fuori dal cerchio di 5 km, non si conta
    _, out = ready()
    assert sorted(by_id(out)) == ["ised:22"] and out["sources"][0]["private_hidden"] == 2
    assert "2 licences of private individuals" in out["note"] and "not listed" in out["note"]
    assert out["sources"][0]["private_probable_hidden"] == 2 and "2 of them are hidden only because the holder name looks like a person" in out["note"]
    dump = json.dumps(out)
    assert "Brown" not in dump and "Paquet" not in dump and "ised:20" not in dump and "ised:21" not in dump
    index = (folder / (FILE + ".index.sqlite")).read_bytes()  # nemmeno nell'indice: solo posizione e numero di conto
    assert b"Brown" not in index and b"Paquet" not in index and b"Jane Smith" not in index and b"Acme Taxi" in index


def test_radius_and_rows_without_coordinates(folder):
    write_zip(folder, [line("30"), line("31", lat="43.7470", lng="-79.3832"),  # 10,4 km a nord
                       line("32", lat="", lng=""), line("33", lat="0", lng="0"), line("34", lat="abc", lng="x"), line("35", lat="99", lng="500")])
    near = ready(radius=5)[1]
    assert sorted(by_id(near)) == ["ised:30"] and near["sources"][0]["register_rows_without_coordinates"] == 4
    assert "4 rows of the ISED register have no coordinates" in near["note"]
    wide = ask(radius=15)
    assert sorted(by_id(wide)) == ["ised:30", "ised:31"] and wide["networks"][0]["id"] == "ised:30"  # il piu' vicino per primo


def test_the_source_runs_only_for_a_point_in_canada(folder):
    write_zip(folder, [line("40")])
    assert [s["name"] for s in ask()["sources"]] == ["ised"]
    out = rn.networks_near(BERLIN[0], BERLIN[1], 5)
    assert [s["name"] for s in out["sources"]] == [] and out["count"] == 0
    assert rn._in_canada_box(45.5, -73.6) and rn._in_canada_box(53.5, -113.5) and rn._in_canada_box(47.56, -52.7) and not rn._in_canada_box(51.5, -0.1)


def test_file_missing_in_a_canadian_zone_is_incomplete_not_empty(folder):
    out = ask()
    s = out["sources"][0]
    assert s["ok"] is False and s["reason"] == "not_on_disk" and out["complete"] is False and out["status"] == "no_source_answered"
    assert "INCOMPLETE" in out["note"] and "NOT an empty zone" in out["note"] and "ised did not answer" in out["note"]
    assert "ised_tafl" in out["not_covered"] and "radio_networks_near does not read it yet" not in out["not_covered"]


def test_partial_download_does_not_count_as_the_file(folder):
    folder.mkdir(parents=True)
    (folder / (FILE + ".part")).write_bytes(b"x" * 100)
    assert radio_dati.item_file("ised_tafl") is None and ask()["sources"][0]["reason"] == "not_on_disk"


def test_wrong_files_are_stated_errors_and_start_no_build(folder):
    folder.mkdir(parents=True)
    (folder / FILE).write_bytes(b"not a zip")
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "bad_format" and "not a zip file" in s["note"]
    write_zip(folder, [["a", "b"]])
    s = ask()["sources"][0]
    assert s["reason"] == "bad_format" and "not the ISED land-mobile extract" in s["note"]
    write_zip(folder, [line("1")], member="readme.txt")
    assert "no .csv inside" in ask()["sources"][0]["note"]
    wrong = line("1")
    wrong[0] = "ZZ"
    write_zip(folder, [wrong])
    assert ask()["sources"][0]["reason"] == "bad_format"
    assert not [t for t in threading.enumerate() if t.name == "ised-index"] and not (folder / (FILE + ".index.sqlite")).exists()


def test_unreadable_file_is_a_stated_error(folder, monkeypatch):
    write_zip(folder, [line("50")])

    def boom(*a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(radio_ised, "_signature", boom)
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "unreadable"


def test_broken_registry_does_not_take_the_command_down(folder, monkeypatch):
    def boom(*a, **k):
        raise ValueError("registry broken")

    monkeypatch.setattr(radio_dati, "load_registry", boom)
    out = ask()
    assert out["sources"][0]["reason"] == "registry_unreadable" and out["complete"] is False


def test_the_index_is_built_once_and_the_zone_is_then_read_from_it(folder, monkeypatch):
    write_zip(folder, [line("60")])
    ready()
    monkeypatch.setattr(radio_ised, "_Csv", lambda path: (_ for _ in ()).throw(AssertionError("the csv must not be read again")))
    assert ask(radius=3)["count"] == 1 and ask(radius=4)["count"] == 1  # altre zone: nessuna rilettura del csv
    assert (folder / (FILE + ".index.sqlite")).is_file() and not (folder / (FILE + ".index.sqlite.part")).exists()


def test_only_one_build_runs_at_a_time(folder, monkeypatch):
    write_zip(folder, [line("61")])
    release, started = threading.Event(), []

    def slow(path, index, signature):
        started.append(1)
        release.wait(10)
        raise RuntimeError("stop")

    monkeypatch.setattr(radio_ised, "_build", slow)
    for _ in range(3):
        assert ask()["sources"][0]["reason"] == "index_building"
    release.set()
    wait_index()
    assert len(started) == 1


def test_a_failed_build_is_said_and_retried_only_after_a_while(folder, monkeypatch):
    write_zip(folder, [line("62")])
    calls = []

    def boom(path, index, signature):
        calls.append(1)
        raise OSError("disk full")

    monkeypatch.setattr(radio_ised, "_build", boom)
    ask()
    wait_index()
    s = ask()["sources"][0]
    assert s["reason"] == "index_build_failed" and "disk full" in s["note"] and "tried again" in s["note"] and len(calls) == 1
    ask()
    assert len(calls) == 1  # prima dei cinque minuti non si riprova
    for state in radio_ised._state.values():
        state["at"] -= radio_ised.RETRY_S + 1
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert len(calls) == 2


def test_a_half_built_index_never_answers(folder):
    path = write_zip(folder, [line("63")])
    index = radio_ised._index_path(path)
    index.write_bytes(b"this is not a database")
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert ask()["count"] == 1  # l'indice rotto e' stato rifatto
    part = index.with_name(index.name + ".part")
    part.write_bytes(b"leftover of a build that died")
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert ask()["count"] == 1 and not part.exists()


def test_a_build_that_dies_midway_leaves_no_index_and_no_part_file(folder, monkeypatch):
    path = write_zip(folder, [line("66")])
    index = radio_ised._index_path(path)
    part = index.with_name(index.name + ".part")
    seen = []

    def dies(con, st, persons, accts):
        seen.append((part.exists(), index.exists()))  # a meta' lavoro il file e' il .part, l'indice non c'e' ancora
        raise OSError("died midway")

    monkeypatch.setattr(radio_ised, "_flush", dies)
    ask()
    wait_index()
    assert seen == [(True, False)] and not index.exists() and not part.exists()
    assert ask()["sources"][0]["reason"] == "index_build_failed" and "died midway" in ask()["sources"][0]["note"]


def test_the_finished_index_is_put_in_place_by_one_atomic_rename(folder, monkeypatch):
    path = write_zip(folder, [line("67")])
    index = radio_ised._index_path(path)
    real, calls = os.replace, []

    def spy(src, dst):
        calls.append((str(src), str(dst), index.exists()))
        real(src, dst)

    monkeypatch.setattr(radio_ised.os, "replace", spy)
    ask()
    wait_index()
    assert calls == [(str(index) + ".part", str(index), False)] and ask()["count"] == 1  # prima del rename l'indice non esiste


def test_an_index_that_is_not_marked_complete_does_not_answer(folder):
    path = write_zip(folder, [line("68")])
    ready()
    con = sqlite3.connect(radio_ised._index_path(path))
    con.execute("update meta set v = '0' where k = 'complete'")
    con.commit()
    con.close()
    assert ask()["sources"][0]["reason"] == "index_building"  # niente risposte da un indice non finito: si rifa
    wait_index()
    assert ask()["count"] == 1


def test_the_index_is_rebuilt_when_the_file_changes(folder):
    path = write_zip(folder, [line("64")])
    ready()
    write_zip(folder, [line("64"), line("65")])
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert ask()["sources"][0]["reason"] == "index_building"  # l'indice vecchio non risponde per il file nuovo
    wait_index()
    assert sorted(by_id(ask())) == ["ised:64", "ised:65"]


def test_an_index_made_under_another_person_rule_does_not_answer(folder, monkeypatch):
    # i nomi di persona sono nascosti dentro l'indice: una regola cambiata (REVISORE #1254, le coppie) vuole un indice rifatto, non quello vecchio
    write_zip(folder, [line("71", name="Ken & Sue Atkin"), line("72")])
    with monkeypatch.context() as old:
        old.setattr(radio_ised, "looks_like_person", lambda name: False)
        old.setattr(radio_ised, "PERSON_RULE", "0123456789ab")
        _, before = ready()
    assert sorted(by_id(before)) == ["ised:71", "ised:72"] and before["sources"][0]["private_hidden"] == 0  # l'indice vecchio la mostrerebbe
    assert ask()["sources"][0]["reason"] == "index_building"  # con la regola di adesso quell'indice non risponde
    wait_index()
    out = ask()
    assert sorted(by_id(out)) == ["ised:72"] and out["sources"][0]["private_hidden"] == 1  # rifatto: la coppia e' nascosta e contata


def test_an_index_with_no_rule_written_does_not_answer(folder):
    path = write_zip(folder, [line("73")])
    ready()
    con = sqlite3.connect(radio_ised._index_path(path))
    con.execute("delete from meta where k = 'rule'")  # un indice di prima che la regola fosse scritta
    con.commit()
    con.close()
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert ask()["count"] == 1


def test_the_index_says_which_rule_hid_its_persons(folder):
    path = write_zip(folder, [line("74")])
    ready()
    with closing(sqlite3.connect(radio_ised._index_path(path))) as con:
        assert dict(con.execute("select k, v from meta"))["rule"] == PERSON_RULE


def test_the_safety_category_says_it_comes_from_the_name_only(folder):
    write_zip(folder, [line("75", name="Ontario Provincial Police"), line("76", name="Regina Public Library")])
    _, out = ready(category="public_safety")
    assert sorted(by_id(out)) == ["ised:75"]
    assert "comes only from the holder's name" in out["note"] and "ask category=companies" in out["note"]
    assert "comes only from the holder's name" not in ask().get("note", "")


def test_a_short_row_does_not_stop_the_build(folder):
    write_zip(folder, [line("70"), ["TX", "150.0"], [], line("71")])
    _, out = ready()
    assert sorted(by_id(out)) == ["ised:70", "ised:71"]


def test_frequency_lists_are_capped_and_say_so(folder):
    write_zip(folder, [line("80", mhz=str(150 + 0.0125 * i)) for i in range(rn.FREQ_CAP + 5)])
    _, out = ready()
    n = out["networks"][0]
    assert len(n["transmit_mhz"]) == rn.FREQ_CAP and n["frequencies_more"] == 5 and n["transmit_mhz"] == sorted(n["transmit_mhz"])


def test_erp_radius_and_blank_values(folder):
    write_zip(folder, [line("81", erp="0", radius="0"), line("81", erp="13", radius="25", mhz="152.0"), line("82", erp="", mhz="0", bw="", em="--", ad="", prov="", radius="")])
    _, out = ready()
    nets = by_id(out)
    assert nets["ised:81"]["erp_w_max"] == 19.953 and nets["ised:81"]["operation_radius_km"] == 25.0 and nets["ised:81"]["digital"] is False
    n = nets["ised:82"]
    assert not {"erp_w_max", "operation_radius_km", "transmit_mhz", "channel_khz", "emission", "province"} & set(n) and n["digital"] is None


def test_zero_dbw_is_one_watt_and_a_zero_radius_is_not_absent(folder):
    write_zip(folder, [line("83", erp="0", radius="0")])
    _, out = ready()
    n = by_id(out)["ised:83"]
    assert n["erp_w_max"] == 1.0 and n["operation_radius_km"] == 0.0


def test_digital_comes_from_the_register_flag_only_when_it_is_the_same_for_the_licensee(folder):
    write_zip(folder, [line("84", ad="D"), line("85", ad="A"), line("86", ad="D"), line("86", ad="A", mhz="152.0")])
    _, out = ready()
    nets = by_id(out)
    assert nets["ised:84"]["digital"] is True and nets["ised:85"]["digital"] is False and "digital" in nets["ised:86"] and nets["ised:86"]["digital"] is None


def test_the_radius_is_a_circle_and_east_west_is_scaled_by_latitude(folder):
    # a 60 N un grado di longitudine sono 55,6 km: 0,08 gradi a est sono 4,4 km (dentro un raggio di 5), 0,10 sono 5,6 km (fuori)
    write_zip(folder, [line("87", lat="60.0", lng="-99.92"), line("88", lat="60.0", lng="-99.90")])
    _, out = ready(60.0, -100.0, 5)
    assert sorted(by_id(out)) == ["ised:87"]


def test_the_operator_name_is_cleaned_and_cut(folder):
    write_zip(folder, [line("89", name="Municipal  Services" + chr(7) + " Corp. " + "x" * 120)])
    _, out = ready()
    op = out["networks"][0]["operator"]
    assert len(op) <= 80 and "  " not in op and chr(7) not in op and op.startswith("Municipal Services Corp.")


def test_registry_knows_that_the_command_reads_the_file(folder):
    item = next(i for i in radio_dati.load_registry() if i["id"] == "ised_tafl")
    assert item["read_by"] == ["radio_networks_near"] and "Open Government Licence - Canada" in item["licence"]
    assert "personal information" in item["licence"] and "dati personali" in item["licence_it"] and "not verified" not in item["licence"]
    assert radio_dati.item_file("ised_tafl") is None
    write_zip(folder, [line("90")])
    assert radio_dati.item_file("ised_tafl") == folder / FILE
    assert "does not read it yet" not in " ".join(radio_dati.register_lines("Canada"))


def test_the_manifest_tells_the_model_about_the_ised_rows():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    entry = text[text.index('"name": "radio_networks_near"'):][:9000]
    for word in ("ISED land-mobile register", "Canada", "index_building", "index_build_failed", "category_basis", "private individuals"):
        assert word in entry, word
    assert "The other FCC ULS files" in entry and "FCC and ISED" not in entry and "FCC ULS land-mobile registers" in entry


def _slow_clock(module, monkeypatch):
    """Il primo controllo del tempo passa, il secondo (dentro la lettura) e' gia' oltre il tetto."""
    import types
    import time as real

    calls = []

    def monotonic():
        calls.append(1)
        return 0.0 if len(calls) == 1 else 1000.0

    monkeypatch.setattr(module, "time", types.SimpleNamespace(monotonic=monotonic, strftime=real.strftime, gmtime=real.gmtime))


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
    write_zip(folder, [line("100"), line("101", lat="43.6550")])
    ready()
    gate, started = _hold_reader(radio_ised, monkeypatch)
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


def test_a_read_that_runs_over_its_time_in_the_middle_raises_and_returns_no_half_list(folder, monkeypatch):
    write_zip(folder, [line(str(100 + i), lat=f"43.65{i:02d}") for i in range(30)])
    ready()
    path = radio_dati.item_file("ised_tafl")
    _slow_clock(radio_ised, monkeypatch)
    with pytest.raises(radio_ised.ReadTooLong):
        radio_ised.read_zone(path, TORONTO[0], TORONTO[1], 5, 10.0)

"""radio_networks_near + registro FCC ULS (Stati Uniti): i titolari di una zona letti dai file su disco tramite l'indice.
Nessuna rete e nessun file vero: zip finti con i file HD, EN, LO e FR a colonne come quelle vere (59, 30, 40 e 20 colonne usate)."""

import io
import json
import os
import sqlite3
import threading
import time
import zipfile

import pytest

from services import radio_dati
from services import radio_fcc
from services import radio_ised
from services import radio_networks as rn
from services.radio_persons import PERSON_RULE

PRIV, COMM = "fcc-uls-l_LMpriv.zip", "fcc-uls-l_LMcomm.zip"
HOUSTON = (29.7604, -95.3698)
BERLIN = (52.52, 13.405)


def dms(value, plus, minus):
    sign = plus if value >= 0 else minus
    value = abs(value)
    deg, rest = int(value), (value - int(value)) * 60
    return [str(deg), str(int(rest)), f"{(rest - int(rest)) * 60:.2f}", sign]


def hd(usi, call="WQAA123", status="A", svc="PW"):
    row = [""] * 59
    row[0], row[1], row[4], row[5], row[6] = "HD", str(usi), call, status, svc
    return row


def en(usi, name="Houston Fire Department", typ="L", applicant="G", first="", last=""):
    row = [""] * 30
    row[0], row[1], row[5], row[7], row[8], row[10], row[23] = "EN", str(usi), typ, name, first, last, applicant
    return row


def lo(usi, lat=HOUSTON[0], lng=HOUSTON[1], num=1, radius="", state="TX"):
    row = [""] * 40
    row[0], row[1], row[8], row[14], row[15] = "LO", str(usi), str(num), state, radius
    row[19:23], row[23:27] = dms(lat, "N", "S"), dms(lng, "E", "W")
    return row


def fr(usi, mhz="154.1", cls="FB2", loc=1, upper="", power="", erp=""):
    row = [""] * 20
    row[0], row[1], row[6], row[8], row[10], row[11], row[15], row[16] = "FR", str(usi), str(loc), cls, mhz, upper, power, erp
    return row


def licence(usi, call="WQAA123", name="Houston Fire Department", svc="PW", status="A", applicant="G", first="", last="", **site):
    """Le righe di una licenza: HD, EN, LO e (con site) una FR per sito."""
    freq = {k: site.pop(k) for k in ("mhz", "cls", "upper", "power", "erp") if k in site}
    return {"HD": [hd(usi, call, status, svc)], "EN": [en(usi, name, "L", applicant, first, last)], "LO": [lo(usi, **site)], "FR": [fr(usi, **freq)]}


def write_zip(folder, name, lics, extra=None):
    folder.mkdir(parents=True, exist_ok=True)
    files = {"HD": [], "EN": [], "LO": [], "FR": []}
    for lic in lics:
        for key, rows in lic.items():
            files[key] += rows
    for key, rows in (extra or {}).items():
        files[key] += rows
    path = folder / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for key, rows in files.items():
            z.writestr(f"{key}.dat", "".join("|".join(r) + "|\r\n" for r in rows).encode("latin-1", "replace"))
    return path


def wait_index():
    for t in threading.enumerate():
        if t.name == "fcc-index":
            t.join(30)


@pytest.fixture
def folder(monkeypatch, tmp_path):
    d = tmp_path / "radio_dati"
    monkeypatch.setenv("RADIO_DATI_DIR", str(d))
    monkeypatch.setenv(rn.SOURCES_ENV, "fcc")  # niente rete: solo i file
    wait_index()
    radio_fcc._state.clear()
    yield d
    wait_index()


def ask(lat=HOUSTON[0], lng=HOUSTON[1], radius=5, **kw):
    return rn.networks_near(lat, lng, radius, **kw)


def ready(lat=HOUSTON[0], lng=HOUSTON[1], radius=5, **kw):
    first = ask(lat, lng, radius, **kw)
    wait_index()
    return first, ask(lat, lng, radius, **kw)


def by_id(out):
    return {n["id"]: n for n in out["networks"]}


def test_first_question_says_the_index_is_building_then_the_zone_answers(folder):
    write_zip(folder, PRIV, [licence(100)])
    first, out = ready()
    s = first["sources"][0]
    assert s["ok"] is False and s["reason"] == "index_building" and first["complete"] is False and first["count"] == 0
    assert "INCOMPLETE" in first["note"] and "NOT an empty zone" in first["note"] and "being built" in first["note"]
    assert out["complete"] is True and out["count"] == 1 and out["sources"][0]["ok"] is True


def test_licence_row_has_sites_frequencies_and_the_service_of_the_register(folder):
    write_zip(folder, PRIV, [{"HD": [hd(100, "KAB123", "A", "PW")], "EN": [en(100, "City of Houston Police")],
                              "LO": [lo(100, num=1), lo(100, HOUSTON[0] + 0.01, HOUSTON[1], num=2, radius="40", state="TX")],
                              "FR": [fr(100, "154.1", "FB2", 1, erp="100"), fr(100, "159.3", "MO", 1), fr(100, "154.1", "FB2", 2, erp="250"),
                                     fr(100, "806", "MO", 1, upper="821"), fr(100, "902.5", "LR", 2)]}])
    _, out = ready()
    n = out["networks"][0]
    assert n["id"] == "fcc:100" and n["kind"] == "fcc_licence" and n["category"] == "public_safety" and n["category_basis"] == "FCC radio service code"
    assert n["operator"] == "City of Houston Police" and n["rete"] == "privata" and "rete_note" in n and n["sites"] == 2 and n["state"] == "TX"
    assert n["service_code"] == "PW" and n["product"] == "Public Safety Pool, Conventional" and n["callsigns"] == ["KAB123"]
    assert n["transmit_mhz"] == [154.1] and n["mobile_mhz"] == [159.3] and n["other_mhz"] == [902.5] and n["band_mhz"] == ["806-821"]
    assert n["station_classes"] == ["FB2", "LR", "MO"] and n["erp_w_max"] == 250.0 and n["operation_radius_km"] == 40.0
    assert n["digital"] is None and n["encrypted"] is None and n["works_now"] is None and n["source"] == "fcc" and n["distance_km"] < 0.2
    assert "receive_mhz" not in n  # il registro non dice cosa si riceve: nessuna frequenza e' spacciata per "ascolto"
    meta = out["sources"][0]
    assert meta["elements"] == 1 and "FCC" in meta["licence"] and meta["file_saved"] and meta["index_built"] and "commercial land mobile file is not on this machine" in meta["coverage"]


def test_only_licences_in_force_are_read_and_the_rest_is_counted(folder):
    write_zip(folder, PRIV, [licence(1, status="A"), licence(2, status="E"), licence(3, status="C"), licence(4, status="T"), licence(5, status=""),
                             licence(6, status="A", lat=10, lng=10)])
    _, out = ready()
    assert sorted(by_id(out)) == ["fcc:1"] and out["sources"][0]["register_rows_not_in_force"] == 4


def test_the_category_comes_from_the_service_code_only(folder):
    write_zip(folder, PRIV, [licence(10, svc="PW", name="Acme Towing"), licence(11, svc="YG", name="Harris County Sheriff"), licence(12, svc="YX", name="Gulf Radio"),
                             licence(13, svc="RS", name="Locator Co"), licence(14, svc="ZZ", name="Mystery Inc"), licence(15, svc="SY", name="Metro Transit"),
                             licence(16, svc="IQ", name="Toll Authority"), licence(17, svc="QQ", name="Toll Co")])
    _, out = ready()
    nets = by_id(out)
    assert nets["fcc:10"]["category"] == "public_safety" and nets["fcc:15"]["category"] == "public_safety" and nets["fcc:16"]["category"] == "public_safety"
    assert nets["fcc:11"]["category"] == "companies" and nets["fcc:12"]["category"] == "companies"  # lo sceriffo con un codice business: non si indovina dal nome
    assert nets["fcc:13"].get("category") is None and "category_basis" not in nets["fcc:13"] and nets["fcc:17"].get("category") is None
    assert nets["fcc:14"].get("category") is None and nets["fcc:14"]["service_code"] == "ZZ" and "radio service code ZZ" in nets["fcc:14"]["product"]
    assert all(n["rete"] == "privata" for n in nets.values())
    only = ask(category="public_safety")
    assert sorted(by_id(only)) == ["fcc:10", "fcc:15", "fcc:16"]
    assert "comes only from the radio service code" in only["note"]


def test_the_public_safety_codes_are_the_listed_ones_and_nothing_else():
    safety = {c for c, v in radio_fcc.SERVICES.items() if v[1] == "public_safety"}
    assert safety == {"PW", "YW", "YE", "GE", "PA", "SY", "SG", "SL", "SP", "IQ", "QM", "GF", "YF", "GP", "YP"}
    assert all(v[1] is None for c, v in radio_fcc.SERVICES.items() if c in ("RS", "LN", "QQ"))
    assert all(v[1] in ("public_safety", "companies", None) for v in radio_fcc.SERVICES.values())


def test_natural_persons_are_counted_and_never_listed_or_stored(folder):
    write_zip(folder, PRIV, [licence(20, name="BROWN, JOHN", applicant="I", call="N0BRN1"), licence(21, name="Smith Jane", first="Jane", last="Smith", call="N0SMT2", svc="IG"),
                             licence(22, name="Paul Dubois", applicant="C", call="N0DBS3", svc="IG"), licence(23, name="Acme Taxi Inc.", applicant="C", svc="IG", call="WQACM1"),
                             licence(24, name="Far Away", applicant="I", lat=HOUSTON[0] + 0.5)])  # l'ultima e' a 55 km: fuori
    _, out = ready()
    assert sorted(by_id(out)) == ["fcc:23"]
    meta = out["sources"][0]
    assert meta["private_hidden"] == 3 and meta["private_probable_hidden"] == 1  # I e nome/cognome: lo dice il registro; "Paul Dubois": lo dice la forma del nome
    assert "3 licences of private individuals" in out["note"] and "1 of them are hidden only because the holder name looks like a person" in out["note"]
    dump = json.dumps(out)
    for word in ("BROWN", "Smith", "Dubois", "N0BRN1", "N0SMT2", "N0DBS3", "fcc:20", "fcc:21", "fcc:22"):
        assert word not in dump, word
    index = (folder / (PRIV + ".index.sqlite")).read_bytes()  # nemmeno nell'indice: solo posizione, numero e il tipo di nascosto
    for word in (b"BROWN", b"Smith", b"Dubois", b"N0BRN1", b"N0SMT2", b"N0DBS3", b"Far Away"):
        assert word not in index, word
    assert b"Acme Taxi" in index and b"WQACM1" in index


def test_only_the_licensee_row_is_the_holder(folder):
    contact = en(30, "Jane Contact", "CL", "I")
    write_zip(folder, PRIV, [{**licence(30, name="Gulf Pipeline LLC", applicant="L", svc="IG"), "EN": [contact, en(30, "Gulf Pipeline LLC", "L", "L")]}])
    _, out = ready()
    assert by_id(out)["fcc:30"]["operator"] == "Gulf Pipeline LLC" and out["sources"][0]["private_hidden"] == 0


def test_radius_and_frequencies_without_a_site(folder):
    near = licence(40)
    far = licence(41, lat=HOUSTON[0] + 0.1)  # 11 km a nord
    nosite = {"HD": [hd(42)], "EN": [en(42, "No Site Org")], "LO": [], "FR": [fr(42, "151.0", "MO", 1)]}
    bad = {"HD": [hd(43)], "EN": [en(43, "Bad Site Org")], "LO": [lo(43, lat=0, lng=0), lo(43, num=2, lat=99, lng=10)], "FR": [fr(43, "151.5", "FB2", 1), fr(43, "151.6", "FB2", 2)]}
    write_zip(folder, PRIV, [near, far, nosite, bad])
    got = ready(radius=5)[1]
    assert sorted(by_id(got)) == ["fcc:40"] and got["sources"][0]["register_rows_without_coordinates"] == 3
    assert "3 rows of the FCC register have no coordinates" in got["note"]
    wide = ask(radius=15)
    assert sorted(by_id(wide)) == ["fcc:40", "fcc:41"] and wide["networks"][0]["id"] == "fcc:40"  # il piu' vicino per primo


def test_south_and_west_signs_and_missing_direction(folder):
    sydney = (-33.8688, 151.2093)
    write_zip(folder, PRIV, [licence(50, lat=sydney[0], lng=sydney[1])])
    # il punto e' in Australia: la scatola degli Stati Uniti non lo legge, ma l'indice lo legge giusto
    path = folder / PRIV
    radio_fcc._build(path, radio_fcc._index_path(path), radio_fcc._signature(path))
    zone = radio_fcc.read_zone(path, sydney[0], sydney[1], 3)
    assert [r["usi"] for r in zone["licensees"]] == [50]
    row = lo(51)
    row[22] = ""  # direzione mancante: la riga non ha coordinate
    assert radio_fcc._dms(row[19:23]) is None and radio_fcc._dms(["10", "30", "0", "S"]) == -10.5 and radio_fcc._dms(["10", "30", "0", "W"]) == -10.5


def test_the_source_runs_only_for_a_point_in_the_united_states(folder):
    write_zip(folder, PRIV, [licence(60)])
    assert [s["name"] for s in ask()["sources"]] == ["fcc"]
    out = rn.networks_near(BERLIN[0], BERLIN[1], 5)
    assert [s["name"] for s in out["sources"]] == [] and out["count"] == 0
    for point in ((40.71, -74.0), (61.2, -149.9), (21.3, -157.85), (18.4, -66.1), (13.45, 144.75), (34.05, -118.25)):
        assert rn._in_us_box(*point), point
    for point in ((51.5, -0.1), (19.4, -99.1), (45.5, -73.6)[0:0] or (60.0, 10.0)):
        assert not rn._in_us_box(*point), point


def test_a_point_that_radioid_puts_in_another_country_gets_the_us_only_sentence():
    meta_radioid = {"name": "radioid", "ok": True, "country": "Mexico"}
    meta_fcc = {"name": "fcc", "ok": True, "coverage": "one row per licence"}
    rn._say_us_only([([], meta_radioid), ([], meta_fcc)])
    assert meta_fcc["coverage"].startswith("US licences only: the point is in Mexico")
    again = {"name": "fcc", "ok": True, "coverage": "x"}
    rn._say_us_only([([], {"name": "radioid", "ok": True, "country": "United States"}), ([], again)])
    assert again["coverage"] == "x"


def test_file_missing_in_a_us_zone_is_incomplete_not_empty(folder):
    out = ask()
    s = out["sources"][0]
    assert s["ok"] is False and s["reason"] == "not_on_disk" and out["complete"] is False and out["status"] == "no_source_answered"
    assert "INCOMPLETE" in out["note"] and "NOT an empty zone" in out["note"] and "fcc did not answer" in out["note"]
    assert "missing fcc_uls_lmpriv" in out["not_covered"]


def test_the_commercial_file_alone_is_not_enough_and_with_both_the_rows_are_joined(folder):
    write_zip(folder, COMM, [licence(70, name="Gulf SMR Co", svc="YX")])
    assert ask()["sources"][0]["reason"] == "not_on_disk"  # il privato e' richiesto
    write_zip(folder, PRIV, [licence(71)])
    first, out = ready()
    assert first["sources"][0]["reason"] == "index_building"
    assert sorted(by_id(out)) == ["fcc:70", "fcc:71"] and out["complete"] is True
    meta = out["sources"][0]
    assert len(meta["files"]) == 2 and "commercial land mobile file is not on this machine" not in meta["coverage"] and "and the commercial one" in meta["coverage"]


def test_one_file_not_ready_makes_the_whole_source_down(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(72)])
    ready()
    write_zip(folder, COMM, [licence(73, svc="YX")])
    s = ask()["sources"][0]  # il commerciale e' sul disco ma il suo indice no: meta' registro sembrerebbe un registro intero
    assert s["ok"] is False and s["reason"] == "index_building"
    wait_index()
    assert sorted(by_id(ask())) == ["fcc:72", "fcc:73"]


def test_wrong_files_are_stated_errors_and_start_no_build(folder):
    folder.mkdir(parents=True)
    (folder / PRIV).write_bytes(b"not a zip")
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "bad_format" and "not a zip file" in s["note"]
    with zipfile.ZipFile(folder / PRIV, "w") as z:
        z.writestr("readme.txt", b"x")
    assert "HD.dat, EN.dat, LO.dat or FR.dat is missing" in ask()["sources"][0]["note"]
    write_zip(folder, PRIV, [], extra={"HD": [["ZZ", "1"]]})
    assert "first row of HD.dat is not a licence" in ask()["sources"][0]["note"]
    assert not [t for t in threading.enumerate() if t.name == "fcc-index"] and not (folder / (PRIV + ".index.sqlite")).exists()


def test_a_file_without_licences_in_force_is_a_stated_error_and_leaves_no_index(folder):
    write_zip(folder, PRIV, [licence(80, status="E")])
    ask()
    wait_index()
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "index_build_failed" and "no licence in force" in s["note"]
    assert not (folder / (PRIV + ".index.sqlite")).exists() and not (folder / (PRIV + ".index.sqlite.part")).exists()
    assert not (folder / (PRIV + ".index.sqlite.work")).exists()


def test_unreadable_file_is_a_stated_error(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(81)])

    def boom(*a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(radio_fcc, "_signature", boom)
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "unreadable"


def test_the_index_is_built_once_and_the_zone_is_then_read_from_it(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(82)])
    ready()
    monkeypatch.setattr(radio_fcc, "_rows", lambda *a: (_ for _ in ()).throw(AssertionError("the zip must not be read again")))
    monkeypatch.setattr(radio_fcc, "_check", lambda path: (_ for _ in ()).throw(AssertionError("the zip must not be opened again")))
    assert ask(radius=3)["count"] == 1 and ask(radius=4)["count"] == 1
    assert (folder / (PRIV + ".index.sqlite")).is_file() and not (folder / (PRIV + ".index.sqlite.part")).exists() and not (folder / (PRIV + ".index.sqlite.work")).exists()


def test_only_one_build_runs_at_a_time(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(83)])
    release, started = threading.Event(), []

    def slow(path, index, signature):
        started.append(1)
        release.wait(10)
        raise RuntimeError("stop")

    monkeypatch.setattr(radio_fcc, "_build", slow)
    for _ in range(3):
        assert ask()["sources"][0]["reason"] == "index_building"
    release.set()
    wait_index()
    assert len(started) == 1


def test_a_failed_build_is_said_and_retried_only_after_a_while(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(84)])
    calls = []

    def boom(path, index, signature):
        calls.append(1)
        raise OSError("disk full")

    monkeypatch.setattr(radio_fcc, "_build", boom)
    ask()
    wait_index()
    s = ask()["sources"][0]
    assert s["reason"] == "index_build_failed" and "disk full" in s["note"] and "tried again" in s["note"] and len(calls) == 1
    ask()
    assert len(calls) == 1
    for state in radio_fcc._state.values():
        state["at"] -= radio_fcc.RETRY_S + 1
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert len(calls) == 2


def test_a_build_that_dies_midway_leaves_no_index_and_no_scratch_files(folder, monkeypatch):
    path = write_zip(folder, PRIV, [licence(85)])
    index = radio_fcc._index_path(path)
    part, work = index.with_name(index.name + ".part"), index.with_name(index.name + ".work")
    seen = []

    def dies(parts):
        seen.append((part.exists(), work.exists(), index.exists()))
        raise OSError("died midway")

    monkeypatch.setattr(radio_fcc, "_dms", dies)
    ask()
    wait_index()
    assert seen == [(True, True, False)] and not index.exists() and not part.exists() and not work.exists()
    assert ask()["sources"][0]["reason"] == "index_build_failed" and "died midway" in ask()["sources"][0]["note"]


def test_the_finished_index_is_put_in_place_by_one_atomic_rename(folder, monkeypatch):
    path = write_zip(folder, PRIV, [licence(86)])
    index = radio_fcc._index_path(path)
    real, calls = os.replace, []

    def spy(src, dst):
        calls.append((str(src), str(dst), index.exists()))
        real(src, dst)

    monkeypatch.setattr(radio_fcc.os, "replace", spy)
    ask()
    wait_index()
    assert calls == [(str(index) + ".part", str(index), False)] and ask()["count"] == 1


def test_an_index_that_is_broken_or_not_marked_complete_does_not_answer(folder):
    path = write_zip(folder, PRIV, [licence(87)])
    index = radio_fcc._index_path(path)
    index.write_bytes(b"this is not a database")
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert ask()["count"] == 1
    con = sqlite3.connect(index)
    con.execute("update meta set v = '0' where k = 'complete'")
    con.commit()
    con.close()
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert ask()["count"] == 1


def test_the_index_is_rebuilt_when_the_file_changes_or_the_person_rule_changes(folder, monkeypatch):
    path = write_zip(folder, PRIV, [licence(88)])
    ready()
    write_zip(folder, PRIV, [licence(88), licence(89)])
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()
    assert sorted(by_id(ask())) == ["fcc:88", "fcc:89"]
    monkeypatch.setattr(radio_fcc, "PERSON_RULE", PERSON_RULE + "x")
    assert ask()["sources"][0]["reason"] == "index_building"
    wait_index()


def test_a_read_past_the_deadline_is_too_long_never_a_partial_list(folder):
    path = write_zip(folder, PRIV, [licence(90)])
    radio_fcc._build(path, radio_fcc._index_path(path), radio_fcc._signature(path))
    with pytest.raises(radio_ised.ReadTooLong):
        radio_fcc.read_zone(path, HOUSTON[0], HOUSTON[1], 5, deadline=time.monotonic() - 1)
    assert len(radio_fcc.read_zone(path, HOUSTON[0], HOUSTON[1], 5, deadline=time.monotonic() + 30)["licensees"]) == 1


def test_a_fcc_read_that_is_too_long_is_a_stated_timeout_not_an_empty_zone(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(91)])

    def slow(*a, **k):
        raise radio_ised.ReadTooLong()

    monkeypatch.setattr(radio_fcc, "read_zone", slow)
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "timeout" and "NOT empty" in s["note"]


def test_the_registry_says_the_files_are_read_and_not_covered_names_what_is_left(folder):
    items = {i["id"]: i for i in radio_dati.load_registry()}
    for ident in ("fcc_uls_lmpriv", "fcc_uls_lmcomm"):
        assert "radio_networks_near" in items[ident]["read_by"] and items[ident]["snapshot"]["bytes"] == items[ident]["size_bytes"] and items[ident]["needs_ok"]
    write_zip(folder, PRIV, [licence(92)])
    write_zip(folder, COMM, [licence(93, svc="YX")])
    out = ask()
    assert "fcc_uls_lmpriv" not in out["not_covered"] and "radio_networks_near does not read it yet" not in out["not_covered"]
    assert "other FCC ULS licence files" in out["not_covered"]


def test_a_site_inside_the_box_but_outside_the_circle_is_not_in_the_zone(folder):
    # 4,5 km a nord e 4,5 km a est: dentro la scatola del raggio (5 km), a 6,4 km dal centro, quindi fuori
    corner = licence(150, lat=HOUSTON[0] + 4.5 / 111.0, lng=HOUSTON[1] + 4.5 / (111.0 * 0.8693))
    write_zip(folder, PRIV, [licence(151), corner])
    assert sorted(by_id(ready(radius=5)[1])) == ["fcc:151"]
    assert sorted(by_id(ask(radius=7))) == ["fcc:150", "fcc:151"]


def test_the_box_is_wider_in_longitude_at_high_latitude(folder):
    anchorage = (61.2, -149.9)  # un grado di longitudine qui vale la meta' di uno di latitudine: a 4,5 km a est il sito e' dentro i 5 km
    east = licence(152, lat=anchorage[0], lng=anchorage[1] + 4.5 / (111.0 * 0.4818))
    write_zip(folder, PRIV, [east])
    assert sorted(by_id(ready(anchorage[0], anchorage[1], 5)[1])) == ["fcc:152"]


def test_a_zone_read_that_starts_past_its_deadline_stops_even_when_the_zone_is_empty(folder):
    path = write_zip(folder, PRIV, [licence(153)])
    radio_fcc._build(path, radio_fcc._index_path(path), radio_fcc._signature(path))
    with pytest.raises(radio_ised.ReadTooLong):
        radio_fcc.read_zone(path, BERLIN[0], BERLIN[1], 5, deadline=time.monotonic() - 1)  # nessuna riga nella zona: la query non arriva a controllare il tempo
    assert radio_fcc.read_zone(path, BERLIN[0], BERLIN[1], 5, deadline=time.monotonic() + 30)["licensees"] == []


def test_a_first_row_that_is_not_a_licence_is_refused_even_with_enough_columns_and_a_number(folder):
    write_zip(folder, PRIV, [], extra={"HD": [["ZZ", "1"] + [""] * 57]})
    s = ask()["sources"][0]
    assert s["ok"] is False and s["reason"] == "bad_format" and "first row of HD.dat is not a licence" in s["note"]
    assert not (folder / (PRIV + ".index.sqlite")).exists()


def test_the_same_site_class_and_frequency_keeps_the_highest_erp_in_either_order(folder):
    def twice(usi, first, second):
        return {"HD": [hd(usi)], "EN": [en(usi, "Gulf Pipeline LLC")], "LO": [lo(usi)], "FR": [fr(usi, "154.1", "FB2", 1, erp=first), fr(usi, "154.1", "FB2", 1, erp=second)]}

    write_zip(folder, PRIV, [twice(154, "250", "100"), twice(155, "100", "250")])
    got = by_id(ready()[1])
    assert got["fcc:154"]["erp_w_max"] == 250.0 and got["fcc:155"]["erp_w_max"] == 250.0


def test_the_hidden_persons_of_both_files_are_added_up(folder):
    write_zip(folder, PRIV, [licence(160, applicant="I"), licence(161)])
    write_zip(folder, COMM, [licence(162, svc="YX"), licence(163, applicant="I", svc="YX"), licence(164, applicant="I", svc="YX")])
    _, out = ready()
    assert sorted(by_id(out)) == ["fcc:161", "fcc:162"]
    assert out["sources"][0]["private_hidden"] == 3 and "3 licences of private individuals" in out["note"]


def test_a_file_that_fails_for_another_reason_makes_the_source_down_never_half_a_register(folder, monkeypatch):
    write_zip(folder, PRIV, [licence(165)])
    write_zip(folder, COMM, [licence(166, svc="YX")])
    assert sorted(by_id(ready()[1])) == ["fcc:165", "fcc:166"]
    real = radio_fcc.read_zone

    def broken(path, *a, **k):
        if str(path).endswith(COMM):
            raise RuntimeError("boom")
        return real(path, *a, **k)

    monkeypatch.setattr(radio_fcc, "read_zone", broken)
    out = ask()
    s = out["sources"][0]
    assert s["ok"] is False and s["reason"] == "error" and "the FCC register failed (RuntimeError)" in s["note"]
    assert out["count"] == 0 and out["complete"] is False


def test_the_us_only_sentence_reaches_the_answer_when_radioid_puts_the_point_in_another_country(folder, monkeypatch):
    monkeypatch.setenv(rn.SOURCES_ENV, "fcc,radioid")
    tijuana = (32.53, -117.04)  # dentro il rettangolo degli Stati Uniti, in Messico
    write_zip(folder, PRIV, [licence(167, lat=tijuana[0], lng=tijuana[1], state="CA")])
    monkeypatch.setattr(rn, "_radioid_networks", lambda lat, lng: ([], {"name": "radioid", "ok": True, "elements": 0, "country": "Mexico"}))
    ready(tijuana[0], tijuana[1])
    for country, us_only in (("Mexico", True), ("United States", False), (None, False)):
        monkeypatch.setattr(rn, "_radioid_networks", lambda lat, lng, c=country: ([], {"name": "radioid", "ok": True, "elements": 0, "country": c}))
        meta = next(s for s in rn.networks_near(tijuana[0], tijuana[1], 5)["sources"] if s["name"] == "fcc")
        assert meta["ok"] is True and meta["coverage"].startswith("US licences only: the point is in Mexico") is us_only


def test_the_frequencies_more_count_includes_the_bands_past_the_fifth(folder):
    bands = [fr(168, str(150 + i), "FB2", 1, upper=str(151 + i)) for i in range(7)]
    write_zip(folder, PRIV, [{"HD": [hd(168)], "EN": [en(168, "Gulf Pipeline LLC")], "LO": [lo(168)], "FR": bands}])
    n = by_id(ready()[1])["fcc:168"]
    assert len(n["band_mhz"]) == 5 and n["frequencies_more"] == 2


def test_the_operator_name_is_one_short_clean_line(folder):
    name = "Gulf\x01Pipeline\t\tCompany LLC " + "Z" * 100
    write_zip(folder, PRIV, [licence(169, name=name)])
    operator = by_id(ready()[1])["fcc:169"]["operator"]
    assert operator == ("Gulf Pipeline Company LLC " + "Z" * 100)[:80] and len(operator) == 80

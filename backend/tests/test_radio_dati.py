"""Registro dei dati radio (T43): da dove viene ogni dato, come si scarica. Nessun test esce in rete:
i download girano contro un http.server locale (127.0.0.1) con file piccoli."""

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from services import radio_dati as rd

BODY = bytes(range(256)) * 40  # 10240 byte


class Srv(BaseHTTPRequestHandler):
    mode = "ok"
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Srv.seen.append(dict(self.headers))
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://localhost:%d/file" % self.server.server_port)  # un altro host: 'localhost' != '127.0.0.1'
            self.end_headers()
            return
        rng = self.headers.get("Range")
        if Srv.mode == "short":  # promette 100 byte, ne manda 40 e chiude
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(BODY[:40])
            return
        if rng and Srv.mode != "ignore_range":
            start = int(rng.split("=")[1].rstrip("-"))
            if start >= len(BODY):
                self.send_response(416)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Length", str(len(BODY) - start))
            self.send_header("Last-Modified", "Wed, 09 Dec 2026 08:45:02 GMT")
            self.end_headers()
            self.wfile.write(BODY[start:])
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.send_header("Last-Modified", "Wed, 09 Dec 2026 08:45:02 GMT")
        self.end_headers()
        self.wfile.write(BODY)


@pytest.fixture
def srv():
    Srv.mode, Srv.seen = "ok", []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Srv)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(autouse=True)
def idle():
    rd._progress.update(id=None, phase="idle", bytes=0, total=None, error=None)


def item(port, **kw):
    base = {"id": "prova", "name": "File di prova", "via": "wizard", "countries": ["Testland", "TL"], "file": "prova.csv",
            "download_url": f"http://127.0.0.1:{port}/file", "hosts": ["127.0.0.1"], "size_bytes": len(BODY),
            "licence": "libera", "used_by": ["radio_networks_near"], "read_by": []}
    base.update(kw)
    return base


def test_the_real_registry_is_valid_and_complete():
    items = rd.load_registry()
    ids = {i["id"] for i in items}
    assert {"piano_bande", "kiwisdr_elenco", "osm_overpass", "radioid", "ofcom_wtr", "ised_tafl", "fcc_uls_lmpriv", "fcc_uls_lmcomm"} <= ids
    by = {i["id"]: i for i in items}
    for i in items:
        assert i["licence"] and i["name"] and i["via"] in rd.VIAS
    for ident in ("ofcom_wtr", "ised_tafl", "fcc_uls_lmpriv", "fcc_uls_lmcomm"):
        assert by[ident]["via"] == "wizard" and by[ident]["download_url"].startswith("https://")
    assert by["fcc_uls_lmpriv"]["needs_ok"] and by["fcc_uls_lmcomm"]["needs_ok"]  # grandi: mai senza un si' esplicito
    assert not by["ofcom_wtr"].get("needs_ok") and not by["ised_tafl"].get("needs_ok")  # il si' di Adrian c'e' (#1129)
    assert by["ofcom_wtr"]["size_bytes"] == 53681282 and by["ised_tafl"]["size_bytes"] == 45785316


def test_every_real_item_has_the_italian_text_the_start_page_shows():
    for st in rd.status()["items"]:
        assert st["what_it"] and st["licence_it"], st["id"]
        assert st["what_it"] != st["what"] and st["licence_it"] != st["licence"], st["id"]  # translated, not copied


def test_the_ones_that_ship_with_the_repo_are_really_there():
    for st in rd.status()["items"]:
        if st["via"] == "repo":
            assert st["state"] == "in_repo" and st["present"], st["id"]


@pytest.mark.parametrize("change,why", [
    ({"id": "Bad Id"}, "bad or repeated id"),
    ({"via": "magia"}, "via must be"),
    ({"licence": ""}, "licence is required"),
    ({"file": "../fuori.csv"}, "plain file name"),
    ({"file": "sub/uno.csv"}, "plain file name"),
    ({"download_url": "http://example.com/x"}, "https"),
    ({"download_url": "ftp://example.com/x"}, "https"),
    ({"hosts": ["altro.example"]}, "host listed in hosts"),
    ({"size_bytes": 0}, "size_bytes"),
    ({"what_it": ""}, "what_it must be text"),
    ({"licence_it": 5}, "licence_it must be text"),
])
def test_a_broken_registry_is_an_error(tmp_path, change, why):
    good = item(1)
    good.update(download_url="https://example.com/x", hosts=["example.com"])
    good.update(change)
    reg = tmp_path / "r.json"
    reg.write_text(json.dumps({"items": [good]}), encoding="utf-8")
    with pytest.raises(ValueError, match=why):
        rd.load_registry(reg)


def test_repeated_ids_and_empty_registry_are_errors(tmp_path):
    good = item(1)
    good.update(download_url="https://example.com/x", hosts=["example.com"])
    reg = tmp_path / "r.json"
    reg.write_text(json.dumps({"items": [good, dict(good)]}), encoding="utf-8")
    with pytest.raises(ValueError, match="repeated"):
        rd.load_registry(reg)
    reg.write_text(json.dumps({"items": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="no items"):
        rd.load_registry(reg)


def test_data_dir_environment_then_env_files_then_default(tmp_path, monkeypatch):
    work = tmp_path / "ws"
    (work / "shadowbroker" / "backend").mkdir(parents=True)
    monkeypatch.setattr(rd, "BACKEND", work / "shadowbroker" / "backend")
    monkeypatch.delenv(rd.DIR_ENV, raising=False)
    assert rd.data_dir() == work / "shadowbroker" / "backend" / "data" / "radio_dati"
    (work / "vergilius.env").write_text("# RADIO_DATI_DIR=nope\nRADIO_DATI_DIR=" + str(tmp_path / "da_vergilius") + "\n", encoding="utf-8")
    assert rd.data_dir() == tmp_path / "da_vergilius"
    (work / "vergilius-hardware.env").write_text("RADIO_DATI_DIR=" + str(tmp_path / "da_hw") + "\n", encoding="utf-8")
    assert rd.data_dir() == tmp_path / "da_hw"  # il file della macchina vince su quello generale
    monkeypatch.setenv(rd.DIR_ENV, str(tmp_path / "da_env"))
    assert rd.data_dir() == tmp_path / "da_env"  # l'ambiente vince su tutto


def test_states_missing_partial_present(tmp_path):
    it = item(1)
    assert rd.item_state(it, tmp_path)["state"] == "missing"
    (tmp_path / "prova.csv.part").write_bytes(b"12345")
    st = rd.item_state(it, tmp_path)
    assert st["state"] == "partial" and st["bytes_on_disk"] == 5 and not st["present"]
    (tmp_path / "prova.csv").write_bytes(b"dati")
    assert rd.item_state(it, tmp_path)["state"] == "present"
    (tmp_path / "prova.csv").write_bytes(b"")  # un file vuoto non e' un dato
    assert rd.item_state(it, tmp_path)["state"] == "partial"


def test_missing_line_names_the_datum_the_link_the_weight_the_licence_and_the_wizard():
    line = rd.missing_line(item(1, download_url="https://x.example/f.csv", size_bytes=53681282, licence="OGL"))
    assert line.startswith("missing prova (File di prova): download it from https://x.example/f.csv (53.7 MB, licence: OGL)")
    assert line.endswith("or from the Radio step of the start page (http://127.0.0.1:7001)")


def test_human_sizes():
    assert rd.human(53681282) == "53.7 MB" and rd.human(425667910) == "425.7 MB" and rd.human(1.5e9) == "1.5 GB"
    assert rd.human(106920) == "0.1 MB" and rd.human(50000) == "50 kB"
    assert rd.human(None) == "size not stated" and rd.human(0) == "size not stated"


def test_register_lines_by_country_and_when_unknown(tmp_path):
    items = [item(1), item(1, id="altro", countries=["Otherland", "OL"], file="altro.csv"),
             item(1, id="online_uno", via="online", countries=None)]
    assert [l.split(" ")[1] for l in rd.register_lines("Testland", items, tmp_path)] == ["prova"]
    assert rd.register_lines("tl", items, tmp_path)[0].startswith("missing prova")  # codice, maiuscole indifferenti
    assert rd.register_lines("Nowhere", items, tmp_path) == []  # un paese senza registro: niente righe inventate
    unknown = rd.register_lines(None, items, tmp_path)
    assert len(unknown) == 2 and unknown[0].startswith("Testland: missing prova") and unknown[1].startswith("Otherland: missing altro")


def test_register_lines_when_the_file_is_there(tmp_path):
    (tmp_path / "prova.csv").write_bytes(b"dati")
    unread = rd.register_lines("Testland", [item(1)], tmp_path)
    assert unread == ["prova is on disk but radio_networks_near does not read it yet"]
    assert rd.register_lines("Testland", [item(1, read_by=["radio_networks_near"])], tmp_path) == []


def test_download_ok_writes_file_sidecar_and_hash(srv, tmp_path):
    out = rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path, wait=True)
    assert out["phase"] == "done" and out["bytes"] == len(BODY)
    assert (tmp_path / "prova.csv").read_bytes() == BODY and not (tmp_path / "prova.csv.part").exists()
    meta = json.loads((tmp_path / "prova.csv.json").read_text(encoding="utf-8"))
    assert meta["sha256"] == hashlib.sha256(BODY).hexdigest() and meta["bytes"] == len(BODY)
    assert meta["url"].endswith("/file") and meta["last_modified"].startswith("Wed, 09 Dec 2026") and meta["retrieved_at"].endswith("Z")
    assert Srv.seen[0]["User-Agent"] == rd.UA  # User-Agent onesto, sempre
    assert Srv.seen[0]["Accept"] == "*/*"  # data.fcc.gov risponde 403 a chi non manda Accept
    assert rd.item_state(item(srv.server_port), tmp_path)["state"] == "present"


def test_download_resumes_from_the_part_file(srv, tmp_path):
    (tmp_path / "prova.csv.part").write_bytes(BODY[:4000])
    out = rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path, wait=True)
    assert out["phase"] == "done" and (tmp_path / "prova.csv").read_bytes() == BODY
    assert Srv.seen[0]["Range"] == "bytes=4000-"


def test_download_restarts_when_the_server_ignores_the_range(srv, tmp_path):
    Srv.mode = "ignore_range"
    (tmp_path / "prova.csv.part").write_bytes(b"x" * 3000)
    out = rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path, wait=True)
    assert out["phase"] == "done" and (tmp_path / "prova.csv").read_bytes() == BODY  # niente file con 3000 byte di troppo


def test_download_restarts_when_the_part_is_longer_than_the_file(srv, tmp_path):
    (tmp_path / "prova.csv.part").write_bytes(b"x" * (len(BODY) + 50))  # 416
    out = rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path, wait=True)
    assert out["phase"] == "done" and (tmp_path / "prova.csv").read_bytes() == BODY


def test_a_cut_download_is_an_error_not_a_file(srv, tmp_path):
    Srv.mode = "short"
    out = rd.start_download("prova", items=[item(srv.server_port, size_bytes=100)], folder=tmp_path, wait=True)
    assert out["phase"] == "error" and "incomplete" in out["error"] and "resume" in out["error"]
    assert not (tmp_path / "prova.csv").exists() and (tmp_path / "prova.csv.part").stat().st_size == 40  # la parte resta per riprendere
    assert not (tmp_path / "prova.csv.json").exists()


def test_a_redirect_to_a_host_the_registry_does_not_list_is_refused(srv, tmp_path):
    it = item(srv.server_port, download_url=f"http://127.0.0.1:{srv.server_port}/redirect")
    out = rd.start_download("prova", items=[it], folder=tmp_path, wait=True)
    assert out["phase"] == "error" and "refused" in out["error"] and not (tmp_path / "prova.csv").exists()


def test_refusals_are_clear_value_errors(srv, tmp_path, monkeypatch):
    items = [item(srv.server_port), item(srv.server_port, id="grosso", file="grosso.zip", needs_ok=True),
             item(srv.server_port, id="online_uno", via="online")]
    with pytest.raises(ValueError, match="only the files the Radio step lists"):
        rd.start_download("non_esiste", items=items, folder=tmp_path)
    with pytest.raises(ValueError, match="only the files the Radio step lists"):
        rd.start_download("online_uno", items=items, folder=tmp_path)  # un dato "online" non si scarica
    with pytest.raises(ValueError, match="only the files"):
        rd.start_download(["prova"], items=items, folder=tmp_path)
    with pytest.raises(ValueError, match="explicit yes"):
        rd.start_download("grosso", items=items, folder=tmp_path)
    with pytest.raises(ValueError, match="explicit yes"):
        rd.start_download("grosso", confirm="yes", items=items, folder=tmp_path)  # solo True vale come si'
    assert Srv.seen == []  # nessuna richiesta e' partita
    (tmp_path / "prova.csv").write_bytes(b"dati")
    with pytest.raises(ValueError, match="already in"):
        rd.start_download("prova", items=items, folder=tmp_path)
    (tmp_path / "prova.csv").unlink()
    monkeypatch.setattr(rd, "_free_bytes", lambda folder: 100)
    with pytest.raises(ValueError, match="not enough free space"):
        rd.start_download("prova", items=items, folder=tmp_path)
    assert Srv.seen == []


def test_free_space_needs_the_margin_over_the_size(srv, tmp_path, monkeypatch):
    items = [item(srv.server_port)]
    exact = int(len(BODY) * 1.05)  # il registro puo' crescere un po' tra il controllo e lo scarico: 5% di margine
    monkeypatch.setattr(rd, "_free_bytes", lambda folder: exact - 1)
    with pytest.raises(ValueError, match="not enough free space"):
        rd.start_download("prova", items=items, folder=tmp_path)
    monkeypatch.setattr(rd, "_free_bytes", lambda folder: exact)
    assert rd.start_download("prova", items=items, folder=tmp_path, wait=True)["phase"] == "done"


def test_start_returns_at_once_and_the_download_goes_on_in_the_background(srv, tmp_path):
    gate = threading.Event()
    real = rd._fetch

    def slow(*a, **k):
        gate.wait(5)
        return real(*a, **k)

    rd._fetch = slow
    try:
        out = rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path)  # wait=False
        assert out["phase"] == "downloading" and out["id"] == "prova" and not (tmp_path / "prova.csv").exists()
        gate.set()
        for _ in range(100):
            if rd.progress()["phase"] != "downloading":
                break
            time.sleep(0.05)
        assert rd.progress()["phase"] == "done" and (tmp_path / "prova.csv").read_bytes() == BODY
    finally:
        rd._fetch = real
        gate.set()


def test_confirmed_big_file_downloads(srv, tmp_path):
    out = rd.start_download("grosso", confirm=True, items=[item(srv.server_port, id="grosso", file="grosso.zip", needs_ok=True)], folder=tmp_path, wait=True)
    assert out["phase"] == "done" and (tmp_path / "grosso.zip").read_bytes() == BODY


def test_one_download_at_a_time(srv, tmp_path):
    rd._progress.update(id="altro", phase="downloading")
    with pytest.raises(RuntimeError, match="another download is running"):
        rd.start_download("prova", items=[item(srv.server_port)], folder=tmp_path)


def test_status_carries_dir_free_space_and_progress(tmp_path):
    st = rd.status([item(1)], tmp_path)
    assert st["dir"] == str(tmp_path) and st["free_bytes"] > 0 and st["download"]["phase"] == "idle"
    assert st["items"][0]["link"].endswith("/file") and st["items"][0]["size_bytes"] == len(BODY)

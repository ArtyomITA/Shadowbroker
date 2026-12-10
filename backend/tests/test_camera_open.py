"""D7a: open_camera (telecamera aperta nel cruscotto + immagine ferma al modello). Nessuna rete: tutto finto.

Cosa si prova: e' un comando di sola vista (nessun livello `full`); spinge UNA azione per il cruscotto; il modello
riceve l'immagine solo per le immagini ferme (byte veri, tetto, magic byte) e per clip/flussi/errori riceve
`image: null` con la nota "non vista"; id sbagliato = risposta, non azione; l'azione non e' riproposta a una
finestra nuova.
"""

import base64

import pytest
from fastapi import HTTPException

from services import camera_open as co

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 100
STILL = {"id": "cam-1", "name": "Via Roma\x00\n 1", "source": "Comune", "media_url": "https://cam.example.org/a.jpg",
         "media_type": "image", "snapshot": "image"}
CLIP = {"id": "cam-2", "name": "Tangenziale", "source": "ASPI", "media_url": "https://cam.example.org/b.mp4",
        "media_type": "video", "snapshot": "clip"}


@pytest.fixture
def telecamere(monkeypatch):
    from routers import cctv
    from services import cctv_pipeline

    tabella = {"cam-1": STILL, "cam-2": CLIP}
    monkeypatch.setattr(cctv_pipeline, "get_camera_media", lambda ident: tabella.get(ident))
    letti = []

    def finto(url, max_bytes=2 * 1024 * 1024):
        letti.append(url)
        return JPEG, "image/jpeg"

    monkeypatch.setattr(cctv, "fetch_still_bytes", finto)
    return tabella, letti


def test_a_still_comes_back_with_the_real_bytes_and_the_dashboard_action(telecamere):
    _, letti = telecamere
    out = co.open_camera("cam-1")
    data = out["data"]
    assert data["image"]["mime"] == "image/jpeg" and data["image"]["bytes"] == len(JPEG)
    assert base64.b64decode(data["image"]["base64"]) == JPEG
    assert data["camera"] == {"id": "cam-1", "name": "Via Roma 1", "source": "Comune", "media_type": "image", "snapshot": "image"}
    assert "not seen" not in data["image_note"] and letti == ["https://cam.example.org/a.jpg"]
    act = out["action"]
    assert act["action"] == "open_camera" and act["id"] == "cam-1" and act["media_url"] == STILL["media_url"]
    assert act["source_agency"] == "Comune" and act["media_type"] == "image"


def test_a_clip_opens_for_the_operator_but_the_model_is_told_it_saw_nothing(telecamere):
    _, letti = telecamere
    out = co.open_camera("cam-2")
    assert out["data"]["image"] is None and letti == []  # nemmeno la rete: non c'e' un fotogramma da leggere
    note = out["data"]["image_note"]
    assert "image not seen" in note and "do not describe" in note and "clip" in note
    assert out["action"]["action"] == "open_camera"


@pytest.mark.parametrize("errore", [HTTPException(status_code=415, detail="Upstream did not return a still picture"), RuntimeError("boom")])
def test_a_failed_read_still_opens_the_camera_and_says_not_seen(telecamere, monkeypatch, errore):
    from routers import cctv

    def rotto(*a, **k):
        raise errore

    monkeypatch.setattr(cctv, "fetch_still_bytes", rotto)
    out = co.open_camera("cam-1")
    assert out["data"]["image"] is None and "image not seen" in out["data"]["image_note"]
    assert out["action"]["id"] == "cam-1"


def test_missing_or_unknown_ids_are_errors(telecamere):
    with pytest.raises(ValueError):
        co.open_camera("")
    with pytest.raises(ValueError):
        co.open_camera(None)
    with pytest.raises(LookupError):
        co.open_camera("cam-che-non-esiste")


def test_the_camera_index_still_loading_is_a_runtime_error(monkeypatch):
    from services import cctv_pipeline

    def carica(_):
        raise RuntimeError("index loading")

    monkeypatch.setattr(cctv_pipeline, "get_camera_media", carica)
    with pytest.raises(RuntimeError):
        co.open_camera("cam-1")


# ---- la lettura vera dell'immagine (rete finta) --------------------------------------------------------------

class _Resp:
    def __init__(self, body, ctype="image/jpeg", declared=None):
        self.headers = {"Content-Type": ctype}
        if declared is not None:
            self.headers["Content-Length"] = str(declared)
        self._body, self.closed = body, False

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        self.closed = True


@pytest.fixture
def rete(monkeypatch):
    from routers import cctv

    monkeypatch.setattr(cctv, "_cctv_host_allowed", lambda host: host == "cam.example.org")
    risposta = {}
    monkeypatch.setattr(cctv, "_fetch_cctv_upstream_response", lambda req, url, profile: risposta["r"])
    return cctv, risposta


def test_fetch_still_bytes_reads_one_picture_and_trusts_the_bytes_not_the_header(rete):
    cctv, risposta = rete
    risposta["r"] = _Resp(JPEG, ctype="image/png")  # l'intestazione dice png, i byte dicono jpeg: vincono i byte
    assert cctv.fetch_still_bytes("https://cam.example.org/a.jpg") == (JPEG, "image/jpeg")
    assert risposta["r"].closed is True
    risposta["r"] = _Resp(b"RIFF\x00\x00\x00\x00WEBPVP8 ", ctype="image/webp")
    assert cctv.fetch_still_bytes("https://cam.example.org/a.webp")[1] == "image/webp"


@pytest.mark.parametrize("risp,codice", [
    (_Resp(b"<html>", ctype="text/html"), 415),
    (_Resp(b"<svg/>", ctype="image/svg+xml"), 415),
    (_Resp(b"not a picture at all", ctype="image/jpeg"), 415),
    (_Resp(JPEG, declared=3 * 1024 * 1024), 413),
    (_Resp(b"\xff\xd8\xff" + b"x" * (2 * 1024 * 1024 + 1)), 413),
])
def test_fetch_still_bytes_refuses_what_is_not_a_small_picture(rete, risp, codice):
    cctv, risposta = rete
    risposta["r"] = risp
    with pytest.raises(HTTPException) as exc:
        cctv.fetch_still_bytes("https://cam.example.org/a.jpg")
    assert exc.value.status_code == codice and risp.closed is True


def test_fetch_still_bytes_never_asks_a_host_outside_the_allow_list(rete):
    cctv, risposta = rete
    risposta["r"] = _Resp(JPEG)
    for url in ("https://evil.example.net/a.jpg", "file:///etc/passwd", "ftp://cam.example.org/a.jpg"):
        with pytest.raises(HTTPException) as exc:
            cctv.fetch_still_bytes(url)
        assert exc.value.status_code == 403


# ---- il canale ------------------------------------------------------------------------------------------------

@pytest.fixture
def canale(telecamere, monkeypatch):
    from routers import ai_intel
    from services import openclaw_channel as ch

    spinte = []
    monkeypatch.setattr(ai_intel, "push_agent_action", lambda a: spinte.append(a) or len(spinte))
    return ch, spinte


def test_open_camera_is_a_view_command_so_no_full_tier_is_needed(canale):
    ch, _ = canale
    assert "open_camera" in ch.VIEW_COMMANDS and "open_camera" not in ch.WRITE_COMMANDS
    assert "open_camera" in ch.allowed_commands("restricted") and "open_camera" in ch.allowed_commands("full")


def test_the_channel_pushes_one_action_and_the_model_gets_the_picture(canale):
    ch, spinte = canale
    res = ch._dispatch_command("open_camera", {"id": "cam-1"})
    assert res["ok"] is True and res["data"]["queued"] is True and res["data"]["displayed"] is False
    assert res["data"]["delivery"] == "best_effort_dashboard_poll" and res["data"]["image"]["mime"] == "image/jpeg"
    assert "action" not in res["data"]
    assert len(spinte) == 1 and spinte[0]["action"] == "open_camera" and spinte[0]["id"] == "cam-1"


def test_bad_arguments_and_unknown_cameras_are_answers_not_pushes(canale, monkeypatch):
    ch, spinte = canale
    assert ch._dispatch_command("open_camera", {})["ok"] is False
    unknown = ch._dispatch_command("open_camera", {"id": "nope"})
    assert unknown["ok"] is False and "find_cameras" in unknown["detail"]
    from services import cctv_pipeline

    def carica(_):
        raise RuntimeError("index loading")

    monkeypatch.setattr(cctv_pipeline, "get_camera_media", carica)
    assert "still loading" in ch._dispatch_command("open_camera", {"id": "cam-1"})["detail"]
    assert spinte == []


def test_the_new_action_is_not_replayed_to_a_new_window_and_has_a_latency_tier():
    from routers import ai_intel
    from services import openclaw_routing as rt

    assert "open_camera" not in ai_intel._REPLAY_VIEW_ACTIONS
    assert rt.LATENCY_TIER_MS["open_camera"] >= 15000  # una lettura di rete, non una risposta immediata


def test_the_manifest_text_is_honest_and_does_not_glue_sentences():
    """The model reads these texts: no picture, no description; two adjacent strings keep their space."""
    from pathlib import Path

    ai = (Path(__file__).resolve().parents[1] / "routers" / "ai_intel.py").read_text(encoding="utf-8")
    assert '"name": "open_camera"' in ai and "Never describe traffic or weather unless `image` is there" in ai
    assert "(`image`); a clip or a live stream opens for the operator but returns no picture \"" in ai

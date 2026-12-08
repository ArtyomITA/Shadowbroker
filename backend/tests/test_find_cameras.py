import sqlite3

import pytest

from services import cctv_pipeline


@pytest.fixture()
def cam_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cctv_pipeline, "DB_PATH", tmp_path / "cctv.db")
    cctv_pipeline.init_db()
    rows = [
        ("A-1", "Example DOT", 40.7580, -73.9855, "Broadway @ 45 St", "https://cams.example.org/a.jpg", "image"),
        ("A-2", "Example DOT", 40.7700, -73.9800, "Central Park South", "https://cams.example.org/b.jpg", "image"),
        ("A-3", "City TV", 40.7600, -73.9900, "Pier clip", "https://cams.example.org/c.mp4", "video"),
        ("ALPR-1", "OSM", 40.7581, -73.9856, "Plate reader", "", "none"),
        ("ALPR-2", "OSM", 40.7582, -73.9857, "Plate reader 2", "https://cams.example.org/alpr.jpg", "image"),
        ("B-1", "Far DOT", 51.5, -0.12, "London Bridge", "https://cams.example.org/l.jpg", "image"),
        ("E-1", "Embed", 40.7585, -73.9858, "Embedded page", "https://cams.example.org/e", "embed"),
        ("P-1", "Pacific", 0.0, 179.99, "East of line", "https://cams.example.org/p1.jpg", "image"),
        ("P-2", "Pacific", 0.0, -179.99, "West of line", "https://cams.example.org/p2.jpg", "image"),
    ]
    conn = sqlite3.connect(str(cctv_pipeline.DB_PATH))
    conn.executemany(
        "INSERT INTO cameras (id, source_agency, lat, lon, direction_facing, media_url, media_type) VALUES (?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()


def test_nearest_first_and_limit(cam_db):
    out = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=5, limit=2)
    assert [c["id"] for c in out["cameras"]] == ["A-1", "A-3"]
    assert out["count"] == 2 and out["matched"] == 3
    assert out["cameras"][0]["snapshot"] == "image" and out["cameras"][1]["snapshot"] == "clip"


def test_plate_readers_placeholders_and_embeds_stay_out_and_url_is_never_returned(cam_db):
    out = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=5, limit=20)
    ids = {c["id"] for c in out["cameras"]}
    assert ids == {"A-1", "A-2", "A-3"}
    assert all("media_url" not in c for c in out["cameras"])


def test_query_words_all_must_match_and_radius_is_exact(cam_db):
    assert [c["id"] for c in cctv_pipeline.find_cameras_near(40.758, -73.9855, 5, query="broadway")["cameras"]] == ["A-1"]
    assert cctv_pipeline.find_cameras_near(40.758, -73.9855, 5, query="broadway pier")["cameras"] == []
    assert [c["id"] for c in cctv_pipeline.find_cameras_near(40.758, -73.9855, 5, query="city tv")["cameras"]] == ["A-3"]
    # wildcard characters in the query are plain text
    assert cctv_pipeline.find_cameras_near(40.758, -73.9855, 5, query="%")["cameras"] == []
    near = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=0.2)
    assert [c["id"] for c in near["cameras"]] == ["A-1"]


def test_search_across_the_antimeridian(cam_db):
    out = cctv_pipeline.find_cameras_near(0.0, 179.995, radius_km=10)
    assert {c["id"] for c in out["cameras"]} == {"P-1", "P-2"}


def test_limits_are_clamped_and_bad_coordinates_refused(cam_db):
    assert cctv_pipeline.find_cameras_near(51.5, -0.12, radius_km=9999)["radius_km"] == 200.0
    with pytest.raises(ValueError):
        cctv_pipeline.find_cameras_near(95, 0)


def test_channel_command_is_a_read_command(cam_db):
    from services.openclaw_channel import READ_COMMANDS, _dispatch_command

    assert "find_cameras" in READ_COMMANDS
    ok = _dispatch_command("find_cameras", {"lat": 40.758, "lng": -73.9855, "radius_km": 2})
    assert ok["ok"] and ok["data"]["cameras"][0]["id"] == "A-1"
    assert _dispatch_command("find_cameras", {"lat": 40.7})["ok"] is False
    assert _dispatch_command("find_cameras", {"lat": "x", "lng": 1})["ok"] is False


def test_camera_db_uses_wal_so_readers_do_not_wait_for_ingest(cam_db):
    conn = sqlite3.connect(str(cctv_pipeline.DB_PATH))
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        conn.close()


def test_get_camera_media_hides_plate_readers_and_unknown_ids(cam_db):
    assert cctv_pipeline.get_camera_media("A-1")["media_url"] == "https://cams.example.org/a.jpg"
    assert cctv_pipeline.get_camera_media("A-3")["snapshot"] == "clip"
    assert cctv_pipeline.get_camera_media("ALPR-2") is None
    assert cctv_pipeline.get_camera_media("ALPR-1") is None
    assert cctv_pipeline.get_camera_media("NOPE") is None
    assert cctv_pipeline.get_camera_media("") is None


def test_snapshot_endpoint_by_id(cam_db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import Response
    from fastapi.testclient import TestClient
    from routers import cctv as cctv_router

    asked = []
    monkeypatch.setattr(cctv_router, "_cctv_host_allowed", lambda host: host == "cams.example.org")
    monkeypatch.setattr(
        cctv_router, "_proxy_cctv_media_response",
        lambda request, url: asked.append(url) or Response(content=b"JPEG", media_type="image/jpeg"),
    )
    app = FastAPI()
    app.state.limiter = cctv_router.limiter
    app.include_router(cctv_router.router)
    client = TestClient(app)
    ok = client.get("/api/cctv/snapshot", params={"id": "A-1"})
    assert ok.status_code == 200 and ok.content == b"JPEG" and asked == ["https://cams.example.org/a.jpg"]
    assert client.get("/api/cctv/snapshot", params={"id": "A-3"}).status_code == 415
    assert client.get("/api/cctv/snapshot", params={"id": "ALPR-2"}).status_code == 404
    assert client.get("/api/cctv/snapshot", params={"id": "NOPE"}).status_code == 404
    assert len(asked) == 1


def test_clip_endpoint_by_id(cam_db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import cctv as cctv_router

    class _Up:
        def __init__(self, body, ctype="video/mp4", length=None):
            self.body, self.closed = body, False
            self.headers = {"Content-Type": ctype}
            if length is not None:
                self.headers["Content-Length"] = str(length)

        def iter_content(self, chunk_size=65536):
            for i in range(0, len(self.body), chunk_size):
                yield self.body[i:i + chunk_size]

        def close(self):
            self.closed = True

    asked, up = [], {"r": _Up(b"MP4DATA")}
    monkeypatch.setattr(cctv_router, "_cctv_host_allowed", lambda host: host == "cams.example.org")
    monkeypatch.setattr(cctv_router, "_fetch_cctv_upstream_response",
                        lambda request, url, profile: asked.append(url) or up["r"])
    app = FastAPI()
    app.state.limiter = cctv_router.limiter
    app.include_router(cctv_router.router)
    client = TestClient(app)
    ok = client.get("/api/cctv/clip", params={"id": "A-3"})
    assert ok.status_code == 200 and ok.content == b"MP4DATA" and asked == ["https://cams.example.org/c.mp4"]
    assert up["r"].closed
    assert client.get("/api/cctv/clip", params={"id": "A-1"}).status_code == 415  # foto, non clip
    assert client.get("/api/cctv/clip", params={"id": "ALPR-2"}).status_code == 404
    assert client.get("/api/cctv/clip", params={"id": "NOPE"}).status_code == 404
    assert len(asked) == 1
    big = cctv_router._CLIP_MAX_BYTES + 1
    up["r"] = _Up(b"", length=big)  # dichiarata troppo grande
    assert client.get("/api/cctv/clip", params={"id": "A-3"}).status_code == 413
    up["r"] = _Up(b"x" * big)  # senza Content-Length ma troppo lunga
    assert client.get("/api/cctv/clip", params={"id": "A-3"}).status_code == 413 and up["r"].closed
    up["r"] = _Up(b"MP4", length="abc")  # Content-Length rotto: non e' un 500
    assert client.get("/api/cctv/clip", params={"id": "A-3"}).status_code == 200
    up["r"] = _Up(b"<html>", ctype="text/html")  # l'host risponde con una pagina
    assert client.get("/api/cctv/clip", params={"id": "A-3"}).status_code == 415


def test_camera_index_serves_from_memory_and_refreshes_in_the_background(cam_db, monkeypatch):
    """Vergilius: una SELECT sul DB in ingestione e' rimasta ferma 124 s; dopo il primo caricamento non si tocca piu'."""
    cctv_pipeline.reset_camera_index()
    first = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=5, limit=20)
    assert {c["id"] for c in first["cameras"]} == {"A-1", "A-2", "A-3"}

    def _boom(*a, **k):
        raise AssertionError("il DB non deve essere letto a ogni richiesta")

    with monkeypatch.context() as m:  # NON monkeypatch.undo(): toglierebbe anche DB_PATH e toccherebbe il DB vero
        m.setattr(cctv_pipeline.sqlite3, "connect", _boom)
        again = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=5, limit=20)
        assert again == first
        media = cctv_pipeline.get_camera_media("A-1")
        assert media["media_url"] == "https://cams.example.org/a.jpg" and media["snapshot"] == "image"
        assert cctv_pipeline.get_camera_media("ALPR-2") is None

    # indice scaduto: la risposta e' ancora quella vecchia, l'aggiornamento parte in un thread
    conn = sqlite3.connect(str(cctv_pipeline.DB_PATH))
    conn.execute(
        "INSERT INTO cameras (id, source_agency, lat, lon, direction_facing, media_url, media_type) VALUES (?,?,?,?,?,?,?)",
        ("A-9", "Example DOT", 40.7581, -73.9856, "New one", "https://cams.example.org/n.jpg", "image"),
    )
    conn.commit()
    conn.close()
    cctv_pipeline._CAMERA_INDEX["loaded_at"] -= cctv_pipeline._CAMERA_INDEX_MAX_AGE_S + 1
    stale = cctv_pipeline.find_cameras_near(40.758, -73.9855, radius_km=5, limit=20)
    assert "A-9" not in {c["id"] for c in stale["cameras"]}
    import time as _t
    for _ in range(50):
        if "A-9" in {c["id"] for c in cctv_pipeline.find_cameras_near(40.758, -73.9855, 5, limit=20)["cameras"]}:
            break
        _t.sleep(0.1)
    else:
        raise AssertionError("l'indice non si e' aggiornato")


def test_first_request_during_the_load_gets_a_clear_retry_message(cam_db, monkeypatch):
    from services.openclaw_channel import _dispatch_command

    cctv_pipeline.reset_camera_index()
    monkeypatch.setattr(cctv_pipeline, "_CAMERA_INDEX_WAIT_S", 0.05)
    assert cctv_pipeline._CAMERA_INDEX_LOAD_LOCK.acquire(timeout=1)  # un altro thread sta caricando
    try:
        out = _dispatch_command("find_cameras", {"lat": 40.758, "lng": -73.9855})
        assert out["ok"] is False and "still loading" in out["detail"]
        with pytest.raises(RuntimeError):
            cctv_pipeline.get_camera_media("A-1")
    finally:
        cctv_pipeline._CAMERA_INDEX_LOAD_LOCK.release()
    assert _dispatch_command("find_cameras", {"lat": 40.758, "lng": -73.9855})["ok"] is True

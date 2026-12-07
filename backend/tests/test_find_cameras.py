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

"""Vergilius: the route report only offers cameras the model may look at, and never shows their media address to it."""
import sqlite3

import pytest

from services import cctv_pipeline
from services import route_report as rr


@pytest.fixture()
def cam_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cctv_pipeline, "DB_PATH", tmp_path / "cctv.db")
    cctv_pipeline.reset_camera_index()
    cctv_pipeline.init_db()
    rows = [
        ("A-1", "Example DOT", 40.0, -100.0, "Mile 1", "https://cams.example.org/a.jpg", "image"),
        ("A-2", "City TV", 40.0, -99.9, "Mile 2 clip", "https://cams.example.org/b.mp4", "video"),
        ("ALPR-1", "OSM", 40.0, -99.8, "Plate reader", "https://cams.example.org/alpr.jpg", "image"),
        ("N-1", "OSM", 40.0, -99.7, "No picture", "", "none"),
        ("E-1", "Embed", 40.0, -99.6, "Embedded page", "https://cams.example.org/e", "embed"),
    ]
    conn = sqlite3.connect(str(cctv_pipeline.DB_PATH))
    conn.executemany(
        "INSERT INTO cameras (id, source_agency, lat, lon, direction_facing, media_url, media_type) VALUES (?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()
    yield
    cctv_pipeline.reset_camera_index()


def test_only_viewable_cameras_feed_the_report(cam_db):
    assert sorted(c["id"] for c in cctv_pipeline.viewable_cameras()) == ["A-1", "A-2"]
    cams, _incs, ready = rr._store_layers()
    assert ready is True and sorted(c["id"] for c in cams) == ["A-1", "A-2"]
    # the operator's own panel keeps the address
    assert all(c["media_url"] for c in cams)


def test_camera_view_says_whether_a_still_exists(cam_db):
    by_id = {c["id"]: rr._camera_view(c) for c in cctv_pipeline.viewable_cameras()}
    assert by_id["A-1"]["snapshot"] == "image" and by_id["A-2"]["snapshot"] == "clip"


def test_report_still_works_while_the_camera_index_loads(monkeypatch):
    def loading():
        raise RuntimeError("camera index is still loading, retry in a minute")

    monkeypatch.setattr(cctv_pipeline, "viewable_cameras", loading)
    cams, _incs, ready = rr._store_layers()
    assert cams == [] and ready is False


def test_agent_command_never_hands_out_the_media_address(monkeypatch):
    from services import openclaw_channel

    cached = {
        "from": {"name": "A"}, "to": {"name": "B"},
        "route": {"distance_km": 1.0, "geometry": [[0, 0], [1, 1]], "steps": []},
        "incidents": [],
        "cameras": {"near_route": 1, "picked": [
            {"id": "A-1", "name": "Mile 1", "media_url": "https://cams.example.org/a.jpg", "snapshot": "image"},
        ]},
        "traffic": {"available": False}, "summary": "s",
    }
    monkeypatch.setattr(rr, "report_from_store", lambda *_a: cached)
    for args in ({"from": "A", "to": "B"}, {"from": "A", "to": "B", "compact": True}):
        res = openclaw_channel._dispatch_command("route_report", args)
        picked = res["data"]["cameras"]["picked"]
        assert picked == [{"id": "A-1", "name": "Mile 1", "snapshot": "image"}]
        assert "cams.example.org" not in repr(res)
    # the cached report (the operator's panel reads the same cache) is untouched
    assert cached["cameras"]["picked"][0]["media_url"]

"""Vergilius: the agent's watches survive a backend restart (SQLite), without starting any inference."""
import pytest

from services import openclaw_watchdog as wd


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(wd, "_ensure_running", lambda: None)  # no watchdog thread in tests
    wd._watches.clear()
    yield tmp_path
    wd._watches.clear()


def _restart():
    wd._watches.clear()  # what a new process starts with
    wd.restore_watches()


def test_watches_come_back_after_a_restart(store):
    kw = wd.add_watch("keyword", {"keyword": "odessa port"})
    geo = wd.add_watch("geofence", {"lat": 46.48, "lng": 30.72, "radius_km": 50})
    _restart()
    assert {w["id"] for w in wd.list_watches()} == {kw["id"], geo["id"]}
    assert (store / "missions.sqlite3").exists()


def test_pause_removal_and_clear_persist(store):
    a = wd.add_watch("keyword", {"keyword": "a"})
    b = wd.add_watch("keyword", {"keyword": "b"})
    wd.update_watch(a["id"], paused=True)
    _restart()
    assert {w["id"]: w["paused"] for w in wd.list_watches()} == {a["id"]: True, b["id"]: False}
    wd.remove_watch(b["id"])
    _restart()
    assert [w["id"] for w in wd.list_watches()] == [a["id"]]
    wd.clear_watches()
    _restart()
    assert wd.list_watches() == []


def test_bad_watches_are_refused_before_they_are_saved(store):
    for kind, params in (("nonsense", {}), ("keyword", {"keyword": " "}), ("geofence", {"lat": 91, "lng": 0, "radius_km": 10}),
                         ("geofence", {"lat": 0, "lng": 0, "radius_km": 5000})):
        with pytest.raises(ValueError):
            wd.add_watch(kind, params)
    _restart()
    assert wd.list_watches() == []

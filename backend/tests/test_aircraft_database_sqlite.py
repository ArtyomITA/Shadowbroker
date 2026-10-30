"""aircraft_database keeps the OpenSky snapshot in sqlite, not in RAM."""

import services.fetchers.aircraft_database as adb

CSV = (
    b"'icao24','registration','manufacturerName','model','typecode','operator'\n"
    b"'4840d6','pH-bxa','Boeing','737-8K2','b738','KLM, Royal Dutch'\n"
    b"'abcdef','','','','',''\n"  # no type and no model: skipped
    b"'000000','x','x','x','X','x'\n"  # placeholder hex: skipped
    b"'ABC123','','','Gulfstream G450','',''\n"
    b"'4840d6','n1','Boeing','737-9','B739',''\n"  # duplicate: last row wins
)


class _Resp:
    def raise_for_status(self):
        pass

    def iter_lines(self, decode_unicode=False):
        return iter(CSV.splitlines())

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(adb, "_DB_PATH", tmp_path / "aircraft_db.sqlite")
    monkeypatch.setattr(adb, "_conn", None)
    monkeypatch.setattr(adb, "_count", 0)
    monkeypatch.setattr(adb, "_last_refresh", 0.0)
    monkeypatch.setattr(adb, "_latest_snapshot_key", lambda: "k.csv")
    monkeypatch.setattr(adb.requests, "get", lambda *a, **k: _Resp())


def test_refresh_then_lookup(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    assert adb.lookup_aircraft("4840d6") is None  # no snapshot yet
    assert adb.lookup_aircraft_type("4840d6") == ""
    assert adb.refresh_aircraft_database(force=True) is True
    assert adb.aircraft_database_status()["aircraft"] == 2
    assert adb.lookup_aircraft_type("4840D6") == "B739"
    assert adb.lookup_aircraft("4840d6") == {
        "typecode": "B739", "model": "737-9", "manufacturer": "Boeing", "registration": "N1",
    }
    assert adb.lookup_aircraft("abc123") == {"model": "Gulfstream G450"}
    assert adb.lookup_aircraft("abcdef") is None and adb.lookup_aircraft("000000") is None
    assert adb.lookup_aircraft("") is None


def test_fresh_snapshot_is_not_downloaded_again(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    adb.refresh_aircraft_database(force=True)
    monkeypatch.setattr(adb, "_conn", None)  # simulate a restart: only the file survives
    monkeypatch.setattr(adb, "_count", 0)
    monkeypatch.setattr(adb, "_last_refresh", 0.0)
    monkeypatch.setattr(adb.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("downloaded")))
    assert adb.refresh_aircraft_database() is False
    assert adb.lookup_aircraft_type("4840d6") == "B739"


def test_failed_refresh_keeps_old_snapshot(monkeypatch, tmp_path):
    _fresh(monkeypatch, tmp_path)
    adb.refresh_aircraft_database(force=True)

    def boom(*a, **k):
        raise adb.requests.ConnectionError("down")

    monkeypatch.setattr(adb.requests, "get", boom)
    assert adb.refresh_aircraft_database(force=True) is True
    assert adb.lookup_aircraft_type("4840d6") == "B739"
    assert not (tmp_path / "aircraft_db.sqlite.tmp").exists()

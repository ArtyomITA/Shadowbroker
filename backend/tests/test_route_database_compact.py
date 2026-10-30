import gzip

import pytest

from services.fetchers import route_database as rdb

AIRPORTS = (
    "ICAO,IATA,Name,CountryISO2,Latitude,Longitude\n"
    "LIRF,FCO,Fiumicino,IT,41.8,12.25\n"
    "EGLL,LHR,Heathrow,GB,51.47,-0.45\n"
    "KJFK,,John F Kennedy,US,40.64,-73.78\n"
    "XXXX,,Bad coords,ZZ,abc,def\n"
)
ROUTES = (
    "Callsign,AirlineCode,AirportCodes\n"
    "baw609,BAW,LIRF-EGLL\n"
    "AZA611,AZA,LIRF-EGLL-KJFK\n"
    "ONEAPT,XXX,LIRF\n"
    ",XXX,LIRF-EGLL\n"
    "NOCODES,XXX,\n"
)


class _Resp:
    def __init__(self, text):
        self.content = gzip.compress(("﻿" + text).encode("utf-8"))

    def raise_for_status(self):
        pass


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(rdb, "_routes_by_callsign", {})
    monkeypatch.setattr(rdb, "_airports_by_icao", {})
    monkeypatch.setattr(rdb, "_last_refresh", 0.0)
    monkeypatch.setattr(rdb, "_route_db_user_agent", lambda: "test")
    monkeypatch.setattr(
        rdb.requests, "get",
        lambda url, **kw: _Resp(AIRPORTS if "airports" in url else ROUTES),
    )


def test_fetch_is_lazy_stream(fresh):
    rows = rdb._fetch_csv_gz(rdb._ROUTES_URL)
    assert not isinstance(rows, list)
    assert next(rows)["Callsign"] == "baw609"


def test_refresh_and_lookup_same_shape(fresh):
    assert rdb.refresh_route_database(force=True) is True
    st = rdb.route_database_status()
    assert st["routes"] == 2 and st["airports"] == 3
    assert rdb.lookup_route(" baw609 ") == {
        "orig_name": "FCO: Fiumicino",
        "dest_name": "LHR: Heathrow",
        "orig_loc": [12.25, 41.8],
        "dest_loc": [-0.45, 51.47],
    }
    # multi-leg route: first and last airport, airport without IATA keeps the bare name
    r = rdb.lookup_route("AZA611")
    assert r["dest_name"] == "John F Kennedy" and r["dest_loc"] == [-73.78, 40.64]
    assert rdb.lookup_route("ONEAPT") is None
    assert rdb.lookup_route("nope") is None


def test_failed_refresh_keeps_old_index(fresh, monkeypatch):
    rdb.refresh_route_database(force=True)

    def boom(url, **kw):
        raise rdb.requests.ConnectionError("down")

    monkeypatch.setattr(rdb.requests, "get", boom)
    rdb.refresh_route_database(force=True)
    assert rdb.lookup_route("baw609") is not None

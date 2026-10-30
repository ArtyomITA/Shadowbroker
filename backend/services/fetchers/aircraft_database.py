"""OpenSky aircraft metadata: ICAO24 hex -> ICAO type code + friendly model.

OpenSky's /states/all does not include aircraft type, so OpenSky-sourced
flights arrive with ``t`` field empty. This module bulk-loads the public
OpenSky aircraft database (one snapshot CSV per month, ~108 MB uncompressed,
~600k aircraft) once every 5 days and exposes a fast in-memory hex lookup.

The data is also useful when adsb.lol's live API is degraded: even the
adsb.lol /v2 feed sometimes returns aircraft with empty ``t`` for newly seen
transponders, and the lookup gracefully fills those in too.
"""

from __future__ import annotations

import csv
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import defusedxml.ElementTree as ET
import requests



def _aircraft_db_user_agent() -> str:
    """Round 7a: lazy import so the per-install operator handle is included."""
    from services.network_utils import outbound_user_agent
    return outbound_user_agent("aircraft-database")

logger = logging.getLogger(__name__)

_BUCKET_LIST_URL = (
    "https://s3.opensky-network.org/data-samples?prefix=metadata/&list-type=2"
)
_BUCKET_BASE = "https://s3.opensky-network.org/data-samples/"
_S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
_REFRESH_INTERVAL_S = 5 * 24 * 3600
_LIST_TIMEOUT_S = 30
_DOWNLOAD_TIMEOUT_S = 600
_lock = threading.RLock()
# On disk, not in RAM: ~600k records as Python dicts cost ~300 MB of heap, a
# sqlite file costs a few MB of page cache. Same lookups, same answers.
_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "aircraft_db.sqlite"
_COLUMNS = ("typecode", "model", "manufacturer", "registration", "operator")
_conn: sqlite3.Connection | None = None
_count = 0
_last_refresh = 0.0
_in_progress = False


def _open_db() -> None:
    """Open the existing snapshot (call with _lock held). Its mtime is the refresh clock."""
    global _conn, _count, _last_refresh
    if _conn is not None or not _DB_PATH.exists():
        return
    try:
        # immutable=1: no per-query file locking (379 us -> 13 us per lookup on Windows). Safe
        # because the file is never written in place: refresh builds a .tmp and os.replace()s it
        # after this connection is closed.
        conn = sqlite3.connect(
            _DB_PATH.as_uri() + "?mode=ro&immutable=1", uri=True, check_same_thread=False
        )
        _count = conn.execute("SELECT COUNT(*) FROM aircraft").fetchone()[0]
        _last_refresh = _DB_PATH.stat().st_mtime
        _conn = conn
    except (sqlite3.Error, OSError):
        _conn = None


def _latest_snapshot_key() -> str:
    """Discover the most recent aircraft-database-complete snapshot key."""
    response = requests.get(
        _BUCKET_LIST_URL,
        timeout=_LIST_TIMEOUT_S,
        headers={"User-Agent": _aircraft_db_user_agent()},
    )
    response.raise_for_status()
    root = ET.fromstring(response.text)
    keys: list[str] = []
    for content in root.iter(f"{_S3_NS}Contents"):
        key_el = content.find(f"{_S3_NS}Key")
        if key_el is None or not key_el.text:
            continue
        if "aircraft-database-complete-" in key_el.text and key_el.text.endswith(".csv"):
            keys.append(key_el.text)
    if not keys:
        raise RuntimeError("no aircraft-database-complete snapshot found in bucket listing")
    return sorted(keys)[-1]


def _stream_csv_into(url: str, path: Path) -> int:
    """Stream-parse the OpenSky aircraft CSV into a fresh sqlite file at ``path``.

    The CSV uses single-quote quoting, so csv.DictReader is configured with
    ``quotechar="'"``. Rows go to disk in batches, so memory stays flat
    even though the file is ~108 MB.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        db.execute(
            "CREATE TABLE aircraft (hex TEXT PRIMARY KEY, typecode TEXT, model TEXT, "
            "manufacturer TEXT, registration TEXT, operator TEXT) WITHOUT ROWID"
        )
        batch: list[tuple[str, ...]] = []
        with requests.get(
            url,
            timeout=_DOWNLOAD_TIMEOUT_S,
            stream=True,
            headers={"User-Agent": _aircraft_db_user_agent()},
        ) as response:
            response.raise_for_status()
            line_iter = (
                line.decode("utf-8", errors="replace")
                for line in response.iter_lines(decode_unicode=False)
                if line
            )
            for row in csv.DictReader(line_iter, quotechar="'"):
                hex_code = (row.get("icao24") or "").strip().lower()
                if not hex_code or hex_code == "000000":
                    continue
                typecode = (row.get("typecode") or "").strip().upper()
                model = (row.get("model") or "").strip()
                if not (typecode or model):
                    continue
                batch.append((
                    hex_code,
                    typecode,
                    model,
                    (row.get("manufacturerName") or "").strip(),
                    (row.get("registration") or "").strip().upper(),
                    (row.get("operator") or "").strip(),
                ))
                if len(batch) >= 5000:
                    db.executemany("INSERT OR REPLACE INTO aircraft VALUES (?,?,?,?,?,?)", batch)
                    batch.clear()
        if batch:
            db.executemany("INSERT OR REPLACE INTO aircraft VALUES (?,?,?,?,?,?)", batch)
        db.commit()
        return db.execute("SELECT COUNT(*) FROM aircraft").fetchone()[0]
    finally:
        db.close()


def refresh_aircraft_database(force: bool = False) -> bool:
    """Download the latest OpenSky aircraft snapshot and rebuild the index.

    Returns True if a refresh was performed (success or attempted), False if
    skipped because the cache is still fresh or another refresh is in flight.
    """
    global _conn, _count, _last_refresh, _in_progress

    now = time.time()
    with _lock:
        if _in_progress:
            return False
        _open_db()
        if not force and (now - _last_refresh) < _REFRESH_INTERVAL_S and _count:
            return False
        _in_progress = True

    tmp = _DB_PATH.with_suffix(".sqlite.tmp")
    try:
        started = time.time()
        key = _latest_snapshot_key()
        count = _stream_csv_into(_BUCKET_BASE + key, tmp)
        with _lock:
            if _conn is not None:
                _conn.close()
                _conn = None
            os.replace(tmp, _DB_PATH)
            _open_db()
            _last_refresh = time.time()
        logger.info(
            "aircraft database refreshed in %.1fs from %s: %d aircraft",
            time.time() - started,
            key,
            count,
        )
        return True
    except (requests.RequestException, OSError, ValueError, ET.ParseError, sqlite3.Error) as exc:
        logger.warning("aircraft database refresh failed: %s", exc)
        tmp.unlink(missing_ok=True)
        return True
    finally:
        with _lock:
            _in_progress = False


def lookup_aircraft(icao24: str) -> dict[str, str] | None:
    """Return the metadata record for an ICAO24 hex code, or None."""
    key = (icao24 or "").strip().lower()
    if not key:
        return None
    with _lock:
        _open_db()
        if _conn is None:
            return None
        row = _conn.execute(
            "SELECT typecode, model, manufacturer, registration, operator FROM aircraft WHERE hex = ?",
            (key,),
        ).fetchone()
    if not row:
        return None
    return {col: val for col, val in zip(_COLUMNS, row) if val}


def lookup_aircraft_type(icao24: str) -> str:
    """Return the ICAO type code (e.g. 'B738', 'GLF4') or '' if unknown."""
    entry = lookup_aircraft(icao24)
    if not entry:
        return ""
    return entry.get("typecode", "")


def aircraft_database_status() -> dict[str, Any]:
    with _lock:
        return {
            "last_refresh": _last_refresh,
            "aircraft": _count,
            "in_progress": _in_progress,
        }

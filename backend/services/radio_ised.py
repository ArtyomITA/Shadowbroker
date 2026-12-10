"""Radio, T45: il registro ISED Canada (SMS, mobile terrestre) letto dal file su disco tramite un indice per zona.

Il file (zip con 312 MB di CSV senza intestazione) lo scarica l'utente dalla pagina di avvio. Rileggerlo tutto a ogni domanda
costa 40 s e il comando ne ha 8: la prima volta un thread in sottofondo ne ricava un indice SQLite nella stessa cartella
(unita' E:), poi ogni zona e' una lettura di millisecondi. Finche' l'indice non c'e' la zona NON e' coperta e lo si dice
(IndexNotReady), mai una zona vuota. Le licenze di persone fisiche entrano nell'indice senza nome: solo posizione e numero di
conto, per contarle. Stdlib."""

from __future__ import annotations

import csv
import io
import math
import os
import re
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

from services.radio_persons import PERSON_RULE, looks_like_person

MIN_COLUMNS = 56  # il file ha 61 colonne; le righe piu' corte di queste non hanno il nome del titolare
FUNC, MHZ, AD, BW, EMISSION, ERP, CALL, PROV, LAT, LNG, RADIUS, AUTH, SUB, STATUS, ACCOUNT, NAME = 0, 1, 9, 10, 11, 14, 33, 39, 40, 41, 45, 47, 49, 51, 53, 54
IN_FORCE = ("G", "11")  # Granted, Authorized: gli altri stati (annullata, modificata, non accordata, in istruttoria) non sono licenze in vigore
SUBSERVICES = {"300": "base-mobile", "301": "light-licensed mobile", "302": "mobile only", "304": "radiodetermination"}
RETRY_S = 300.0  # dopo un indice fallito non si riprova prima di cinque minuti
BATCH = 20000

SCHEMA = """
create table meta(k text primary key, v text) without rowid;
create table acct(id text primary key, name text not null) without rowid;
create table person(lat real, lng real, acct text, primary key(lat, lng, acct)) without rowid;
create table st(lat real, lng real, acct text, fn text, mhz real, bw real, em text, ad text, erp real, rad real, sub text, call text, prov text,
                primary key(lat, lng, acct, fn, mhz, bw, em, ad, erp, rad, sub, call, prov)) without rowid;
"""
# nessun NULL nelle chiavi: un NULL farebbe scartare la riga in silenzio da `insert or ignore`
NO_ERP, NO_RADIUS = -999.0, -1.0

_state: dict[str, dict[str, Any]] = {}
_state_lock = threading.Lock()


class ReadTooLong(RuntimeError):
    """La lettura della zona e' andata oltre il tempo concesso (zona densa, raggio largo, macchina sotto carico): mai un elenco tagliato,
    la fonte risulta non risposta e chi chiama lo dice."""


class IndexNotReady(RuntimeError):
    """L'indice della zona non c'e' ancora (si sta costruendo) o non si e' potuto costruire: `reason` e' building o build_failed."""

    def __init__(self, reason: str, note: str):
        super().__init__(note)
        self.reason = reason


def is_person(name: str) -> bool:
    """True se il nome del titolare ha la forma di quello di una persona (regola condivisa con Ofcom: `radio_persons.looks_like_person`).
    Qui e' l'unico segno: il registro ISED non ha cognome ne' titolo. Una ditta con un nome da persona e' nascosta anche lei; una persona scritta come ditta no."""
    return looks_like_person(name)


def _float(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _index_path(path: Path) -> Path:
    return path.with_name(path.name + ".index.sqlite")


def _signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


class _Csv:
    """Il CSV dentro lo zip, aperto in lettura; la prima riga deve essere una riga del registro ISED, altrimenti ValueError."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        try:
            self._zip = zipfile.ZipFile(self.path)
        except zipfile.BadZipFile:
            raise ValueError("the file is not the ISED land-mobile extract: it is not a zip file") from None
        self._raw = None
        try:
            member = next((i for i in self._zip.infolist() if i.filename.lower().endswith(".csv")), None)
            if member is None:
                raise ValueError("the file is not the ISED land-mobile extract: there is no .csv inside the zip")
            self._raw = self._zip.open(member)
            self.reader = csv.reader(io.TextIOWrapper(self._raw, encoding="utf-8-sig", errors="replace", newline=""))
            head = next(self.reader, None)
            if not head or len(head) < MIN_COLUMNS or head[FUNC] not in ("TX", "RX") or _float(head[MHZ]) is None:
                raise ValueError("the file is not the ISED land-mobile extract: the first row does not have the columns of the register")
            self.head = head
        except BaseException:
            if self._raw:
                self._raw.close()
            self._zip.close()
            raise
        return self

    def rows(self):
        yield self.head
        yield from self.reader

    def __exit__(self, *exc):
        self._raw.close()
        self._zip.close()


def _flush(con: sqlite3.Connection, st: list, persons: list, accts: list) -> None:
    con.executemany("insert or ignore into st values (?,?,?,?,?,?,?,?,?,?,?,?,?)", st)
    con.executemany("insert or ignore into person values (?,?,?)", persons)
    con.executemany("insert or ignore into acct values (?,?)", accts)
    st.clear(), persons.clear(), accts.clear()


def _build(path: Path, index: Path, signature: str) -> None:
    """Costruisce l'indice in un file .part e lo mette al suo posto solo a lavoro finito: un indice a meta' non esiste."""
    part = index.with_name(index.name + ".part")
    part.unlink(missing_ok=True)
    con = sqlite3.connect(part)
    try:
        con.executescript("pragma journal_mode=off; pragma synchronous=off; " + SCHEMA)  # un file .part che muore si butta: niente giornale, niente fsync
        count = dict(rows=0, short=0, not_in_force=0, without_coordinates=0, person_rows=0)
        is_person_by_name: dict[str, bool] = {}
        st: list = []
        persons: list = []
        accts: list = []
        with _Csv(path) as source:
            for row in source.rows():
                count["rows"] += 1
                account = (row[ACCOUNT].strip() or row[AUTH].strip()) if len(row) >= MIN_COLUMNS else ""
                if not account:
                    count["short"] += 1
                    continue
                if row[STATUS].strip() not in IN_FORCE:
                    count["not_in_force"] += 1
                    continue
                la, lo = _float(row[LAT]), _float(row[LNG])
                if la is None or lo is None or not (-90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
                    count["without_coordinates"] += 1
                    continue
                la, lo = round(la, 5), round(lo, 5)
                name = row[NAME].strip()
                person = is_person_by_name.get(name)
                if person is None:
                    person = is_person_by_name[name] = is_person(name)
                if person:
                    count["person_rows"] += 1
                    persons.append((la, lo, account))
                else:
                    mhz, bw, erp, rad = _float(row[MHZ]), _float(row[BW]), _float(row[ERP]), _float(row[RADIUS])
                    st.append((la, lo, account, row[FUNC].strip(), mhz if mhz and mhz > 0 else 0.0, bw if bw and bw > 0 else 0.0, row[EMISSION].strip().strip("-"),
                               row[AD].strip().strip("-"), erp if erp is not None else NO_ERP, rad if rad is not None and rad >= 0 else NO_RADIUS,
                               row[SUB].strip(), row[CALL].strip().strip("-"), row[PROV].strip()))
                    accts.append((account, name))
                if len(st) + len(persons) >= BATCH:
                    _flush(con, st, persons, accts)
        _flush(con, st, persons, accts)
        if count["rows"] == count["short"]:
            raise ValueError("the file is not the ISED land-mobile extract: no row has the columns of the register")
        con.executemany("insert into meta values (?,?)", [
            ("sig", signature), ("built_at", time.strftime("%Y-%m-%d", time.gmtime())), ("rows", str(count["rows"])),
            ("not_in_force", str(count["not_in_force"])), ("without_coordinates", str(count["without_coordinates"])),
            ("person_rows", str(count["person_rows"])), ("rule", PERSON_RULE), ("complete", "1")])
        con.commit()
    except BaseException:
        con.close()
        part.unlink(missing_ok=True)
        raise
    con.close()
    os.replace(part, index)


def _build_thread(key: str, path: Path, index: Path, signature: str) -> None:
    try:
        _build(path, index, signature)
    except Exception as exc:  # il thread non deve morire in silenzio: l'errore resta e la prossima domanda lo dice
        with _state_lock:
            _state[key] = {"phase": "failed", "at": time.monotonic(), "error": f"{type(exc).__name__}: {exc}"[:200]}
    else:
        with _state_lock:
            _state.pop(key, None)


def _open_ready(index: Path, signature: str) -> sqlite3.Connection | None:
    """L'indice aperto in sola lettura, se c'e', e' finito, e' quello di questo file ed e' stato fatto con la regola persone di adesso (i nomi di persona
    sono nascosti nell'indice, non alla lettura: una regola cambiata vuole un indice rifatto); altrimenti None."""
    if not index.is_file():
        return None
    con = sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        meta = dict(con.execute("select k, v from meta"))
    except sqlite3.Error:
        meta = {}
    if meta.get("sig") == signature and meta.get("rule") == PERSON_RULE and meta.get("complete") == "1":
        return con
    con.close()
    return None


def _ensure_build(path: Path, index: Path, signature: str) -> None:
    """Avvia la costruzione dell'indice se non c'e' gia' (una sola alla volta) e dice che la zona non e' ancora coperta."""
    key = str(path)
    with _state_lock:
        known = _state.get(key)
        if known and known["phase"] == "failed" and time.monotonic() - known["at"] < RETRY_S:
            raise IndexNotReady("build_failed", f"the index of the ISED register could not be built ({known['error']}): it is tried again in a few minutes")
        if not known or known["phase"] == "failed":
            _state[key] = {"phase": "building", "at": time.monotonic()}
            threading.Thread(target=_build_thread, args=(key, path, index, signature), daemon=True, name="ised-index").start()
    raise IndexNotReady("building", "the index of the ISED register is being built on this machine (once: from under a minute to a few minutes, longer when the machine is busy): this Canadian zone is missing until "
                                    "it is ready, ask again in a minute")


def _names(con: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out.update(con.execute(f"select id, name from acct where id in ({','.join('?' * len(part))})", part))
    return out


def read_zone(path: Path, lat: float, lng: float, radius_km: float, deadline: float | None = None) -> dict[str, Any]:
    """I titolari con almeno un sito nel raggio, senza le persone fisiche. Solleva IndexNotReady (indice in costruzione o fallito),
    ReadTooLong (oltre `deadline`, un time.monotonic(): mai un elenco a meta'), OSError (file) o ValueError (formato)."""
    from services.telemetry import _haversine_km

    signature = _signature(path)
    index = _index_path(path)
    con = _open_ready(index, signature)
    if con is None:
        with _Csv(path):  # un file che non e' il registro e' un errore subito, non dopo la costruzione
            pass
        _ensure_build(path, index, signature)
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.05))
    box = (lat - dlat, lat + dlat, lng - dlng, lng + dlng)
    recs: dict[str, dict[str, Any]] = {}
    with closing(con):
        if deadline is not None:
            if time.monotonic() > deadline:
                raise ReadTooLong()
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 50000)  # ferma anche la query dentro SQLite
        try:
            for n, (la, lo, acct, fn, mhz, bw, em, ad, erp, rad, sub, call, prov) in enumerate(con.execute(
                    "select lat, lng, acct, fn, mhz, bw, em, ad, erp, rad, sub, call, prov from st where lat between ? and ? and lng between ? and ?", box)):
                if deadline is not None and n % 4096 == 0 and time.monotonic() > deadline:
                    raise ReadTooLong()
                dist = _haversine_km(lat, lng, la, lo)
                if dist > radius_km:
                    continue
                rec = recs.get(acct)
                if rec is None:
                    rec = recs[acct] = {"account": acct, "sites": {}, "tx": set(), "rx": set(), "widths_khz": set(), "emissions": set(), "analog_digital": set(),
                                        "services": set(), "callsigns": set(), "provinces": set(), "erp_dbw": None, "radius_km": None}
                rec["sites"][(la, lo)] = round(dist, 1)
                if mhz:
                    rec["tx" if fn == "TX" else "rx"].add(mhz)
                if bw:
                    rec["widths_khz"].add(bw)
                for key, value in (("emissions", em), ("analog_digital", ad), ("callsigns", call), ("provinces", prov), ("services", SUBSERVICES.get(sub))):
                    if value:
                        rec[key].add(value)
                if erp != NO_ERP:
                    rec["erp_dbw"] = erp if rec["erp_dbw"] is None else max(rec["erp_dbw"], erp)
                if rad != NO_RADIUS:
                    rec["radius_km"] = rad if rec["radius_km"] is None else max(rec["radius_km"], rad)
            hidden = {acct for la, lo, acct in con.execute("select lat, lng, acct from person where lat between ? and ? and lng between ? and ?", box)
                      if _haversine_km(lat, lng, la, lo) <= radius_km}
            names = _names(con, list(recs))
            meta = dict(con.execute("select k, v from meta"))
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc):
                raise ReadTooLong() from None
            raise
    for acct, rec in recs.items():
        rec["operator"] = names.get(acct, "")
    return {"licensees": list(recs.values()), "private_hidden": len(hidden), "private_probable_hidden": len(hidden), "without_coordinates": int(meta["without_coordinates"]),
            "not_in_force": int(meta["not_in_force"]), "file_date": time.strftime("%Y-%m-%d", time.gmtime(path.stat().st_mtime)),
            "index_built": meta["built_at"]}

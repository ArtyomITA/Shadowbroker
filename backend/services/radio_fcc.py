"""Radio: il registro FCC ULS (Stati Uniti, mobile terrestre privato e commerciale) letto dai file su disco tramite un indice per zona.

I due zip (l_LMpriv 426 MB, l_LMcomm 82 MB) sono archivi di file .dat con colonne separate da "|" e senza intestazione: HD (la licenza: stato,
servizio radio), EN (il titolare), LO (i siti, in gradi-primi-secondi) e FR (le frequenze). Rileggerli a ogni domanda e' impossibile: la prima
volta un thread ne ricava un indice SQLite accanto al file (qualche minuto), poi ogni zona e' una lettura di millisecondi. Finche' l'indice
non c'e' la zona NON e' coperta e lo si dice (IndexNotReady), mai una zona vuota. Solo le licenze in vigore (stato A). Le persone fisiche
(tipo di richiedente I, o nome e cognome compilati nel registro) entrano nell'indice senza nome, solo posizione e numero, per contarle; un
titolare che sembra una persona dal solo nome e' nascosto e contato a parte (`private_probable_hidden`). Stdlib."""

from __future__ import annotations

import io
import math
import os
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

from services.radio_ised import IndexNotReady, ReadTooLong  # le stesse eccezioni del lettore ISED: chi chiama le gestisce una volta
from services.radio_persons import PERSON_RULE, looks_like_person

# colonne (da 0) dei .dat, controllate sui file veri il 10 dic 2026
HD_USI, HD_CALL, HD_STATUS, HD_SERVICE = 1, 4, 5, 6
EN_USI, EN_TYPE, EN_NAME, EN_FIRST, EN_LAST, EN_APPLICANT = 1, 5, 7, 8, 10, 23
LO_USI, LO_NUM, LO_STATE, LO_RADIUS, LO_LAT, LO_LNG = 1, 8, 14, 15, 19, 23
FR_USI, FR_LOC, FR_CLASS, FR_MHZ, FR_UPPER, FR_POWER, FR_ERP = 1, 6, 8, 10, 11, 15, 16
IN_FORCE = "A"  # HD: A attiva; C cancellata, E scaduta, T terminata non sono licenze in vigore
INDIVIDUAL = "I"  # EN: tipo di richiedente "Individual"
NO_RADIUS, NO_POWER = -1.0, -1.0  # nessun NULL nelle chiavi
RETRY_S = 300.0
BATCH = 50000
CACHE_KB = 200_000  # per ciascuno dei due file della costruzione (indice e lavoro): ~400 MB di memoria solo mentre si costruisce

SCHEMA = """
create table meta(k text primary key, v text) without rowid;
create table lic(usi integer primary key, call text not null, svc text not null, name text not null, hid integer not null);
create table person(lat real, lng real, usi integer, hid integer, primary key(lat, lng, usi)) without rowid;
create table st(lat real, lng real, usi integer, cls text, mhz real, upper real, pw real, erp real, rad real, ste text,
                primary key(lat, lng, usi, cls, mhz, upper)) without rowid;
"""
WORK = """
create table w.loc(usi integer, num integer, lat real, lng real, rad real, ste text, primary key(usi, num)) without rowid;
create table w.fr(usi integer, loc integer, cls text, mhz real, upper real, pw real, erp real);
"""

# Codice del servizio radio (HD) -> (descrizione, categoria). Le descrizioni sono quelle della tabella dei codici di servizio FCC come la riporta
# https://wiki.radioreference.com/index.php/FCC_Radio_Service_Codes (le pagine fcc.gov non sono leggibili da un lettore automatico). public_safety
# SOLO per i codici la cui descrizione dice Public Safety; companies per i servizi business, industriali, SMR, 220 MHz e paging; senza categoria
# (None) cio' che non e' ne' l'uno ne' l'altro o che la tabella non dice (RS, LN, QQ e ogni codice non qui: nessuna categoria inventata).
PUBLIC_SAFETY, COMPANIES = "public_safety", "companies"
SERVICES: dict[str, tuple[str, str | None]] = {
    "PW": ("Public Safety Pool, Conventional", PUBLIC_SAFETY), "YW": ("Public Safety Pool, Trunked", PUBLIC_SAFETY),
    "YE": ("Public Safety/Spec Emerg/PS Natl Plan, 806-817/851-862 MHz, Trunked", PUBLIC_SAFETY),
    "GE": ("Public Safety/Spec Emerg/PS Natl Plan, 806-817/851-862 MHz, Conventional", PUBLIC_SAFETY),
    "PA": ("Public Safety 4940-4990 MHz Band", PUBLIC_SAFETY), "SY": ("Public Safety 700 MHz Trunked", PUBLIC_SAFETY),
    "SG": ("Public Safety 700 MHz Conventional", PUBLIC_SAFETY), "SL": ("Public Safety 700 MHz State License", PUBLIC_SAFETY),
    "SP": ("Public Safety 700 MHz Broadband Nationwide License", PUBLIC_SAFETY), "IQ": ("Intelligent Transportation Service (Public Safety)", PUBLIC_SAFETY),
    "QM": ("220 MHz Non-Nationwide Public Safety/Mutual Aid", PUBLIC_SAFETY),
    "GF": ("Public Safety National Plan, 821-824/866-869 MHz, Conventional", PUBLIC_SAFETY),
    "YF": ("Public Safety National Plan, 821-824/866-869 MHz, Trunked", PUBLIC_SAFETY),
    "GP": ("Public Safety/Spec Emerg, 806-821/851-866 MHz, Conventional", PUBLIC_SAFETY),
    "YP": ("Public Safety/Spec Emerg, 806-821/851-866 MHz, Trunked", PUBLIC_SAFETY),
    "IG": ("Industrial/Business Pool, Conventional", COMPANIES), "YG": ("Industrial/Business Pool, Trunked", COMPANIES),
    "IK": ("Industrial/Business Pool - Commercial, Conventional", COMPANIES), "YK": ("Industrial/Business Pool - Commercial, Trunked", COMPANIES),
    "GB": ("Business, 806-821/851-866 MHz, Conventional", COMPANIES), "YB": ("Business, 806-821/851-866 MHz, Trunked", COMPANIES),
    "GU": ("Business, 896-901/935-940 MHz, Conventional", COMPANIES), "YU": ("Business, 896-901/935-940 MHz, Trunked", COMPANIES),
    "GO": ("Other Indust/Land Transp, 806-821/851-866 MHz, Conventional", COMPANIES), "YO": ("Other Indust/Land Transp, 806-821/851-866 MHz, Trunked", COMPANIES),
    "GI": ("Other Indust/Land Transp, 896-901/935-940 MHz, Conventional", COMPANIES), "YI": ("Other Indust/Land Transp, 896-901/935-940 MHz, Trunked", COMPANIES),
    "GJ": ("Business/Industrial/Land Trans, 809-824/854-869 MHz, Conventional", COMPANIES), "YJ": ("Business/Industrial/Land Trans, 809-824/854-869 MHz, Trunked", COMPANIES),
    "YM": ("SMR, 800 MHz, Trunked (site-specific)", COMPANIES), "GM": ("SMR, 800 MHz, Conventional (site-specific)", COMPANIES),
    "YX": ("SMR, 806-821/851-866 MHz, Trunked", COMPANIES), "GX": ("SMR, 806-821/851-866 MHz, Conventional", COMPANIES),
    "YS": ("SMR, 896-901/935-940 MHz, Trunked", COMPANIES), "GR": ("SMR, 896-901/935-940 MHz, Conventional", COMPANIES),
    "YL": ("SMR, 900 MHz, Trunked", COMPANIES), "GL": ("SMR, 900 MHz, Conventional", COMPANIES),
    "GS": ("Private Carrier Paging, 929-930 MHz", COMPANIES), "NC": ("220 MHz Nationwide Commercial 5 Channel", COMPANIES),
    "QT": ("220 MHz Non-Nationwide 5 Channel Trunked", COMPANIES), "QO": ("220 MHz Non-Nationwide Other", COMPANIES),
    "QD": ("220 MHz Non-Nationwide Data", COMPANIES),
    "RS": ("Land Mobile Radiolocation", None), "LN": ("902-928 MHz Location Narrowband (Non-multilateration)", None),
    "QQ": ("Intelligent Transportation Service (Non-Public Safety)", None),
}
SOURCE_URL = "https://www.fcc.gov/wireless/support/universal-licensing-system-uls"  # shortcut: l'indirizzo e' quello dello ULS, i singoli file hanno la loro pagina dati; la licenza d'uso non e' stata letta
_state: dict[str, dict[str, Any]] = {}
_state_lock = threading.Lock()


def _float(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _dms(parts: list[str]) -> float | None:
    """Gradi, primi, secondi e direzione (N S E W) come nelle colonne LO; None se manca il grado o la direzione."""
    degrees, direction = _float(parts[0]), parts[3].strip().upper()
    if degrees is None or direction not in ("N", "S", "E", "W"):
        return None
    value = degrees + (_float(parts[1]) or 0.0) / 60 + (_float(parts[2]) or 0.0) / 3600
    return -value if direction in ("S", "W") else value


def _index_path(path: Path) -> Path:
    return path.with_name(path.name + ".index.sqlite")


def _signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_size}:{stat.st_mtime_ns}"


def _rows(archive: zipfile.ZipFile, member: str):
    with archive.open(member) as raw:
        for line in io.TextIOWrapper(raw, encoding="latin-1", newline="\n"):  # solo \n: un \r dentro di un campo libero non spezza la riga
            yield line.rstrip("\r\n").split("|")


def _check(path: Path) -> zipfile.ZipFile:
    """Lo zip aperto, se e' un estratto ULS (ha HD, EN, LO e FR e la prima riga di HD e' una licenza), altrimenti ValueError."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ValueError("the file is not a FCC ULS land-mobile extract: it is not a zip file") from None
    try:
        names = set(archive.namelist())
        if not {"HD.dat", "EN.dat", "LO.dat", "FR.dat"} <= names:
            raise ValueError("the file is not a FCC ULS land-mobile extract: HD.dat, EN.dat, LO.dat or FR.dat is missing from the zip")
        head = next(_rows(archive, "HD.dat"), None)
        if not head or head[0] != "HD" or len(head) <= HD_SERVICE or _int(head[HD_USI]) is None:
            raise ValueError("the file is not a FCC ULS land-mobile extract: the first row of HD.dat is not a licence")
    except BaseException:
        archive.close()
        raise
    return archive


def _build(path: Path, index: Path, signature: str) -> None:
    """Costruisce l'indice in un file .part (con un file di lavoro accanto) e lo mette al suo posto solo a lavoro finito."""
    part, work = index.with_name(index.name + ".part"), index.with_name(index.name + ".work")
    for stale in (part, work):
        stale.unlink(missing_ok=True)
    con = sqlite3.connect(part)
    try:
        # cache grande: con i 2 MB di default gli inserimenti sparsi nelle tabelle da milioni di righe vanno su disco una pagina alla volta (misurato: ~1 MB/s, ore)
        con.executescript("pragma journal_mode=off; pragma synchronous=off; pragma cache_size=-%d; " % CACHE_KB + SCHEMA)
        con.execute("attach database ? as w", (str(work),))
        con.executescript("pragma w.journal_mode=off; pragma w.synchronous=off; pragma w.cache_size=-%d; " % CACHE_KB + WORK)
        count = dict(not_in_force=0, licences=0, hidden=0, probable=0, no_site=0)
        by_name: dict[str, bool] = {}
        with _check(path) as archive:
            service: dict[int, tuple[str, str]] = {}
            for r in _rows(archive, "HD.dat"):
                if len(r) <= HD_SERVICE:
                    continue
                if r[HD_STATUS] != IN_FORCE:
                    count["not_in_force"] += 1
                    continue
                usi = _int(r[HD_USI])
                if usi is not None:
                    service[usi] = (r[HD_CALL].strip(), r[HD_SERVICE].strip())
            hid: dict[int, int] = {}  # usi -> 0 mostrata, 1 persona (lo dice il registro), 2 persona probabile (lo dice la forma del nome)
            lic: list = []
            for r in _rows(archive, "EN.dat"):
                if len(r) <= EN_APPLICANT or r[EN_TYPE] != "L":
                    continue
                usi = _int(r[EN_USI])
                got = service.get(usi)
                if got is None or usi in hid:
                    continue
                name = r[EN_NAME].strip()
                if r[EN_APPLICANT] == INDIVIDUAL or r[EN_FIRST].strip() or r[EN_LAST].strip():
                    flag = 1
                else:
                    if name not in by_name:
                        by_name[name] = looks_like_person(name)
                    flag = 2 if by_name[name] else 0
                hid[usi] = flag
                lic.append((usi, got[0] if flag == 0 else "", got[1], name if flag == 0 else "", flag))  # di una persona resta solo il servizio: niente nome, niente nominativo
                if len(lic) >= BATCH:
                    con.executemany("insert or ignore into lic values (?,?,?,?,?)", lic)
                    lic.clear()
            con.executemany("insert or ignore into lic values (?,?,?,?,?)", lic)
            count["licences"] = len(hid)
            count["hidden"] = sum(1 for v in hid.values() if v)
            count["probable"] = sum(1 for v in hid.values() if v == 2)
            del service
            loc: list = []
            for r in _rows(archive, "LO.dat"):
                if len(r) <= LO_LNG + 3:
                    continue
                usi, num = _int(r[LO_USI]), _int(r[LO_NUM])
                if usi not in hid or num is None:
                    continue
                la, lo = _dms(r[LO_LAT:LO_LAT + 4]), _dms(r[LO_LNG:LO_LNG + 4])
                if la is None or lo is None or not (-90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
                    continue
                rad = _float(r[LO_RADIUS])
                loc.append((usi, num, round(la, 5), round(lo, 5), rad if rad is not None and rad >= 0 else NO_RADIUS, r[LO_STATE].strip()))
                if len(loc) >= BATCH:
                    con.executemany("insert or ignore into w.loc values (?,?,?,?,?,?)", loc)
                    loc.clear()
            con.executemany("insert or ignore into w.loc values (?,?,?,?,?,?)", loc)
            fr: list = []
            for r in _rows(archive, "FR.dat"):
                if len(r) <= FR_ERP:
                    continue
                usi, num, mhz = _int(r[FR_USI]), _int(r[FR_LOC]), _float(r[FR_MHZ])
                if usi not in hid or num is None or not mhz or mhz <= 0:
                    continue
                upper, pw, erp = _float(r[FR_UPPER]), _float(r[FR_POWER]), _float(r[FR_ERP])
                fr.append((usi, num, r[FR_CLASS].strip(), round(mhz, 6), round(upper, 6) if upper and upper > mhz else 0.0,
                           pw if pw is not None and pw >= 0 else NO_POWER, erp if erp is not None and erp >= 0 else NO_POWER))
                if len(fr) >= BATCH:
                    con.executemany("insert into w.fr values (?,?,?,?,?,?,?)", fr)
                    fr.clear()
            con.executemany("insert into w.fr values (?,?,?,?,?,?,?)", fr)
        if not count["licences"]:
            raise ValueError("the file is not a FCC ULS land-mobile extract: no licence in force with a holder")
        join = "from w.fr as fr join w.loc as loc on loc.usi = fr.usi and loc.num = fr.loc join lic on lic.usi = fr.usi"
        con.execute("insert into st(lat, lng, usi, cls, mhz, upper, pw, erp, rad, ste) "
                    "select loc.lat, loc.lng, fr.usi, fr.cls, fr.mhz, fr.upper, fr.pw, fr.erp, loc.rad, loc.ste " + join + " where lic.hid = 0 "
                    "order by loc.lat, loc.lng, fr.usi, fr.cls, fr.mhz, fr.upper "  # nell'ordine della chiave: inserimenti in fila, non sparsi
                    "on conflict(lat, lng, usi, cls, mhz, upper) do update set pw = max(pw, excluded.pw), erp = max(erp, excluded.erp)")
        con.execute("insert or ignore into person select distinct loc.lat, loc.lng, fr.usi, lic.hid " + join + " where lic.hid > 0 "
                    "order by loc.lat, loc.lng, fr.usi")
        no_site = con.execute("select count(*) from w.fr as fr where not exists (select 1 from w.loc as loc where loc.usi = fr.usi and loc.num = fr.loc)").fetchone()[0]
        con.executemany("insert into meta values (?,?)", [
            ("sig", signature), ("built_at", time.strftime("%Y-%m-%d", time.gmtime())), ("not_in_force", str(count["not_in_force"])),
            ("without_coordinates", str(no_site)), ("licences", str(count["licences"])), ("hidden_licences", str(count["hidden"])),
            ("rule", PERSON_RULE), ("complete", "1")])
        con.commit()
        con.execute("detach database w")
    except BaseException:
        con.close()
        part.unlink(missing_ok=True)
        work.unlink(missing_ok=True)
        raise
    con.close()
    work.unlink(missing_ok=True)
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
    """L'indice aperto in sola lettura, se c'e', e' finito, e' quello di questo file ed e' stato fatto con la regola persone di adesso; altrimenti None."""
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
    """Avvia la costruzione dell'indice se non c'e' gia' (una sola alla volta per file) e dice che la zona non e' ancora coperta."""
    key = str(path)
    with _state_lock:
        known = _state.get(key)
        if known and known["phase"] == "failed" and time.monotonic() - known["at"] < RETRY_S:
            raise IndexNotReady("build_failed", f"the index of the FCC register could not be built ({known['error']}): it is tried again in a few minutes")
        if not known or known["phase"] == "failed":
            _state[key] = {"phase": "building", "at": time.monotonic()}
            threading.Thread(target=_build_thread, args=(key, path, index, signature), daemon=True, name="fcc-index").start()
    raise IndexNotReady("building", "the index of the FCC register is being built on this machine (once per file: several minutes for the 426 MB private file, "
                                    "longer when the machine is busy): this US zone is missing until it is ready, ask again in a few minutes")


def read_zone(path: Path, lat: float, lng: float, radius_km: float, deadline: float | None = None) -> dict[str, Any]:
    """I titolari con almeno un sito nel raggio, senza le persone fisiche. Solleva IndexNotReady (indice in costruzione o fallito),
    ReadTooLong (oltre `deadline`, un time.monotonic(): mai un elenco a meta'), OSError (file) o ValueError (formato)."""
    from services.telemetry import _haversine_km

    signature = _signature(path)
    index = _index_path(path)
    con = _open_ready(index, signature)
    if con is None:
        with _check(path):  # un file che non e' il registro e' un errore subito, non dopo la costruzione
            pass
        _ensure_build(path, index, signature)
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.05))
    box = (lat - dlat, lat + dlat, lng - dlng, lng + dlng)
    recs: dict[int, dict[str, Any]] = {}
    with closing(con):
        if deadline is not None:
            if time.monotonic() > deadline:
                raise ReadTooLong()
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 50000)  # ferma anche la query dentro SQLite
        try:
            for n, (la, lo, usi, cls, mhz, upper, pw, erp, rad, ste) in enumerate(con.execute(
                    "select lat, lng, usi, cls, mhz, upper, pw, erp, rad, ste from st where lat between ? and ? and lng between ? and ?", box)):
                if deadline is not None and n % 4096 == 0 and time.monotonic() > deadline:
                    raise ReadTooLong()
                dist = _haversine_km(lat, lng, la, lo)
                if dist > radius_km:
                    continue
                rec = recs.get(usi)
                if rec is None:
                    rec = recs[usi] = {"usi": usi, "sites": {}, "tx": set(), "mobile": set(), "other": set(), "bands": set(), "classes": set(), "states": set(),
                                       "erp_w": None, "radius_km": None}
                rec["sites"][(la, lo)] = round(dist, 1)
                if upper:
                    rec["bands"].add((mhz, upper))
                else:  # F* base e fisse (trasmettono dal sito), M* unita' mobili (trasmettono verso il sito), il resto (LR...) non lo si assegna a nessuno dei due
                    rec["tx" if cls.startswith("F") else "mobile" if cls.startswith("M") else "other"].add(mhz)
                if cls:
                    rec["classes"].add(cls)
                if ste:
                    rec["states"].add(ste)
                if erp != NO_POWER:
                    rec["erp_w"] = erp if rec["erp_w"] is None else max(rec["erp_w"], erp)
                if rad != NO_RADIUS:
                    rec["radius_km"] = rad if rec["radius_km"] is None else max(rec["radius_km"], rad)
            hidden = {usi: flag for la, lo, usi, flag in con.execute("select lat, lng, usi, hid from person where lat between ? and ? and lng between ? and ?", box)
                      if _haversine_km(lat, lng, la, lo) <= radius_km}
            known: dict[int, tuple[str, str, str]] = {}
            ids = list(recs)
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                known.update((u, (c, s, n)) for u, c, s, n in con.execute(f"select usi, call, svc, name from lic where usi in ({','.join('?' * len(part))})", part))
            meta = dict(con.execute("select k, v from meta"))
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc):
                raise ReadTooLong() from None
            raise
    for usi, rec in recs.items():
        rec["call"], rec["service"], rec["operator"] = known.get(usi, ("", "", ""))
    return {"licensees": list(recs.values()), "private_hidden": len(hidden), "private_probable_hidden": sum(1 for f in hidden.values() if f == 2),
            "without_coordinates": int(meta["without_coordinates"]), "not_in_force": int(meta["not_in_force"]),
            "file_date": time.strftime("%Y-%m-%d", time.gmtime(path.stat().st_mtime)), "index_built": meta["built_at"]}

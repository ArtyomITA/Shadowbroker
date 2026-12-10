"""Radio, T45: il registro delle licenze Ofcom (Wireless Telegraphy Register, Regno Unito) letto dal file su disco.

Il file lo scarica l'utente dalla pagina di avvio (radio_dati, 53 MB, sull'unita' E:). Qui solo la lettura: una zona
(centro e raggio) diventa l'elenco delle licenze con siti e frequenze. Le licenze di persone fisiche (e le righe che il registro segna come non pubblicabili) NON escono: si
contano soltanto, perche' la Open Government Licence non copre i dati personali. Le persone sicure (cognome, titolo) e quelle PROBABILI
(il nome ha la forma di un nome di persona, regola di radio_persons) si contano a parte: tra le probabili puo' esserci un ente vero. Stdlib; un file che non e' quello
atteso e' un errore dichiarato, mai una zona vuota."""

from __future__ import annotations

import csv
import math
import re
import threading
import time
from pathlib import Path
from typing import Any

from services.radio_persons import looks_like_person
from services.radio_ised import ReadTooLong

NEED = ("Licence Number", "Frequency (Hz)", "Station Type", "Channel Width (Hz)", "Antenna ERP", "Antenna ERP Unit", "Antenna ERP Type",
        "Emission Code", "Licencee Surname", "Licencee Company", "Product Description", "Latitude(Deg)", "Longitude(Deg)", "Publishable")
CACHE_TTL_S, CACHE_MAX = 3600.0, 16
_PERSON_TITLE = re.compile(r"^(mr|mrs|ms|miss|mx|dr|prof|sir|lady|lord)\b\.?\s", re.I)
# un nome con titolo ("Sir Robert McAlpine Limited", "Lady Lumley's School") e' una ditta o un ente, non una persona
_ORG_WORD = re.compile(r"\b(ltd|limited|plc|llp|llc|inc|school|academy|college|trust|museum|council|church|laboratories|company|group|"
                       r"services|foundation|university|hospital|partnership|association|club|society|sons)\b", re.I)
_scan_lock = threading.Lock()  # una lettura alla volta: 1,6 s di CPU, non serve farne due insieme
_cache: dict[tuple, tuple[float, dict[str, Any]]] = {}


def _blank(value: str) -> bool:
    return value.strip() in ("", "-")


def person_kind(surname: str, company: str) -> str | None:
    """"sure" se la licenza e' di una persona fisica: ha un cognome, oppure un titolo (Mr, Dr...) davanti a un nome senza parole da ente.
    "probable" se il nome ha solo la forma di uno di persona (due-quattro parole di lettere, senza parole da ente): puo' essere un ente vero.
    None per il resto. Una persona scritta come ragione sociale con parole da ente (o con una sigla) resta elencata: il registro non lo dice."""
    if not _blank(surname):
        return "sure"
    if _PERSON_TITLE.match(company.strip()) and not _ORG_WORD.search(company):
        return "sure"
    return "probable" if looks_like_person(company) else None


def _float(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def read_zone(path: Path, lat: float, lng: float, radius_km: float, deadline: float | None = None) -> dict[str, Any]:
    """Le licenze con almeno un sito nel raggio, senza le persone fisiche. Solleva ReadTooLong (oltre `deadline`, un time.monotonic():
    mai un elenco a meta'), OSError (file) o ValueError (formato)."""
    from services.telemetry import _haversine_km

    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size, round(lat, 4), round(lng, 4), radius_km)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL_S:
        return hit[1]
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.05))
    licences: dict[str, dict[str, Any]] = {}
    private: dict[str, bool] = {}  # numero -> True se nascosta solo per la forma del nome (probabile), False se sicura
    without_coordinates = 0
    with _scan_lock, open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        head = next(reader, None) or []
        missing = [name for name in NEED if name not in head]
        if missing:
            raise ValueError(f"the file is not the Ofcom register: column {missing[0]!r} is missing")
        ix = {name: head.index(name) for name in NEED}
        last = max(ix.values())
        i_lat, i_lng = ix["Latitude(Deg)"], ix["Longitude(Deg)"]
        for n, row in enumerate(reader):
            if deadline is not None and n % 8192 == 0 and time.monotonic() > deadline:
                raise ReadTooLong()
            if len(row) <= last:
                continue
            la, lo = _float(row[i_lat]), _float(row[i_lng])
            if la is None or lo is None:
                without_coordinates += 1
                continue
            if abs(la - lat) > dlat or abs(lo - lng) > dlng:
                continue
            dist = _haversine_km(lat, lng, la, lo)
            if dist > radius_km:
                continue
            number = row[ix["Licence Number"]]
            if private.get(number) is False:
                continue
            # una persona fisica, o una riga che il registro stesso segna come non pubblicabile: contata, mai elencata
            kind = "sure" if row[ix["Publishable"]].strip().lower() == "no" else person_kind(row[ix["Licencee Surname"]], row[ix["Licencee Company"]])
            if kind:
                private[number] = private.get(number, True) and kind == "probable"  # una riga sicura la rende sicura, per qualunque ordine
                licences.pop(number, None)
                continue
            if number in private:  # nascosta da un'altra riga: le righe seguenti non la rimettono fuori
                continue
            rec = licences.get(number)
            if rec is None:
                rec = licences[number] = {"licence": number, "operator": row[ix["Licencee Company"]].strip(), "product": row[ix["Product Description"]].strip(),
                                          "sites": {}, "tx": set(), "rx": set(), "other": set(), "widths_hz": set(), "emissions": set(), "erp_w": None}
            site = (round(la, 5), round(lo, 5))
            rec["sites"][site] = round(dist, 1)
            hz = _float(row[ix["Frequency (Hz)"]])
            if hz is not None and hz > 0:
                rec[{"T": "tx", "R": "rx"}.get(row[ix["Station Type"]].strip(), "other")].add(int(hz))
            width = _float(row[ix["Channel Width (Hz)"]])
            if width:
                rec["widths_hz"].add(int(width))
            if not _blank(row[ix["Emission Code"]]):
                rec["emissions"].add(row[ix["Emission Code"]].strip())
            erp = _float(row[ix["Antenna ERP"]])
            if erp is not None and row[ix["Antenna ERP Unit"]].strip() == "W" and row[ix["Antenna ERP Type"]].strip() == "E":
                rec["erp_w"] = erp if rec["erp_w"] is None else max(rec["erp_w"], erp)
    out = {"licences": list(licences.values()), "private_hidden": len(private),
           "private_probable_hidden": sum(private.values()), "without_coordinates": without_coordinates,
           "file_date": time.strftime("%Y-%m-%d", time.gmtime(stat.st_mtime))}
    if len(_cache) >= CACHE_MAX:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now, out)
    return out

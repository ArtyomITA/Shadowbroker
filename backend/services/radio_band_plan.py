"""Radio, tappa 1: piano delle frequenze da ascoltare (solo ricezione).

Il piano e' un file di dati (data/radio_band_plan.json) con una fonte per voce: radiodiffusione (anche stazioni
estere rivolte all'Europa), CB 27 MHz, radioamatori e loro segmenti CW, radiofari, segnali orari, meteo aeronautico
(VOLMET) e marittimo (NAVTEX), stazioni di servizio (meteo fax, radio costiere, radio aeronautica), frequenze
internazionali di soccorso e di ricerca e salvataggio. Ogni voce dice se la rete e' pubblica o privata (campo `rete`). Nessuna categoria e'
rifiutata: ascoltare si puo', trasmettere mai (questo codice non sa trasmettere).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

PLAN_PATH = Path(__file__).resolve().parent.parent / "data" / "radio_band_plan.json"
CATEGORIES = (
    "broadcast", "amateur", "beacon", "time_signal", "aero_weather", "maritime_weather", "distress", "emergency_services",
    "cb", "utility",
)
DEFAULT_LIMIT = 30  # voci per risposta: il piano ne ha centinaia, il resto si chiede con `offset`
MAX_LIMIT = 100
FREQ_TOLERANCE_KHZ = 0.5  # una frequenza "coincide" con un canale della lista entro mezzo kHz
KIWISDR_MAX_KHZ = 30000.0  # un KiwiSDR riceve 0-30 MHz: sopra serve un ricevitore VHF/UHF
RECEIVER_NOTE = "not receivable by a KiwiSDR (0-30 MHz): a VHF/UHF receiver is needed"

# `rete`: pubblica (radiodiffusione e servizi aperti a chiunque) o privata (rete di servizio con utenti autorizzati:
# soccorso, emergenza, polizia, aziende...). Una voce senza `rete` valida e una frequenza fuori dal piano sono
# "non classificata": mai fatte passare per pubbliche senza dirlo.
RETE_PUBLIC, RETE_PRIVATE, RETE_UNKNOWN = "pubblica", "privata", "non classificata"
RETE_NOTES = {
    RETE_PRIVATE: "rete privata di servizio: l'ascolto e' a responsabilita' dell'utente",
    RETE_UNKNOWN: "rete non classificata: il piano non dice se e' pubblica o privata, l'ascolto e' a responsabilita' dell'utente",
}
_RETE_ORDER = (RETE_PUBLIC, RETE_UNKNOWN, RETE_PRIVATE)  # dal meno al piu' delicato: un insieme prende il piu' delicato

# Parole che la gente usa per le reti di servizio -> categorie del piano. Il secondo valore dice se e' una rete
# nazionale (polizia, pompieri, ambulanze): il piano non ne ha, solo le frequenze internazionali con fonte.
_ALIASES: dict[str, tuple[tuple[str, ...], bool]] = {
    **{k: (("emergency_services",), True) for k in (
        "police", "polizia", "carabinieri", "fire", "firefighters", "vigili", "vigili_del_fuoco", "ambulance",
        "ambulanza", "ems", "paramedics", "911", "112", "113", "115", "118", "pompieri", "vigili_urbani", "polizia_locale",
        "guardia_costiera", "coast_guard", "coastguard", "protezione_civile", "civil_protection", "guardia_di_finanza",
        "forze_dell_ordine", "sheriff")},
    **{k: (("distress", "emergency_services"), False) for k in (
        "emergency", "emergenza", "rescue", "soccorso", "sar", "search_and_rescue")},
    **{k: (("distress",), False) for k in ("mayday", "distress_frequency", "soccorso_in_mare")},
    **{k: (("cb",), False) for k in ("citizens_band", "citizen_band", "cb_radio", "27mhz", "camionisti", "truckers")},
    **{k: (("utility",), False) for k in ("utilities", "weather_fax", "coast_radio")},
}
NATIONAL_NOTE = (
    "police, fire and ambulance networks are national and licensed per area: this plan lists only the international "
    "distress and search-and-rescue frequencies that have a verified source; the networks known in a zone (BOS, GSM-R, "
    "emergency-service sites, amateur repeaters) are in radio_networks_near(lat, lng)"
)


def rete_fields(rete: str) -> dict[str, str]:
    """`rete` e, se la rete non e' pubblica, la nota che l'accompagna."""
    out = {"rete": rete}
    if rete in RETE_NOTES:
        out["rete_note"] = RETE_NOTES[rete]
    return out


def rete_of(entry: dict[str, Any]) -> str:
    value = entry.get("rete")
    return value if value in (RETE_PUBLIC, RETE_PRIVATE) else RETE_UNKNOWN


def combined_rete(entries: list[dict[str, Any]]) -> str:
    """La rete di una frequenza coperta da piu' voci: la piu' delicata; nessuna voce = non classificata."""
    if not entries:
        return RETE_UNKNOWN
    return max((rete_of(e) for e in entries), key=_RETE_ORDER.index)


def kiwisdr_receivable(entry: dict[str, Any]) -> bool:
    low_high = entry.get("range_khz")
    if isinstance(low_high, list) and len(low_high) == 2:
        top = low_high[1]
    else:
        top = max(entry.get("freqs_khz") or [0])
    return top <= KIWISDR_MAX_KHZ


def load_plan() -> list[dict[str, Any]]:
    """Le voci del piano, lette dal file; un file mancante o rotto e' un errore chiaro, non un elenco vuoto."""
    try:
        doc = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        entries = doc["entries"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"radio band plan unreadable: {exc.__class__.__name__}") from None
    if not isinstance(entries, list):
        raise RuntimeError("radio band plan unreadable: entries is not a list")
    return [e for e in entries if isinstance(e, dict)]


def covers(entry: dict[str, Any], khz: float) -> bool:
    low_high = entry.get("range_khz")
    if isinstance(low_high, list) and len(low_high) == 2:
        return low_high[0] <= khz <= low_high[1]
    return any(abs(khz - f) <= FREQ_TOLERANCE_KHZ for f in entry.get("freqs_khz") or [])


def _describe(entry: dict[str, Any]) -> dict[str, Any]:
    """La voce com'e' nel file, piu' `rete` (e la nota) e se un KiwiSDR la puo' ricevere."""
    out = dict(entry)
    out.update(rete_fields(rete_of(entry)))
    out["kiwisdr"] = kiwisdr_receivable(entry)
    if not out["kiwisdr"]:
        out["receiver_note"] = RECEIVER_NOTE
    return out


def _freq(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("freq_khz must be a number")
    try:
        khz = float(value)
    except (TypeError, ValueError):
        raise ValueError("freq_khz must be a number") from None
    if not math.isfinite(khz) or khz <= 0:
        raise ValueError("freq_khz must be a positive finite number")
    return khz


def _category(value: Any) -> tuple[tuple[str, ...] | None, bool]:
    """(categorie volute, e' una rete nazionale che il piano non ha); None = tutte."""
    if value is None or value == "":
        return None, False
    if not isinstance(value, str):
        raise ValueError("category must be text")
    key = re.sub(r"[\s-]+", "_", value.strip().lower())
    if key in CATEGORIES:
        return (key,), False
    if key in _ALIASES:
        return _ALIASES[key]
    raise ValueError(f"unknown category {value.strip()[:40]!r}; valid: {', '.join(CATEGORIES)}")


def _int(value: Any, name: str, default: int, low: int, high: int | None = None) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        number = int(value)
        if number != float(value):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer") from None
    if number < low or (high is not None and number > high):
        raise ValueError(f"{name} must be between {low} and {high}" if high is not None else f"{name} must be at least {low}")
    return number


def band_plan(category: Any = None, freq_khz: Any = None, limit: Any = None, offset: Any = None) -> dict[str, Any]:
    """Le frequenze del piano, per categoria e/o per frequenza (kHz); ogni voce dice se la rete e' pubblica o privata.

    Il piano ha centinaia di voci: una risposta ne porta `limit` (30) a partire da `offset`; `count` e' quante
    corrispondono, `omitted` quante restano fuori e `next_offset` da dove chiederle."""
    wanted, national = _category(category)
    khz = _freq(freq_khz)
    size = _int(limit, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    start = _int(offset, "offset", 0, 0)
    plan = load_plan()
    matched = [
        e
        for e in plan
        if (wanted is None or e.get("category") in wanted) and (khz is None or covers(e, khz))
    ]
    if national and khz is None:
        matched = []  # REVISORE #1114 N2: la voce di soccorso aeronautico non e' una rete di polizia: nessuna voce che lo sembri
    entries = [_describe(e) for e in matched[start:start + size]]
    omitted = max(0, len(matched) - start - len(entries))
    out: dict[str, Any] = {
        "entries": entries,
        "count": len(matched),
        "shown": len(entries),
        "omitted": omitted,
        "total": len(plan),
        "categories": list(CATEGORIES),
        "note": (
            "frequencies come from the cited public listings, stations change schedules; `rete` says whether the "
            "network is public or private; listening only, this tool never transmits"
        ),
    }
    if omitted:
        out["next_offset"] = start + len(entries)
        out["note"] += (
            f"; {omitted} more entries match and are not in this answer: ask again with offset={out['next_offset']} "
            "(limit up to 100), or narrow by category or freq_khz"
        )
    if matched and not entries:
        out["note"] += f"; offset {start} is past the last of the {len(matched)} matching entries: ask from offset=0"
    if national:
        out["national"] = True
        out["note"] += "; " + NATIONAL_NOTE
    if not matched and national and khz is None:
        out["not_in_plan"] = True
        counts = {c: sum(1 for e in plan if e.get("category") == c) for c in ("distress", "emergency_services")}
        out["note"] = (
            "this plan has no police, fire or ambulance network, so nothing is listed for that word; " + NATIONAL_NOTE
            + f"; the international rescue frequencies are category=distress ({counts['distress']} entries listed) "
            f"and category=emergency_services ({counts['emergency_services']} listed)"
        )
    elif not matched:
        out["not_in_plan"] = True
        out["note"] = (
            "no entry in the plan covers that: the plan lists known frequencies, it is not a limit "
            "(radio_smeter reads any frequency a receiver covers; off the plan its `rete` is 'non classificata'); "
            f"categories: {', '.join(CATEGORIES)}"
        ) + ("; " + NATIONAL_NOTE if national else "")
    return out

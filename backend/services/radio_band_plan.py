"""Radio, tappa 1: piano delle frequenze PUBBLICHE da ascoltare (solo ricezione).

Il piano e' un file di dati (data/radio_band_plan.json) con una fonte per voce: radiodiffusione, radioamatori,
radiofari, segnali orari, meteo aeronautico (VOLMET) e meteo marittimo (NAVTEX). Polizia, soccorsi ed emergenze
non ci sono e non si possono chiedere: il comando rifiuta quelle categorie e le frequenze di soccorso note.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

PLAN_PATH = Path(__file__).resolve().parent.parent / "data" / "radio_band_plan.json"
CATEGORIES = ("broadcast", "amateur", "beacon", "time_signal", "aero_weather", "maritime_weather")
FREQ_TOLERANCE_KHZ = 0.5  # una frequenza "coincide" con un canale della lista entro mezzo kHz

REFUSAL = (
    "police, fire, ambulance, rescue, distress and other emergency services are out of scope: "
    "this plan lists public bands only"
)
# Argomenti rifiutati (parole intere, minuscole); "sar" e "fire" non sono prefissi, per non prendere altro.
_REFUSED_TOPIC = re.compile(
    r"\b(?:police|polizia|carabinier\w*|emergenc\w*|emergenz\w*|rescue|soccors\w*|distress|mayday|sar|fire|"
    r"firefighter\w*|vigili|ambulan\w*|ems|paramedic\w*|911|112|113|115|118|scanner\w*|openmhz)\b"
)
# Frequenze di soccorso note (kHz, mezza larghezza): ITU RR App.15 e GMDSS. Si rifiutano anche se chieste da sole.
_DISTRESS_KHZ = (
    (500.0, 1.0), (2182.0, 1.0), (2187.5, 1.0), (3023.0, 1.0), (4125.0, 1.0), (4207.5, 1.0), (5680.0, 1.0),
    (6215.0, 1.0), (6312.0, 1.0), (8291.0, 1.0), (8414.5, 1.0), (12290.0, 1.0), (12577.0, 1.0), (16420.0, 1.0),
    (16804.5, 1.0), (121500.0, 25.0), (156525.0, 25.0), (156800.0, 25.0), (243000.0, 25.0), (406050.0, 50.0),
)


class Refused(ValueError):
    """Richiesta fuori perimetro: polizia, soccorsi, emergenza."""


def refused_topic(text: Any) -> bool:
    return isinstance(text, str) and bool(_REFUSED_TOPIC.search(text.lower()))


def refused_freq(khz: float) -> str | None:
    """Il motivo, se `khz` e' una frequenza di soccorso nota; altrimenti None."""
    for centre, half in _DISTRESS_KHZ:
        if abs(khz - centre) <= half:
            return f"{khz:g} kHz is a distress frequency: {REFUSAL}"
    return None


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


def _category(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("category must be text")
    if refused_topic(value):
        raise Refused(REFUSAL)
    key = re.sub(r"[\s-]+", "_", value.strip().lower())
    if key not in CATEGORIES:
        raise ValueError(f"unknown category {value.strip()[:40]!r}; valid: {', '.join(CATEGORIES)}")
    return key


def band_plan(category: Any = None, freq_khz: Any = None) -> dict[str, Any]:
    """Le frequenze pubbliche del piano, per categoria e/o per frequenza (kHz)."""
    wanted = _category(category)
    khz = _freq(freq_khz)
    if khz is not None:
        why = refused_freq(khz)
        if why:
            raise Refused(why)
    plan = load_plan()
    entries = [e for e in plan if (wanted is None or e.get("category") == wanted) and (khz is None or covers(e, khz))]
    out: dict[str, Any] = {
        "entries": entries,
        "count": len(entries),
        "total": len(plan),
        "categories": list(CATEGORIES),
        "note": "public bands only; frequencies come from the cited public listings, stations change schedules",
    }
    if not entries:
        out["note"] = (
            "no entry in the plan covers that: the plan lists public bands only, "
            f"categories: {', '.join(CATEGORIES)}"
        )
    return out

"""Radio D7a: sintonia richiesta (tune_sdr), solo ricezione.

Il modello chiede "sintonizza questo ricevitore su questa frequenza": il cruscotto seleziona il ricevitore
nel pannello SDR TRACKER e prepara l'indirizzo sintonizzato (?f=<kHz><modo>). NON si apre nessuna finestra e non
si ascolta nulla: l'ascolto comincia solo quando l'utente preme TUNE IN (e il consenso KiwiSDR resta quello di
sempre). L'esito e' quindi "sintonia richiesta", mai "stai ascoltando". Il ricevitore viene dall'elenco pubblico,
come per radio_smeter. Ogni frequenza fino a 30 MHz si sintonizza (polizia, soccorso, reti private comprese: la
risposta dice se la rete e' pubblica, privata o non classificata); sopra 30 MHz un KiwiSDR non riceve e non si
chiede niente. Non si trasmette mai.
"""

from __future__ import annotations

from typing import Any

from services import radio_smeter as sm
from services.radio_band_plan import KIWISDR_MAX_KHZ, RECEIVER_NOTE, covers, load_plan

NOT_IN_PLAN = "non e' nel piano"
LISTEN_NOTE = (
    "tuning requested, not listening: the dashboard selected the receiver and prepared the tuned address; "
    "listening starts only when the user presses TUNE IN there (the KiwiSDR consent stays as it is). "
    "Nothing is played, recorded or decoded by this request"
)


def kiwi_f(khz: float, mode: str) -> str:
    """Il valore del parametro ?f= di un KiwiSDR: <kHz><modo>, es. 7021.3cw.

    Fonte: openwebrx.js di jks-prv/KiwiSDR, parse_freq_pb_mode_zoom: "freq[pb][mode][zoom]", la frequenza e' in
    kHz (il suffisso k e' ignorato); i modi sono quelli di kiwi.modes_lc (am amn usb lsb cw cwn nbfm sam ...).
    """
    return f"{khz:.3f}".rstrip("0").rstrip(".") + mode


def tune(receiver: Any, freq_khz: Any, mode: Any = None) -> dict[str, Any]:
    """La sintonia richiesta: `action` per il cruscotto (solo se `requested`) e l'esito per il modello."""
    if not sm.enabled():  # lo stesso interruttore della lettura: la radio spenta e' spenta per tutto
        raise RuntimeError("tune_sdr is switched off (RADIO_SMETER_ENABLED=0)")
    khz = sm.parse_khz(freq_khz)
    entries = sorted((e for e in load_plan() if covers(e, khz)), key=sm._band_width)
    mode = sm._mode(mode, entries)
    context = sm._context(khz, mode, entries)
    if khz > KIWISDR_MAX_KHZ:  # nessun ricevitore da scegliere: non e' una sintonia che si possa chiedere
        return {
            "requested": False, "reason": "above_kiwisdr_range", "receiver": None, "url": None,
            "note": f"{khz:g} kHz: {RECEIVER_NOTE}; nothing was requested", **context,
        }
    node = sm.find_receiver(receiver)
    band = sm._band_khz(node)
    if band and not band[0] <= khz <= band[1]:
        raise ValueError(f"that receiver covers {band[0]:g}-{band[1]:g} kHz, not {khz:g}: pick another from radio_receivers_near")
    f = kiwi_f(khz, mode)
    out: dict[str, Any] = {
        "requested": True, "listening": False, "receiver": str(node.get("name") or "")[:60],
        "url": str(node.get("url") or "")[:120], "f": f, **context, "note": LISTEN_NOTE,
    }
    if not entries:
        out["plan_note"] = f"{khz:g} kHz {NOT_IN_PLAN}: the network is 'non classificata'"
    out["action"] = {
        "action": "tune_sdr", "source": "tune_sdr", "f": f, "freq_khz": khz, "mode": mode,
        "sdr": {k: node.get(k) for k in ("name", "url", "lat", "lon", "users", "users_max", "bands", "antenna", "location")
                if node.get(k) is not None},
    }
    return out

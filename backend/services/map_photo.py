"""D7a: map_photo, la foto della mappa come la vede l'operatore adesso, per il modello.

Il modello chiede la foto: il comando mette in coda un'azione per il cruscotto (con un numero di richiesta), il
cruscotto VISIBILE disegna un fotogramma della mappa, lo riduce (JPEG, lato massimo 1280 px) e lo rimanda a
`POST /api/ai/map-photo`; il comando aspetta fino a WAIT_S secondi e risponde con la foto. Tutto in RAM: niente
disco, niente rete verso l'esterno (la foto va solo dal cruscotto dell'operatore al modello che lui stesso usa).
Una richiesta si chiude una volta sola: la seconda finestra che risponde trova la richiesta gia' chiusa.
Nella foto c'e' solo la mappa (tegole e livelli disegnati sopra): pannelli, schede e marcatori HTML restano fuori.
"""

from __future__ import annotations

import base64
import binascii
import re
import secrets
import threading
import time
from typing import Any, Callable

WAIT_S = 12.0           # quanto aspetta il comando: dentro i 30 s del canale, con il giro di rete del cruscotto
MAX_BYTES = 2 * 1024 * 1024  # la foto che arriva al modello: lo stesso tetto delle immagini di open_camera
MAX_BODY_BYTES = 3 * 1024 * 1024  # il corpo JSON con la foto in base64 (2 MB diventano ~2,8 MB)
_MAX_PENDING = 3        # richieste aperte insieme: oltre, il comando dice di riprovare
_PENDING_TTL_S = 60.0
_MAX_EDGE = 8192        # sopra, la misura dichiarata dal cruscotto non e' credibile
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")

NOTE = (
    "this is the map as the operator sees it right now: tiles and the layers drawn on it, at most 1280 px on the long side. "
    "Panels, cards, popups and HTML markers are NOT in the picture; do not describe what is not on the map itself"
)

_lock = threading.Lock()
_pending: dict[str, dict[str, Any]] = {}


def _text(value: Any, limit: int) -> str:
    return " ".join(_CONTROL.sub(" ", str(value or "")).split())[:limit]


def _purge(now: float) -> None:
    for rid in [r for r, e in _pending.items() if now - e["ts"] > _PENDING_TTL_S]:
        _pending.pop(rid, None)


def begin() -> str:
    """Apre una richiesta e ne dice il numero. RuntimeError se ce ne sono gia' troppe."""
    now = time.time()
    with _lock:
        _purge(now)
        if len(_pending) >= _MAX_PENDING:
            raise RuntimeError("too many map photos requested at once, try again in a few seconds")
        rid = secrets.token_urlsafe(12)
        _pending[rid] = {"event": threading.Event(), "result": None, "ts": now}
    return rid


def forget(request_id: str) -> None:
    with _lock:
        _pending.pop(request_id, None)


def deliver(request_id: Any, *, image_base64: Any = None, width: Any = None, height: Any = None, error: Any = None) -> dict[str, Any]:
    """Il cruscotto consegna la foto (o dice perche' non c'e'). Alza ValueError su dati malformati,
    LookupError se la richiesta non esiste, e' scaduta o e' gia' chiusa."""
    rid = str(request_id or "")
    if not _ID_RE.match(rid):
        raise ValueError("request_id is not valid")
    if error not in (None, ""):
        result: dict[str, Any] = {"error": _text(error, 120) or "the dashboard could not draw the map"}
    else:
        if not isinstance(image_base64, str) or len(image_base64) > MAX_BODY_BYTES:
            raise ValueError("image_base64 missing or too large")
        try:
            raw = base64.b64decode(image_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("image_base64 is not valid base64") from None
        if len(raw) > MAX_BYTES:
            raise ValueError(f"picture over {MAX_BYTES // (1024 * 1024)} MB")
        if not raw.startswith(b"\xff\xd8\xff"):
            raise ValueError("the picture is not a JPEG")
        try:
            w, h = int(width), int(height)
        except (TypeError, ValueError):
            raise ValueError("width and height required") from None
        if not (1 <= w <= _MAX_EDGE and 1 <= h <= _MAX_EDGE):
            raise ValueError("width and height out of range")
        result = {"mime": "image/jpeg", "bytes": len(raw), "width": w, "height": h, "base64": base64.b64encode(raw).decode("ascii")}
    with _lock:
        _purge(time.time())
        entry = _pending.get(rid)
        if entry is None or entry["result"] is not None:
            raise LookupError("no such map photo request (already answered, expired or never made)")
        entry["result"] = result
        entry["event"].set()
    return {"ok": True}


def map_photo(push: Callable[[dict[str, Any]], Any], wait_s: float = WAIT_S) -> dict[str, Any]:
    """Il comando: foto della mappa del cruscotto aperto. `push` mette l'azione in coda per il cruscotto."""
    from services.view_state import read_snapshot

    snap = read_snapshot()
    if not snap.get("ok"):
        return {"ok": False, "detail": snap.get("detail") or "no dashboard open"}
    view = snap["data"]
    if view.get("stale"):
        return {"ok": False, "detail": "no dashboard open: the last sign of the map is over 2 minutes old (closed or hidden tab); ask the operator to open it"}
    try:
        rid = begin()
    except RuntimeError as exc:
        return {"ok": False, "detail": str(exc)}
    try:
        push({"action": "map_photo", "source": "map_photo", "request_id": rid})
        with _lock:
            event = _pending[rid]["event"]
        if not event.wait(wait_s):
            return {"ok": False, "detail": f"the dashboard did not send the picture within {int(wait_s)} s (tab hidden, busy or offline); try again or ask the operator to look at the map"}
        with _lock:
            result = _pending[rid]["result"]
    finally:
        forget(rid)
    if result.get("error"):
        return {"ok": False, "detail": f"the dashboard could not photograph the map: {result['error']}"}
    return {"ok": True, "data": {
        "image": result,
        "view": {k: view["view"].get(k) for k in ("bounds", "center", "zoom")},
        "view_age_s": view.get("age_s"),
        "image_note": NOTE,
        "delivery": "dashboard_roundtrip",
    }}


def _reset_for_tests() -> None:
    with _lock:
        _pending.clear()

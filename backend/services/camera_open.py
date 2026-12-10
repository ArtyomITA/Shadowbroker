"""D7a: open_camera, la telecamera pubblica aperta nel cruscotto E la sua immagine data al modello.

Il modello nomina una telecamera (id da find_cameras): il cruscotto apre la stessa finestra che si apre col clic sulla
mappa e il modello riceve l'immagine ferma, cosi' guarda davvero invece di dedurre. Solo immagini ferme: una clip o
un flusso si apre nel cruscotto ma non esce nessun fotogramma da qui (`image` e' null e la nota dice di non descrivere
cio' che non si e' visto). Nessuna scrittura, nessun invio: e' una vista, come `centra`. Mai ALPR (lettori di targhe):
`get_camera_media` li esclude.
"""

from __future__ import annotations

import base64
from typing import Any

NOT_SEEN_NOTE = (
    "image not seen: do not describe traffic, weather or anything on the picture, say you have not looked "
    "(the dashboard shows the camera to the operator)"
)
SEEN_NOTE = "the picture below is the one the camera sent a moment ago; the dashboard shows the same camera to the operator"


def _text(value: Any, limit: int) -> str:
    # Nomi scelti da estranei (enti, comuni): una riga, corti.
    import re

    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", str(value or "")).split())[:limit]


def open_camera(camera_id: Any) -> dict[str, Any]:
    """`action` per il cruscotto (sempre, se la telecamera esiste) e l'esito per il modello (`data`).

    Alza ValueError (id mancante), LookupError (id sconosciuto o non vedibile), RuntimeError (indice in caricamento).
    """
    ident = str(camera_id or "").strip()[:120]
    if not ident:
        raise ValueError("id required: the camera id from find_cameras")
    from services.cctv_pipeline import get_camera_media

    camera = get_camera_media(ident)  # RuntimeError se l'indice delle camere si sta ancora caricando
    if not camera:
        raise LookupError("no viewable camera with that id (take it from find_cameras)")
    media_type = str(camera.get("media_type") or "image").lower()
    info = {
        "id": str(camera["id"]),
        "name": _text(camera.get("name"), 80),
        "source": _text(camera.get("source"), 60),
        "media_type": media_type,
        "snapshot": str(camera.get("snapshot") or "none"),
    }
    media_url = str(camera.get("media_url") or "")
    action = {
        "action": "open_camera", "source": "open_camera", "id": info["id"], "name": info["name"],
        "source_agency": info["source"], "media_type": media_type, "media_url": media_url,
    }
    data: dict[str, Any] = {"camera": info, "image": None}
    if info["snapshot"] != "image":
        data["image_note"] = f"{NOT_SEEN_NOTE}; this camera is a {'clip' if info['snapshot'] == 'clip' else 'live stream'}, not a still picture"
        return {"action": action, "data": data}
    try:
        from fastapi import HTTPException

        from routers.cctv import fetch_still_bytes

        raw, mime = fetch_still_bytes(media_url)
    except HTTPException as exc:
        data["image_note"] = f"{NOT_SEEN_NOTE}; the camera did not give a picture ({exc.status_code}: {_text(exc.detail, 80)})"
    except Exception as exc:  # rete o libreria: il cruscotto la apre lo stesso, il modello sa di non aver visto
        data["image_note"] = f"{NOT_SEEN_NOTE}; the picture could not be read ({_text(type(exc).__name__, 40)})"
    else:
        data["image"] = {"mime": mime, "bytes": len(raw), "base64": base64.b64encode(raw).decode("ascii")}
        data["image_note"] = SEEN_NOTE
    return {"action": action, "data": data}

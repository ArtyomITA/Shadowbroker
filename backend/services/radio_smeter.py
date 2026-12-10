"""Radio, tappa 1: S-meter di un ricevitore KiwiSDR pubblico (solo ricezione).

Si collega a UN ricevitore preso dall'elenco pubblico, lo sintonizza su una frequenza e legge il livello (S-meter)
per un paio di secondi. Ogni frequenza si puo' leggere (polizia, soccorso, emergenza, reti private comprese): il
risultato dice se la rete e' pubblica, privata o non classificata (frequenza fuori dal piano). L'audio che il
ricevitore manda viene scartato subito: non si salva e non si decodifica (l'ascolto e il testo sono la tappa 2).
Non si trasmette mai.

Le macchine dei ricevitori sono di volontari: una lettura alla volta, con pause e un tetto all'ora, e un
interruttore (RADIO_SMETER_ENABLED=0) che spegne il comando. L'IP di chi legge e' visibile al volontario.
"""

from __future__ import annotations

import ipaddress
import math
import os
import socket
import threading
import time
from collections import deque
from typing import Any
from urllib.parse import urlsplit

from services.radio_band_plan import KIWISDR_MAX_KHZ, RECEIVER_NOTE, combined_rete, covers, load_plan, rete_fields
from services.radio_receive import _band_khz, _directory

# modo -> taglio basso/alto del filtro in Hz (le stesse impostazioni di default del client ufficiale KiwiSDR)
PASSBANDS = {
    "am": (-4900, 4900), "amn": (-2500, 2500), "sam": (-4900, 4900), "usb": (300, 2700),
    "lsb": (-2700, -300), "cw": (300, 700), "cwn": (470, 530), "nbfm": (-6000, 6000),
}
IDENT = "Vergilius-smeter"  # il volontario vede chi si e' collegato: nome chiaro, non nascosto
S9_DBM = -73.0  # 6 dB per punto S, S9 = -73 dBm (HF)
SETTLE_FRAMES = 12  # i primi pacchetti (circa mezzo secondo) si buttano: il controllo del guadagno si assesta
SAMPLE_FRAMES = 40  # poi si leggono questi (circa due secondi)
OPEN_TIMEOUT_S = 6.0  # connessione e handshake: al peggio 6 + 6 + DEADLINE_S sta sotto i 30 s di COMMAND_TIMEOUT del canale
DEADLINE_S = 10.0  # tetto di tempo per la lettura dopo il collegamento
MIN_GAP_S = 20.0  # tra la fine di una lettura e l'inizio della successiva (qualunque ricevitore)
PER_RECEIVER_GAP_S = 120.0  # stesso ricevitore: non prima
MAX_PER_HOUR = 20

_clock = time.monotonic
_run = threading.Lock()
_state: dict[str, Any] = {"last_end": None, "starts": deque(), "by_receiver": {}}


class RateLimited(RuntimeError):
    """Troppe letture troppo vicine: il messaggio dice fra quanti secondi riprovare."""


def enabled() -> bool:
    return os.environ.get("RADIO_SMETER_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def reset_limits() -> None:
    """Azzera pause e conteggi (per i test)."""
    _state.update(last_end=None, starts=deque(), by_receiver={})


# ---------------------------------------------------------------- lettura dei pacchetti


def s_reading(dbm: float) -> str:
    """Il livello in punti S (S9 = -73 dBm, 6 dB a punto); sopra S9 si dice di quanti dB."""
    if dbm > S9_DBM + 2:
        return f"S9+{round(dbm - S9_DBM)} dB"
    return f"S{max(0, min(9, round(9 + (dbm - S9_DBM) / 6)))}"


def parse_frame(data: Any) -> tuple[str, Any]:
    """Un pacchetto del ricevitore: ("snd", dBm), ("msg", {chiave: valore}) o ("other", None).

    SND = 'SND' + flag(1) + numero(4, LE) + s-meter(2, BE) + audio; dBm = 0,1 x s-meter - 127.
    MSG = 'MSG' + uno spazio + coppie chiave=valore separate da spazi.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) < 3:
        return "other", None
    tag = bytes(data[:3])
    if tag == b"SND":
        if len(data) < 10:
            return "other", None
        return "snd", 0.1 * int.from_bytes(data[8:10], "big") - 127.0
    if tag == b"MSG":
        pairs: dict[str, str] = {}
        for part in bytes(data[4:]).decode("utf-8", "replace").split(" "):
            if part:
                key, _, value = part.partition("=")
                pairs[key] = value
        return "msg", pairs
    return "other", None


def _failed(reason: str, note: str) -> dict[str, Any]:
    return {"measured": False, "reason": reason, "note": note}


def read_level(ws: Any, freq_khz: float, mode: str, clock: Any = None) -> dict[str, Any]:
    """Parla con il ricevitore sul websocket `ws` (send, recv) e torna il livello medio, o il motivo del fallimento."""
    clock = clock or _clock
    low, high = PASSBANDS[mode]
    started = clock()
    last_keepalive = started
    tuned = False
    frames = 0
    levels: list[float] = []
    ws.send("SET auth t=kiwi p=")
    ws.send(f"SET ident_user={IDENT}")
    while len(levels) < SAMPLE_FRAMES:
        left = DEADLINE_S - (clock() - started)
        if left <= 0:
            return _failed("timeout", f"no signal level arrived within {DEADLINE_S:g} s: the receiver is slow or busy")
        try:
            frame = ws.recv(timeout=min(2.0, left))
        except TimeoutError:
            continue
        except Exception as exc:  # il ricevitore ha chiuso: motivo chiaro, non un'eccezione
            return _failed("closed", f"the receiver closed the connection ({exc.__class__.__name__})")
        kind, value = parse_frame(frame)
        if kind == "msg":
            if "too_busy" in value:
                return _failed("too_busy", "all the receiver's slots are taken: try another receiver or retry later")
            if value.get("badp", "0") != "0":  # badp=0 e' il "password ok" del ricevitore aperto (prova dal vivo 9/12), 1 e oltre rifiuto
                return _failed("refused", "the receiver wants a password or refused this address")
            if "down" in value:
                return _failed("down", "the receiver reports it is down")
            if "redirect" in value:
                return _failed("redirect", "the receiver asks to go elsewhere: not followed (public directory only)")
            if "audio_rate" in value and value["audio_rate"].isdigit():
                ws.send(f"SET AR OK in={int(value['audio_rate'])} out=44100")
            if "sample_rate" in value and not tuned:
                tuned = True
                ws.send("SET squelch=0 max=0")
                ws.send(f"SET mod={mode} low_cut={low} high_cut={high} freq={freq_khz:.3f}")
                ws.send("SET agc=1 hang=0 thresh=-100 slope=6 decay=1000 manGain=50")
                ws.send("SET compression=0")
                ws.send("SET keepalive")
        elif kind == "snd" and tuned:
            frames += 1
            if frames > SETTLE_FRAMES:
                levels.append(value)
        if clock() - last_keepalive >= 1.0:  # il client ufficiale ne manda al piu' uno al secondo
            ws.send("SET keepalive")
            last_keepalive = clock()
    mean_dbm = 10.0 * math.log10(sum(10.0 ** (x / 10.0) for x in levels) / len(levels))  # media in potenza
    return {
        "measured": True,
        "dbm": round(mean_dbm, 1),
        "s": s_reading(mean_dbm),
        "dbm_peak": round(max(levels), 1),
        "dbm_floor": round(min(levels), 1),
        "frames": len(levels),
        "seconds": round(clock() - started, 1),
    }


# ---------------------------------------------------------------- ricevitore, rete, pause


def _key(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(str(url or "").strip())
        scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return (scheme, host, port) if scheme in ("http", "https") and host and 0 < port < 65536 and not parts.username else None


def find_receiver(receiver: Any) -> dict[str, Any]:
    """Il ricevitore dall'ELENCO pubblico (per url o per nome): un indirizzo qualunque non si accetta."""
    if not isinstance(receiver, str) or not receiver.strip():
        raise ValueError("receiver must be the url (or name) of a receiver listed by radio_receivers_near")
    text = receiver.strip()
    wanted = _key(text)
    for node in _directory():
        if not isinstance(node, dict):
            continue
        if (wanted is not None and _key(node.get("url")) == wanted) or (
            wanted is None and str(node.get("name") or "").strip().lower() == text.lower()
        ):
            if _key(node.get("url")) is None:
                raise ValueError("that receiver has no usable address in the directory")
            return node
    raise ValueError(
        "receiver not found in the public directory: call radio_receivers_near and pass the url of one of its receivers"
    )


def resolve_public(host: str, port: int) -> str:
    """L'indirizzo IP del ricevitore; se non e' un indirizzo pubblico (rete locale, loopback...) si rifiuta."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(str(i[4][0]).split("%", 1)[0]) for i in infos]
    except (OSError, ValueError):
        raise ValueError("the receiver's host does not resolve") from None
    if not addresses or not all(a.is_global for a in addresses):
        raise ValueError("the receiver's host is not a public address: refused")
    return str(addresses[0])


def _open_ws(host: str, port: int, secure: bool, ip: str) -> Any:
    """Websocket verso l'IP gia' controllato (niente seconda risoluzione del nome, niente proxy)."""
    from websockets.sync.client import connect

    try:
        from services.network_utils import outbound_user_agent

        agent = outbound_user_agent("radio-smeter")
    except Exception:
        agent = "radio-smeter"
    sock = socket.create_connection((ip, port), timeout=OPEN_TIMEOUT_S)
    try:
        netloc = f"[{host}]" if ":" in host else host
        uri = f"{'wss' if secure else 'ws'}://{netloc}:{port}/{int(time.time())}/SND"
        return connect(
            uri, sock=sock, proxy=None, compression=None, ping_interval=None, open_timeout=OPEN_TIMEOUT_S,
            max_size=2**20, user_agent_header=agent, legacy=True,  # websockets 17: senza "with", legacy=True evita l'avviso
        )
    except BaseException:
        sock.close()
        raise


def _http_status(exc: BaseException) -> int | None:
    """Il codice HTTP che il ricevitore ha risposto all'apertura (la libreria lo nasconde dietro altri errori)."""
    for err in (exc, exc.__context__, exc.__cause__):
        code = getattr(getattr(err, "response", None), "status_code", None)
        if isinstance(code, int):
            return code
    return None


def _wait_needed(key: Any, now: float) -> float:
    starts = _state["starts"]
    while starts and now - starts[0] >= 3600.0:
        starts.popleft()
    wait = 0.0
    if len(starts) >= MAX_PER_HOUR:
        wait = 3600.0 - (now - starts[0])
    if _state["last_end"] is not None:
        wait = max(wait, MIN_GAP_S - (now - _state["last_end"]))
    if key in _state["by_receiver"]:
        wait = max(wait, PER_RECEIVER_GAP_S - (now - _state["by_receiver"][key]))
    return wait


def _mode(value: Any, entries: list[dict[str, Any]]) -> str:
    if value is None or value == "":
        first = str((entries[0].get("mode") if entries else None) or "am").lower()
        return first if first in PASSBANDS else "am"
    mode = str(value).strip().lower()
    if mode not in PASSBANDS:
        raise ValueError(f"unknown mode {mode[:20]!r}; valid: {', '.join(PASSBANDS)}")
    return mode


def _band_width(entry: dict[str, Any]) -> float:
    """0 per un canale preciso, la larghezza per una banda (ordine: canali, poi bande dalla piu' stretta)."""
    span = entry.get("range_khz")
    return (span[1] - span[0] + 1) if isinstance(span, list) and len(span) == 2 else 0


def _context(khz: float, mode: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Cosa dice il piano di questa frequenza: le voci che la coprono e la `rete` (nota compresa)."""
    return {
        "freq_khz": khz,
        "mode": mode,
        "plan": [{"id": e.get("id"), "name": e.get("name"), "category": e.get("category")} for e in entries],
        "in_plan": bool(entries),
        **rete_fields(combined_rete(entries)),
    }


def parse_khz(freq_khz: Any) -> float:
    """La frequenza in kHz come numero finito e positivo, o ValueError (condiviso con radio_tune)."""
    if isinstance(freq_khz, bool) or freq_khz in (None, ""):
        raise ValueError("freq_khz is required (kHz)")
    try:
        khz = float(freq_khz)
    except (TypeError, ValueError):
        raise ValueError("freq_khz must be a number") from None
    if not math.isfinite(khz) or khz <= 0:
        raise ValueError("freq_khz must be a positive finite number")
    return khz


def smeter(receiver: Any, freq_khz: Any, mode: Any = None) -> dict[str, Any]:
    """Il livello (S-meter) di una frequenza vista da UN ricevitore dell'elenco; una lettura breve, solo ricezione."""
    if not enabled():
        raise RuntimeError("radio_smeter is switched off (RADIO_SMETER_ENABLED=0)")
    khz = parse_khz(freq_khz)
    entries = [e for e in load_plan() if covers(e, khz)]
    # un canale preciso (FT8, radiofaro) prima di una banda, la banda stretta (segmento CW) prima di quella larga
    entries.sort(key=_band_width)
    mode = _mode(mode, entries)
    if khz > KIWISDR_MAX_KHZ:  # nessun ricevitore e nessuna pausa consumata: non e' una lettura che si puo' fare
        out = _failed("above_kiwisdr_range", f"{khz:g} kHz: {RECEIVER_NOTE}; nothing was read")
        out.update(receiver=None, url=None, **_context(khz, mode, entries))
        return out
    node = find_receiver(receiver)
    band = _band_khz(node)
    if band and not band[0] <= khz <= band[1]:
        raise ValueError(f"that receiver covers {band[0]:g}-{band[1]:g} kHz, not {khz:g}: pick another from radio_receivers_near")
    scheme, host, port = _key(node.get("url"))  # type: ignore[misc]
    ip = resolve_public(host, port)

    if not _run.acquire(blocking=False):
        raise RateLimited("another radio_smeter read is running: wait for it, one at a time (volunteers' receivers)")
    try:
        now = _clock()
        wait = _wait_needed((scheme, host, port), now)
        if wait > 0:
            raise RateLimited(
                f"radio_smeter is paused to spare the volunteers' receivers: retry in {math.ceil(wait)} s "
                f"(gap {MIN_GAP_S:g} s between reads, {PER_RECEIVER_GAP_S:g} s on the same receiver, {MAX_PER_HOUR} per hour)"
            )
        _state["starts"].append(now)
        _state["by_receiver"][(scheme, host, port)] = now
        if len(_state["by_receiver"]) > 300:
            _state["by_receiver"] = {k: v for k, v in _state["by_receiver"].items() if now - v < PER_RECEIVER_GAP_S}
        try:
            try:
                ws = _open_ws(host, port, scheme == "https", ip)
            except (OSError, TimeoutError):
                out = _failed("unreachable", "the receiver did not answer: try another one from radio_receivers_near")
            except Exception as exc:
                code = _http_status(exc)
                if code is not None and 300 <= code < 400:  # i ricevitori dietro proxy.kiwisdr.com rimandano a un'altra porta
                    out = _failed("redirect", f"the receiver redirects (HTTP {code}) to another address: not followed (public directory only), try another from radio_receivers_near")
                else:
                    out = _failed("handshake_failed", f"the receiver did not accept the connection ({exc.__class__.__name__}{f', HTTP {code}' if code else ''})")
            else:
                try:
                    out = read_level(ws, khz, mode)
                except Exception as exc:  # una send su una connessione caduta: un motivo, non un'eccezione
                    out = _failed("closed", f"the connection broke while reading ({exc.__class__.__name__})")
                finally:
                    try:
                        ws.close()
                    except Exception:
                        pass
        finally:
            _state["last_end"] = _clock()
    finally:
        _run.release()

    out.update(receiver=str(node.get("name") or "")[:60], url=str(node.get("url") or "")[:120], **_context(khz, mode, entries))
    if out.get("measured"):
        out["note"] = (
            "one short read (about two seconds), not a long-term level: it depends on this receiver's antenna, the hour "
            "and the propagation; nothing is recorded, the audio is discarded; for another view call radio_receivers_near "
            "and read the next receiver (one at a time, with a pause)"
        )
    return out

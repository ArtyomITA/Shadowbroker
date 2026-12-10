"""Radio, tappa 1 (T42): le reti radio in una zona, da fonti aperte. Solo letture: niente trasmissione, nessun
collegamento a ricevitori.

Fonti senza chiave, una richiesta alla volta per fonte, con cache e un User-Agent onesto:
- OpenStreetMap via Overpass (ODbL): tralicci e antenne con i tag communication:* (BOS, GSM-R, emergenza, PMR,
  ponti radioamatoriali, aeronautica). Dice che li' c'e' una rete e chi la gestisce; la frequenza solo dove il tag
  o la tabella dei fatti con fonte la danno.
- RadioID (ponti DMR radioamatoriali), per citta' del punto: l'elenco non ha coordinate.
- Ofcom (Regno Unito, T45): il registro delle licenze letto dal file su disco (radio_dati), solo organizzazioni; le
  licenze di persone fisiche si contano e non si mostrano.
- ISED (Canada, T45): il registro SMS mobile terrestre dal file su disco, tramite un indice per zona (radio_ised) che
  si costruisce la prima volta; stesse regole sulle persone.
- FCC ULS (Stati Uniti): i due registri mobile terrestre (privato e commerciale) dai file su disco, tramite un indice per
  zona (radio_fcc); persone fisiche escluse e contate, public_safety solo dal codice del servizio radio.
Fuori da queste fonti: gli
scanner (OpenMHz, RadioReference: chiave o blocco). Un elenco vuoto qui NON dice che in zona non ci sia niente:
una fonte che non risponde e' scritta come errore, mai come zona vuota.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout, wait as futures_wait
from datetime import datetime, timezone
from typing import Any

import requests

from services.near_summary import _center, _clean
from services import radio_fcc, radio_ised, radio_ofcom
from services.radio_band_plan import RETE_PRIVATE, RETE_PUBLIC, RETE_UNKNOWN, rete_fields
from services.radio_receive import _number

USER_AGENT = "Vergilius-research/1.0 (read-only, low rate)"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
RADIOID_URL = "https://radioid.net/api/dmr/repeater/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
DEFAULT_RADIUS_KM, MAX_RADIUS_KM = 15.0, 50.0
DEFAULT_LIMIT, MAX_LIMIT = 20, 50
OSM_ELEMENT_CAP = 300  # il tetto della query: se arriva a tanto la risposta dice che e' tagliata
OVERPASS_SERVER_S, OVERPASS_CLIENT_S, RADIOID_CLIENT_S, NOMINATIM_CLIENT_S = 15, 20.0, 6.0, 6.0  # in parallelo: il caso peggiore sta sotto i 30 s del comando
REGISTER_READ_S = 14.0  # il tetto della lettura dei registri su disco (ISED, Ofcom): il comando e' di classe 15000 ms; oltre, la fonte e' dichiarata non risposta, mai una zona vuota
BG_READ_S = 120.0  # la lettura di un registro che non e' finita nel tetto del comando continua in sottofondo fino a qui, poi si ferma
COMMAND_BUDGET_S = 25.0  # tetto di TUTTO il comando (il canale taglia a 30 s): oltre, la fonte ancora in corso e' dichiarata non risposta e il resto si consegna INCOMPLETE
MAX_BYTES = 2_000_000  # un risultato piu' grosso e' un errore dichiarato, mai letto a meta'
CACHE_TTL_S = 3600.0
COOLDOWN_S = 60.0  # dopo un errore la fonte non si richiama per un minuto
MIN_GAP_S = {"osm": 5.0, "radioid": 3.0, "nominatim": 1.1}
SOURCES_ENV = "RADIO_NETWORKS_SOURCES"  # elenco separato da virgole; vuoto = spento
SOURCE_NAMES = ("osm", "radioid", "ofcom", "ised", "fcc")
FREQ_CAP = 30  # frequenze per elenco e per licenza (trasmette, riceve, altre); il resto e' contato in `frequencies_more`
OFCOM_BOX = (49.5, 61.5, -9.0, 2.5)  # lat min, lat max, lng min, lng max: fuori da qui il registro Ofcom non si legge
OFCOM_ID = "ofcom_wtr"
OFCOM_URL = "https://www.ofcom.org.uk/spectrum/information/data/wireless-telegraphy-licences-data"
OFCOM_LICENCE = ("Open Government Licence v3.0 (the data.gov.uk record that lists the Wireless Telegraphy Register under it, publisher Ofcom, is a 2017 snapshot; "
                 "Ofcom's own page was not readable by an automated reader). Contains public sector information licensed under the Open Government Licence v3.0. "
                 "The licence does not cover personal data: licences of private individuals are not shown")
# categoria e rete dal NOME del prodotto nel registro, non dal testo della licenza: nessun nome qui sotto vuol dire "non classificata, senza categoria"
OFCOM_PRODUCTS: dict[str, tuple[str | None, str]] = {
    "BR Tech Assigned": ("companies", RETE_PRIVATE), "BR Area Defined": ("companies", RETE_PRIVATE),
    "Fixed Links": (None, RETE_PRIVATE), "Self Co-Ord Links": (None, RETE_PRIVATE),
    **{name: ("ports", RETE_UNKNOWN) for name in ("AIS", "Maritime Navaids and Radar", "CSR Marina", "CSR UK", "CSR International",
                                                  "Coastal Station Radio (UK) Area Defined", "Coastal Station Radio (Int.) Area Defined", "Maritime Suppliers")},
}

CANADA_BOX = (41.6, 83.2, -141.1, -52.5)  # lat min, lat max, lng min, lng max: fuori da qui il registro ISED non si legge
ISED_ID = "ised_tafl"
ISED_URL = "https://open.canada.ca/data/en/dataset/508040d7-6fa9-46e4-afbc-aa61f3ca317e"
ISED_LICENCE = ("Open Government Licence - Canada (stated on the dataset page of open.canada.ca, publisher ISED). Contains information licensed under the "
                "Open Government Licence - Canada. The licence does not grant any right to use personal information: licences of private individuals are not shown")
US_BOXES = ((24.4, 49.5, -125.0, -66.9), (51.0, 72.0, -180.0, -129.0), (18.8, 22.3, -160.7, -154.7), (17.6, 18.6, -67.5, -64.5), (13.2, 13.7, 144.6, 145.0))
# lat min, lat max, lng min, lng max: Stati contigui, Alaska, Hawaii, Porto Rico e isole Vergini, Guam. I rettangoli prendono anche un po' di Canada, Messico e Caraibi:
# `_say_us_only` lo dice quando RadioID mette il punto in un altro paese. Fuori da qui il registro FCC non si legge.
FCC_PRIV_ID, FCC_COMM_ID = "fcc_uls_lmpriv", "fcc_uls_lmcomm"
FCC_URL = radio_fcc.SOURCE_URL
FCC_LICENCE = ("FCC Universal Licensing System public access data (data.fcc.gov). The FCC pages that would state the terms of use are not readable by an automated reader, "
               "so no licence text is quoted here. Licences of private individuals are not shown")
# il registro non ha il settore: public_safety viene dal NOME del titolare (e la riga lo dice), tutto il resto e' "companies" (radio privata con licenza)
_PUBLIC_SAFETY_NAME = re.compile(
    r"\b(police|rcmp|gendarmerie royale|firefighters?|incendie|pompiers?|ambulances?|paramedics?|search and rescue|sauvetage|"
    r"fire (?:department|dept|service|services|protection|rescue|district|brigade|authority)|(?:volunteer|rural|municipal) fire|"
    r"emergency (?:medical|management|measures|response)|urgences?)\b|s\S{1,2}ret\S{1,2} du qu", re.I)

CATEGORIES = ("public_safety", "railways", "airports", "companies", "amateur", "ports", "utilities", "transport", "security", "cb", "broadcast")
_ALIASES = {
    **{k: "public_safety" for k in ("police", "polizia", "carabinieri", "fire", "vigili", "pompieri", "vigili_del_fuoco", "health",
                                    "sanita", "ambulanza", "ambulance", "118", "112", "civil_protection", "protezione_civile",
                                    "emergency", "emergenza", "rescue", "soccorso", "bos")},
    **{k: "railways" for k in ("railway", "rail", "ferrovie", "ferrovia", "treni", "gsm_r")},
    **{k: "airports" for k in ("airport", "aviation", "aeroporti", "aeroporto", "aeronautical")},
    **{k: "companies" for k in ("company", "aziende", "business", "pmr")},
    **{k: "amateur" for k in ("ham", "radioamatori", "repeater", "ripetitori")},
    **{k: "ports" for k in ("port", "porti", "harbour", "harbor")},
    **{k: "utilities" for k in ("utility", "energia", "acqua")},
    **{k: "transport" for k in ("taxi", "trasporti", "autobus", "bus")},
    **{k: "security" for k in ("sicurezza", "vigilanza")},
}
NO_DATA_CATEGORIES = ("ports", "utilities", "transport", "security", "cb", "broadcast")
NOT_COVERED = (
    "not in these sources: national licence registers other than FCC ULS (private and commercial land mobile), Ofcom and ISED (big optional files, read only when loaded on this machine), the other FCC ULS licence files "
    "(amateur, maritime, aviation, broadcast, microwave), and scanner feeds "
    "(OpenMHz, RadioReference: key or block); a network missing here may still exist. Public frequencies (CB, broadcast, "
    "amateur bands) are in radio_band_plan"
)
ROWS_NOTE = (
    "each row groups the sites of one kind and one operator, so `count` is rows, not distinct networks: the same real network "
    "can span several rows (for example one railway network under three operator spellings)"
)
WORKS_NOW_NOTE = (
    "works_now is null for every network here: a live check exists only through radio_smeter on a KiwiSDR below 30 MHz, "
    "and these networks are VHF/UHF; listing_status is what the source says, not a measurement"
)

_WIKI_BOS = "https://de.wikipedia.org/wiki/Digitalfunk_der_Beh%C3%B6rden_und_Organisationen_mit_Sicherheitsaufgaben"
# Fatti per tipo di rete, ciascuno con la sua pagina: niente da memoria. Il tag OSM dice solo che li' c'e' un sito.
KINDS: dict[str, dict[str, Any]] = {
    "bos": {
        "tag": "communication:bos", "yes": ("yes", "tetra", "y"), "category": "public_safety", "rete": RETE_PRIVATE,
        "label": "BOS public-safety radio (police, fire, rescue, civil protection: the source does not split them)",
        "digital": True, "system": "TETRA", "band": "380-385 MHz uplink, 390-395 MHz downlink (Germany)",
        "encrypted": True, "facts_note": "the radio link is encrypted (air interface, plus end-to-end for all users); facts are for the German network",
        "facts_source": _WIKI_BOS,
    },
    "gsm_r": {
        "tag": "communication:gsm-r", "yes": ("yes",), "category": "railways", "rete": RETE_PRIVATE,
        "label": "GSM-R railway radio", "digital": True, "system": "GSM-R",
        "band": "876-880 MHz uplink, 921-925 MHz downlink (the standard band; some countries use other ranges)",
        "facts_source": "https://en.wikipedia.org/wiki/GSM-R",
    },
    "emergency": {
        "tag": "communication:emergency", "yes": ("yes",), "category": "public_safety", "rete": RETE_PRIVATE,
        "label": "emergency-service radio site (the tag does not say which service or system)",
    },
    "pmr": {
        "tag": "communication:pmr", "yes": ("yes",), "category": "companies", "rete": RETE_PRIVATE,
        "label": "private mobile radio site (business radio; the tag does not say which system)",
    },
    "aeronautical": {
        "tag": "communication:aeronautical", "yes": ("yes",), "category": "airports", "rete": RETE_PRIVATE,
        "label": "aeronautical ground radio site", "band": "108-137 MHz is the VHF airband (the tag does not say which channel)",
        "facts_source": "https://en.wikipedia.org/wiki/Airband",
    },
}
REPEATER_TAG = "communication:amateur_radio:repeater"

_cache: dict[tuple, tuple[float, Any]] = {}
_last_call: dict[str, float] = {}
_cooldown: dict[str, float] = {}
_busy = {"osm": threading.Lock(), "radioid": threading.Lock(), "nominatim": threading.Lock()}
_state_lock = threading.Lock()
_bg_lock = threading.Lock()
_bg: dict[tuple, Any] = {}  # le letture di registro in corso per (lettore, file, zona): la stessa domanda si unisce, non ne parte un'altra
_bg_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="radio-register")


class SourceDown(Exception):
    """Una fonte non ha risposto come serve: `reason` e' un dato, non un errore del comando."""

    def __init__(self, reason: str, note: str):
        super().__init__(note)
        self.reason, self.note = reason, note


def enabled_sources() -> list[str]:
    raw = os.environ.get(SOURCES_ENV)
    names = list(SOURCE_NAMES) if raw is None else [x.strip().lower() for x in raw.split(",") if x.strip()]
    return [n for n in names if n in SOURCE_NAMES]  # nominatim non e' una fonte di reti: serve solo a dare il nome della citta' a radioid


def _category(value: Any) -> str | None:
    if value in (None, ""):
        return None
    word = re.sub(r"[\s\-]+", "_", str(value).strip().lower())
    word = _ALIASES.get(word, word)
    if word not in CATEGORIES:
        raise ValueError(f"category must be one of {', '.join(CATEGORIES)} (or police, fire, health, civil_protection...)")
    return word


def _rete(value: Any) -> str | None:
    if value in (None, ""):
        return None
    word = str(value).strip().lower()
    word = {"public": RETE_PUBLIC, "private": RETE_PRIVATE, "unclassified": RETE_UNKNOWN}.get(word, word)
    if word not in (RETE_PUBLIC, RETE_PRIVATE, RETE_UNKNOWN):
        raise ValueError(f"rete must be {RETE_PUBLIC}, {RETE_PRIVATE} or {RETE_UNKNOWN}")
    return word


def _flag(name: str, value: Any, words: dict[str, bool] | None = None) -> bool | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    table = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False, **(words or {})}
    if word not in table:
        raise ValueError(f"{name} must be true or false")
    return table[word]


def _fetch_json(source: str, url: str, params: dict[str, Any], timeout: float) -> tuple[Any, float]:
    """GET con cache, una richiesta alla volta, pausa fra richieste e riposo dopo un errore. Ritorna (json, istante del dato)."""
    key = (source, url, tuple(sorted((k, str(v)) for k, v in params.items())))
    now = time.monotonic()
    with _state_lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        if _cooldown.get(source, 0.0) > now:
            raise SourceDown("cooling_down", f"{source} failed a moment ago: not asked again for {_cooldown[source] - now:.0f} s")
        wait = MIN_GAP_S[source] - (now - _last_call.get(source, -1e9))
    if wait > 0:
        time.sleep(wait)  # la pausa fra richieste alla stessa fonte e' al massimo di 5 s
    if not _busy[source].acquire(blocking=False):
        raise SourceDown("busy", f"another read of {source} is in progress")
    try:
        with _state_lock:
            _last_call[source] = time.monotonic()
        try:
            resp = requests.get(url, params=params, timeout=timeout, allow_redirects=False,
                                headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            body = resp.content or b""
        except requests.Timeout:
            raise SourceDown("timeout", f"{source} did not answer within {timeout:g} s") from None
        except requests.RequestException as exc:
            raise SourceDown("unreachable", f"{source} could not be reached ({type(exc).__name__})") from None
        if resp.status_code in (429, 502, 503, 504):
            raise SourceDown("busy", f"{source} is at capacity (HTTP {resp.status_code})")
        if resp.status_code != 200:
            raise SourceDown("refused", f"{source} answered HTTP {resp.status_code}")
        if len(body) > MAX_BYTES:
            raise SourceDown("too_big", f"{source} answer is over {MAX_BYTES} bytes: narrow the radius")
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            snippet = _clean(re.sub(r"<[^>]+>", " ", body[:600].decode("utf-8", "replace")), 100)
            raise SourceDown("bad_answer", f"{source} did not answer with data (a busy or check page: {snippet!r})") from None
        stamp = time.monotonic()
        with _state_lock:
            for stale in [k for k, v in _cache.items() if v[0] <= stamp]:  # le voci scadute non restano a crescere
                del _cache[stale]
            _cache[key] = (stamp + CACHE_TTL_S, (data, time.time()))
        return data, time.time()
    except SourceDown:
        with _state_lock:
            _cooldown[source] = time.monotonic() + COOLDOWN_S
        raise
    finally:
        _busy[source].release()


def _mhz(value: Any) -> float | None:
    """Frequenza dei tag OSM: "145.65 MHz", "145650000" (Hz), "145650" (kHz) o "145.65" (MHz), nel range 1,8-1300 MHz."""
    text = str(value or "").strip().lower().replace(",", ".")
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(mhz|khz|hz)?", text)
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2)
    if unit == "khz" or (unit is None and 1e3 <= number < 1e6):
        number /= 1e3
    elif unit == "hz" or (unit is None and number >= 1e6):
        number /= 1e6
    return round(number, 6) if 1.8 <= number <= 1300 else None


def _digital_from_designator(value: Any) -> bool | None:
    """Designatore di emissione ITU (es. 11K2F3E): il secondo carattere dopo il tipo dice se e' analogico (3, 8) o digitale (1, 2, 7)."""
    text = str(value or "").strip().upper()
    if text in ("FM", "AM"):
        return False
    m = re.fullmatch(r"[0-9]{1,3}[HKMG][0-9]{0,3}[A-Z]([0-9X])[A-Z]", text)
    if not m:
        return None
    return {"3": False, "8": False, "1": True, "2": True, "7": True}.get(m.group(1))


def _osm_query(lat: float, lng: float, radius_m: int) -> str:
    around = f"(around:{radius_m},{lat},{lng})"
    tags = [spec["tag"] for spec in KINDS.values()] + [REPEATER_TAG]
    clauses = "".join(f'nwr{around}["{tag}"];' for tag in tags)
    return f"[out:json][timeout:{OVERPASS_SERVER_S}];({clauses});out tags center {OSM_ELEMENT_CAP};"


def _point(el: dict[str, Any]) -> tuple[float | None, float | None]:
    center = el.get("center") or {}
    lat, lon = el.get("lat", center.get("lat")), el.get("lon", center.get("lon"))
    return (lat, lon) if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) else (None, None)


def _osm_networks(lat: float, lng: float, radius_km: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from services.telemetry import _haversine_km

    data, got_at = _fetch_json("osm", OVERPASS_URL, {"data": _osm_query(lat, lng, int(radius_km * 1000))}, OVERPASS_CLIENT_S)
    elements = [e for e in (data.get("elements") if isinstance(data, dict) else None) or [] if isinstance(e, dict)]
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for el in elements:
        tags = el.get("tags") or {}
        elat, elng = _point(el)
        dist = round(_haversine_km(lat, lng, elat, elng), 1) if elat is not None else None
        url = f"https://www.openstreetmap.org/{el.get('type')}/{el.get('id')}"
        operator = _clean(tags.get("operator") or tags.get("communication:operator"), 60)
        repeater = tags.get(REPEATER_TAG)
        if repeater not in (None, "", "no"):
            freq = _mhz(tags.get(f"{REPEATER_TAG}:frequency_out"))
            call = _clean(tags.get("communication:amateur_radio:callsign") or tags.get("name") or (repeater if repeater != "yes" else ""), 20)
            design = _clean(tags.get(f"{REPEATER_TAG}:modulation"), 20)
            out.append({
                "id": f"osm:{el.get('type')}/{el.get('id')}", "name": f"amateur repeater {call}".strip(), "kind": "amateur_repeater",
                "category": "amateur", **rete_fields(RETE_PUBLIC), "operator": operator or None, "frequency_mhz": freq,
                "shift": _clean(tags.get(f"{REPEATER_TAG}:shift"), 20) or None, "modulation": design or None,
                "ctcss": _clean(tags.get(f"{REPEATER_TAG}:ctcss"), 20) or None,
                "digital": _digital_from_designator(design), "encrypted": None, "sites": 1, "distance_km": dist,
                "lat": elat, "lng": elng, "source": "osm", "source_url": url, "works_now": None,
            })
            continue
        for name, spec in KINDS.items():
            if str(tags.get(spec["tag"], "")).lower() not in spec["yes"]:
                continue
            g = groups.get((name, operator))
            if g is None:
                g = groups[(name, operator)] = {
                    "id": f"osm:{name}:{operator or 'unspecified'}", "name": spec["label"], "kind": name, "category": spec["category"],
                    **rete_fields(spec["rete"]), "operator": operator or None, "system": spec.get("system"), "band": spec.get("band"),
                    "digital": spec.get("digital"), "encrypted": spec.get("encrypted"), "facts_note": spec.get("facts_note"),
                    "facts_source": spec.get("facts_source"), "sites": 0, "distance_km": None, "lat": None, "lng": None,
                    "source": "osm", "source_url": url, "works_now": None,
                }
                out.append(g)
            g["sites"] += 1
            if dist is not None and (g["distance_km"] is None or dist < g["distance_km"]):
                g.update(distance_km=dist, lat=elat, lng=elng, source_url=url)
    meta = {"name": "osm", "ok": True, "provider": "OpenStreetMap via Overpass", "licence": "ODbL 1.0 (c) OpenStreetMap contributors",
            "data_date": (data.get("osm3s") or {}).get("timestamp_osm_base") if isinstance(data, dict) else None,
            "retrieved_at": datetime.fromtimestamp(got_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "elements": len(elements), "cut": len(elements) >= OSM_ELEMENT_CAP}
    return out, meta


def _place(lat: float, lng: float) -> tuple[list[str], str] | None:
    """(nomi della citta' da chiedere a RadioID, paese in inglese) dal geocoder inverso di OpenStreetMap; None se non c'e' una citta'.
    L'elenco di RadioID usa i nomi locali (Roma, non Rome): si chiedono il nome locale e quello inglese."""
    params = {"lat": f"{lat:.4f}", "lon": f"{lng:.4f}", "format": "jsonv2", "zoom": 10, "addressdetails": 1, "namedetails": 1, "accept-language": "en"}
    data, _ = _fetch_json("nominatim", NOMINATIM_URL, params, NOMINATIM_CLIENT_S)
    if not isinstance(data, dict):
        return None
    addr = data.get("address") or {}
    english = _clean(addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality"), 60)
    local = _clean((data.get("namedetails") or {}).get("name"), 60)
    names = [n for n in dict.fromkeys([local, english]) if n]
    return (names, _clean(addr.get("country"), 60)) if names else None


def _radioid_networks(lat: float, lng: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        place = _place(lat, lng)
    except SourceDown as exc:
        raise SourceDown(exc.reason, f"the city name for the point could not be read: {exc.note}") from None
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if place is None:
        return [], {"name": "radioid", "ok": True, "skipped": "the point has no city name to ask the DMR repeater list with", "elements": 0, "retrieved_at": stamp}
    cities, country = place
    rows: dict[Any, dict[str, Any]] = {}
    got_at = time.time()
    for city in cities:
        params = {"city": city, **({"country": country} if country else {})}
        data, got_at = _fetch_json("radioid", RADIOID_URL, params, RADIOID_CLIENT_S)
        for r in (data.get("results") if isinstance(data, dict) else None) or []:
            if isinstance(r, dict):
                rows.setdefault((r.get("identity_id"), r.get("callsign"), r.get("frequency")), r)
    out = []
    for r in rows.values():
        out.append({
            "id": f"radioid:{r.get('identity_id') or r.get('callsign')}:{r.get('frequency')}", "name": f"DMR repeater {_clean(r.get('callsign'), 20)}",
            "kind": "dmr_repeater", "category": "amateur", **rete_fields(RETE_PUBLIC), "operator": None, "system": "DMR", "digital": True,
            "encrypted": None, "frequency_mhz": _mhz(r.get("frequency")), "offset_mhz": _clean(r.get("offset"), 12) or None,
            "color_code": r.get("color_code") if isinstance(r.get("color_code"), int) else None,
            "network": _clean(r.get("ipsc_network"), 30) or None, "listing_status": _clean(r.get("status"), 20) or None,
            "where": _clean(f"{r.get('city') or cities[0]}, {r.get('state') or ''}".strip(", "), 60), "sites": 1, "distance_km": None,
            "lat": None, "lng": None, "source": "radioid", "source_url": "https://radioid.net/", "works_now": None,
        })
    meta = {"name": "radioid", "ok": True, "provider": "RadioID.net DMR repeater list", "licence": "not stated: the terms page was behind a browser check and was not read",
            "data_date": None, "retrieved_at": datetime.fromtimestamp(got_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "queried_cities": cities, "country": country or None, "elements": len(out), "note": "listed by city name: a repeater in a nearby town is not here"}
    return out, meta


def _in_ofcom_box(lat: float, lng: float) -> bool:
    return OFCOM_BOX[0] <= lat <= OFCOM_BOX[1] and OFCOM_BOX[2] <= lng <= OFCOM_BOX[3]


def _in_canada_box(lat: float, lng: float) -> bool:
    return CANADA_BOX[0] <= lat <= CANADA_BOX[1] and CANADA_BOX[2] <= lng <= CANADA_BOX[3]


def _freq_fields(lists: dict[str, set[float]]) -> tuple[dict[str, list[float]], int]:
    """Per list (transmit_mhz...) the first FREQ_CAP frequencies in MHz, and how many more there are (`frequencies_more`)."""
    out, more = {}, 0
    for name, found in lists.items():
        mhz = sorted(found)
        if mhz:
            out[name] = mhz[:FREQ_CAP]
        more += max(0, len(mhz) - FREQ_CAP)
    return out, more


def _ofcom_row(rec: dict[str, Any]) -> dict[str, Any]:
    """One Ofcom licence (one operator, its sites inside the radius, its frequencies) as a network row."""
    product = rec["product"] or "unspecified"
    category, rete = OFCOM_PRODUCTS.get(product, (None, RETE_UNKNOWN))
    nearest_site, nearest_km = min(rec["sites"].items(), key=lambda kv: kv[1])
    lists, more = _freq_fields({name: {round(hz / 1e6, 6) for hz in rec[key]}
                                for key, name in (("tx", "transmit_mhz"), ("rx", "receive_mhz"), ("other", "other_mhz"))})
    codes = sorted(rec["emissions"])
    verdicts = {_digital_from_designator(code[:7]) for code in codes}
    digital = verdicts.pop() if len(verdicts) == 1 and None not in verdicts else None
    return {
        "id": f"ofcom:{rec['licence']}", "name": f"Ofcom licence {rec['licence']}: {product}", "kind": "ofcom_licence", "category": category,
        **rete_fields(rete), "operator": _clean(rec["operator"], 80) or None, "product": product, "digital": digital, "encrypted": None,
        "sites": len(rec["sites"]), "distance_km": nearest_km, "lat": nearest_site[0], "lng": nearest_site[1], **lists,
        "frequencies_more": more or None, "channel_khz": sorted({round(w / 1000, 4) for w in rec["widths_hz"]})[:5] or None,
        "emission": codes[:5] or None, "erp_w_max": rec["erp_w"], "source": "ofcom", "source_url": OFCOM_URL, "works_now": None,
    }


def _register_file(item_id: str, label: str, where: str):
    """The file of a national register when it is complete on disk. No file: the source is down, said."""
    from services import radio_dati

    try:
        path = radio_dati.item_file(item_id)
    except Exception:  # un registro dati illeggibile non deve far cadere il comando
        raise SourceDown("registry_unreadable", "the registry of optional data files could not be read: ask the operator to check radio_dati") from None
    if path is None:
        raise SourceDown("not_on_disk", f"the {label} register file is not on this machine, so the licences of this {where} zone are missing (see not_covered for how to load it)")
    return path


def _bg_read(key: tuple, module: Any, path: Any, lat: float, lng: float, radius_km: float, deadline: float) -> dict[str, Any]:
    try:
        return module.read_zone(path, lat, lng, radius_km, deadline)
    finally:
        with _bg_lock:  # prima che il risultato sia visibile: una domanda subito dopo trova la cache del lettore, non questo lavoro finito
            _bg.pop(key, None)


def _read_register(module: Any, path: Any, lat: float, lng: float, radius_km: float) -> dict[str, Any]:
    """Il registro si legge in un filo a parte. Il comando aspetta REGISTER_READ_S; se non basta (zona densa, macchina sotto carico) la
    lettura NON si butta: continua fino a BG_READ_S e finisce nella cache del lettore, cosi' la stessa domanda dopo un po' ha il dato.
    Solleva ReadTooLong se non e' finita in tempo (o se il lettore stesso e' andato oltre)."""
    key = (module.__name__, str(path), round(lat, 4), round(lng, 4), radius_km)
    with _bg_lock:
        job = _bg.get(key)
        if job is None:
            job = _bg[key] = _bg_pool.submit(_bg_read, key, module, path, lat, lng, radius_km, time.monotonic() + BG_READ_S)
    try:
        return job.result(timeout=REGISTER_READ_S)
    except FutureTimeout:
        if job.done():  # un TimeoutError del file: lo gestisce il chiamante come OSError
            raise
        raise radio_ised.ReadTooLong() from None


def _ofcom_networks(lat: float, lng: float, radius_km: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The licences of the Ofcom register with a site in the zone, read from the file on disk (T45). No file: the source is down, said."""
    path = _register_file(OFCOM_ID, "Ofcom", "UK")
    try:
        zone = _read_register(radio_ofcom, path, lat, lng, radius_km)
    except radio_ised.ReadTooLong:
        raise SourceDown("timeout", f"the Ofcom register was not read within {REGISTER_READ_S:g} s (dense zone or machine under load): the read goes on in the background (up to {BG_READ_S:g} s a try), so the same question a minute or two later usually has the data; in a dense zone under load it took about 5 minutes (London 15 km, measured 10 dec), so ask again later or ask a smaller radius; the zone is NOT empty") from None
    except OSError:
        raise SourceDown("unreadable", "the Ofcom register file could not be read") from None
    except ValueError as exc:
        raise SourceDown("bad_format", str(exc)) from None
    rows = [_ofcom_row(rec) for rec in zone["licences"]]
    meta = {"name": "ofcom", "ok": True, "provider": "Ofcom Wireless Telegraphy Register (file on this machine)", "licence": OFCOM_LICENCE,
            "file_saved": zone["file_date"], "elements": len(rows), "private_hidden": zone["private_hidden"],
            "private_probable_hidden": zone["private_probable_hidden"], "register_rows_without_coordinates": zone["without_coordinates"],
            "coverage": "one row per licence, with the sites inside the radius; category and rete come from the register's product name; "
                        "a person's licence is hidden when the register gives a surname or a title, or (probable, counted apart) when the holder name looks like a "
                        "person's: a real organisation with such a name is hidden too, and a person written like a firm is still shown"}
    return rows, meta


UK_NAMES = {"united kingdom", "uk", "great britain", "gb", "england", "scotland", "wales", "northern ireland"}


def _say_uk_only(results: list[tuple[list[dict[str, Any]], dict[str, Any]]]) -> None:
    """The Ofcom box also covers Ireland and the French coast: when RadioID's own lookup puts the point in another country, the Ofcom `coverage` says UK licences only."""
    country = next((m.get("country") for _, m in results if m.get("name") == "radioid" and m.get("ok") and m.get("country")), None)
    if not country or str(country).strip().lower() in UK_NAMES:
        return
    for _, meta in results:
        if meta.get("name") == "ofcom" and meta.get("ok"):
            meta["coverage"] = (f"UK licences only: the point is in {country}, whose own licences are not in this register (its box also covers part of Ireland and the French coast); "
                                + meta["coverage"])


US_NAMES = {"united states", "united states of america", "usa", "us", "u.s.", "america"}


def _say_us_only(results: list[tuple[list[dict[str, Any]], dict[str, Any]]]) -> None:
    """The US boxes also cover parts of Canada, Mexico and the Caribbean: when RadioID's own lookup puts the point in another country, the FCC `coverage` says US licences only."""
    country = next((m.get("country") for _, m in results if m.get("name") == "radioid" and m.get("ok") and m.get("country")), None)
    if not country or str(country).strip().lower() in US_NAMES:
        return
    for _, meta in results:
        if meta.get("name") == "fcc" and meta.get("ok"):
            meta["coverage"] = (f"US licences only: the point is in {country}, whose own licences are not in this register (its boxes also cover parts of Canada, Mexico and the Caribbean); "
                                + meta["coverage"])


def _ised_row(rec: dict[str, Any]) -> dict[str, Any]:
    """One ISED licensee (its sites inside the radius, its frequencies) as a network row."""
    operator = _clean(rec["operator"], 80)
    safety = bool(_PUBLIC_SAFETY_NAME.search(operator))
    nearest_site, nearest_km = min(rec["sites"].items(), key=lambda kv: kv[1])
    lists, more = _freq_fields({"transmit_mhz": {round(m, 6) for m in rec["tx"]}, "receive_mhz": {round(m, 6) for m in rec["rx"]}})
    kinds = rec["analog_digital"]
    dbw = rec["erp_dbw"]
    return {
        "id": f"ised:{rec['account']}", "name": f"ISED licensee {rec['account']}: land mobile", "kind": "ised_licence",
        "category": "public_safety" if safety else "companies", "category_basis": "licensee name" if safety else None, **rete_fields(RETE_PRIVATE),
        "operator": operator or None, "product": "land mobile" + (": " + ", ".join(sorted(rec["services"])) if rec["services"] else ""),
        "digital": {"D": True, "A": False}.get(next(iter(kinds))) if len(kinds) == 1 else None, "encrypted": None,
        "province": ", ".join(sorted(rec["provinces"])[:3]) or None, "sites": len(rec["sites"]), "distance_km": nearest_km,
        "lat": nearest_site[0], "lng": nearest_site[1], **lists, "frequencies_more": more or None,
        "channel_khz": sorted({round(w, 4) for w in rec["widths_khz"]})[:5] or None, "emission": sorted(rec["emissions"])[:5] or None,
        "erp_w_max": round(10 ** (dbw / 10), 3) if dbw is not None else None, "callsigns": sorted(rec["callsigns"])[:5] or None,
        "operation_radius_km": rec["radius_km"], "source": "ised", "source_url": ISED_URL, "works_now": None,
    }


def _ised_networks(lat: float, lng: float, radius_km: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The licensees of the ISED register with a site in the zone, read through the index next to the file (T45). No file or no index yet: the source is down, said."""
    path = _register_file(ISED_ID, "ISED", "Canadian")
    try:
        zone = _read_register(radio_ised, path, lat, lng, radius_km)
    except radio_ised.IndexNotReady as exc:
        raise SourceDown(f"index_{exc.reason}", str(exc)) from None
    except radio_ised.ReadTooLong:
        raise SourceDown("timeout", f"the ISED register was not read within {REGISTER_READ_S:g} s (dense zone or machine under load): the read goes on in the background (up to {BG_READ_S:g} s a try), so the same question a minute or two later usually has the data; in a dense zone under load it took about 5 minutes (London 15 km, measured 10 dec), so ask again later or ask a smaller radius; the zone is NOT empty") from None
    except OSError:
        raise SourceDown("unreadable", "the ISED register file could not be read") from None
    except ValueError as exc:
        raise SourceDown("bad_format", str(exc)) from None
    rows = [_ised_row(rec) for rec in zone["licensees"]]
    meta = {"name": "ised", "ok": True, "provider": "ISED Canada Spectrum Management System, land mobile authorization data (file on this machine)",
            "licence": ISED_LICENCE, "file_saved": zone["file_date"], "index_built": zone["index_built"], "elements": len(rows),
            "private_hidden": zone["private_hidden"], "private_probable_hidden": zone["private_probable_hidden"],
            "register_rows_without_coordinates": zone["without_coordinates"], "register_rows_not_in_force": zone["not_in_force"],
            "coverage": "one row per licensee, with the sites inside the radius and its frequencies; only licences in force (granted or authorized); every row is companies "
                        "(private licensed radio: the register has no sector and holds businesses, municipalities, schools and utilities) except public_safety, "
                        "which is read from the holder's name (police, fire, ambulance, rescue, emergency) and marked with category_basis; a holder whose name looks "
                        "like a person's is hidden and counted, which also hides a firm named like a person, while a person written like a firm stays listed"}
    return rows, meta


def _in_us_box(lat: float, lng: float) -> bool:
    return any(b[0] <= lat <= b[1] and b[2] <= lng <= b[3] for b in US_BOXES)


def _fcc_row(rec: dict[str, Any]) -> dict[str, Any]:
    """One FCC licence (its holder, the sites inside the radius, its frequencies) as a network row."""
    code = rec["service"]
    label, category = radio_fcc.SERVICES.get(code, (f"radio service code {code}" if code else "radio service not stated", None))
    nearest_site, nearest_km = min(rec["sites"].items(), key=lambda kv: kv[1])
    lists, more = _freq_fields({"transmit_mhz": {round(m, 6) for m in rec["tx"]}, "mobile_mhz": {round(m, 6) for m in rec["mobile"]},
                                "other_mhz": {round(m, 6) for m in rec["other"]}})
    bands = sorted(f"{lo:g}-{hi:g}" for lo, hi in rec["bands"])
    return {
        "id": f"fcc:{rec['usi']}", "name": f"FCC licence {rec['call']}: {label}", "kind": "fcc_licence", "category": category,
        "category_basis": "FCC radio service code" if category else None, **rete_fields(RETE_PRIVATE),
        "operator": _clean(rec["operator"], 80) or None, "product": label, "service_code": code or None, "digital": None, "encrypted": None,
        "state": ", ".join(sorted(rec["states"])[:3]) or None, "sites": len(rec["sites"]), "distance_km": nearest_km,
        "lat": nearest_site[0], "lng": nearest_site[1], **lists, "band_mhz": bands[:5] or None, "frequencies_more": (more + max(0, len(bands) - 5)) or None,
        "station_classes": sorted(rec["classes"])[:8] or None, "erp_w_max": rec["erp_w"], "callsigns": [rec["call"]] if rec["call"] else None,
        "operation_radius_km": rec["radius_km"], "source": "fcc", "source_url": FCC_URL, "works_now": None,
    }


def _fcc_networks(lat: float, lng: float, radius_km: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The licensees of the FCC ULS land-mobile registers (private, and commercial when its file is there) with a site in the zone, read through
    the index next to each file (radio_fcc). The private file is required; the commercial one is read when it is on disk. A file that is on disk
    but not ready (index building, read too long) makes the whole source down, said: half a register would look like a whole one."""
    priv = _register_file(FCC_PRIV_ID, "FCC ULS private land mobile", "US")
    try:
        from services import radio_dati
        comm = radio_dati.item_file(FCC_COMM_ID)
    except Exception:  # un registro dati illeggibile non deve far cadere il comando
        comm = None
    files = [priv] + ([comm] if comm else [])
    pool = ThreadPoolExecutor(max_workers=len(files))
    try:
        jobs = [pool.submit(_read_register, radio_fcc, path, lat, lng, radius_km) for path in files]
        zones, errors = [], []
        for job in jobs:
            try:
                zones.append(job.result())
            except Exception as exc:
                errors.append(exc)
    finally:
        pool.shutdown(wait=False)
    for kind in (radio_ised.IndexNotReady, radio_ised.ReadTooLong, OSError, ValueError):  # la prima ragione che conta: indice in costruzione, poi tempo, poi file
        exc = next((e for e in errors if isinstance(e, kind)), None)
        if exc is None:
            continue
        if kind is radio_ised.IndexNotReady:
            raise SourceDown(f"index_{exc.reason}", str(exc)) from None
        if kind is radio_ised.ReadTooLong:
            raise SourceDown("timeout", f"the FCC register was not read within {REGISTER_READ_S:g} s (dense zone or machine under load): the read goes on in the background (up to {BG_READ_S:g} s a try), so the same question a minute or two later usually has the data; the zone is NOT empty, ask again later or ask a smaller radius") from None
        raise SourceDown("unreadable" if kind is OSError else "bad_format", "the FCC register file could not be read" if kind is OSError else str(exc)) from None
    if errors:
        raise SourceDown("error", f"the FCC register failed ({type(errors[0]).__name__})")
    rows = [_fcc_row(rec) for zone in zones for rec in zone["licensees"]]
    meta = {"name": "fcc", "ok": True, "provider": "FCC Universal Licensing System, land mobile licences (files on this machine)", "licence": FCC_LICENCE,
            "file_saved": zones[0]["file_date"], "index_built": max(z["index_built"] for z in zones), "elements": len(rows),
            "files": ["private land mobile (l_LMpriv)"] + (["commercial land mobile (l_LMcomm)"] if comm else []),
            "private_hidden": sum(z["private_hidden"] for z in zones), "private_probable_hidden": sum(z["private_probable_hidden"] for z in zones),
            "register_rows_without_coordinates": sum(z["without_coordinates"] for z in zones), "register_rows_not_in_force": sum(z["not_in_force"] for z in zones),
            "coverage": "one row per licence, with the sites inside the radius and its frequencies (transmit_mhz: base and fixed stations; mobile_mhz: the mobile units of the licence; "
                        "other_mhz: station classes that are neither, band_mhz: licensed ranges); only licences in force; US licences only. The register is private radio "
                        "(the private land mobile file" + (" and the commercial one" if comm else "; the commercial land mobile file is not on this machine, so its licences are missing") + "), not the whole FCC: "
                        "amateur, maritime, aviation, broadcast, microwave and cellular are other files. category comes from the FCC radio service code of the licence "
                        "(public_safety only when the code's own description says Public Safety; business, industrial, SMR, 220 MHz and paging codes are companies; other codes have no category). "
                        "A holder is hidden and counted when the register says it is an individual (applicant type, or a first and last name), or, counted apart, when its name looks like a person's. "
                        "Digital or analog and encryption are not read (the emission file is not read): digital is null"}
    return rows, meta


def _not_covered(country: str | None) -> str:
    """NOT_COVERED plus, per national register of the point's country, what is missing and where to get it (T43)."""
    try:
        from services import radio_dati
        lines = radio_dati.register_lines(country)
    except Exception:  # un registro dati illeggibile non deve far cadere il comando: lo si dice
        lines = ["the registry of optional data files could not be read: ask the operator to check radio_dati"]
    return NOT_COVERED + "".join(f" | {line}" for line in lines)


def _run(name: str, fn, *args) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        return fn(*args)
    except SourceDown as exc:
        return [], {"name": name, "ok": False, "reason": exc.reason, "note": exc.note}
    except Exception as exc:  # una fonte che si rompe non deve far cadere il comando: errore dichiarato
        return [], {"name": name, "ok": False, "reason": "error", "note": f"{name} failed ({type(exc).__name__})"}


def _unknown(row: dict[str, Any], field: str) -> bool:
    return row.get(field) is None


def networks_near(lat: Any, lng: Any, radius_km: Any = None, rete: Any = None, category: Any = None, digital: Any = None,
                  encrypted: Any = None, limit: Any = None, offset: Any = None) -> dict[str, Any]:
    """Le reti radio note in una zona, ciascuna con rete (pubblica/privata), categoria, digitale/analogica, cifrata solo se
    la fonte lo dice, e la fonte. Una fonte che non risponde e' un errore nella lista `sources`, non una zona vuota."""
    lat, lng = _center(lat, lng)
    if isinstance(radius_km, bool):  # True non e' "1 km"
        raise ValueError("radius_km must be a number")
    radius = _number("radius_km", radius_km, DEFAULT_RADIUS_KM, 1.0, MAX_RADIUS_KM)
    limit = int(_number("limit", limit, DEFAULT_LIMIT, 1, MAX_LIMIT))
    start = int(_number("offset", offset, 0, 0, 1e6))
    want_rete, want_cat = _rete(rete), _category(category)
    want_digital = _flag("digital", digital, {"digital": True, "digitale": True, "analog": False, "analogue": False, "analogico": False})
    want_enc = _flag("encrypted", encrypted)
    names = enabled_sources()
    if not names:
        raise RuntimeError(f"radio_networks_near is off ({SOURCES_ENV} is empty): ask the operator to turn a source on")

    jobs = []
    pool = ThreadPoolExecutor(max_workers=4)  # osm, radioid e al massimo due registri (un punto di confine puo' stare in due caselle)
    try:
        if "osm" in names:
            jobs.append(("osm", pool.submit(_run, "osm", _osm_networks, lat, lng, radius)))
        if "radioid" in names:
            jobs.append(("radioid", pool.submit(_run, "radioid", _radioid_networks, lat, lng)))
        if "ofcom" in names and _in_ofcom_box(lat, lng):
            jobs.append(("ofcom", pool.submit(_run, "ofcom", _ofcom_networks, lat, lng, radius)))
        if "ised" in names and _in_canada_box(lat, lng):
            jobs.append(("ised", pool.submit(_run, "ised", _ised_networks, lat, lng, radius)))
        if "fcc" in names and _in_us_box(lat, lng):
            jobs.append(("fcc", pool.submit(_run, "fcc", _fcc_networks, lat, lng, radius)))
        done, _ = futures_wait([j for _, j in jobs], timeout=COMMAND_BUDGET_S)
    finally:
        pool.shutdown(wait=False)  # una fonte appesa non tiene fermo il comando: il suo filo finisce da solo (ogni lettura ha il suo timeout)
    late = ([], {"ok": False, "reason": "timeout", "note": f"still reading after the {COMMAND_BUDGET_S:g} s the command has: the zone is NOT empty, try again later or ask a smaller radius"})
    results = [job.result() if job in done else (late[0], {"name": name, **late[1]}) for name, job in jobs]
    _say_uk_only(results)
    _say_us_only(results)
    rows = [row for part, _ in results for row in part]
    sources = [meta for _, meta in results]
    answered = [s for s in sources if s["ok"]]

    def dist_key(row):
        return (row["distance_km"] is None, row["distance_km"] or 0.0, row.get("frequency_mhz") or 0.0)

    rows.sort(key=dist_key)
    matched, unknown_excl = [], {"digital": 0, "encrypted": 0}
    for row in rows:
        if want_rete and row["rete"] != want_rete or want_cat and row["category"] != want_cat:
            continue
        if want_digital is not None:
            if _unknown(row, "digital"):
                unknown_excl["digital"] += 1
                continue
            if row["digital"] != want_digital:
                continue
        if want_enc is not None:
            if _unknown(row, "encrypted"):
                unknown_excl["encrypted"] += 1
                continue
            if row["encrypted"] != want_enc:
                continue
        matched.append({k: v for k, v in row.items() if v is not None or k in ("works_now", "encrypted", "digital")})
    page = matched[start:start + limit]
    out: dict[str, Any] = {
        "center": [round(lat, 4), round(lng, 4)], "radius_km": radius, "networks": page, "count": len(matched), "shown": len(page),
        "omitted": max(0, len(matched) - start - len(page)), "total_before_filters": len(rows), "sources": sources,
        "complete": len(answered) == len(sources), "rows_note": ROWS_NOTE, "works_now_note": WORKS_NOW_NOTE,
        "not_covered": _not_covered(next((s.get("country") for s in sources if s.get("name") == "radioid"), None)),
    }
    if out["omitted"]:
        out["next_offset"] = start + len(page)
    notes = []
    failed = [s for s in sources if not s["ok"]]
    if failed:
        notes.append("INCOMPLETE: " + "; ".join(f"{s['name']} did not answer ({s['reason']}: {s['note']})" for s in failed)
                     + ". An empty list here is NOT an empty zone: try again later")
    if not answered:
        out["status"] = "no_source_answered"
    if out["omitted"]:
        notes.append(f"{out['omitted']} more networks match and are not in this answer: ask again with offset={out['next_offset']} (limit up to {MAX_LIMIT}), or narrow with rete, category, digital or encrypted")
    if start and not page and matched:
        notes.append(f"offset {start} is past the last of the {len(matched)} matching networks: ask from offset=0")
    for field, n in unknown_excl.items():
        if n:
            notes.append(f"{n} networks have no `{field}` information in their source and are left out of this filtered answer: ask without the `{field}` filter to see them")
    hidden = sum(s.get("private_hidden") or 0 for s in sources)
    probable = sum(s.get("private_probable_hidden") or 0 for s in sources)
    if hidden:
        notes.append(f"{hidden} licences of private individuals (or marked not publishable in the register, or with a holder name that looks like a person's) in this zone are not shown (personal data: counted, not listed)"
                     + (f"; {probable} of them are hidden only because the holder name looks like a person's, so some real organisations may be among them" if probable else ""))
    for s in sources:
        if s.get("register_rows_without_coordinates"):
            label, what = {"ofcom": ("Ofcom", "area and mobile licences"), "ised": ("ISED", "mostly mobile units"),
                           "fcc": ("FCC", "mostly mobile units and area licences")}[s["name"]]
            notes.append(f"{s['register_rows_without_coordinates']} rows of the {label} register have no coordinates ({what}): they cannot be placed in a zone and are not listed here")
    if any(r.get("frequencies_more") for r in page):
        notes.append(f"some licences list only their first {FREQ_CAP} frequencies per list: the count of the others is in `frequencies_more`, the full list is in the register file under that licence number")
    if want_cat in NO_DATA_CATEGORIES and not (want_cat == "ports" and any(s["name"] == "ofcom" and s["ok"] for s in sources)):
        notes.append(f"no source in this command lists category {want_cat}: see radio_band_plan for the public ones (cb, broadcast)")
    if want_cat == "public_safety" and any(s["name"] == "ised" and s["ok"] for s in sources):
        notes.append("ISED: public_safety here comes only from the holder's name (police, fire, ambulance...): public bodies whose name does not say it (municipalities, hospitals, schools) are listed as companies, ask category=companies to see them")
    if want_cat == "public_safety" and any(s["name"] == "fcc" and s["ok"] for s in sources):
        notes.append("FCC: public_safety here comes only from the radio service code of the licence (the codes whose description says Public Safety): a police, fire or EMS body licensed under "
                     "a business or industrial code is listed as companies (or without category for the codes that have none): ask category=companies to see those")
    if any(s.get("cut") for s in sources):
        notes.append(f"the OpenStreetMap query was cut at {OSM_ELEMENT_CAP} elements: use a smaller radius_km to see the rest")
    if radius_km not in (None, "") and float(radius_km) > radius:
        notes.append(f"radius_km was limited to {radius:g} km")
    elif radius_km not in (None, "") and float(radius_km) < radius:
        notes.append(f"radius_km was raised to {radius:g} km, the smallest zone this command reads")
    if not matched and rows:
        notes.append(f"0 networks match the filters you asked for, but the zone has {len(rows)} before the filters: ask again without them to see what is there")
    elif answered and not matched and not rows and not failed:
        notes.append("no network in these sources for this zone (OpenStreetMap is mapped by volunteers and RadioID lists amateur repeaters only)")
    if notes:
        out["note"] = "; ".join(notes)
    return out

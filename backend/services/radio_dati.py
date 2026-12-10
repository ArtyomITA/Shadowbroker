"""Radio data registry (T43): which data the radio functions use, where it comes from, how to get it.

Three routes per datum: a) small, ships in the repository ("repo"); b) fetched by the function itself at first
use ("auto") or asked live ("online"); c) big or to choose ("wizard"): downloaded from the Radio step of the start
page (boot, :7001) or by hand from the link. Nothing here blocks start-up and nothing is downloaded without a
click. A missing datum is a line in the answer ("missing <id>: download it from <link> ..."), never a silent gap.
Standard library only: boot/ loads this file by path, without the backend's packages.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BACKEND = Path(__file__).resolve().parent.parent
REGISTRY = BACKEND / "data" / "radio_dati.json"
DIR_ENV = "RADIO_DATI_DIR"
START_PAGE = "http://127.0.0.1:7001"
UA = "Vergilius-research/1.0 (read-only, low rate)"
VIAS = ("repo", "auto", "online", "wizard")
CHUNK = 1 << 20
TIMEOUT_S = 30
FREE_MARGIN = 1.05  # the register can grow a little between the check and the download
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_ID = re.compile(r"^[a-z0-9_]{2,40}$")

_progress: dict[str, Any] = {"id": None, "phase": "idle", "bytes": 0, "total": None, "error": None}
_lock = threading.Lock()  # one download at a time: the sources are volunteers' or public servers


def _url_ok(url: Any) -> bool:
    parts = urlsplit(url) if isinstance(url, str) else None
    return bool(parts and parts.hostname and (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK)))


def load_registry(path: Path | None = None) -> list[dict[str, Any]]:
    """The items of radio_dati.json, checked: a broken registry is an error, not a half-working download list."""
    data = json.loads((path or REGISTRY).read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("radio_dati.json has no items")
    seen: set[str] = set()
    for it in items:
        ident = it.get("id") if isinstance(it, dict) else None
        if not isinstance(ident, str) or not _ID.match(ident) or ident in seen:
            raise ValueError(f"radio_dati.json: bad or repeated id {ident!r}")
        seen.add(ident)
        if it.get("via") not in VIAS:
            raise ValueError(f"radio_dati.json: {ident}: via must be one of {', '.join(VIAS)}")
        for key in ("name", "licence"):
            if not isinstance(it.get(key), str) or not it[key].strip():
                raise ValueError(f"radio_dati.json: {ident}: {key} is required")
        for key in ("what_it", "licence_it"):  # the Italian text the start page shows: optional, but never empty or not text
            if key in it and (not isinstance(it[key], str) or not it[key].strip()):
                raise ValueError(f"radio_dati.json: {ident}: {key} must be text")
        if it["via"] == "wizard":
            name = it.get("file")
            if not isinstance(name, str) or Path(name).name != name or name.startswith("."):
                raise ValueError(f"radio_dati.json: {ident}: file must be a plain file name")
            hosts = it.get("hosts")
            if not _url_ok(it.get("download_url")) or not isinstance(hosts, list) or urlsplit(it["download_url"]).hostname not in hosts:
                raise ValueError(f"radio_dati.json: {ident}: download_url must be https and its host listed in hosts")
            if not isinstance(it.get("size_bytes"), int) or it["size_bytes"] <= 0:
                raise ValueError(f"radio_dati.json: {ident}: size_bytes is required")
    return items


def _env_file_value(name: str) -> str | None:
    root = BACKEND.parent.parent  # <workspace>/shadowbroker/backend -> <workspace>: the same env files the boot reads
    for fname in ("vergilius-hardware.env", "vergilius.env"):
        try:
            text = (root / fname).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            key, _, value = line.strip().partition("=")
            if key.strip() == name and value.strip():
                return value.strip()
    return None


def data_dir() -> Path:
    """Where the big files live: RADIO_DATI_DIR (environment, then the workspace env files), else backend/data/radio_dati."""
    raw = os.environ.get(DIR_ENV) or _env_file_value(DIR_ENV)
    return Path(raw).expanduser() if raw else BACKEND / "data" / "radio_dati"


def human(n: Any) -> str:
    if not isinstance(n, (int, float)) or n <= 0:
        return "size not stated"
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} kB"


def _free_bytes(folder: Path) -> int | None:
    probe = folder
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _link(item: dict[str, Any]) -> str | None:
    return item.get("download_url") or item.get("link")


def item_state(item: dict[str, Any], folder: Path | None = None) -> dict[str, Any]:
    """One item with where it stands: in_repo / auto / online / present / partial / missing."""
    folder = folder or data_dir()
    out = {k: item.get(k) for k in ("id", "name", "via", "what", "what_it", "licence", "licence_it", "info_url", "countries", "used_by", "read_by", "needs_ok", "note", "size_bytes")}
    out["link"] = _link(item)
    out.update(present=None, path=None, bytes_on_disk=None)
    via = item["via"]
    if via == "repo":
        path = BACKEND / item["repo_path"]
        out.update(state="in_repo" if path.is_file() else "missing", present=path.is_file(), path=str(path))
    elif via == "auto":
        cache, fallback = BACKEND / item["cache_path"], BACKEND / "data" / "kiwisdr_directory.json"
        out.update(state="auto", present=cache.is_file() or fallback.is_file(), path=str(cache))
    elif via == "online":
        out["state"] = "online"
    else:
        path = folder / item["file"]
        part = Path(str(path) + ".part")
        if path.is_file() and path.stat().st_size > 0:
            out.update(state="present", present=True, path=str(path), bytes_on_disk=path.stat().st_size)
        elif part.is_file():
            out.update(state="partial", present=False, path=str(path), bytes_on_disk=part.stat().st_size)
        else:
            out.update(state="missing", present=False, path=str(path), bytes_on_disk=0)
    return out


def item_file(item_id: str, folder: Path | None = None) -> Path | None:
    """The file of a wizard item when it is complete on disk, else None (T45: the readers of the national registers ask here)."""
    for it in load_registry():
        if it["id"] == item_id:
            st = item_state(it, folder)
            return Path(st["path"]) if st["present"] and st["path"] else None
    return None


def status(items: list[dict[str, Any]] | None = None, folder: Path | None = None) -> dict[str, Any]:
    folder = folder or data_dir()
    items = load_registry() if items is None else items
    return {"dir": str(folder), "free_bytes": _free_bytes(folder), "items": [item_state(i, folder) for i in items], "download": progress()}


def missing_line(item: dict[str, Any], prefix: str = "") -> str:
    """The line a function puts in its answer when a datum is not on disk."""
    return (f"{prefix}missing {item['id']} ({item['name']}): download it from {_link(item)} ({human(item.get('size_bytes'))}, "
            f"licence: {item['licence']}), or from the Radio step of the start page ({START_PAGE})")


def register_lines(country: Any, items: list[dict[str, Any]] | None = None, folder: Path | None = None) -> list[str]:
    """Lines about the national licence registers for a point in `country` (English name or ISO code; None = unknown:
    then every register is named with its country). Present and read: no line. Present and not read yet: said."""
    items = load_registry() if items is None else items
    want = country.strip().lower() if isinstance(country, str) and country.strip() else None
    lines = []
    for it in items:
        names = [c.lower() for c in it.get("countries") or []]
        if it["via"] != "wizard" or not names or (want and want not in names):
            continue
        prefix = "" if want else f"{it['countries'][0]}: "
        st = item_state(it, folder)
        if not st["present"]:
            lines.append(missing_line(it, prefix))
        elif "radio_networks_near" not in (it.get("read_by") or []):
            lines.append(f"{prefix}{it['id']} is on disk but radio_networks_near does not read it yet")
    return lines


def progress() -> dict[str, Any]:
    with _lock:
        return dict(_progress)


def _set(**kw: Any) -> None:
    with _lock:
        _progress.update(kw)


class _SameHosts(urllib.request.HTTPRedirectHandler):
    """A redirect may only stay on the hosts the registry lists for that item."""

    def __init__(self, hosts: list[str]):
        self.hosts = {h.lower() for h in hosts}

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        if not _url_ok(newurl) or (urlsplit(newurl).hostname or "").lower() not in self.hosts:
            raise urllib.error.URLError(f"redirect to {newurl[:80]} refused: not a host the registry lists for this file")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(item: dict[str, Any], folder: Path) -> None:
    path = folder / item["file"]
    part = Path(str(path) + ".part")
    folder.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(_SameHosts(item["hosts"]))
    for attempt in (0, 1):
        have = part.stat().st_size if part.is_file() else 0
        headers = {"User-Agent": UA, "Accept": "*/*", **({"Range": f"bytes={have}-"} if have else {})}  # data.fcc.gov (Akamai) refuses a request with no Accept: 403
        try:
            resp = opener.open(urllib.request.Request(item["download_url"], headers=headers), timeout=TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and attempt == 0:  # the partial file is not a prefix of the file now served: start over
                part.unlink(missing_ok=True)
                continue
            raise
        break
    with resp:
        if have and resp.status != 206:  # the server ignored the range: it sends the whole file
            have = 0
        length = resp.headers.get("Content-Length")
        total = (int(length) + have) if length and length.isdigit() else None
        _set(phase="downloading", bytes=have, total=total or item.get("size_bytes"))
        with open(part, "ab" if have else "wb") as out:
            while chunk := resp.read(CHUNK):
                out.write(chunk)
                have += len(chunk)
                _set(bytes=have)
    if total is not None and have != total:
        raise OSError(f"incomplete: {have} of {total} bytes; press download again to resume")
    os.replace(part, path)
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            digest.update(block)
    meta = {"id": item["id"], "url": item["download_url"], "bytes": have, "sha256": digest.hexdigest(), "licence": item["licence"],
            "last_modified": resp.headers.get("Last-Modified"), "retrieved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    Path(str(path) + ".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def _run(item: dict[str, Any], folder: Path) -> None:
    try:
        _fetch(item, folder)
        _set(phase="done")
    except Exception as exc:  # noqa: BLE001 - any failure is shown to the operator, the partial file stays for the resume
        _set(phase="error", error=f"{type(exc).__name__}: {str(exc)[:200]}")


def start_download(item_id: Any, confirm: bool = False, items: list[dict[str, Any]] | None = None, folder: Path | None = None,
                   wait: bool = False) -> dict[str, Any]:
    """Start the download of one registry file (a thread; wait=True for tests). ValueError = refused for a reason the caller shows."""
    items = load_registry() if items is None else items
    folder = folder or data_dir()
    item = next((i for i in items if i["id"] == item_id), None) if isinstance(item_id, str) else None
    if item is None or item["via"] != "wizard":
        raise ValueError("only the files the Radio step lists can be downloaded")
    if item.get("needs_ok") and confirm is not True:
        raise ValueError(f"{item['name']} is {human(item['size_bytes'])}: it is downloaded only after an explicit yes")
    st = item_state(item, folder)
    if st["present"]:
        raise ValueError(f"{item['file']} is already in {folder}: delete it to download a fresh copy")
    needed = int(item["size_bytes"] * FREE_MARGIN) - (st["bytes_on_disk"] or 0)
    free = _free_bytes(folder)
    if free is not None and free < needed:
        raise ValueError(f"not enough free space in {folder}: {human(free)} free, {human(needed)} needed")
    with _lock:
        if _progress["phase"] == "downloading":
            raise RuntimeError(f"another download is running ({_progress['id']})")
        _progress.update(id=item["id"], phase="downloading", bytes=st["bytes_on_disk"] or 0, total=item["size_bytes"], error=None)
    worker = threading.Thread(target=_run, args=(item, folder), name=f"radio-dati-{item['id']}", daemon=True)
    worker.start()
    if wait:
        worker.join()
    return progress()

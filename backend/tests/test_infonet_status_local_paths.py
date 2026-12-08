"""infonet_status non fa uscire percorsi del disco locale (CONTRATTI-COMANDI.md, difetto 13).

Prima: runtime.bootstrap.last_bootstrap_error conteneva "bootstrap manifest not found: D:/.../backend/data/bootstrap_peers.json".
"""

import sys
import types

import pytest

from services import openclaw_infonet
from services.openclaw_infonet import _hide_local_paths, get_infonet_status

BACKSLASH = chr(92)
WIN_PATH = BACKSLASH.join(["D:", "assistenteeee", "shadowbroker", "backend", "data", "bootstrap_peers.json"])


@pytest.mark.parametrize("text, expected", [
    ("bootstrap manifest not found: " + WIN_PATH, "bootstrap manifest not found: bootstrap_peers.json"),
    ("cannot open C:/Users/x/AppData/node.db now", "cannot open node.db now"),
    ("failed at /home/ubuntu/sb/data/peers.json.", "failed at peers.json."),
    ("opened file:///C:/Users/x/AppData/node.db now", "opened node.db now"),
    ("opened file:///home/ubuntu/sb/peers.json.", "opened peers.json."),
    ("http://participant.onion:8000", "http://participant.onion:8000"),
    ("https://example.org/home/a/b", "https://example.org/home/a/b"),
    ("onion sync requires Arti to be enabled", "onion sync requires Arti to be enabled"),
])
def test_only_the_file_name_of_a_local_path_stays(text, expected):
    assert _hide_local_paths(text) == expected


def test_it_walks_dicts_and_lists_and_leaves_other_values():
    data = {"a": [WIN_PATH, 3, None, True], "b": {"c": "ok " + WIN_PATH}, "n": 1.5}
    assert _hide_local_paths(data) == {"a": ["bootstrap_peers.json", 3, None, True], "b": {"c": "ok bootstrap_peers.json"}, "n": 1.5}


def test_infonet_status_has_no_local_path(monkeypatch):
    from services import wormhole_supervisor
    from services.mesh import mesh_hashchain

    chain = types.SimpleNamespace(get_info=lambda: {"total_events": 1}, validate_chain=lambda verify_signatures=False: (True, "Valid"))
    monkeypatch.setattr(mesh_hashchain, "infonet", chain)
    monkeypatch.setattr(wormhole_supervisor, "get_wormhole_state", lambda: {"ready": False, "last_error": "no " + WIN_PATH})
    fake_main = types.SimpleNamespace(
        _node_runtime_snapshot=lambda: {"bootstrap": {"last_bootstrap_error": "bootstrap manifest not found: " + WIN_PATH,
                                                      "last_peer_url": "http://participant.onion:8000"}},
        _current_private_lane_tier=lambda wormhole: "public_degraded",
    )
    monkeypatch.setitem(sys.modules, "main", fake_main)
    out = get_infonet_status()
    assert out["runtime"]["bootstrap"]["last_bootstrap_error"] == "bootstrap manifest not found: bootstrap_peers.json"
    assert out["runtime"]["bootstrap"]["last_peer_url"] == "http://participant.onion:8000"
    assert out["wormhole"]["last_error"] == "no bootstrap_peers.json"
    assert "assistenteeee" not in str(out) and out["ok"] is True and out["valid"] is True

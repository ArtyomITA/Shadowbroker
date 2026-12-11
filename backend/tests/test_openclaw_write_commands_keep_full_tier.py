"""I comandi di scrittura del canale restano al livello full, anche dopo il passo di parita' OpenClaw (6f55659).

Si prova con un finto _dispatch_command: nessun comando gira davvero, nessuno stato cambia.
"""

import pytest

from services import openclaw_channel, openclaw_routing

# L'elenco intero, scritto a mano: se qualcuno sposta un comando fuori dalle scritture, il test lo dice.
WRITE = {
    "gt_analyze", "gt_rolling_freeze", "gt_rolling_label", "poll_dms", "place_pin", "inject_data",
    "take_snapshot", "delete_pin", "timemachine_playback", "create_layer", "update_layer", "delete_layer",
    "refresh_feed", "add_watch", "track_entity", "watch_area", "remove_watch", "clear_watches",
    "show_satellite", "show_sentinel", "sar_aoi_add", "sar_aoi_remove", "sar_pin_from_anomaly",
    "sar_watch_anomaly", "sar_focus_aoi", "place_analysis_zone", "delete_analysis_zone",
    "clear_analysis_zones", "osint_sweep", "ensure_infonet_ready", "join_infonet_swarm",
    "post_gate_message", "cast_vote", "send_dm",
}


@pytest.fixture
def seen(monkeypatch):
    calls = []

    def fake(cmd, args, access_tier="full"):
        calls.append((cmd, access_tier))
        return {"ok": True, "data": {"fake": cmd}}

    monkeypatch.setattr(openclaw_channel, "_dispatch_command", fake)
    return calls


def test_write_set_is_the_one_we_ship():
    assert openclaw_channel.WRITE_COMMANDS == WRITE


@pytest.mark.parametrize("cmd", sorted(WRITE))
def test_restricted_never_reaches_a_write_command(seen, cmd):
    channel = openclaw_channel.CommandChannel()
    single = channel.submit_command(cmd, {}, "restricted")
    batch = channel.submit_batch([{"cmd": cmd}], "restricted")["results"][0]
    assert single["ok"] is False and "requires full access tier" in single["detail"]
    assert batch["ok"] is False and "requires full access tier" in batch["detail"]
    assert seen == []


@pytest.mark.parametrize("cmd", sorted(WRITE))
def test_full_still_runs_every_write_command_with_its_tier(seen, cmd):
    channel = openclaw_channel.CommandChannel()
    assert channel.submit_command(cmd, {}, "full")["ok"] is True
    assert channel.submit_batch([{"cmd": cmd}], "full")["results"][0]["ok"] is True
    assert seen == [(cmd, "full"), (cmd, "full")]


def test_view_commands_stay_open_to_restricted(seen):
    channel = openclaw_channel.CommandChannel()
    view = sorted(openclaw_channel.VIEW_COMMANDS)
    assert view and not set(view) & WRITE
    for cmd in view:
        assert channel.submit_command(cmd, {}, "restricted")["ok"] is True
    assert [tier for _, tier in seen] == ["restricted"] * len(view)


def test_playbook_runs_reads_and_blocks_writes_for_restricted(monkeypatch):
    # Qui il dispatch e' quello vero: si usano solo un comando di lettura e uno di scrittura che non parte.
    monkeypatch.setattr(openclaw_routing, "plan_playbook", lambda *_: {
        "ok": True, "batch": [{"cmd": "get_sigint_totals"}, {"cmd": "place_pin", "args": {"lat": 1, "lng": 2}}],
    })
    channel = openclaw_channel.CommandChannel()
    out = channel.submit_command("run_playbook", {}, "restricted")["result"]["data"]["results"]
    assert out[0]["cmd"] == "get_sigint_totals"
    assert out[0].get("detail") != "Command not allowed for this access tier"  # la lettura passa il livello
    assert out[1] == {"cmd": "place_pin", "ok": False, "detail": "Command not allowed for this access tier"}

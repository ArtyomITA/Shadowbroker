"""I comandi che cambiano stato non stanno fra le letture (CONTRATTI-COMANDI.md, difetto 3).

gt_rolling_freeze e gt_rolling_label scrivono un file; poll_dms svuota la casella dei messaggi che legge
(main.py: "Removes them from mailbox after retrieval"). Con il livello solo-lettura non devono partire.
"""

import pytest

from services.openclaw_channel import (
    READ_COMMANDS,
    WRITE_COMMANDS,
    CommandChannel,
    allowed_commands,
)

STATE_CHANGING = ("gt_rolling_freeze", "gt_rolling_label", "poll_dms")


@pytest.mark.parametrize("cmd", STATE_CHANGING)
def test_the_command_needs_the_full_tier(cmd):
    assert cmd in WRITE_COMMANDS and cmd not in READ_COMMANDS
    assert cmd not in allowed_commands("restricted") and cmd in allowed_commands("full")
    refused = CommandChannel().submit_command(cmd, {"week_id": "2026-W30"})  # tier restricted per default
    assert refused["ok"] is False and "requires full access tier" in refused["detail"]
    assert CommandChannel().submit_command(cmd, {"week_id": "2026-W30"}, access_tier="full")["ok"] is True


def test_the_tool_lists_say_write(client):
    tools = {t["name"]: t for t in client.get("/api/ai/tools").json()["tools"]}
    for cmd in STATE_CHANGING:
        assert tools[cmd]["type"] == "write", cmd
        assert "classed as a read" not in tools[cmd]["description"]
    from routers.ai_intel import _connect_info_metadata  # the access_tiers shown in the Connect modal
    from services.config import get_settings

    tiers = _connect_info_metadata(get_settings())["access_tiers"]
    assert not set(STATE_CHANGING) & set(tiers["restricted"]["capabilities"])
    assert set(STATE_CHANGING) <= set(tiers["full"]["capabilities"])
    channel = client.get("/api/ai/capabilities").json()["command_channel_http"]
    assert set(STATE_CHANGING) <= set(channel["write_commands"])
    assert not set(STATE_CHANGING) & set(channel["read_commands"])


def test_the_routing_guide_lists_poll_dms_as_a_write():
    from services.openclaw_routing import routing_manifest

    surface = routing_manifest()["agent_surface"]
    assert "poll_dms" in surface["writes"] and "poll_dms" not in surface["infonet_reads"]

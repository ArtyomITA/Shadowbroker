"""The OpenClaw skill SDK exposes the route_report channel command (upstream f0cb9aa)."""

import asyncio
import importlib.util
from pathlib import Path

from services import openclaw_channel


def _load_sb_query():
    module_path = Path(__file__).resolve().parents[2] / "openclaw-skills" / "shadowbroker" / "sb_query.py"
    spec = importlib.util.spec_from_file_location("shadowbroker_skill_sb_query_route_test", module_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_route_report_sends_the_channel_command(monkeypatch):
    client = _load_sb_query().ShadowBrokerClient()
    sent = []

    async def fake_send(cmd, args=None, *a, **k):
        sent.append((cmd, args))
        return {"ok": True}

    monkeypatch.setattr(client, "send_command", fake_send)
    asyncio.run(client.route_report("Denver, CO", "Boulder, CO", cameras=5, traffic=False))
    assert sent == [("route_report", {"from": "Denver, CO", "to": "Boulder, CO", "cameras": 5, "traffic": False, "compact": True})]


def test_route_report_is_a_read_command_and_the_skill_documents_it():
    assert "route_report" in openclaw_channel.READ_COMMANDS
    skill = (Path(__file__).resolve().parents[2] / "openclaw-skills" / "shadowbroker" / "SKILL.md").read_text(encoding="utf-8")
    assert "route_report" in skill

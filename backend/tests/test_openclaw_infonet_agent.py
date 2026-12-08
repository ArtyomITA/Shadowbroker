"""OpenClaw Infonet delegation — command allowlist and dispatch."""

from __future__ import annotations

from unittest.mock import patch

from services.openclaw_channel import (
    READ_COMMANDS,
    WRITE_COMMANDS,
    _dispatch_command,
    allowed_commands,
)
from services.openclaw_channel import CommandChannel


INFONET_READS = frozenset({
    "infonet_status",
    "list_gates",
    "read_gate_messages",
})

INFONET_WRITES = frozenset({
    "ensure_infonet_ready",
    "join_infonet_swarm",
    "post_gate_message",
    "cast_vote",
    "send_dm",
    "poll_dms",  # empties the mailbox it reads
})


def test_infonet_commands_in_allowlists():
    assert INFONET_READS <= READ_COMMANDS
    assert INFONET_WRITES <= WRITE_COMMANDS


def test_restricted_tier_allows_infonet_reads_only():
    allowed = allowed_commands("restricted")
    assert INFONET_READS <= allowed
    assert not (INFONET_WRITES & allowed)


def test_full_tier_allows_infonet_writes():
    allowed = allowed_commands("full")
    assert INFONET_WRITES <= allowed


def test_restricted_tier_blocks_post_gate_message():
    channel = CommandChannel()
    result = channel.submit_command("post_gate_message", {"gate_id": "infonet", "plaintext": "hi"})
    assert result["ok"] is False
    assert "full access tier" in str(result.get("detail", ""))


def test_dispatch_infonet_status_mocked():
    fake = {"ok": True, "chain": {"length": 3}, "valid": True}
    with patch("services.openclaw_infonet.get_infonet_status", return_value=fake):
        result = _dispatch_command("infonet_status", {})
    assert result == fake


def test_dispatch_list_gates_mocked():
    fake = {"ok": True, "gates": [{"id": "infonet"}]}
    with patch("services.openclaw_infonet.list_gates", return_value=fake):
        result = _dispatch_command("list_gates", {})
    assert result["gates"][0]["id"] == "infonet"


class _FakeGateStore:
    def __init__(self, messages):
        self._messages = messages

    def get_messages_with_cursor(self, gate_id, limit=20, offset=0):
        return list(self._messages)[:limit], len(self._messages)


class _FakeGateManager:
    gates = {"infonet": {}, "general-talk": {}}


def _read_gate(args, messages=()):
    with patch("services.mesh.mesh_hashchain.gate_store", _FakeGateStore(messages)), patch(
        "services.mesh.mesh_reputation.gate_manager", _FakeGateManager()
    ):
        return _dispatch_command("read_gate_messages", args)


def test_read_gate_messages_says_when_the_gate_does_not_exist():
    known = _read_gate({"gate_id": "INFONET "})
    assert known["ok"] is True and known["gate"] == "infonet" and known["known_gate"] is True
    assert known["count"] == 0 and known["messages"] == []
    typo = _read_gate({"gate_id": "ukraine-fronte"})
    assert typo["ok"] is True and typo["known_gate"] is False and typo["count"] == 0


def test_read_gate_messages_limit_must_be_a_number_and_gate_required():
    for bad in ("tanti", [1], {"a": 1}):
        result = _read_gate({"gate_id": "infonet", "limit": bad})
        assert result == {"ok": False, "detail": "limit must be an integer"}
    assert _read_gate({"limit": 5}) == {"ok": False, "detail": "gate_id required"}
    msgs = [{"event_id": f"e{i}"} for i in range(5)]
    assert _read_gate({"gate_id": "infonet", "limit": 2}, msgs)["count"] == 2
    assert _read_gate({"gate_id": "infonet", "limit": "3"}, msgs)["count"] == 3  # a numeric string still works
    assert _read_gate({"gate_id": "infonet", "limit": -4}, msgs)["count"] == 1  # clamped, never negative


def test_read_gate_messages_decrypt_failure_is_never_silent():
    msgs = [{"event_id": "a", "epoch": 1}, {"event_id": "b", "epoch": 1}, {"event_id": "c", "epoch": 1}]
    answers = iter([{"ok": True, "plaintext": "ciao"}, {"ok": False, "detail": "no key for epoch"}, {"ok": False}])
    with patch(
        "services.mesh.mesh_gate_repair.decrypt_gate_message_with_repair",
        side_effect=lambda **kw: next(answers),
    ):
        result = _read_gate({"gate_id": "infonet", "decrypt": True}, msgs)
    first, second, third = result["messages"]
    assert first["plaintext"] == "ciao" and "decrypt_error" not in first
    assert second["decrypt_error"] == "no key for epoch" and "plaintext" not in second
    assert third["decrypt_error"] == "decrypt failed"
    with patch("services.mesh.mesh_gate_repair.decrypt_gate_message_with_repair", side_effect=RuntimeError("boom")):
        result = _read_gate({"gate_id": "infonet", "decrypt": True}, msgs[:1])
    assert result["messages"][0]["decrypt_error"] == "boom"


def test_dispatch_post_gate_message_mocked():
    fake = {"ok": True, "event_id": "evt-test"}
    with patch("services.openclaw_infonet.post_gate_message", return_value=fake):
        result = _dispatch_command(
            "post_gate_message",
            {"gate_id": "infonet", "plaintext": "agent bulletin"},
        )
    assert result["event_id"] == "evt-test"


def test_cast_vote_rejects_invalid_vote():
    result = _dispatch_command("cast_vote", {"target_id": "!sb_test", "vote": 2})
    assert result["ok"] is False

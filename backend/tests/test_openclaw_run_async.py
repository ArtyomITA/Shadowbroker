"""_run_async must work with and without a running event loop (upstream 58faf59)."""

import asyncio

from services.openclaw_infonet import _run_async


async def _answer():
    return 42


def test_run_async_without_a_running_loop():
    assert _run_async(_answer()) == 42


def test_run_async_inside_a_running_loop():
    async def outer():
        # asyncio.run() alone raises RuntimeError here
        return _run_async(_answer())

    assert asyncio.run(outer()) == 42

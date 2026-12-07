"""Playwright's sync driver starts even with the Selector loop policy (Windows)."""

import asyncio
import os

import pytest

pytest.importorskip("playwright.sync_api")

from services import liveuamap_scraper


@pytest.mark.skipif(os.name != "nt", reason="the Selector loop only blocks subprocesses on Windows")
def test_driver_starts_under_selector_policy_and_policy_is_restored():
    selector = asyncio.WindowsSelectorEventLoopPolicy()
    previous = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(selector)
    try:
        with liveuamap_scraper._sync_playwright() as playwright:
            assert playwright.chromium.name == "chromium"
        assert asyncio.get_event_loop_policy() is selector
    finally:
        asyncio.set_event_loop_policy(previous)

"""Landing accessibility: keyboard reach and launch."""

from __future__ import annotations

from typing import Any

import httpx


async def test_landing_field_and_button_are_keyboard_reachable(
    stub, browser_page: Any, view_server: httpx.AsyncClient
) -> None:
    stub.add_page("Keyboard")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.focus("#launch-seed")
    await browser_page.keyboard.press("Tab")
    assert await browser_page.evaluate("() => document.activeElement.id") == "launch-submit"
    await browser_page.focus("#launch-seed")
    await browser_page.keyboard.type("Keyboard")
    await browser_page.keyboard.press("Enter")
    await browser_page.wait_for_function("() => new URL(location.href).searchParams.has('run')")
    await browser_page.wait_for_function("() => window.__wikigraph && window.__wikigraph.graph.hasNode('Keyboard')")

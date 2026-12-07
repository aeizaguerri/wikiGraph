"""v2 Ticket 08 — physics contract: settle once, drag re-heat, real rest.

The graph animates once into place (FA2 web-worker settle), then comes fully
to rest: nothing moves while untouched, the first real drag movement re-heats
the layout and the burst decays back to stillness by itself. A selection
click never disturbs a settled graph (``test_graph_selection.py``).

Everything is asserted through the headless-browser seam: real Playwright
mouse events drive the drag, and the state string shared with the UI status
chip (``window.__wikigraph.getState()``) is the physics state machine.

Requires the bundle built via ``npm run build`` (``frontend/``).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from tests.support.browser import boot_view, completed_run
from tests.support.graph import NODE_POS_JS, POSITIONS_JS, page_decay, populate, wait_static
from tests.support.mediawiki import FakeMediaWiki

FROST_PAUSE = 0.4

STATE_JS = "() => window.__wikigraph.getState()"
STATUS_JS = "() => document.getElementById('status').textContent"


async def test_settle_rests_then_drag_re_heats_and_decays_to_rest(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    """settling → static and frozen; a real drag re-heats; the burst decays to rest."""
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=2)

    await boot_view(browser_page, view_server, run_id)
    assert await browser_page.evaluate(STATUS_JS) == "settling…"
    await wait_static(browser_page)
    assert await browser_page.evaluate(STATUS_JS) == ""
    before = await browser_page.evaluate(POSITIONS_JS)
    await asyncio.sleep(FROST_PAUSE)
    assert await browser_page.evaluate(POSITIONS_JS) == before

    pos = await browser_page.evaluate(NODE_POS_JS, "Ana")
    await browser_page.mouse.move(pos["x"], pos["y"])
    await browser_page.mouse.down()
    await browser_page.mouse.move(pos["x"] + 60, pos["y"] + 30, steps=6)
    assert await browser_page.evaluate(STATE_JS) == "re-heating"
    assert await browser_page.evaluate(STATUS_JS) == "re-heating…"
    await browser_page.mouse.move(pos["x"] + 120, pos["y"] + 60, steps=6)
    await browser_page.mouse.up()

    await page_decay(browser_page)
    assert await browser_page.evaluate(STATUS_JS) == ""
    after = await browser_page.evaluate(POSITIONS_JS)
    assert after != before
    await asyncio.sleep(FROST_PAUSE)
    assert await browser_page.evaluate(POSITIONS_JS) == after

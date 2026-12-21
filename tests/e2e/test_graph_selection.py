"""v2 Ticket 09 — spotlight: hover preview, click pin, info card.

Hovering an article lights its neighbors and incident edges and dims the
rest (Sigma reducer recipe driven by a focus state); clicking pins the
selection and opens the info card (title, level, degree, community, plus
the "open on Wikipedia" link for the run's edition); a backdrop-level
gesture deselects and unpins. The full hover → click → info card →
deselect sequence is driven by real Playwright mouse events with zero
page errors.

Requires the bundle built via ``npm run build`` (``frontend/``).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from tests.support.browser import boot_view, completed_run
from tests.support.api import fetch_graph
from tests.support.graph import NODE_POS_JS, POSITIONS_JS, community_names, populate, wait_static
from tests.support.mediawiki import FakeMediaWiki

STATE_SPOTLIGHT_JS = "() => window.__wikigraph.getSpotlight()"
STATE_SELECTED_JS = "() => window.__wikigraph.getSelected()"
CARD_TITLE_JS = "() => document.getElementById('card-title').textContent"
CARD_FACTS_JS = """
() => ({
  level: document.getElementById('card-level').textContent,
  degree: document.getElementById('card-degree').textContent,
  community: document.getElementById('card-community').textContent,
})
"""
CARD_LINK_JS = "() => document.getElementById('card-link').href"
CARD_HIDDEN_JS = "() => document.getElementById('info-card').hidden"

# A screen point over no node. Points under a visible info card are skipped,
# so the synthetic click lands on the graph backdrop, not on the DOM card.
EMPTY_POINT_JS = """
() => {
  const sigma = window.__wikigraph.sigma;
  const rect = document.getElementById("graph").getBoundingClientRect();
  const card = document.getElementById('info-card');
  const blocked = (!card.hidden)
    ? card.getBoundingClientRect()
    : null;
  const intersects = ({ x, y }) => blocked
    && y > blocked.top - 10 && y < blocked.bottom + 10
    && x > blocked.left - 10 && x < blocked.right + 10;
  for (let y = 20; y < rect.height - 20; y += 20) {
    for (let x = 20; x < rect.width - 20; x += 20) {
      const pagePoint = { x: rect.left + x, y: rect.top + y };
      if (intersects(pagePoint)) continue;
      if (!sigma.getNodeAtPosition({ x, y })) return pagePoint;
    }
  }
  return null;
}
"""


async def read_card(page: Any) -> dict[str, Any]:
    return {
        "hidden": await page.evaluate(CARD_HIDDEN_JS),
        "title": await page.evaluate(CARD_TITLE_JS),
        "facts": await page.evaluate(CARD_FACTS_JS),
        "link": await page.evaluate(CARD_LINK_JS),
    }


async def test_hover_previews_click_pins_card_and_backdrop_deselects(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    """Hover previews, click pins and opens the card without moving the layout."""
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=2)
    await boot_view(browser_page, view_server, run_id)
    await wait_static(browser_page)
    layout = await browser_page.evaluate(POSITIONS_JS)
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) is None
    assert await browser_page.evaluate(CARD_HIDDEN_JS) is True

    pos = await browser_page.evaluate(NODE_POS_JS, "Ana")
    await browser_page.mouse.move(pos["x"], pos["y"])
    await browser_page.wait_for_function("() => window.__wikigraph.getSpotlight() === 'Ana'")
    empty = await browser_page.evaluate(EMPTY_POINT_JS)
    await browser_page.mouse.move(empty["x"], empty["y"])
    await browser_page.wait_for_function("() => window.__wikigraph.getSpotlight() === null")
    assert await browser_page.evaluate(CARD_HIDDEN_JS) is True

    await browser_page.mouse.move(pos["x"], pos["y"])
    await browser_page.mouse.down()
    await browser_page.mouse.up()
    assert await browser_page.evaluate(STATE_SELECTED_JS) == "Ana"
    # A click without movement never re-heats or displaces a settled graph.
    await asyncio.sleep(0.2)
    assert await browser_page.evaluate("() => window.__wikigraph.getState()") == "static"
    assert await browser_page.evaluate(POSITIONS_JS) == layout

    empty = await browser_page.evaluate(EMPTY_POINT_JS)
    await browser_page.mouse.move(empty["x"], empty["y"])
    await browser_page.wait_for_function("() => !document.getElementById('info-card').hidden")
    # The pinned spotlight holds even though the pointer moved away.
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) == "Ana"
    card = await read_card(browser_page)
    assert card["title"] == "Ana"
    assert card["facts"]["level"] == "Level 0"
    assert card["facts"]["degree"] == "5 links"
    graph = await fetch_graph(view_server, run_id)
    ana = next(n for n in graph["nodes"] if n["title"] == "Ana")
    assert card["facts"]["community"] == community_names(graph)[ana["communityId"]]
    assert card["link"] == "https://es.wikipedia.org/wiki/Ana"

    # Keep the two clicks more than 300 ms apart: within Sigma's double-click
    # window the second click is consumed as a zoom gesture and does not
    # deselect anything.
    await asyncio.sleep(0.35)
    await browser_page.mouse.click(empty["x"], empty["y"])
    await browser_page.wait_for_function("() => document.getElementById('info-card').hidden")
    assert await browser_page.evaluate(STATE_SELECTED_JS) is None
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) is None

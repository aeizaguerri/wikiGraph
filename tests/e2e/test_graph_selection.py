"""v2 Ticket 09 — spotlight: hover preview, click pin, selected article.

Hovering an article lights its neighbors and incident edges and dims the
rest (Sigma reducer recipe driven by a focus state); clicking pins the
selection and fills the details column's selected article block (title,
level, links in this graph, community by name, plus the "open on
Wikipedia" link for the graph's edition); a backdrop-level gesture or the
block's close button deselects and unpins. The sequence is driven by real
Playwright mouse events with zero page errors.

Requires the bundle built via ``npm run build`` (``frontend/``).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from tests.support.api import fetch_graph
from tests.support.browser import boot_view, completed_run
from tests.support.graph import NODE_POS_JS, POSITIONS_JS, community_names, populate, wait_static
from tests.support.mediawiki import FakeMediaWiki

STATE_SPOTLIGHT_JS = "() => window.__wikigraph.getSpotlight()"
STATE_SELECTED_JS = "() => window.__wikigraph.getSelected()"
BLOCK_HIDDEN_JS = "() => document.getElementById('selection').hidden"

# A screen point over no node.
EMPTY_POINT_JS = """
() => {
  const sigma = window.__wikigraph.sigma;
  const rect = document.getElementById("graph").getBoundingClientRect();
  for (let y = 20; y < rect.height - 20; y += 20) {
    for (let x = 20; x < rect.width - 20; x += 20) {
      if (!sigma.getNodeAtPosition({ x, y })) return { x: rect.left + x, y: rect.top + y };
    }
  }
  return null;
}
"""


async def read_block(page: Any) -> dict[str, Any]:
    return await page.evaluate("""() => ({
      hidden: document.getElementById('selection').hidden,
      title: document.getElementById('selection-title').textContent,
      level: document.getElementById('selection-level').textContent,
      links: document.getElementById('selection-links').textContent,
      community: document.getElementById('selection-community-name').textContent,
      link: document.getElementById('selection-link').href,
    })""")


async def test_hover_previews_click_pins_the_article_and_backdrop_deselects(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    """Hover previews, click pins and shows the article without moving the layout."""
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=2)
    await boot_view(browser_page, view_server, run_id)
    await wait_static(browser_page)
    layout = await browser_page.evaluate(POSITIONS_JS)
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) is None
    assert await browser_page.evaluate(BLOCK_HIDDEN_JS) is True

    pos = await browser_page.evaluate(NODE_POS_JS, "Ana")
    await browser_page.mouse.move(pos["x"], pos["y"])
    await browser_page.wait_for_function("() => window.__wikigraph.getSpotlight() === 'Ana'")
    empty = await browser_page.evaluate(EMPTY_POINT_JS)
    await browser_page.mouse.move(empty["x"], empty["y"])
    await browser_page.wait_for_function("() => window.__wikigraph.getSpotlight() === null")
    assert await browser_page.evaluate(BLOCK_HIDDEN_JS) is True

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
    await browser_page.wait_for_function("() => !document.getElementById('selection').hidden")
    # The pinned spotlight holds even though the pointer moved away.
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) == "Ana"
    block = await read_block(browser_page)
    graph = await fetch_graph(view_server, run_id)
    ana = next(n for n in graph["nodes"] if n["title"] == "Ana")
    assert block["title"] == "Ana"
    assert block["level"] == "0"
    assert block["links"] == "5 in this graph"
    assert block["community"] == community_names(graph)[ana["communityId"]]
    assert block["link"] == "https://es.wikipedia.org/wiki/Ana"

    # Keep the two clicks more than 300 ms apart: within Sigma's double-click
    # window the second click is consumed as a zoom gesture and does not
    # deselect anything.
    await asyncio.sleep(0.35)
    await browser_page.mouse.click(empty["x"], empty["y"])
    await browser_page.wait_for_function("() => document.getElementById('selection').hidden")
    assert await browser_page.evaluate(STATE_SELECTED_JS) is None
    assert await browser_page.evaluate(STATE_SPOTLIGHT_JS) is None

    # The block's close button deselects as well.
    await asyncio.sleep(0.35)
    await browser_page.mouse.click(pos["x"], pos["y"])
    await browser_page.wait_for_function("() => !document.getElementById('selection').hidden")
    await browser_page.click("#selection-close")
    assert await browser_page.evaluate(BLOCK_HIDDEN_JS) is True
    assert await browser_page.evaluate(STATE_SELECTED_JS) is None

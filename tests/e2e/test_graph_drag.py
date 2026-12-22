"""Dragging a node and growing a settled graph, on two linked stars.

"Hub" and "Far hub" have their own leaves, so one star is the dragged
neighbourhood and the other the rest of the graph.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.support.browser import boot_view, completed_run
from tests.support.graph import NODE_POS_JS, page_decay, wait_static
from tests.support.mediawiki import FakeMediaWiki

LEAVES = [f"Leaf {i}" for i in range(12)]
FAR_LEAVES = [f"Far leaf {i}" for i in range(12)]

XY_JS = """
() => Object.fromEntries(window.__wikigraph.graph.mapNodes((node, { x, y }) => [node, [x, y]]))
"""
# Pixels per graph unit: it changes when the view rescales.
SCALE_JS = """
() => {
  const { sigma } = window.__wikigraph;
  const [a, b] = [{ x: 0, y: 0 }, { x: 1, y: 0 }].map((point) => sigma.graphToViewport(point));
  return Math.hypot(b.x - a.x, b.y - a.y);
}
"""


def distance(a: list[float], b: list[float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def mean_distance(xy: dict[str, list[float]], hub: str, leaves: list[str]) -> float:
    return sum(distance(xy[hub], xy[leaf]) for leaf in leaves) / len(leaves)


@pytest.fixture
async def stars(stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any) -> Any:
    stub.add_page("Hub", [(0, title) for title in [*LEAVES, "Far hub"]])
    stub.add_page("Far hub", [(0, title) for title in FAR_LEAVES])
    for title in [*LEAVES, *FAR_LEAVES]:
        stub.add_page(title)
    run_id = await completed_run(stub, view_server, seed="Hub", depth=2)
    await boot_view(browser_page, view_server, run_id)
    await wait_static(browser_page)
    return browser_page


async def hold(page: Any, node: str, dx: float, dy: float) -> dict[str, float]:
    """Drag a node by (dx, dy) pixels and keep the button down."""
    start = await page.evaluate(NODE_POS_JS, node)
    await page.mouse.move(start["x"], start["y"])
    await page.mouse.down()
    end = {"x": start["x"] + dx, "y": start["y"] + dy}
    await page.mouse.move(end["x"], end["y"], steps=12)
    return end


async def test_mouse_drag_neither_selects_nor_rescales(stars: Any) -> None:
    scale = await stars.evaluate(SCALE_JS)
    end = await hold(stars, "Hub", 160, -120)
    held = await stars.evaluate(NODE_POS_JS, "Hub")
    assert abs(held["x"] - end["x"]) < 1.5 and abs(held["y"] - end["y"]) < 1.5
    assert await stars.evaluate(SCALE_JS) == pytest.approx(scale)
    await stars.mouse.up()
    await page_decay(stars)
    assert await stars.evaluate(SCALE_JS) == pytest.approx(scale)
    assert await stars.evaluate("() => window.__wikigraph.getSelected()") is None


async def test_neighbours_follow_a_drag_and_the_rest_stays_put(stars: Any) -> None:
    before = await stars.evaluate(XY_JS)
    await hold(stars, "Hub", 160, -120)
    await stars.mouse.up()
    await page_decay(stars)
    after = await stars.evaluate(XY_JS)
    assert mean_distance(after, "Hub", LEAVES) < 1.5 * mean_distance(before, "Hub", LEAVES)
    assert {leaf: after[leaf] for leaf in FAR_LEAVES} == {leaf: before[leaf] for leaf in FAR_LEAVES}


async def test_window_resize_during_a_drag_raises_nothing(stars: Any) -> None:
    end = await hold(stars, "Hub", 80, -60)
    for step in range(10):
        await stars.evaluate("() => window.dispatchEvent(new Event('resize'))")
        await stars.mouse.move(end["x"] + step, end["y"])
    await stars.mouse.up()
    await page_decay(stars)
    # The browser_page fixture fails the test on any page error.


async def test_new_articles_start_beside_their_neighbours(stars: Any) -> None:
    # A live preview with four more leaves on the far hub, seen before the
    # solver has moved anything.
    fresh = [f"Fresh leaf {i}" for i in range(4)]
    placed = await stars.evaluate(
        """([fresh]) => {
          const { graph, update } = window.__wikigraph;
          const nodes = graph.mapNodes((title, { level, isSeed, communityId }) => (
            { title, level, isSeed, communityId }));
          const edges = graph.mapEdges((edge, attrs, source, target) => ({ source, target }));
          for (const title of fresh) {
            nodes.push({ title, level: 2, isSeed: false, communityId: 0 });
            edges.push({ source: "Far hub", target: title });
          }
          update({ language: "es", nodes, edges });
          return Object.fromEntries(graph.mapNodes((node, { x, y }) => [node, [x, y]]));
        }""",
        [fresh],
    )
    far_leaf = mean_distance(placed, "Far hub", FAR_LEAVES)
    assert mean_distance(placed, "Far hub", fresh) < far_leaf / 2
    await page_decay(stars)
    settled = await stars.evaluate(XY_JS)
    assert mean_distance(settled, "Far hub", fresh) == pytest.approx(
        mean_distance(settled, "Far hub", FAR_LEAVES), rel=0.35
    )

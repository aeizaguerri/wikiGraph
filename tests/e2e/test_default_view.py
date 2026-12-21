"""A capped graph's details column: the partial status, the lens and the
legend stay inside the viewport and off the graph at phone and desktop widths."""

from __future__ import annotations

from typing import Any

import httpx

from tests.support.browser import BOOT_TIMEOUT, GRAPH_READY_JS, view_url
from tests.support.api import create_run
from tests.support.mediawiki import FakeMediaWiki

LAYOUT_JS = """() => {
  const rect = id => {
    const {left, top, right, bottom} = document.getElementById(id).getBoundingClientRect();
    return {left, top, right, bottom};
  };
  return {
    status: rect('graph-status'), lens: rect('lens'), legend: rect('legend'), graph: rect('graph-map'),
    viewport: {width: innerWidth, height: innerHeight},
    scrollWidth: document.documentElement.scrollWidth,
  };
}"""


def overlaps(a: dict[str, float], b: dict[str, float]) -> bool:
    return a["left"] < b["right"] and a["right"] > b["left"] and a["top"] < b["bottom"] and a["bottom"] > b["top"]


async def test_capped_graph_details_stay_in_view_and_off_the_graph(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    stub.add_page("Seed", [(0, "A"), (0, "B"), (0, "C")])
    for title in ("A", "B", "C"):
        stub.add_page(title)
    run_id = await create_run(view_server, seed="Seed", node_cap=2)

    for width, height in ((320, 740), (393, 852), (1280, 800)):
        await browser_page.set_viewport_size({"width": width, "height": height})
        await browser_page.goto(view_url(view_server, run_id))
        await browser_page.wait_for_function(f"() => window.__wikigraph && {GRAPH_READY_JS}", timeout=BOOT_TIMEOUT)
        assert "partial, node cap reached" in await browser_page.text_content("#graph-status")

        for lens_id in ("lens-level", "lens-community"):
            await browser_page.click(f"#{lens_id}")
            assert await browser_page.get_attribute(f"#{lens_id}", "aria-pressed") == "true"
            layout = await browser_page.evaluate(LAYOUT_JS)
            assert layout["scrollWidth"] <= layout["viewport"]["width"], (width, layout)
            for name in ("status", "lens", "legend"):
                box = layout[name]
                assert 0 <= box["left"] <= box["right"] <= layout["viewport"]["width"], (width, name, layout)
                assert not overlaps(box, layout["graph"]), f"{name} overlaps the graph at {width}px: {layout}"

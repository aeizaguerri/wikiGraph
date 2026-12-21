"""v2 Ticket 10 — color lens: community ⇄ level selector, on screen.

The selector repaints the WebGL canvas live with no re-layout, writes the
choice to the URL (``?color=``) and a reload paints the restored lens. The
legend and color rules are pure and covered by
``frontend/tests/unit/frontend-pure.test.js``.

Requires the bundle built via ``npm run build`` (``frontend/``).
"""

from __future__ import annotations

from typing import Any

import httpx

from tests.support.browser import BOOT_TIMEOUT, boot_view, completed_run
from tests.support.api import fetch_graph
from tests.support.graph import community_names, wait_static
from tests.support.mediawiki import FakeMediaWiki

# The pinned lens contract, mirrored from frontend/src/graph-style.js:
# the paper community palette (ticket 07) and a 4-step level ladder for the
# depth range 0-3; levels beyond the ladder render neutral. The seed article
# keeps the accent under every lens.
PALETTE = [
    "#1F6FB2", "#B4530F", "#0F7B6C", "#6B4FB8", "#8A6A00", "#00728F",
    "#B33A3A", "#3D7A1F", "#2F4FA0", "#A0632B", "#2E9A6E", "#8F6E4A",
]
NEUTRAL = "#8C99A5"
SEED = "#C0267E"
LEVEL_LADDER = [SEED, "#17324D", "#5E7183", "#9FB3C2"]
COLOR_TOLERANCE = 3

SAMPLE_NODES_JS = """
() => {
  const experience = window.__wikigraph;
  const sigma = experience.sigma;
  const graph = experience.graph;
  const gl = sigma.webGLContexts.nodes;
  const dpr = sigma.pixelRatio;
  const samples = [];
  const handler = () => {
    sigma.removeListener("afterRender", handler);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    for (const node of graph.nodes()) {
      const attrs = graph.getNodeAttributes(node);
      const { x, y } = sigma.graphToViewport({ x: attrs.x, y: attrs.y });
      const pixel = new Uint8Array(4);
      gl.readPixels(
        Math.round(x * dpr),
        Math.round(gl.drawingBufferHeight - y * dpr),
        1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel
      );
      samples.push({
        node,
        level: attrs.level,
        isSeed: attrs.isSeed,
        communityId: attrs.communityId,
        x,
        y,
        rgb: [pixel[0], pixel[1], pixel[2]],
      });
    }
  };
  sigma.on("afterRender", handler);
  sigma.refresh();
  return samples;
}
"""

# Sampling positions (or pixels) twice only compares like with like once the
# FA2 settle has ended and the layout is truly frozen.


def hex_rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def matches(rendered: list[int], expected: tuple[int, ...]) -> bool:
    return all(
        abs(channel - wanted) <= COLOR_TOLERANCE
        for channel, wanted in zip(rendered, expected)
    )


def community_color(sample: dict[str, Any]) -> str:
    if sample["isSeed"]:
        return SEED
    return PALETTE[sample["communityId"]] if sample["communityId"] < len(PALETTE) else NEUTRAL


def level_color(level: int) -> str:
    return LEVEL_LADDER[level] if level < len(LEVEL_LADDER) else NEUTRAL


def add_two_cluster_graph(stub: FakeMediaWiki) -> None:
    stub.add_page("Seed", links=[(0, "P1"), (0, "Q1")])
    for cluster in "PQ":
        for i in range(1, 4):
            stub.add_page(
                f"{cluster}{i}",
                links=[(0, f"{cluster}{j}") for j in range(1, 4) if j != i],
            )


async def sampled_nodes(page: Any) -> list[dict[str, Any]]:
    return await page.evaluate(SAMPLE_NODES_JS)


async def assert_paint(
    page: Any, color_of: Any
) -> None:
    for sample in await sampled_nodes(page):
        expected = hex_rgb(color_of(sample))
        assert matches(sample["rgb"], expected), sample


async def test_lens_repaints_live_and_is_restored_from_the_url(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    """The selector repaints in place, writes ?color=, and a reload repaints it."""
    add_two_cluster_graph(stub)
    run_id = await completed_run(stub, view_server, seed="Seed", depth=2)
    graph = await fetch_graph(view_server, run_id)
    assert len({node["communityId"] for node in graph["nodes"]}) >= 2

    await boot_view(browser_page, view_server, run_id)
    await wait_static(browser_page)
    assert "color=community" in browser_page.url
    await assert_paint(browser_page, community_color)
    names = community_names(graph)
    legend = await browser_page.locator("#legend li").all_inner_texts()
    assert [row.split("\n")[0] for row in legend] == [names[i] for i in sorted(names)]

    before = {s["node"]: (s["x"], s["y"]) for s in await sampled_nodes(browser_page)}
    await browser_page.click("#lens-level")
    await browser_page.wait_for_function("() => window.__wikigraph.getLens() === 'level'")
    await assert_paint(browser_page, lambda s: level_color(s["level"]))
    after = {s["node"]: (s["x"], s["y"]) for s in await sampled_nodes(browser_page)}
    assert after == before, "the lens switch must not re-layout"
    assert "color=level" in browser_page.url
    legend = await browser_page.locator("#legend li").all_inner_texts()
    assert [row.split("\n")[0] for row in legend] == ["Level 0", "Level 1", "Level 2"]

    await browser_page.reload()
    await browser_page.wait_for_function("() => window.__wikigraph", timeout=BOOT_TIMEOUT)
    assert await browser_page.get_attribute("#lens-level", "aria-pressed") == "true"
    # Restoring a URL must paint the selected lens, not only label it correctly.
    await assert_paint(browser_page, lambda s: level_color(s["level"]))

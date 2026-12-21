"""Ticket 25 — the browser-facing durable waiting lifecycle."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from tests.support.browser_diagnostics import GraphClickDiagnostics
from tests.support.browser import (
    BOOT_TIMEOUT,
    GRAPH_READY_JS,
    STATUS_LABEL_JS,
    view_url,
)
from tests.support.api import collect_events, create_run
from tests.support.graph import NODE_POS_JS, wait_static
from wikigraph.runs import OVERLOAD_WAITING_EVENT, RunEvent, RunStatus


def cancel_server_run(run) -> None:
    assert run.task is not None
    run.task.get_loop().call_soon_threadsafe(run.task.cancel)


async def test_browser_launch_shows_real_preview_and_reconnects_without_relaunch(
    stub, view_server, browser_page
):
    gate = stub.gate("Live preview")
    stub.add_page("Live preview", links=[(0, "Visible link")])
    browser_requests = []
    browser_page.on("request", lambda request: browser_requests.append(request))

    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Live preview")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function(
        "() => new URL(location.href).searchParams.has('run')", timeout=BOOT_TIMEOUT
    )
    # The landing may look the article up on Wikipedia; the run view never does.
    browser_requests.clear()
    run_url = browser_page.url
    await browser_page.wait_for_function(
        "() => window.__wikigraph && window.__wikigraph.graph.hasNode('Live preview')",
        timeout=BOOT_TIMEOUT,
    )
    assert await browser_page.text_content("#graph-status-label") == "Building"
    assert "you can close this tab" in await browser_page.text_content("#graph-status")
    assert not any("wikipedia.org" in request.url for request in browser_requests)

    reopened_context = await browser_page.context.browser.new_context()
    reopened = await reopened_context.new_page()
    reopened_requests = []
    reopened.on("request", lambda request: reopened_requests.append(request))
    try:
        await reopened.goto(run_url)
        await reopened.wait_for_function(
            "() => window.__wikigraph && window.__wikigraph.graph.hasNode('Live preview')",
            timeout=BOOT_TIMEOUT,
        )
        assert reopened.url.split("&", 1)[0] == run_url.split("&", 1)[0]
        assert not any(
            request.method == "POST" and request.url.endswith("/api/runs")
            for request in reopened_requests
        )
        await browser_page.close()
        gate.set()
        await reopened.wait_for_function(
            f"() => {GRAPH_READY_JS} && window.__wikigraph.graph.hasNode('Visible link')",
            timeout=BOOT_TIMEOUT,
        )
    finally:
        await reopened_context.close()


async def test_browser_retry_reuses_run_id_and_does_not_create_a_new_run(
    stub, view_server, view_store, browser_page
):
    gate = stub.gate("Resume me")
    stub.add_page("Resume me", links=[(0, "After retry")])
    run_id = await create_run(view_server, seed="Resume me", depth=1)
    run = view_store.get(run_id)
    assert run is not None and run.task is not None
    cancel_server_run(run)
    for _ in range(100):
        if (await view_server.get(f"/api/runs/{run_id}")).json()["status"] == "recoverable":
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("the server-owned run did not become recoverable")

    browser_requests = []
    browser_page.on("request", lambda request: browser_requests.append(request))
    await browser_page.goto(view_url(view_server, run_id))
    await browser_page.wait_for_function(f"() => {STATUS_LABEL_JS} === 'Interrupted'", timeout=BOOT_TIMEOUT)
    assert await browser_page.is_visible("#graph-resume")
    assert "interrupted" in (await browser_page.text_content("#graph-status")).lower()
    gate.set()
    await browser_page.click("#graph-resume")
    await browser_page.wait_for_function(
        f"() => {GRAPH_READY_JS} && window.__wikigraph.graph.hasNode('After retry')",
        timeout=BOOT_TIMEOUT,
    )
    assert not await browser_page.is_visible("#graph-resume")
    assert f"run={run_id}" in browser_page.url
    assert not any(
        request.method == "POST" and request.url.endswith("/api/runs")
        for request in browser_requests
    )
    assert any(
        request.method == "POST" and request.url.endswith(f"/api/runs/{run_id}/retry")
        for request in browser_requests
    )


@pytest.mark.parametrize(
    ("status", "label", "message", "browser_page"),
    [
        ("overload", "Waiting", "Wikimedia is busy", ()),
        ("expired", "Expired", "expired", (410,)),
    ],
    indirect=["browser_page"],
)
async def test_browser_distinguishes_non_successful_terminal_lifecycles(
    stub, view_server, view_store, browser_page, status, label, message
):
    stub.gate(f"{status} run")
    stub.add_page(f"{status} run")
    run_id = await create_run(view_server, seed=f"{status} run", depth=1)
    run = view_store.get(run_id)
    assert run is not None and run.task is not None
    cancel_server_run(run)
    for _ in range(100):
        if (await view_server.get(f"/api/runs/{run_id}")).json()["status"] == "recoverable":
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("the server-owned run did not become recoverable")
    if status == "overload":
        run.status = RunStatus.OVERLOAD_WAITING
        run.error = "Wikimedia is busy; retry later."
        run._events.clear()
        run.publish(RunEvent(OVERLOAD_WAITING_EVENT, {"error": run.error}))
    else:
        run.status = RunStatus.EXPIRED
        run.error = "This crawl run has expired."
    run._done.set()

    await browser_page.goto(view_url(view_server, run_id))
    await browser_page.wait_for_function(
        f"label => {STATUS_LABEL_JS} === label", arg=label, timeout=BOOT_TIMEOUT
    )
    assert message.lower() in (await browser_page.text_content("#graph-status")).lower()
    assert not await browser_page.is_visible("#graph-resume")


async def test_graph_fills_the_page_beside_its_details_at_any_width(
    stub, view_server, browser_page
):
    stub.add_page("Responsive graph", links=[(0, "Visible link")])
    run_id = await create_run(view_server, seed="Responsive graph", depth=1)

    await browser_page.set_viewport_size({"width": 1440, "height": 900})
    await browser_page.goto(view_url(view_server, run_id))
    await browser_page.wait_for_function(
        "() => window.__wikigraph && document.querySelector('#graph canvas')",
        timeout=BOOT_TIMEOUT,
    )
    desktop = await browser_page.evaluate("""() => {
      const graph = document.getElementById('graph-map').getBoundingClientRect();
      const details = document.getElementById('details').getBoundingClientRect();
      return {graph: {left: graph.left, right: graph.right, top: graph.top, bottom: graph.bottom},
        detailsRight: details.right, scrollWidth: document.documentElement.scrollWidth,
        scrollHeight: document.documentElement.scrollHeight, width: innerWidth, height: innerHeight};
    }""")
    # Full bleed to the right of the column, and no page scroll.
    assert desktop["graph"]["left"] >= desktop["detailsRight"]
    assert desktop["graph"]["right"] == desktop["width"]
    assert desktop["graph"]["top"] == 0 and desktop["graph"]["bottom"] == desktop["height"]
    assert desktop["scrollWidth"] == desktop["width"]
    assert desktop["scrollHeight"] == desktop["height"]

    await browser_page.set_viewport_size({"width": 390, "height": 844})
    await browser_page.wait_for_timeout(100)
    mobile = await browser_page.evaluate("""() => {
      const box = id => document.getElementById(id).getBoundingClientRect();
      return {scrollWidth: document.documentElement.scrollWidth, width: innerWidth,
        graph: box('graph-map').width, graphHeight: box('graph-map').height,
        graphTop: box('graph-map').top, statusBottom: box('graph-status').bottom,
        lensTop: box('lens').top, graphBottom: box('graph-map').bottom};
    }""")
    assert mobile["scrollWidth"] <= mobile["width"]
    assert mobile["graph"] == mobile["width"]
    assert mobile["graphHeight"] > 300
    # Title and status above the graph, the lens under it.
    assert mobile["statusBottom"] <= mobile["graphTop"]
    assert mobile["lensTop"] >= mobile["graphBottom"]


@pytest.fixture
async def graph_click_diagnostics(
    browser_page: Any, view_server: Any
) -> AsyncIterator[GraphClickDiagnostics]:
    diagnostics = GraphClickDiagnostics(Path("test-results/graph-click"))
    enabled = (
        os.environ.get("WIKIGRAPH_GRAPH_CLICK_DIAGNOSTICS") == "1"
        and view_server.base_url.host == "127.0.0.1"
    )
    await diagnostics.start(browser_page, enabled=enabled)
    try:
        yield diagnostics
    finally:
        await diagnostics.finish(browser_page, diagnostics.evidence)


async def test_clicked_article_opens_in_the_column_and_a_resize_repaints(
    stub, view_server, browser_page, graph_click_diagnostics
):
    stub.add_page("Focus graph", links=[(0, "Selected article")])
    stub.add_page("Selected article")
    run_id = await create_run(view_server, seed="Focus graph", depth=1)
    await browser_page.set_viewport_size({"width": 1280, "height": 800})
    await browser_page.goto(view_url(view_server, run_id))
    await wait_static(browser_page, "window.__wikigraph.graph.hasNode('Selected article')")
    point = await browser_page.evaluate(NODE_POS_JS, "Selected article")
    graph_click_diagnostics.evidence["click"] = point
    await browser_page.mouse.click(point["x"], point["y"])
    await browser_page.wait_for_function(
        "() => document.getElementById('selection-title').textContent === 'Selected article'",
        timeout=BOOT_TIMEOUT,
    )
    assert await browser_page.is_visible("#selection")
    await browser_page.click("#selection-close")
    assert await browser_page.is_hidden("#selection")
    assert await browser_page.evaluate("() => window.__wikigraph.getSelected()") is None

    # A static graph must still repaint when its container resizes.
    assert await browser_page.evaluate("() => window.__wikigraph.getState()") == "static"
    await browser_page.evaluate("""() => {
      window.redraws = 0;
      window.__wikigraph.sigma.on('afterRender', () => window.redraws++);
    }""")
    await browser_page.set_viewport_size({"width": 1000, "height": 700})
    await browser_page.wait_for_timeout(200)
    assert await browser_page.evaluate("() => window.redraws") > 0


async def test_building_graph_shows_levels_until_communities_exist(
    stub, view_server, browser_page
):
    gate = stub.gate("Still crawling")
    stub.add_page("Still crawling", links=[(0, "After completion")])
    stub.add_page("After completion")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Still crawling")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function(
        "() => window.__wikigraph && window.__wikigraph.graph.hasNode('Still crawling')",
        timeout=BOOT_TIMEOUT,
    )
    assert await browser_page.text_content("#graph-status-label") == "Building"
    assert await browser_page.evaluate("() => window.__wikigraph.getLens()") == "level"
    assert await browser_page.get_attribute("#lens-level", "aria-pressed") == "true"
    assert await browser_page.is_disabled("#lens-community")
    assert await browser_page.text_content("#fact-communities") == "after it finishes"
    assert (await browser_page.locator("#legend li").all_inner_texts())[0].startswith("Level 0")
    gate.set()
    await browser_page.wait_for_function(f"() => {GRAPH_READY_JS}", timeout=BOOT_TIMEOUT)
    # Complete: the lens returns to the URL's choice, the community default.
    await browser_page.wait_for_function("() => window.__wikigraph.getLens() === 'community'")
    assert await browser_page.is_enabled("#lens-community")
    assert await browser_page.get_attribute("#lens-community", "aria-pressed") == "true"
    assert "color=community" in browser_page.url


async def test_browser_failed_run_is_not_presented_as_a_graph(
    stub, view_server, view_store, browser_page
):
    stub.add_page("Failed run")
    stub.fail_links("Failed run", 500)
    run_id = await create_run(view_server, seed="Failed run", depth=1)
    assert (await collect_events(view_server, run_id))[-1]["type"] == "failed"

    await browser_page.goto(view_url(view_server, run_id))
    await browser_page.wait_for_function(f"() => {STATUS_LABEL_JS} === 'Failed'", timeout=BOOT_TIMEOUT)
    assert not await browser_page.is_visible("#graph-resume")
    assert await browser_page.evaluate("() => window.__wikigraph") is None


async def test_snapshot_poll_answered_after_completion_does_not_reopen_waiting(
    stub, view_server, browser_page
):
    gate = stub.gate("Late poll")
    stub.add_page("Late poll", links=[(0, "Final neighbour")])
    stub.add_page("Final neighbour")
    run_id = await create_run(view_server, seed="Late poll", depth=1)
    state_requests = 0
    poll_held = asyncio.Event()
    release_poll = asyncio.Event()

    async def hold_first_poll(route: Any) -> None:
        nonlocal state_requests
        state_requests += 1
        if state_requests != 2:
            await route.continue_()
            return
        # Snapshot taken while the run is still running, answered only after
        # the browser has rendered completion: a slow or reordered response.
        response = await route.fetch()
        poll_held.set()
        await release_poll.wait()
        await route.fulfill(response=response)

    await browser_page.route(f"**/api/runs/{run_id}", hold_first_poll)
    await browser_page.goto(view_url(view_server, run_id))
    await asyncio.wait_for(poll_held.wait(), BOOT_TIMEOUT / 1000)
    gate.set()
    await browser_page.wait_for_function(
        f"() => {GRAPH_READY_JS} && window.__wikigraph.graph.hasNode('Final neighbour')",
        timeout=BOOT_TIMEOUT,
    )
    release_poll.set()
    await browser_page.wait_for_timeout(500)
    assert await browser_page.text_content("#graph-status-label") == "Ready"
    assert await browser_page.evaluate("() => window.__wikigraph.graph.hasNode('Final neighbour')")

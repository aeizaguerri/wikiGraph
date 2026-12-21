"""The graph view's details column (variant 3): the graph's facts from the
API, the compact search field that opens in place of the details, and new
graphs that swap in without a page load."""

from __future__ import annotations

import json
from typing import Any

import httpx

from tests.support.api import fetch_graph
from tests.support.browser import BOOT_TIMEOUT, GRAPH_READY_JS, boot_view, completed_run
from tests.support.graph import populate
from tests.support.mediawiki import FakeMediaWiki

VIEW_JS = "() => ({view: document.getElementById('app').dataset.view, search: document.getElementById('app').dataset.search})"


async def test_details_show_the_graphs_real_counts(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=2)
    state = (await view_server.get(f"/api/runs/{run_id}")).json()
    graph = await fetch_graph(view_server, run_id)
    await boot_view(browser_page, view_server, run_id)
    await browser_page.wait_for_function(f"() => {GRAPH_READY_JS}", timeout=BOOT_TIMEOUT)

    assert await browser_page.evaluate(VIEW_JS) == {"view": "graph", "search": "collapsed"}
    assert await browser_page.text_content("#graph-title") == "Ana"
    facts = await browser_page.evaluate("""() => Object.fromEntries(
      ['crawled', 'found', 'links', 'communities', 'depth'].map(k => [k, document.getElementById('fact-' + k).textContent])
    )""")
    assert facts == {
        "crawled": str(state["crawled"]),
        "found": str(state["discovered"]),
        "links": str(len(graph["edges"])),
        "communities": str(graph["communityCount"]),
        "depth": "2",
    }
    assert await browser_page.text_content("#graph-status") == (
        f"Ready · {state['crawled']} articles crawled · {state['discovered']} found"
    )


async def test_focusing_the_field_opens_search_and_escape_brings_the_details_back(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=1)
    await browser_page.goto(str(view_server.base_url))
    recent = [
        {"title": "Ana", "lang": "es", "runId": run_id, "at": "2026-01-02T00:00:00Z"},
        {"title": "Berlin", "lang": "en", "runId": None, "at": "2026-01-01T00:00:00Z"},
    ]
    await browser_page.evaluate(
        "list => localStorage.setItem('wikigraph.recentSearches', list)", json.dumps(recent)
    )
    await boot_view(browser_page, view_server, run_id)
    assert await browser_page.get_attribute("#launch-seed", "placeholder") == "New graph from an article"
    assert not await browser_page.is_visible("#launch-submit")

    await browser_page.focus("#launch-seed")
    assert await browser_page.evaluate(VIEW_JS) == {"view": "graph", "search": "open"}
    assert not await browser_page.is_visible("#details")
    assert await browser_page.is_visible("#launch-depth")
    assert await browser_page.is_checked("#launch-depth input[value='3']")
    assert await browser_page.text_content("#launch-submit") == "Create graph"
    rows = await browser_page.eval_on_selector_all(
        "#recent-list button", "items => items.map(i => i.innerText.replace(/\\s*\\n\\s*/g, ' | '))"
    )
    assert rows == ["Ana | Español · graph created", "Berlin | English"]

    await browser_page.keyboard.press("Escape")
    assert await browser_page.evaluate(VIEW_JS) == {"view": "graph", "search": "collapsed"}
    assert await browser_page.is_visible("#details")
    assert not await browser_page.is_visible("#recent")

    # Leaving an empty field for the graph closes it too.
    await browser_page.click("#launch-seed")
    assert (await browser_page.evaluate(VIEW_JS))["search"] == "open"
    box = await browser_page.locator("#graph").bounding_box()
    assert box is not None
    await browser_page.mouse.click(box["x"] + box["width"] - 10, box["y"] + 10)
    assert (await browser_page.evaluate(VIEW_JS))["search"] == "collapsed"


async def test_a_new_graph_from_the_graph_view_swaps_in_place(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    populate(stub)
    stub.add_page("Selva", [(0, "Rosario")])
    stub.add_page("Rosario")
    first = await completed_run(stub, view_server, seed="Ana", depth=1)
    await boot_view(browser_page, view_server, first)
    await browser_page.evaluate("() => { window.__marker = 'same page'; }")

    await browser_page.click("#launch-seed")
    await browser_page.click("#launch-depth label:has-text('1')")
    await browser_page.fill("#launch-seed", "Selva")
    async with browser_page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith("/api/runs")
    ) as launched:
        await browser_page.click("#launch-submit")
    assert (await launched.value).post_data_json["depth"] == 1
    await browser_page.wait_for_function(
        "first => { const run = new URL(location.href).searchParams.get('run'); return run && run !== first; }",
        arg=first,
        timeout=BOOT_TIMEOUT,
    )
    await browser_page.wait_for_function(
        f"() => {GRAPH_READY_JS} && window.__wikigraph.graph.hasNode('Rosario')", timeout=BOOT_TIMEOUT
    )
    assert await browser_page.evaluate("() => window.__marker") == "same page"
    assert await browser_page.evaluate(VIEW_JS) == {"view": "graph", "search": "collapsed"}
    assert await browser_page.text_content("#graph-title") == "Selva"
    assert await browser_page.input_value("#launch-seed") == ""
    assert not await browser_page.evaluate("() => window.__wikigraph.graph.hasNode('Ana')")

    # Back returns to the first graph, still without a page load.
    await browser_page.go_back()
    await browser_page.wait_for_function(
        "() => document.getElementById('graph-title').textContent === 'Ana' && window.__wikigraph?.graph.hasNode('Ana')",
        timeout=BOOT_TIMEOUT,
    )
    assert await browser_page.evaluate("() => window.__marker") == "same page"


async def test_copy_link_copies_the_graphs_address(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    populate(stub)
    run_id = await completed_run(stub, view_server, seed="Ana", depth=1)
    await browser_page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    await boot_view(browser_page, view_server, run_id)
    await browser_page.click("#copy-link")
    await browser_page.wait_for_function("() => document.getElementById('copy-done').textContent === 'Copied'")
    copied = await browser_page.evaluate("() => navigator.clipboard.readText()")
    assert f"run={run_id}" in copied

"""The landing's live preview: suggestions, the graph, depth and recent searches."""

from __future__ import annotations

from typing import Any

import httpx

from tests.support.browser import BOOT_TIMEOUT
from tests.support.mediawiki import FakeMediaWiki
from tests.support.wikipedia import BrowserWikipedia

LANDING_STATE = "document.getElementById('app').dataset.state"
SHOWN_NODES = "svg.wg-graph .wg-node[aria-hidden='false']"


async def wait_state(page: Any, state: str) -> None:
    await page.wait_for_function(f"() => {LANDING_STATE} === '{state}'", timeout=BOOT_TIMEOUT)


async def recent_rows(page: Any) -> list[str]:
    return await page.eval_on_selector_all(
        "#recent-list button",
        "buttons => buttons.map(b => b.querySelector('.landing-recent-title').textContent"
        " + ' | ' + b.querySelector('.landing-recent-meta').textContent)",
    )


def berlin(wiki: BrowserWikipedia) -> None:
    wiki.add_search("es", "Berl", ["Berlín", "Berlín Este"])
    wiki.add_search("en", "Berl", ["Berlin", "Berlin Wall"])
    wiki.add_page("es", "Berlín", ["Alemania", "Spree"])
    wiki.add_page("es", "Alemania", ["Europa"])
    wiki.add_page("es", "Spree", ["Río"])
    wiki.add_page("es", "Europa", [])
    wiki.add_page("en", "Berlin", ["Germany"])
    wiki.add_page("en", "Germany", [])


async def test_suggestions_come_from_both_editions_and_picking_one_shows_its_graph(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    berlin(browser_wikipedia)
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Berl")
    await wait_state(browser_page, "suggestions")

    options = await browser_page.eval_on_selector_all(
        "#launch-suggestions [role=option]", "items => items.map(i => i.innerText.replace(/\\s*\\n\\s*/g, ' | '))"
    )
    # The reader's edition (the browser reads Spanish) comes first.
    assert options == ["Berlín | Español", "Berlín Este | Español", "Berlin | English", "Berlin Wall | English"]
    assert not await browser_page.is_visible("#launch-depth")

    await browser_page.keyboard.press("ArrowDown")
    await browser_page.keyboard.press("Enter")
    await wait_state(browser_page, "ready")

    assert await browser_page.input_value("#launch-seed") == "Berlín"
    assert await browser_page.text_content("svg.wg-graph .wg-root text") == "Berlín"
    await browser_page.wait_for_function(f"() => document.querySelectorAll(\"{SHOWN_NODES}\").length === 5")
    assert await browser_page.is_visible("#launch-depth")
    assert await browser_page.is_checked("#launch-depth input[value='3']")
    assert "es.wikipedia.org" in await browser_page.text_content("#preview-caption")


async def test_depth_hides_and_shows_rings_of_the_preview(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    berlin(browser_wikipedia)
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "https://es.wikipedia.org/wiki/Berl%C3%ADn")
    await wait_state(browser_page, "ready")
    shown = lambda: browser_page.locator(SHOWN_NODES).count()  # noqa: E731
    await browser_page.wait_for_function(f"() => document.querySelectorAll(\"{SHOWN_NODES}\").length === 5")

    await browser_page.click("#launch-depth label:has-text('1')")
    assert await shown() == 3
    assert await browser_page.text_content("#depth-help") == "The article and the articles it links to"
    await browser_page.click("#launch-depth label:has-text('2')")
    assert await shown() == 5
    await browser_page.click("#launch-depth label:has-text('3')")
    assert await shown() == 5


async def test_invalid_link_is_blocked_inline_and_clears_the_preview(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    berlin(browser_wikipedia)
    posts: list[Any] = []
    browser_page.on("request", lambda r: posts.append(r) if r.method == "POST" else None)
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "https://es.wikipedia.org/wiki/Berl%C3%ADn")
    await wait_state(browser_page, "ready")

    await browser_page.fill("#launch-seed", "https://fr.wikipedia.org/wiki/Paris")
    await wait_state(browser_page, "invalid-url")
    await browser_page.click("#launch-submit")

    assert "Not a Wikipedia article link" in await browser_page.text_content("#launch-message")
    assert await browser_page.get_attribute("#launch-seed", "aria-invalid") == "true"
    assert await browser_page.locator("svg.wg-graph .wg-node").count() == 0
    assert not await browser_page.is_visible("#launch-depth")
    assert posts == []


async def test_create_uses_the_edition_of_the_picked_suggestion(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia, stub: FakeMediaWiki
) -> None:
    berlin(browser_wikipedia)
    stub.add_page("Berlin")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Berl")
    await wait_state(browser_page, "suggestions")
    await browser_page.click("#launch-suggestions [role=option]:has-text('English') >> nth=0")
    await wait_state(browser_page, "ready")
    async with browser_page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith("/api/runs")
    ) as launched:
        await browser_page.click("#launch-submit")
    assert (await launched.value).post_data_json == {
        "seed": "Berlin", "language": "en", "depth": 3, "nodeCap": 5000,
    }


async def test_recent_searches_keep_ten_previews_newest_first(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    titles = [f"Ciudad {n}" for n in range(1, 13)]
    for title in titles:
        browser_wikipedia.add_page("es", title)
    await browser_page.goto(str(view_server.base_url))

    for title in titles:
        await browser_page.fill("#launch-seed", f"https://es.wikipedia.org/wiki/{title.replace(' ', '_')}")
        await wait_state(browser_page, "ready")

    rows = await recent_rows(browser_page)
    assert rows == [f"{title} | Español" for title in reversed(titles)][:10]
    # Older titles fade by color, never by opacity.
    styles = await browser_page.eval_on_selector_all(
        "#recent-list li",
        "items => items.map(i => [getComputedStyle(i).opacity, getComputedStyle(i.querySelector('.landing-recent-title')).color])",
    )
    assert {opacity for opacity, _ in styles} == {"1"}
    assert styles[0][1] != styles[-1][1]

    await browser_page.reload()
    assert await recent_rows(browser_page) == rows
    await browser_page.click("#recent-list button:has-text('Ciudad 5')")
    await wait_state(browser_page, "ready")
    assert await browser_page.input_value("#launch-seed") == "Ciudad 5"
    assert (await recent_rows(browser_page))[0] == "Ciudad 5 | Español"


async def test_a_created_graph_reopens_from_recent_searches(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia, stub: FakeMediaWiki
) -> None:
    browser_wikipedia.add_page("es", "Historia", ["Tiempo"])
    browser_wikipedia.add_page("es", "Tiempo")
    stub.add_page("Historia")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "https://es.wikipedia.org/wiki/Historia")
    await wait_state(browser_page, "ready")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function("() => new URL(location.href).searchParams.has('run')", timeout=BOOT_TIMEOUT)
    run_id = await browser_page.evaluate("() => new URL(location.href).searchParams.get('run')")

    await browser_page.goto(str(view_server.base_url))
    assert await recent_rows(browser_page) == ["Historia | Español · graph created"]
    await browser_page.click("#recent-list button")
    await browser_page.wait_for_function(
        "(id) => new URL(location.href).searchParams.get('run') === id", arg=run_id, timeout=BOOT_TIMEOUT
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('app').dataset.view === 'graph' && window.__wikigraph?.graph.hasNode('Historia')",
        timeout=BOOT_TIMEOUT,
    )
    assert await browser_page.text_content("#graph-title") == "Historia"

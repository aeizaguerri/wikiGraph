"""Browser regression coverage for the landing's launch flow."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.support.browser import BOOT_TIMEOUT
from tests.support.mediawiki import FakeMediaWiki
from tests.support.wikipedia import BrowserWikipedia


async def test_landing_creates_a_graph_with_defaults_even_when_wikipedia_is_unreachable(
    browser_page: Any, view_server: httpx.AsyncClient, stub: FakeMediaWiki
) -> None:
    # browser_wikipedia answers nothing, so every preview lookup fails.
    stub.add_page("Apache Spark")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.wait_for_function("() => !document.getElementById('landing-view').hidden")

    assert await browser_page.is_visible("#launch-seed")
    assert await browser_page.input_value("#launch-seed") == ""
    assert await browser_page.get_attribute("#launch-seed", "placeholder") == "Title or link"
    assert await browser_page.text_content("#launch-submit") == "Create graph"
    assert await browser_page.locator("#launch-edition").count() == 0
    assert not await browser_page.is_visible("#launch-depth")
    assert not await browser_page.is_visible("#recent")
    await browser_page.fill("#launch-seed", "Apache Spark")
    await browser_page.wait_for_function("() => document.getElementById('landing-view').dataset.state === 'network-error'")
    async with browser_page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith("/api/runs")
    ) as launched:
        await browser_page.click("#launch-submit")
    assert (await launched.value).post_data_json == {
        "seed": "Apache Spark", "language": "es", "depth": 3, "nodeCap": 5000,
    }


@pytest.mark.parametrize("browser_page", [(404,)], indirect=True)
async def test_variant_c_invalid_seed_error_recovers_inline(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    stub.add_missing("Inexistente")
    stub.add_page("Historia")
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Inexistente")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function("() => document.getElementById('launch-error').textContent.length > 0", timeout=BOOT_TIMEOUT)
    assert await browser_page.is_visible("#landing-view")
    await browser_page.fill("#launch-seed", "Historia")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function("() => new URL(location.href).searchParams.has('run')", timeout=BOOT_TIMEOUT)
    await browser_page.wait_for_function("() => window.__wikigraph && window.__wikigraph.graph.hasNode('Historia')", timeout=BOOT_TIMEOUT)


async def test_variant_c_mid_crawl_failure_is_visible_without_graph_or_retry(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any
) -> None:
    stub.add_page("Historia")
    stub.fail_links("Historia", 500)
    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "Historia")
    await browser_page.click("#launch-submit")
    await browser_page.wait_for_function("() => document.getElementById('run-state').textContent.includes('failed')", timeout=BOOT_TIMEOUT)
    assert await browser_page.is_visible("#run-waiting")
    assert not await browser_page.is_visible("#run-retry")
    assert await browser_page.locator("#run-orbit").count() == 0
    assert await browser_page.text_content("#run-badge") == "Needs attention"
    assert "failed" in (await browser_page.text_content("#run-state")).lower()
    assert await browser_page.locator("#run-crawled").count() == 1
    assert await browser_page.locator("#run-discovered").count() == 1
    assert await browser_page.text_content("#run-detail") == "This run failed and did not produce a completed Graph."


async def test_variant_c_real_run_uses_live_graph_preview_and_same_run_url(
    stub: FakeMediaWiki, view_server: httpx.AsyncClient, browser_page: Any,
    browser_wikipedia: BrowserWikipedia,
) -> None:
    gate = stub.gate("Selva")
    stub.add_page("Selva", [(0, "Rosario")])
    stub.add_page("Rosario")
    browser_wikipedia.add_page("es", "Selva", ["Rosario"])
    browser_wikipedia.add_page("es", "Rosario")

    await browser_page.goto(str(view_server.base_url))
    await browser_page.fill("#launch-seed", "https://es.wikipedia.org/wiki/Selva")
    await browser_page.click("#launch-depth label:has-text('1')")
    async with browser_page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith("/api/runs")
    ) as launched:
        await browser_page.click("#launch-submit")
    assert (await launched.value).post_data_json["depth"] == 1
    await browser_page.wait_for_function("() => new URL(location.href).searchParams.has('run')", timeout=BOOT_TIMEOUT)
    run_id = await browser_page.evaluate("() => new URL(location.href).searchParams.get('run')")
    await browser_page.wait_for_function("() => window.__wikigraph && window.__wikigraph.graph.hasNode('Selva')", timeout=BOOT_TIMEOUT)
    assert await browser_page.is_visible("#run-view")
    assert "Building your Graph" in await browser_page.text_content("#run-state")
    assert await browser_page.text_content("#run-detail") == "You can leave this tab. The server keeps the run alive."
    assert await browser_page.locator("#run-orbit").count() == 0
    assert await browser_page.text_content("#run-badge") == "Live"
    assert await browser_page.text_content("#run-crawled") == "0"
    assert await browser_page.text_content("#run-discovered") == "1"
    assert await browser_page.locator("#launch-chip").count() == 0

    gate.set()
    await browser_page.wait_for_function("() => document.getElementById('run-waiting').hidden && window.__wikigraph.graph.hasNode('Rosario')", timeout=BOOT_TIMEOUT)
    assert f"run={run_id}" in browser_page.url
    assert await browser_page.locator("#run-orbit").count() == 0
    assert await browser_page.text_content("#run-badge") == "Ready"
    assert int(await browser_page.text_content("#run-crawled")) > 0
    assert int(await browser_page.text_content("#run-discovered")) >= int(await browser_page.text_content("#run-crawled"))


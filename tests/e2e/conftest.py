from __future__ import annotations

import asyncio
import os
import re
import socket
import threading
from collections.abc import AsyncIterator, Callable, Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from tests.support.browser import boot_view, completed_run, view_url
from tests.support.mediawiki import FakeMediaWiki
from tests.support.wikipedia import BROWSER_FONTS, BROWSER_WIKIPEDIA, BrowserWikipedia, is_outside_request
from wikigraph.app import STATIC_DIR, create_app
from wikigraph.runs import InMemoryCrawlRunStore

VIEW_ENTRY = STATIC_DIR / "index.html"
TRACE_DIR = Path("test-results/playwright")
CALL_FAILED = pytest.StashKey[bool]()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep every ``index % total == shard - 1`` test when WIKIGRAPH_E2E_SHARD=shard/total."""
    shard = os.environ.get("WIKIGRAPH_E2E_SHARD")
    if not shard:
        return
    index, total = (int(part) for part in shard.split("/"))
    assert 1 <= index <= total, f"invalid WIKIGRAPH_E2E_SHARD={shard}"
    e2e = sorted((item for item in items if "tests/e2e/" in item.nodeid), key=lambda item: item.nodeid)
    skipped = {item.nodeid for position, item in enumerate(e2e) if position % total != index - 1}
    config.hook.pytest_deselected(items=[item for item in items if item.nodeid in skipped])
    items[:] = [item for item in items if item.nodeid not in skipped]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, Any, Any]:
    report = yield
    if report.when == "call":
        item.stash[CALL_FAILED] = report.failed
    return report


def console_errors(bucket: list[str]) -> Callable[[Any], None]:
    def handler(message: Any) -> None:
        # A browser request to Wikipedia or the font host that the test did
        # not answer is aborted on purpose; Chromium logs it as an error.
        if message.type == "error" and not is_outside_request(message.location.get("url", "")):
            bucket.append(message.text)

    return handler


@pytest.fixture
async def view_server(
    stub: FakeMediaWiki, free_port: int, view_store: InMemoryCrawlRunStore
) -> AsyncIterator[httpx.AsyncClient]:
    """The real FastAPI app on a real port, MediaWiki transport stubbed."""
    if not VIEW_ENTRY.is_file():
        pytest.skip("view not built: run `npm run build` in frontend/")
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(mediawiki_transport=stub.transport, run_store=view_store),
            host="127.0.0.1", port=free_port, log_level="error",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(500):
        if server.started:
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("the FastAPI server never finished starting")
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{free_port}") as client:
            yield client
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture
def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def view_store() -> InMemoryCrawlRunStore:
    return InMemoryCrawlRunStore()


@pytest.fixture
def browser_wikipedia() -> BrowserWikipedia:
    return BrowserWikipedia()


@pytest.fixture
async def browser_page(
    request: pytest.FixtureRequest, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> AsyncIterator[Any]:
    """Chromium page that fails teardown on unexpected browser errors.

    The browser reads Spanish first, and never reaches the internet: Wikipedia
    answers come from ``browser_wikipedia`` and everything else outside is
    aborted.
    """
    expected_statuses = getattr(request, "param", ())
    playwright = pytest.importorskip("playwright.async_api")
    page_errors: list[str] = []
    driver = await playwright.async_playwright().start()
    browser = await driver.chromium.launch()
    context = await browser.new_context(locale="es-ES")
    await context.route(BROWSER_WIKIPEDIA, browser_wikipedia.route)
    for fonts in BROWSER_FONTS:
        await context.route(fonts, lambda route: route.abort())
    page = await context.new_page()
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.on("console", console_errors(page_errors))
    await page.context.tracing.start(screenshots=True, snapshots=True)
    yield page
    # A test that closed its page also closed the page's context and trace.
    if not page.is_closed():
        trace = None
        if request.node.stash.get(CALL_FAILED, False):
            # Keep the evidence of a failure: a trace (`playwright show-trace`) and the last frame.
            TRACE_DIR.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^\w.-]+", "_", request.node.nodeid)
            await page.screenshot(path=TRACE_DIR / f"{name}.png")
            trace = TRACE_DIR / f"{name}.zip"
        await page.context.tracing.stop(path=trace)
    await page.close()
    await context.close()
    await browser.close()
    await driver.stop()
    unexpected = [
        message for message in page_errors
        if not any(f"status of {status} " in message for status in expected_statuses)
    ]
    assert unexpected == [], f"the view produced errors: {page_errors}"

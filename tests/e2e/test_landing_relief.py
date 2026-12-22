"""The landing's ambient relief graph: growth, caption, pause and reduced motion."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.support.browser import BOOT_TIMEOUT
from tests.support.wikipedia import BrowserWikipedia

ROOT = Path(__file__).resolve().parents[2]
RELIEF_ES = ROOT / "frontend/src/relief-links/es.json"
MODE_JS = "(mode) => document.querySelector('.relief')?.dataset.mode === mode"
CAPTION_READY_JS = """() => {
  const caption = document.getElementById('relief-caption');
  const seed = document.getElementById('relief-seed');
  return caption && !caption.hidden && seed && seed.textContent.length > 0;
}"""
INK_JS = """() => {
  const canvas = document.querySelector('.relief canvas');
  if (!canvas || !canvas.width) return 0;
  const data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
  let count = 0;
  for (let i = 3; i < data.length; i += 16) if (data[i]) count++;
  return count;
}"""
SNAPSHOT_JS = "() => document.querySelector('.relief canvas').toDataURL()"
SEED_POINT_JS = """() => {
  const canvas = document.querySelector('.relief canvas');
  const rect = canvas.getBoundingClientRect();
  const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
  let sx = 0, sy = 0, n = 0;
  for (let y = 0; y < canvas.height; y++) {
    for (let x = 0; x < canvas.width; x++) {
      const i = (y * canvas.width + x) * 4;
      if (pixels[i] > 150 && pixels[i + 1] < 100 && pixels[i + 2] > 80 && pixels[i + 3] > 200) {
        sx += x; sy += y; n++;
      }
    }
  }
  if (!n) return null;
  return {
    x: rect.left + (sx / n) * (rect.width / canvas.width),
    y: rect.top + (sy / n) * (rect.height / canvas.height),
    centerX: rect.left + rect.width / 2,
    centerY: rect.top + rect.height / 2,
  };
}"""


async def wait_mode(page: Any, mode: str) -> None:
    await page.wait_for_function(MODE_JS, arg=mode, timeout=BOOT_TIMEOUT)


async def wait_caption(page: Any) -> None:
    await page.wait_for_function(CAPTION_READY_JS, timeout=BOOT_TIMEOUT)


async def wait_ink(page: Any) -> None:
    await page.wait_for_function(f"() => ({INK_JS})() > 0", timeout=BOOT_TIMEOUT)


def seed_titles() -> set[str]:
    data = json.loads(RELIEF_ES.read_text(encoding="utf-8"))
    return {data["titles"][index] for index in data["seeds"]}


async def test_caption_seed_button_preview_and_modes(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    await browser_page.goto(str(view_server.base_url))
    await wait_caption(browser_page)
    title = await browser_page.text_content("#relief-seed")
    assert title in seed_titles()
    assert await browser_page.text_content("#relief-edition") == "Spanish"
    await wait_mode(browser_page, "full")

    browser_wikipedia.add_page("es", title, [])
    await browser_page.click("#relief-seed")
    await browser_page.wait_for_function(
        "() => document.getElementById('app').dataset.state === 'ready'", timeout=BOOT_TIMEOUT
    )
    assert await browser_page.input_value("#launch-seed") == title
    assert await browser_page.text_content("svg.wg-graph .wg-root text") == title
    await wait_mode(browser_page, "off")

    await browser_page.fill("#launch-seed", "")
    await wait_mode(browser_page, "full")
    await browser_page.fill("#launch-seed", "zzz")
    await wait_mode(browser_page, "quiet")


async def test_pause_stops_the_canvas_and_resume_restarts_it(
    browser_page: Any, view_server: httpx.AsyncClient
) -> None:
    await browser_page.goto(str(view_server.base_url))
    await wait_caption(browser_page)
    await wait_ink(browser_page)
    await browser_page.click("#relief-pause")
    await browser_page.wait_for_timeout(120)
    paused = await browser_page.evaluate(SNAPSHOT_JS)
    await browser_page.wait_for_timeout(400)
    assert await browser_page.evaluate(SNAPSHOT_JS) == paused

    assert await browser_page.text_content("#relief-pause") == "Resume"
    await browser_page.click("#relief-pause")
    await browser_page.wait_for_timeout(300)
    assert await browser_page.evaluate(SNAPSHOT_JS) != paused
    assert await browser_page.text_content("#relief-pause") == "Pause"


async def test_reduced_motion_draws_static_relief_and_centre_click_picks_the_seed(
    browser_page: Any, view_server: httpx.AsyncClient, browser_wikipedia: BrowserWikipedia
) -> None:
    await browser_page.emulate_media(reduced_motion="reduce")
    await browser_page.goto(str(view_server.base_url))
    await wait_caption(browser_page)
    await wait_mode(browser_page, "full")
    await wait_ink(browser_page)
    assert not await browser_page.is_visible("#relief-pause")

    still = await browser_page.evaluate(SNAPSHOT_JS)
    await browser_page.wait_for_timeout(400)
    assert await browser_page.evaluate(SNAPSHOT_JS) == still

    title = await browser_page.text_content("#relief-seed")
    browser_wikipedia.add_page("es", title, [])
    seed = await browser_page.evaluate(SEED_POINT_JS)
    assert seed is not None
    assert abs(seed["x"] - seed["centerX"]) < 120
    assert abs(seed["y"] - seed["centerY"]) < 120
    await browser_page.mouse.click(seed["x"], seed["y"])
    await browser_page.wait_for_function(
        "() => document.getElementById('app').dataset.state === 'ready'", timeout=BOOT_TIMEOUT
    )
    assert await browser_page.input_value("#launch-seed") == title
    assert await browser_page.text_content("svg.wg-graph .wg-root text") == title
    await wait_mode(browser_page, "off")


async def test_reduced_motion_keeps_the_seed_centred_when_the_window_shrinks(
    browser_page: Any, view_server: httpx.AsyncClient
) -> None:
    await browser_page.emulate_media(reduced_motion="reduce")
    await browser_page.set_viewport_size({"width": 1440, "height": 900})
    await browser_page.goto(str(view_server.base_url))
    await wait_caption(browser_page)
    await wait_ink(browser_page)
    await browser_page.set_viewport_size({"width": 800, "height": 600})
    await browser_page.wait_for_timeout(300)
    seed = await browser_page.evaluate(SEED_POINT_JS)
    assert abs(seed["x"] - seed["centerX"]) < 120
    assert abs(seed["y"] - seed["centerY"]) < 120


@pytest.mark.parametrize("browser_page", [(404,)], indirect=True)
async def test_only_the_landing_downloads_the_relief_links(
    browser_page: Any, view_server: httpx.AsyncClient
) -> None:
    chunk = next((ROOT / "src/wikigraph/static/assets").glob("es-*.js")).name
    requests: list[str] = []
    browser_page.on("request", lambda request: requests.append(request.url))
    await browser_page.goto(f"{view_server.base_url}/?run=missing")
    await browser_page.wait_for_function("() => document.getElementById('app').dataset.view === 'graph'", timeout=BOOT_TIMEOUT)
    await browser_page.wait_for_timeout(300)
    assert not any(chunk in url for url in requests)

    await browser_page.goto(str(view_server.base_url))
    await wait_caption(browser_page)
    assert any(chunk in url for url in requests)

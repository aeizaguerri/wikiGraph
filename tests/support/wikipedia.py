"""Wikipedia as the browser sees it, for the landing preview.

The landing page calls ``https://{es,en}.wikipedia.org/w/api.php`` straight
from the browser. Browser tests route those requests here so none reaches the
internet: a request with a canned answer is fulfilled, any other is aborted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

BROWSER_WIKIPEDIA = "https://*.wikipedia.org/**"
# Web fonts are the page's other outside request.
BROWSER_FONTS = ("https://fonts.googleapis.com/**", "https://fonts.gstatic.com/**")


@dataclass
class BrowserWikipedia:
    """Canned opensearch and lead-section answers, keyed by edition."""

    searches: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    pages: dict[tuple[str, str], list[str]] = field(default_factory=dict)

    def add_search(self, lang: str, query: str, titles: list[str]) -> None:
        self.searches[(lang, query)] = titles

    def add_page(self, lang: str, title: str, links: list[str] | None = None) -> None:
        self.pages[(lang, title)] = links or []

    def answer(self, url: str) -> Any | None:
        parsed = urlparse(url)
        lang = parsed.hostname.split(".")[0]
        params = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        if params.get("action") == "opensearch":
            titles = self.searches.get((lang, params["search"]))
            return None if titles is None else [params["search"], titles, [], []]
        if params.get("action") == "parse":
            links = self.pages.get((lang, params["page"]))
            if links is None:
                return None
            anchors = " ".join(f'<a href="/wiki/{quote(link.replace(" ", "_"))}">{link}</a>' for link in links)
            return {"parse": {"title": params["page"], "text": f'<div class="mw-parser-output"><p>{anchors}</p></div>'}}
        return None

    async def route(self, route: Any) -> None:
        body = self.answer(route.request.url)
        if body is None:
            await route.abort()
            return
        await route.fulfill(
            status=200,
            content_type="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
            body=json.dumps(body),
        )


def is_outside_request(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host.endswith(".wikipedia.org") or host in {"fonts.googleapis.com", "fonts.gstatic.com"}

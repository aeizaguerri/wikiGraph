"""Time one real Wikipedia crawl through the production governor.

Usage: WIKIGRAPH_USER_AGENT='name/1.0 (contact)' uv run python scripts/bench_crawl.py \
    SEED LANGUAGE DEPTH NODE_CAP OUT.json

Prints a JSON summary (wall seconds, upstream requests by kind, non-200 responses,
graph size) and writes the summary plus the sorted graph to OUT.json, so two code
versions can be compared for identical output. Point PYTHONPATH at another
checkout's `src` to benchmark that version.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import Counter

import httpx

from wikigraph.crawler import CrawlRequest, Crawler
from wikigraph.governor import GlobalWikimediaGovernor


class CountingTransport(httpx.AsyncHTTPTransport):
    def __init__(self) -> None:
        super().__init__()
        self.kinds: Counter[str] = Counter()
        self.statuses: Counter[int] = Counter()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if "generator" in params:
            kind = "link-targets"
        elif params.get("prop") == "links":
            kind = "links"
        else:
            kind = "titles"
        self.kinds[kind] += 1
        response = await super().handle_async_request(request)
        self.statuses[response.status_code] += 1
        return response


async def main(seed: str, language: str, depth: int, node_cap: int, out: str) -> None:
    transport = CountingTransport()
    governor = GlobalWikimediaGovernor()
    crawler = Crawler(
        CrawlRequest(seed, depth, language, node_cap),
        transport=transport,
        governor=governor,
    )
    started = time.monotonic()
    result = await crawler.crawl()
    seconds = time.monotonic() - started
    await governor.shutdown()
    summary = {
        "seconds": round(seconds, 2),
        "requests": sum(transport.kinds.values()),
        "kinds": dict(transport.kinds),
        "non_200": sum(n for status, n in transport.statuses.items() if status != 200),
        "nodes": len(result.nodes),
        "edges": len(result.edges),
        "crawled": result.crawled,
        "truncated": result.truncated,
    }
    print(json.dumps(summary))
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "summary": summary,
                "nodes": sorted([node.title, node.level] for node in result.nodes),
                "edges": sorted([edge.source, edge.target] for edge in result.edges),
            },
            handle,
            ensure_ascii=False,
        )


if __name__ == "__main__":
    seed, language, depth, node_cap, out = sys.argv[1:6]
    asyncio.run(main(seed, language, int(depth), int(node_cap), out))

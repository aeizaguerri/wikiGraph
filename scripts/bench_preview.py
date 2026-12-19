"""Measure the CPU one /api/runs/{id}/preview request costs at the node cap.

The stub store hands the endpoint the same work the Supabase store does on
every request (decode the checkpoint row, rebuild the snapshot), so the timing
covers decode, response building and serialization, without the network.

    uv run python scripts/bench_preview.py [--nodes 5000] [--edges 15000]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time

import httpx

from wikigraph.app import create_app
from wikigraph.crawler import CrawlRequest
from wikigraph.runs import (
    InMemoryCrawlRunStore,
    RunPreviewSnapshot,
    RunProgressSnapshot,
    RunStateSnapshot,
    RunStatus,
    _checkpoint_snapshot_from_json,
)

RUN_ID = "00000000-0000-0000-0000-000000000001"


def checkpoint_bytes(nodes: int, edges: int) -> bytes:
    titles = [f"Article title number {i} (disambiguation)" for i in range(nodes)]
    return json.dumps({
        "level": 2, "frontier": titles[:50], "batch_start": 0,
        "next_frontier": titles[50:100], "current_batch": titles[:50],
        "continuation": None, "truncated": False, "crawled": nodes // 10,
        "recent": titles[:5],
        "nodes": [{"title": t, "level": min(i, 2), "is_seed": i == 0} for i, t in enumerate(titles)],
        "edges": [{"source": titles[i % nodes], "target": titles[(i * 7 + 1) % nodes]} for i in range(edges)],
    }).encode()


class StubStore(InMemoryCrawlRunStore):
    def __init__(self, row: bytes) -> None:
        super().__init__()
        self._row = row
        self._state = RunStateSnapshot(
            id=RUN_ID, request=CrawlRequest("Seed", 2, "en", 5000),
            status=RunStatus.RUNNING,
            progress=RunProgressSnapshot(500, 5000, 2, ()),
            error=None, retry_state=None, expires_at=None,
        )

    async def get_preview(self, run_id: str) -> RunPreviewSnapshot | None:
        row = await asyncio.to_thread(json.loads, self._row)
        checkpoint = await asyncio.to_thread(_checkpoint_snapshot_from_json, row)
        return RunPreviewSnapshot(self._state, checkpoint, None, None)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--nodes", type=int, default=5000)
    parser.add_argument("--edges", type=int, default=15000)
    parser.add_argument("--requests", type=int, default=20)
    args = parser.parse_args()
    row = checkpoint_bytes(args.nodes, args.edges)
    app = create_app(run_store=StubStore(row), production=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bench") as client:
        timings = []
        for _ in range(args.requests + 2):
            start = time.process_time()
            response = await client.get(f"/api/runs/{RUN_ID}/preview")
            timings.append(time.process_time() - start)
            response.raise_for_status()
        timings = timings[2:]
    median = statistics.median(timings)
    print(f"checkpoint row: {len(row) / 1e6:.2f} MB, response: {len(response.content) / 1e6:.2f} MB")
    print(f"CPU per preview: median {median * 1000:.0f} ms, max {max(timings) * 1000:.0f} ms")
    print(f"at Render free 0.15 vCPU: ~{median / 0.15:.2f} s of wall time per preview")


if __name__ == "__main__":
    asyncio.run(main())

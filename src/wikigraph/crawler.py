"""Crawl run engine: breadth-first walk over Article links, bounded by the Node cap."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from wikigraph.mediawiki import (
    ARTICLE_LINK_BATCH_SIZE,
    ArticleLink,
    LinkTargets,
    MediaWikiClient,
)
from wikigraph.governor import DEFAULT_GOVERNOR, GlobalWikimediaGovernor
from wikigraph.titles import clean_title
from wikigraph.response_cache import InMemoryResponseCache, ResponseCache

DEFAULT_NODE_CAP = 5000
RECENT_FEED_SIZE = 10
ARTICLE_NAMESPACE = 0


@dataclass(frozen=True)
class CrawlRequest:
    seed: str
    depth: int
    language: str
    node_cap: int = DEFAULT_NODE_CAP


@dataclass(frozen=True)
class GraphNode:
    title: str
    level: int
    is_seed: bool


@dataclass(frozen=True)
class GraphEdge:
    source: str
    target: str


@dataclass(frozen=True)
class Progress:
    crawled: int
    discovered: int
    level: int
    recent: list[str]


@dataclass
class CrawlResult:
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool
    crawled: int
    discovered: int


@dataclass(frozen=True)
class CrawlCheckpoint:
    """Durable boundary for resuming a crawl without publishing a Graph."""

    level: int
    frontier: list[str]
    batch_start: int
    next_frontier: list[str]
    current_batch: list[str]
    continuation: str | None
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool
    crawled: int
    recent: list[str]


class Crawler:
    """Walks the graph level by level; each Article is crawled exactly once."""

    def __init__(
        self,
        request: CrawlRequest,
        transport: httpx.AsyncBaseTransport | None = None,
        on_progress: Callable[[Progress], Awaitable[None]] | None = None,
        governor: GlobalWikimediaGovernor = DEFAULT_GOVERNOR,
        owner: str | None = None,
        checkpoint: CrawlCheckpoint | None = None,
        on_checkpoint: Callable[[CrawlCheckpoint], Awaitable[None]] | None = None,
        cache: ResponseCache | None = None,
    ) -> None:
        self._request = request
        self._transport = transport
        self._on_progress = on_progress
        self._governor = governor
        self._owner = owner or request.seed
        self._checkpoint = checkpoint
        self._on_checkpoint = on_checkpoint
        self._cache = cache if cache is not None else InMemoryResponseCache()

    async def crawl(self) -> CrawlResult:
        client = MediaWikiClient(
            self._request.language,
            transport=self._transport,
            governor=self._governor,
            owner=self._owner,
            cache=self._cache,
            clock=self._governor.clock,
        )
        try:
            return await self._crawl(client)
        finally:
            await client.aclose()

    async def _crawl(self, client: MediaWikiClient) -> CrawlResult:
        checkpoint = self._checkpoint
        nodes: dict[str, GraphNode] = (
            {node.title: node for node in checkpoint.nodes} if checkpoint else {}
        )
        edges: list[GraphEdge] = list(checkpoint.edges) if checkpoint else []
        seen_edges: set[tuple[str, str]] = set()
        truncated = checkpoint.truncated if checkpoint else False
        crawled = checkpoint.crawled if checkpoint else 0
        recent: deque[str] = deque(
            checkpoint.recent if checkpoint else [], maxlen=RECENT_FEED_SIZE
        )
        seed = self._request.seed
        if not checkpoint:
            nodes[seed] = GraphNode(seed, 0, True)
        frontier = checkpoint.frontier if checkpoint else [seed]
        start_at = checkpoint.batch_start if checkpoint else 0
        next_frontier = checkpoint.next_frontier if checkpoint else []
        first_level = checkpoint.level if checkpoint else 1

        for level in range(first_level, self._request.depth + 1):
            if truncated or not frontier:
                break
            if level != first_level:
                start_at = 0
                next_frontier = []
            starts = range(start_at, len(frontier), ARTICLE_LINK_BATCH_SIZE)
            batches = [frontier[start : start + ARTICLE_LINK_BATCH_SIZE] for start in starts]
            pending = _acquire(client, batches[0]) if batches else None
            try:
                for index, (start, source_batch) in enumerate(zip(starts, batches)):
                    assert pending is not None
                    links_by_source, targets = await pending
                    pending = (
                        _acquire(client, batches[index + 1])
                        if index + 1 < len(batches)
                        else None
                    )
                    candidates: list[tuple[str, str]] = []
                    for crawled_title in source_batch:
                        crawled += 1
                        recent.append(crawled_title)
                        candidates.extend(
                            (crawled_title, cleaned)
                            for link in links_by_source[crawled_title]
                            if link.namespace == ARTICLE_NAMESPACE
                            and (cleaned := clean_title(link.title))
                        )
                    # Publish acquisition progress before redirect resolution, which
                    # may wait behind the same deployment-wide request budget.
                    await self._emit_progress(crawled, len(nodes), level, recent)
                    if candidates:
                        truncated |= await self._discover(
                            client,
                            targets,
                            candidates,
                            level,
                            nodes,
                            edges,
                            seen_edges,
                            next_frontier,
                        )
                    await self._emit_progress(crawled, len(nodes), level, recent)
                    await self._emit_checkpoint(
                        CrawlCheckpoint(
                            level=level,
                            frontier=list(frontier),
                            batch_start=start + len(source_batch),
                            next_frontier=list(next_frontier),
                            current_batch=list(source_batch),
                            continuation=None,
                            nodes=list(nodes.values()),
                            edges=list(edges),
                            truncated=truncated,
                            crawled=crawled,
                            recent=list(recent),
                        )
                    )
                    if truncated:
                        break
            finally:
                if pending is not None:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
            frontier = next_frontier

        return CrawlResult(
            nodes=list(nodes.values()),
            edges=edges,
            truncated=truncated,
            crawled=crawled,
            discovered=len(nodes),
        )

    async def _discover(
        self,
        client: MediaWikiClient,
        targets: LinkTargets,
        candidates: list[tuple[str, str]],
        level: int,
        nodes: dict[str, GraphNode],
        edges: list[GraphEdge],
        seen_edges: set[tuple[str, str]],
        next_frontier: list[str],
    ) -> bool:
        """Canonicalize candidates and grow the graph. Returns True if truncated."""
        unique_titles = list(dict.fromkeys(title for _, title in candidates))
        resolved = await client.resolve_link_targets(targets, unique_titles)
        truncated = False
        for source, title in candidates:
            resolution = resolved[title]
            if resolution.missing or resolution.namespace != ARTICLE_NAMESPACE:
                continue
            target = resolution.title
            if target == source:
                continue
            if target not in nodes:
                if len(nodes) >= self._request.node_cap:
                    truncated = True
                    continue
                nodes[target] = GraphNode(target, level, False)
                next_frontier.append(target)
            edge = (source, target)
            if edge not in seen_edges:
                seen_edges.add(edge)
                edges.append(GraphEdge(source, target))
        return truncated

    async def _emit_checkpoint(self, checkpoint: CrawlCheckpoint) -> None:
        if self._on_checkpoint is not None:
            await self._on_checkpoint(checkpoint)

    async def _emit_progress(
        self, crawled: int, discovered: int, level: int, recent: deque[str]
    ) -> None:
        if self._on_progress is not None:
            await self._on_progress(
                Progress(crawled, discovered, level, list(recent))
            )


def _acquire(
    client: MediaWikiClient, sources: list[str]
) -> asyncio.Future[tuple[dict[str, list[ArticleLink]], LinkTargets]]:
    """Start fetching a batch's links and resolved targets concurrently."""
    return asyncio.gather(client.article_links_batch(sources), client.link_targets(sources))

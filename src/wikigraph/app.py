"""FastAPI app: run creation, SSE progress, Graph delivery, and the static UI."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NoReturn

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from starlette.responses import Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from wikigraph.crawler import DEFAULT_NODE_CAP, CrawlRequest
from wikigraph.governor import DEFAULT_GOVERNOR, GlobalWikimediaGovernor
from wikigraph.mediawiki import MediaWikiClient
from wikigraph.runs import (
    CrawlRunHandle,
    CrawlRunStore,
    InMemoryCrawlRunStore,
    RunCheckpointSnapshot,
    RunCompletedGraphSnapshot,
    RunCommunitySnapshot,
    RunGraphSnapshot,
    RunEvent,
    RunStateSnapshot,
    LaunchAdmissionDecision,
    LaunchAdmissionStore,
    PersistenceError,
    RunStatus,
    SupabaseCrawlRunStore,
    public_event,
    public_run_error,
    TERMINAL_EVENT_TYPES,
)
from wikigraph.seed import SeedError, parse_seed

STATIC_DIR = Path(__file__).parent / "static"
SSE_HEARTBEAT_SECONDS = 15.0
LAUNCH_WINDOW_SECONDS = 60.0
QUOTA_WINDOW_SECONDS = 24 * 60 * 60
RETENTION_CLEANUP_INTERVAL_SECONDS = 15 * 60
OPERATOR_CANCEL_TOKEN_ENV = "WIKIGRAPH_OPERATOR_CANCEL_TOKEN"
OPERATOR_CANCEL_TOKEN_MIN_LENGTH = 32
logger = logging.getLogger(__name__)


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class CreateRunBody(CamelModel):
    seed: str = Field(min_length=1)
    depth: int = Field(default=1, ge=1, le=3)
    language: Literal["es", "en"] = "es"
    node_cap: int = Field(default=DEFAULT_NODE_CAP, ge=1, le=5000)


class RunCreated(CamelModel):
    run_id: str


class GraphNodeOut(CamelModel):
    title: str
    level: int
    is_seed: bool
    community_id: int


class GraphEdgeOut(CamelModel):
    source: str
    target: str


class GraphOut(CamelModel):
    run_id: str
    seed: str
    language: str
    depth: int
    truncated: bool
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]
    crawled: int
    discovered: int
    community_count: int
    modularity: float


class RunStateOut(CamelModel):
    run_id: str
    seed: str
    language: str
    depth: int
    node_cap: int
    status: str
    crawled: int
    discovered: int
    current_depth: int
    recent: list[str]
    error: str | None = None
    retry_after: float | None = None


class PreviewOut(GraphOut):
    complete: bool


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status, detail={"error": {"code": code, "message": message}}
    )


@dataclass(frozen=True)
class LaunchLimits:
    """Limits on accepted Crawl launches, separate from MediaWiki accounting."""

    per_ip_per_minute: int = 5
    deployment_per_minute: int = 30
    per_ip_per_day: int = 50
    max_ip_keys: int = 10_000
    run_attempt_quota: int = 120

    @classmethod
    def from_environment(cls) -> "LaunchLimits":
        return cls(
            per_ip_per_minute=_positive_setting("WIKIGRAPH_LAUNCHES_PER_IP", 5),
            deployment_per_minute=_positive_setting("WIKIGRAPH_LAUNCHES_PER_MINUTE", 30),
            per_ip_per_day=_positive_setting("WIKIGRAPH_LAUNCH_QUOTA", 50),
            max_ip_keys=_positive_setting("WIKIGRAPH_LAUNCH_IP_KEYS", 10_000),
            run_attempt_quota=_positive_setting("WIKIGRAPH_RUN_ATTEMPT_QUOTA", 120),
        )


def _positive_setting(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer.") from exc
    if value < 1:
        raise RuntimeError(f"{name} must be a positive integer.")
    return value


def _positive_float_setting(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive number.") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive number.")
    return value


class LaunchLimiter:
    def __init__(
        self, limits: LaunchLimits, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limits = limits
        self._clock = clock
        self._per_ip: dict[str, deque[float]] = defaultdict(deque)
        self._deployment: deque[float] = deque()
        self._quota: dict[str, deque[float]] = defaultdict(deque)

    def admit(self, ip: str) -> None:
        now = self._clock()
        self._trim(self._deployment, now, LAUNCH_WINDOW_SECONDS)
        per_ip = self._per_ip[ip]
        quota = self._quota[ip]
        self._trim(per_ip, now, LAUNCH_WINDOW_SECONDS)
        self._trim(quota, now, QUOTA_WINDOW_SECONDS)
        if len(per_ip) >= self._limits.per_ip_per_minute:
            raise _error(
                429,
                "launch_rate_limited",
                "Too many crawl launches from this address. Try again shortly.",
            )
        if len(self._deployment) >= self._limits.deployment_per_minute:
            raise _error(
                429,
                "launch_rate_limited",
                "The crawl launch service is busy. Try again shortly.",
            )
        if len(quota) >= self._limits.per_ip_per_day:
            raise _error(
                429,
                "launch_quota_exceeded",
                "This address has reached its crawl quota. Try again tomorrow.",
            )
        per_ip.append(now)
        self._deployment.append(now)
        quota.append(now)

    @staticmethod
    def _trim(values: deque[float], now: float, window: float) -> None:
        while values and now - values[0] >= window:
            values.popleft()


def validate_production_configuration() -> None:
    """Fail startup rather than silently running without canonical persistence."""
    missing = [
        name
        for name in (
            "SUPABASE_URL",
            "SUPABASE_SERVICE_ROLE_KEY",
            "WIKIGRAPH_USER_AGENT",
            "WIKIGRAPH_IP_HASH_SECRET",
        )
        if not os.environ.get(name)
    ]
    if missing:
        raise RuntimeError(
            "Production configuration is missing required server-only settings: "
            + ", ".join(missing)
        )


def _hash_client_ip(client_ip: str) -> str:
    secret = os.environ.get("WIKIGRAPH_IP_HASH_SECRET", "local-development-only")
    return hmac.new(secret.encode(), client_ip.encode(), hashlib.sha256).hexdigest()


def _require_admission(decision: LaunchAdmissionDecision) -> None:
    if decision.admitted:
        return
    messages = {
        "launch_rate_limited": "Too many crawl launches right now. Try again shortly.",
        "launch_quota_exceeded": "This address has reached its crawl quota. Try again tomorrow.",
        "storage_quota_exceeded": "The crawl launch service is at capacity. Try again later.",
    }
    status = 429 if decision.code in messages else 503
    raise _error(status, decision.code, messages.get(decision.code, "Launch admission is unavailable."))


def create_app(
    mediawiki_transport: httpx.AsyncBaseTransport | None = None,
    run_store: CrawlRunStore | None = None,
    *,
    launch_limits: LaunchLimits | None = None,
    clock: Callable[[], float] = time.monotonic,
    production: bool | None = None,
    launch_admission_store: LaunchAdmissionStore | None = None,
    governor: GlobalWikimediaGovernor = DEFAULT_GOVERNOR,
) -> FastAPI:
    limits = launch_limits or LaunchLimits.from_environment()
    require_production_config = (
        production
        if production is not None
        else os.environ.get("WIKIGRAPH_ENV") == "production"
    )
    if require_production_config:
        validate_production_configuration()
    if run_store is None:
        store: CrawlRunStore = (
            SupabaseCrawlRunStore(
                governor=governor, attempt_quota=limits.run_attempt_quota
            )
            if require_production_config
            else InMemoryCrawlRunStore(governor)
        )
    else:
        store = run_store
    operator_cancel_token = os.environ.get(OPERATOR_CANCEL_TOKEN_ENV, "")
    ip_hash_secret = os.environ.get("WIKIGRAPH_IP_HASH_SECRET", "")
    service_role_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    operator_cancel_token_configured = (
        len(operator_cancel_token) >= OPERATOR_CANCEL_TOKEN_MIN_LENGTH
        and operator_cancel_token.isascii()
        and operator_cancel_token.strip() == operator_cancel_token
        and operator_cancel_token not in {ip_hash_secret, service_role_key}
    )
    admission_store = launch_admission_store
    if admission_store is None and require_production_config:
        from wikigraph.runs import SupabaseLaunchAdmissionStore

        admission_store = SupabaseLaunchAdmissionStore()
    limiter = None if admission_store is not None else LaunchLimiter(limits, clock)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        retention_task: asyncio.Task[None] | None = None
        if require_production_config:
            validate_production_configuration()
            try:
                if isinstance(store, SupabaseCrawlRunStore):
                    store.validate_runtime_schema()
                else:
                    store.healthcheck()
                store.cleanup_expired()
            except PersistenceError as exc:
                raise RuntimeError("Canonical Supabase persistence is unavailable.") from exc
            interval = _positive_float_setting(
                "WIKIGRAPH_RETENTION_INTERVAL_SECONDS",
                RETENTION_CLEANUP_INTERVAL_SECONDS,
            )

            async def retention_loop() -> None:
                while True:
                    await asyncio.sleep(interval)
                    try:
                        await asyncio.to_thread(store.cleanup_expired)
                    except PersistenceError:
                        logger.exception("Supabase retention cleanup failed")

            retention_task = asyncio.create_task(retention_loop())
        try:
            yield
        finally:
            if retention_task is not None:
                retention_task.cancel()
                await asyncio.gather(retention_task, return_exceptions=True)
            if admission_store is not None:
                admission_store.close()
            await store.shutdown()
        # The module-level governor is shared by the default app and clients;
        # closing it here would leave later app instances with a worker tied to
        # an already-closed event loop. Injected governors remain app-owned.
        if governor is not DEFAULT_GOVERNOR:
            await governor.shutdown()

    app = FastAPI(title="wikiGraph", lifespan=lifespan)
    # Reading and encoding a Graph costs tens of milliseconds of CPU at the node
    # cap. One at a time, so a burst of viewers queues here instead of starving
    # the loop and the default thread pool that health checks and persistence use.
    graph_slot = asyncio.Semaphore(1)

    @app.get("/healthz")
    async def healthcheck() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readiness() -> dict[str, str]:
        try:
            await asyncio.wait_for(asyncio.to_thread(store.healthcheck), timeout=3.5)
        except (PersistenceError, asyncio.TimeoutError) as exc:
            logger.exception("Run store readiness check failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
        return {
            "status": "ready",
            "persistence": "supabase" if require_production_config else "local",
        }

    @app.exception_handler(HTTPException)
    async def structured_errors(request: Request, exc: HTTPException) -> Response:
        if isinstance(exc.detail, dict) and "error" in exc.detail:
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def validation_errors(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        del request, exc
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_request",
                    "message": "The launch request is invalid. Check the seed, edition, depth, and node cap.",
                }
            },
        )

    @app.post("/api/runs", status_code=201)
    async def create_run(request: Request, body: CreateRunBody) -> RunCreated:
        try:
            parsed = parse_seed(body.seed)
        except SeedError as exc:
            raise _error(422, "malformed_seed", "The seed is invalid. Enter a Wikipedia article title or URL.") from exc
        if parsed.language is not None and parsed.language != body.language:
            raise _error(
                422,
                "edition_mismatch",
                f'The seed URL points at the "{parsed.language}" edition, '
                f'but the selected edition is "{body.language}". Match them and try again.',
            )
        language = parsed.language or body.language
        client = MediaWikiClient(
            language,
            transport=mediawiki_transport,
            governor=governor,
            owner="launch-validation",
        )
        try:
            resolved = await client.resolve_titles([parsed.title])
        finally:
            await client.aclose()
        seed_resolution = resolved.get(parsed.title)
        if seed_resolution is None or seed_resolution.missing:
            raise _error(
                404,
                "missing_article",
                f'There is no article "{parsed.title}" in this edition.',
            )
        if seed_resolution.namespace != 0:
            raise _error(
                422,
                "not_an_article",
                f'"{seed_resolution.title}" is not an article in this edition.',
            )
        client_ip = request.client.host if request.client is not None else "unknown"
        ip_hash = _hash_client_ip(client_ip)
        if admission_store is not None:
            try:
                decision = admission_store.admit(
                    ip_hash,
                    per_ip_per_minute=limits.per_ip_per_minute,
                    deployment_per_minute=limits.deployment_per_minute,
                    per_ip_per_day=limits.per_ip_per_day,
                    max_ip_keys=limits.max_ip_keys,
                )
            except PersistenceError as exc:
                logger.exception("Launch admission persistence failed")
                raise _error(503, "launch_admission_unavailable", "Launch admission is temporarily unavailable. Try again later.") from exc
            _require_admission(decision)
        else:
            assert limiter is not None
            limiter.admit(client_ip)
        crawl_request = CrawlRequest(
            seed=seed_resolution.title,
            depth=body.depth,
            language=language,
            node_cap=body.node_cap,
        )
        try:
            run = store.start_run(crawl_request, mediawiki_transport)
        except PersistenceError as exc:
            logger.exception("Crawl run creation persistence failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
        return RunCreated(run_id=run.id)

    @app.post("/api/runs/{run_id}/retry", status_code=202)
    async def retry_run(run_id: str) -> RunCreated:
        try:
            run = store.retry_run(run_id, mediawiki_transport)
        except PersistenceError as exc:
            logger.exception("Crawl run retry was rejected")
            safe_messages = {
                "No crawl run with that identifier.",
                "Only recoverable crawl runs can be retried.",
                "Recoverable crawl run has no checkpoint.",
            }
            message = str(exc) if str(exc) in safe_messages else "This crawl run cannot be resumed."
            raise _error(409, "run_not_recoverable", message) from exc
        return RunCreated(run_id=run.id)

    @app.post("/api/operator/runs/{run_id}/cancel")
    async def cancel_run(run_id: str, request: Request) -> dict[str, str]:
        if not operator_cancel_token_configured:
            raise _error(
                503,
                "operator_cancel_unconfigured",
                "Operator cancellation is not configured with a strong server token.",
            )
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(
            supplied.encode(), f"Bearer {operator_cancel_token}".encode()
        ):
            raise _error(401, "operator_unauthorized", "Operator authorization is required.")
        if not isinstance(store, SupabaseCrawlRunStore):
            raise _error(
                503,
                "operator_cancel_unavailable",
                "Durable operator cancellation is unavailable.",
            )
        try:
            result = await store.cancel_run(run_id)
        except PersistenceError as exc:
            logger.exception("Operator cancellation persistence failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
        if result == "not_found":
            raise _error(404, "unknown_run", "No crawl run with that identifier.")
        if result == "not_running":
            raise _error(409, "run_not_running", "The crawl run is not running.")
        if result == "expired":
            raise _error(410, "run_expired", "The crawl run has expired.")
        return {"runId": run_id, "result": result}

    @app.get("/api/runs/{run_id}/events")
    async def run_events(run_id: str) -> StreamingResponse:
        try:
            state = await store.get_state(run_id)
        except PersistenceError as exc:
            logger.exception("Crawl run event lookup failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
        if state is None:
            raise _error(404, "unknown_run", "No crawl run with that identifier.")
        if state.status is RunStatus.EXPIRED:
            raise _error(410, "run_expired", "This crawl run has expired and its detailed state was removed.")
        worker = _matching_local_worker(store, state)
        stream = (
            _canonical_local_event_stream(store, run_id, worker, state)
            if worker is not None
            else _remote_event_stream(store, run_id, state)
        )
        return StreamingResponse(
            stream,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/api/runs/{run_id}", response_model=RunStateOut)
    async def run_state(run_id: str) -> RunStateOut:
        try:
            state = await store.get_state(run_id)
        except PersistenceError as exc:
            logger.exception("Crawl run state lookup failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
        if state is None:
            raise _error(404, "unknown_run", "No crawl run with that identifier.")
        if state.status is RunStatus.EXPIRED:
            raise _error(
                410,
                "run_expired",
                "This crawl run has expired and its detailed state was removed.",
            )
        return _state_out(state)

    @app.get("/api/runs/{run_id}/preview", response_model=PreviewOut)
    async def run_preview(run_id: str) -> Response:
        async with graph_slot:
            try:
                preview = await store.get_preview(run_id)
            except PersistenceError as exc:
                logger.exception("Crawl run preview lookup failed")
                raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc
            if preview is None:
                raise _error(404, "unknown_run", "No crawl run with that identifier.")
            state = preview.state
            if state.status is RunStatus.EXPIRED:
                raise _error(
                    410,
                    "run_expired",
                    "This crawl run has expired and its detailed state was removed.",
                )
            if preview.graph is not None and preview.communities is not None:
                return await _graph_response(
                    state, preview.graph, preview.communities, complete=True
                )
            checkpoint = preview.checkpoint
            if checkpoint is None:
                raise _error(409, "preview_unavailable", "No committed preview is available yet.")
            return await _graph_response(state, checkpoint, None, complete=False)

    @app.get("/api/runs/{run_id}/graph", response_model=GraphOut)
    async def run_graph(run_id: str) -> Response:
        try:
            state = await store.get_state(run_id)
            if state is None:
                raise _error(404, "unknown_run", "No crawl run with that identifier.")
            while True:
                while state.status is RunStatus.RUNNING:
                    await asyncio.sleep(_run_poll_interval(store))
                    state = await store.get_state(run_id)
                    if state is None:
                        raise _error(404, "unknown_run", "No crawl run with that identifier.")
                if state.status is not RunStatus.COMPLETED:
                    _raise_graph_status(state)
                async with graph_slot:
                    graph = await store.get_graph(run_id)
                    if graph is None:
                        raise _error(404, "unknown_run", "No crawl run with that identifier.")
                    state = graph.state
                    if state.status is RunStatus.RUNNING:
                        continue
                    if state.status is not RunStatus.COMPLETED:
                        _raise_graph_status(state)
                    if graph.graph is None or graph.communities is None:
                        _raise_graph_status(state)
                    return await _graph_response(state, graph.graph, graph.communities)
        except PersistenceError as exc:
            logger.exception("Crawl run graph retrieval failed")
            raise _error(503, "persistence_unavailable", "Crawl persistence is unavailable. Try again later.") from exc

    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
    return app


def _state_out(state: RunStateSnapshot) -> RunStateOut:
    progress = state.progress
    return RunStateOut(
        run_id=state.id,
        seed=state.request.seed,
        language=state.request.language,
        depth=state.request.depth,
        node_cap=state.request.node_cap,
        status=state.status.value,
        crawled=int(progress.crawled),
        discovered=int(progress.discovered),
        current_depth=int(progress.depth),
        recent=[str(item) for item in progress.recent],
        error=public_run_error(state.status, state.error),
        retry_after=state.retry_state.retry_after if state.retry_state is not None else None,
    )


async def _graph_response(
    state: RunStateSnapshot,
    graph: RunGraphSnapshot | RunCheckpointSnapshot,
    communities: RunCommunitySnapshot | None,
    *,
    complete: bool | None = None,
) -> Response:
    """Encode a Graph off the event loop, in the GraphOut/PreviewOut shape.

    At the node cap a Graph is megabytes of JSON. Building it on the loop
    starves every other request on a small instance, health checks included.
    """
    body = await asyncio.to_thread(_graph_json, state, graph, communities, complete)
    return Response(body, media_type="application/json")


def _graph_json(
    state: RunStateSnapshot,
    graph: RunGraphSnapshot | RunCheckpointSnapshot,
    communities: RunCommunitySnapshot | None,
    complete: bool | None,
) -> bytes:
    # A live preview has no communities yet: every node is in community 0.
    community_ids = dict(communities.ids) if communities is not None else None
    payload: dict[str, Any] = {
        "runId": state.id,
        "seed": state.request.seed,
        "language": state.request.language,
        "depth": state.request.depth,
        "truncated": graph.truncated,
        "nodes": [
            {
                "title": node.title,
                "level": node.level,
                "isSeed": node.is_seed,
                "communityId": community_ids[node.title] if community_ids is not None else 0,
            }
            for node in graph.nodes
        ],
        "edges": [{"source": edge.source, "target": edge.target} for edge in graph.edges],
        "crawled": graph.crawled,
        "discovered": graph.discovered if isinstance(graph, RunGraphSnapshot) else len(graph.nodes),
        "communityCount": communities.count if communities is not None else 1,
        "modularity": communities.modularity if communities is not None else 0.0,
    }
    if complete is not None:
        payload["complete"] = complete
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def _run_poll_interval(store: CrawlRunStore) -> float:
    return max(0.0, getattr(store, "_remote_poll_seconds", 0.05))


def _raise_graph_status(state: RunStateSnapshot) -> NoReturn:
    if state.status is RunStatus.OVERLOAD_WAITING:
        raise _error(
            409,
            "run_overload_waiting",
            public_run_error(state.status, state.error) or "Wikimedia is busy; retry later.",
        )
    if state.status is RunStatus.RECOVERABLE:
        raise _error(
            409,
            "run_recoverable",
            public_run_error(state.status, state.error) or "The crawl process was interrupted; retry to resume.",
        )
    if state.status is RunStatus.EXPIRED:
        raise _error(
            410,
            "run_expired",
            "This crawl run has expired and its detailed state was removed.",
        )
    raise _error(409, "run_failed", public_run_error(state.status, state.error) or "The crawl run failed.")


def _matching_local_worker(
    store: CrawlRunStore, state: RunStateSnapshot
) -> CrawlRunHandle | None:
    lookup = getattr(store, "get_local_worker", None)
    run: CrawlRunHandle | None = lookup(state.id) if lookup is not None else None
    if run is None or getattr(run, "_ownership_lost", False):
        return None
    if isinstance(store, SupabaseCrawlRunStore):
        if (
            state.owner_token != getattr(run, "_owner_token", None)
            or state.owner_version != getattr(run, "_owner_version", None)
        ):
            return None
    return run


def _state_progress(state: RunStateSnapshot) -> dict[str, Any]:
    progress = state.progress
    return {
        "crawled": progress.crawled,
        "discovered": progress.discovered,
        "depth": progress.depth,
        "recent": list(progress.recent),
    }


def _state_terminal_event(state: RunStateSnapshot) -> str | None:
    event_type = {
        RunStatus.COMPLETED: "completed",
        RunStatus.FAILED: "failed",
        RunStatus.RECOVERABLE: "recoverable",
        RunStatus.OVERLOAD_WAITING: "overload_waiting",
        RunStatus.EXPIRED: "expired",
    }.get(state.status)
    if event_type is None:
        return None
    payload: dict[str, Any] = {}
    if event_type == "completed" and isinstance(state.truncated, bool):
        payload["truncated"] = state.truncated
    if event_type != "completed" and state.error:
        payload["error"] = public_run_error(state.status, state.error)
    if event_type == "overload_waiting" and state.retry_state is not None:
        if state.retry_state.retry_after is not None:
            payload["retryAfter"] = state.retry_state.retry_after
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


async def _event_stream(run: CrawlRunHandle) -> AsyncIterator[str]:
    queue = run.subscribe()
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=SSE_HEARTBEAT_SECONDS)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            safe_event = public_event(event)
            yield f"event: {safe_event.type}\ndata: {json.dumps(safe_event.data)}\n\n"
            if event.type in TERMINAL_EVENT_TYPES:
                await run.wait_done()
                return
    finally:
        run.unsubscribe(queue)


async def _canonical_local_event_stream(
    store: CrawlRunStore,
    run_id: str,
    run: CrawlRunHandle,
    initial: RunStateSnapshot,
) -> AsyncIterator[str]:
    queue = run.subscribe()
    cadence = max(0.01, _run_poll_interval(store))
    current = initial
    loop = asyncio.get_running_loop()
    last_heartbeat = loop.time()

    async def canonical() -> RunStateSnapshot | None:
        return await store.get_state(run_id)

    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=cadence)
            except TimeoutError:
                latest = await canonical()
                if latest is None:
                    yield 'event: error\ndata: {"code":"run_unavailable"}\n\n'
                    return
                current = latest
                if current.status is RunStatus.EXPIRED:
                    yield _state_terminal_event(current) or "event: expired\\ndata: {}\\n\\n"
                    return
                if _matching_local_worker(store, current) is None:
                    async for output in _remote_event_stream(store, run_id, current):
                        yield output
                    return
                now = loop.time()
                if now - last_heartbeat >= SSE_HEARTBEAT_SECONDS:
                    last_heartbeat = now
                    yield ": ping\\n\\n"
                continue
            if event.type in TERMINAL_EVENT_TYPES:
                latest = await canonical()
                if latest is None:
                    yield 'event: error\ndata: {"code":"run_unavailable"}\n\n'
                    return
                current = latest
                if current.status is RunStatus.EXPIRED:
                    yield _state_terminal_event(current) or "event: expired\\ndata: {}\\n\\n"
                    return
                if _matching_local_worker(store, current) is None:
                    async for output in _remote_event_stream(store, run_id, current):
                        yield output
                    return
            safe_event = (
                RunEvent(
                    "completed",
                    {"truncated": current.truncated}
                    if isinstance(current.truncated, bool)
                    else {},
                )
                if event.type == "completed" and current.status is RunStatus.COMPLETED
                else public_event(event)
            )
            yield f"event: {safe_event.type}\ndata: {json.dumps(safe_event.data)}\n\n"
            if event.type in TERMINAL_EVENT_TYPES:
                return
    except PersistenceError:
        yield 'event: error\ndata: {"code":"persistence_unavailable"}\n\n'
    finally:
        run.unsubscribe(queue)


async def _remote_event_stream(
    store: CrawlRunStore, run_id: str, initial: RunStateSnapshot
) -> AsyncIterator[str]:
    """Deliver remote progress from canonical state-only snapshots."""
    previous_progress: dict[str, Any] | None = None
    previous_status: RunStatus | None = None
    last_heartbeat = asyncio.get_running_loop().time()
    current: RunStateSnapshot | None = initial
    try:
        while current is not None:
            progress = _state_progress(current)
            if progress != previous_progress:
                previous_progress = progress
                yield f"event: progress\ndata: {json.dumps(progress)}\n\n"
            if current.status is not previous_status:
                previous_status = current.status
                terminal = _state_terminal_event(current)
                if terminal is not None:
                    yield terminal
                    return
            if current.status is not RunStatus.RUNNING:
                return
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= SSE_HEARTBEAT_SECONDS:
                last_heartbeat = now
                yield ": ping\n\n"
            await asyncio.sleep(_run_poll_interval(store))
            current = await store.get_state(run_id)
            if current is None:
                yield 'event: error\ndata: {"code":"run_unavailable"}\n\n'
                return
    except PersistenceError:
        yield 'event: error\ndata: {"code":"persistence_unavailable"}\n\n'
        return


app = create_app()

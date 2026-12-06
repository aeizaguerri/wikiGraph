"""Real PostgREST proof of cross-client Wikimedia admission sharing."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable

import httpx
import pytest

from wikigraph.governor import GlobalWikimediaGovernor, SupabaseWikimediaAdmission

from tests.support.postgres import load_postgres_harness, run_postgres_admin_sql

HARNESS = load_postgres_harness()
URL = HARNESS.url if HARNESS else None
JWT = HARNESS.service_role_jwt if HARNESS else None
pytestmark = pytest.mark.skipif(
    not URL or not JWT,
    reason="ticket28 disposable loopback PostgREST credentials are required",
)


def _sql(query: str) -> str:
    return run_postgres_admin_sql(query).stdout.strip()


def _governor() -> GlobalWikimediaGovernor:
    assert URL is not None and JWT is not None
    return GlobalWikimediaGovernor(admission=SupabaseWikimediaAdmission(URL, JWT, rest_path=""))


def _headers() -> dict[str, str]:
    assert JWT is not None
    return {"apikey": JWT, "Authorization": f"Bearer {JWT}", "Content-Type": "application/json"}


async def _until(condition: Callable[[], bool], message: str) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(message)


def _leases(owner: str) -> int:
    return int(_sql(f"select count(*) from public.wikimedia_governor_leases where owner like '{owner}%'"))


def _queued(owner: str) -> int:
    return int(_sql(f"select count(*) from public.wikimedia_governor_queue where owner like '{owner}%'"))


async def _cancel_all(tasks: list[asyncio.Task[str]], governors: list[GlobalWikimediaGovernor]) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.gather(*(governor.shutdown() for governor in governors))


async def test_independent_clients_share_three_concurrent_leases() -> None:
    prefix = f"cap-{uuid.uuid4().hex[:8]}-"
    governors = [_governor() for _ in range(4)]
    release = asyncio.Event()
    running = 0
    peak = 0

    async def operation(owner: str) -> str:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await release.wait()
        running -= 1
        return owner

    def submit(governor: GlobalWikimediaGovernor, owner: str) -> asyncio.Task[str]:
        return asyncio.create_task(governor.request(owner, lambda: operation(owner)))

    owners = [f"{prefix}{index}" for index in range(4)]
    tasks = [submit(governor, owner) for governor, owner in zip(governors[:3], owners)]
    try:
        await _until(lambda: running == 3, "three independent clients did not run together")
        tasks.append(submit(governors[3], owners[3]))
        await _until(lambda: _queued(prefix) == 1, "fourth client did not queue")
        await asyncio.sleep(0.3)
        assert running == 3
        assert _leases(prefix) == 3

        release.set()
        assert await asyncio.wait_for(asyncio.gather(*tasks), timeout=10) == owners
    finally:
        release.set()
        await _cancel_all(tasks, governors)

    assert peak == 3
    assert _leases(prefix) == 0
    assert _queued(prefix) == 0


async def test_freed_lease_goes_to_waiting_owner_before_busy_owner() -> None:
    prefix = f"rr-{uuid.uuid4().hex[:8]}-"
    busy, other = f"{prefix}busy", f"{prefix}other"
    holder, busy_again, waiting = _governor(), _governor(), _governor()
    release = asyncio.Event()
    started: list[str] = []

    async def operation(owner: str, *, hold: bool = False) -> str:
        started.append(owner)
        if hold:
            await release.wait()
        return owner

    held = [
        asyncio.create_task(holder.request(busy, lambda: operation(busy, hold=True)))
        for _ in range(3)
    ]
    queued: list[asyncio.Task[str]] = []
    try:
        await _until(lambda: len(started) == 3, "busy owner did not take all three leases")
        queued.append(asyncio.create_task(busy_again.request(busy, lambda: operation(busy))))
        await _until(lambda: _queued(busy) == 1, "busy owner did not queue")
        queued.append(asyncio.create_task(waiting.request(other, lambda: operation(other))))
        await _until(lambda: _queued(other) == 1, "other owner did not queue")

        release.set()
        await asyncio.wait_for(asyncio.gather(*held, *queued), timeout=10)
    finally:
        release.set()
        await _cancel_all([*held, *queued], [holder, busy_again, waiting])

    assert started == [busy, busy, busy, other, busy]
    assert _leases(prefix) == 0


async def test_rolling_minute_admits_two_hundred_attempts_then_waits() -> None:
    assert URL is not None
    owner = f"window-{uuid.uuid4().hex[:8]}"
    _sql("update public.wikimedia_governor_state set attempts='{}' where singleton")
    try:
        async with httpx.AsyncClient(timeout=20) as client:

            async def call(function: str, payload: dict[str, str]) -> httpx.Response:
                response = await client.post(f"{URL}/rpc/{function}", headers=_headers(), json=payload)
                assert response.is_success, response.text
                return response

            async def acquire(request_id: str) -> dict[str, object]:
                response = await call(
                    "acquire_wikimedia_attempt", {"p_request_id": request_id, "p_owner": owner}
                )
                return response.json()[0]

            for _ in range(200):
                request_id = str(uuid.uuid4())
                assert (await acquire(request_id))["granted"] is True
                await call("release_wikimedia_attempt", {"p_request_id": request_id})

            over = str(uuid.uuid4())
            denied = await acquire(over)
            _sql(f"delete from public.wikimedia_governor_queue where request_id='{over}'")
        assert denied["granted"] is False
        assert denied["denial_code"] is None
        assert 0 < float(str(denied["retry_after_seconds"])) <= 60
        assert _leases(owner) == 0
    finally:
        _sql("update public.wikimedia_governor_state set attempts='{}' where singleton")


async def test_release_of_unknown_request_is_a_no_op() -> None:
    assert URL is not None
    before = _sql("select count(*) from public.wikimedia_governor_leases")
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            f"{URL}/rpc/release_wikimedia_attempt", headers=_headers(),
            json={"p_request_id": str(uuid.uuid4())},
        )
    assert response.status_code in {200, 204}, response.text
    assert _sql("select count(*) from public.wikimedia_governor_leases") == before

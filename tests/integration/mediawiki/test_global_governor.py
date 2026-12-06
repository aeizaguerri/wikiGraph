import asyncio

from wikigraph.governor import GlobalWikimediaGovernor


class FakeClock:
    def __init__(self) -> None:
        self.current = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.current

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.current += delay
        await asyncio.sleep(0)


class SharedCanonicalAdmission:
    """Small in-process model of the Supabase lease/RPC boundary."""

    def __init__(self) -> None:
        self.pending: list[str] = []
        self.last_owner: str | None = None
        self.leases: set[str] = set()
        self.max_in_flight = 0

    async def acquire(self, owner: str) -> str:
        self.pending.append(owner)
        while True:
            distinct_waiter = any(candidate != self.last_owner for candidate in self.pending)
            is_turn = self.pending[0] == owner and (
                owner != self.last_owner or not distinct_waiter
            )
            if len(self.leases) < 3 and is_turn:
                break
            await asyncio.sleep(0)
        self.pending.remove(owner)
        lease = f"{owner}-{len(self.leases)}-{id(object())}"
        self.leases.add(lease)
        self.max_in_flight = max(self.max_in_flight, len(self.leases))
        self.last_owner = owner
        return lease

    async def release(self, lease: str) -> None:
        self.leases.remove(lease)


async def test_governor_runs_three_in_flight_and_round_robin_across_runs() -> None:
    clock = FakeClock()
    governor = GlobalWikimediaGovernor(clock)
    active = 0
    maximum = 0
    started: list[str] = []

    async def operation(owner: str) -> str:
        nonlocal active, maximum
        started.append(owner)
        active += 1
        maximum = max(maximum, active)
        for _ in range(3):
            await asyncio.sleep(0)
        active -= 1
        return owner

    await asyncio.gather(
        *(governor.request(owner, lambda owner=owner: operation(owner)) for owner in ("es-1", "en-1") for _ in range(4))
    )

    assert maximum == 3
    assert started == ["es-1", "en-1"] * 4


async def test_governor_counts_all_attempts_in_a_global_minute_window() -> None:
    clock = FakeClock()
    governor = GlobalWikimediaGovernor(clock)
    attempts: list[float] = []

    async def attempt() -> None:
        attempts.append(clock.now())

    await asyncio.gather(*(governor.request("run", attempt) for _ in range(201)))

    starts = [timestamp for _, timestamp in governor.dispatch_log]
    assert len(attempts) == 201
    assert starts[199] == 0
    assert starts[200] >= 60


async def test_distinct_runtime_governors_share_canonical_concurrency() -> None:
    admission = SharedCanonicalAdmission()
    first = GlobalWikimediaGovernor(FakeClock(), admission=admission)
    second = GlobalWikimediaGovernor(FakeClock(), admission=admission)
    started: list[str] = []

    async def operation(owner: str) -> None:
        started.append(owner)
        for _ in range(3):
            await asyncio.sleep(0)

    await asyncio.gather(
        *(first.request("es-run", lambda: operation("es-run")) for _ in range(4)),
        *(second.request("en-run", lambda: operation("en-run")) for _ in range(4)),
    )

    assert admission.max_in_flight == 3
    assert not admission.leases
    assert sorted(started) == ["en-run"] * 4 + ["es-run"] * 4

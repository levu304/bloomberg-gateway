import threading
import time
from typing import Any

import pytest
from session_pool import Lease, SessionPool
from utils import resolve_pool_settings


class FakeApi:
    def __init__(self, *, close_ok: bool = True, close_raises: bool = False) -> None:
        self.invalidated = False
        self.close_calls = 0
        self._close_ok = close_ok
        self._close_raises = close_raises

    def close(self) -> bool:
        self.close_calls += 1
        if self._close_raises:
            raise RuntimeError("stop boom")
        return self._close_ok


class FakeClock:
    """Controllable monotonic clock.

    Signals on the second `monotonic()` call: a waiter calls it once for its
    deadline and once inside the pool lock for the remaining wait, just
    before it parks on the condition.
    """

    def __init__(self) -> None:
        self.now = 1_000.0
        self.calls = 0
        self._lock = threading.Lock()
        self.waiter_parked = threading.Event()

    def monotonic(self) -> float:
        with self._lock:
            self.calls += 1
            if self.calls == 2:
                self.waiter_parked.set()
            return self.now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds


def test_pool_is_lazy_and_reuses_healthy_session() -> None:
    created: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        created.append(api)
        return api

    pool = SessionPool(factory, size=2, wait_seconds=0.2)
    assert created == []
    with pool.acquire() as first:
        assert created == [first]
    with pool.acquire() as second:
        assert second is first
    assert len(created) == 1
    pool.shutdown()
    assert created[0].close_calls == 1


def test_pool_capacity_under_thread_contention_and_checkout_timeout() -> None:
    created: list[FakeApi] = []
    created_lock = threading.Lock()
    active = 0
    peak = 0
    active_lock = threading.Lock()

    def factory() -> FakeApi:
        api = FakeApi()
        with created_lock:
            created.append(api)
        return api

    pool = SessionPool(factory, size=2, wait_seconds=0.3)
    acquired = [threading.Event(), threading.Event()]
    release = threading.Event()

    def hold(index: int) -> None:
        nonlocal active, peak
        with pool.acquire():
            with active_lock:
                active += 1
                peak = max(peak, active)
            acquired[index].set()
            release.wait(timeout=5)
            with active_lock:
                active -= 1

    threads = [threading.Thread(target=hold, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    assert acquired[0].wait(timeout=5)
    assert acquired[1].wait(timeout=5)
    started = time.monotonic()
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert time.monotonic() - started < 2
    assert peak == 2
    assert len(created) == 2
    release.set()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    pool.shutdown()


def test_pool_expired_waiter_does_not_take_late_returned_idle_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock()
    pool = SessionPool(FakeApi, size=1, wait_seconds=5)
    holder = pool.acquire()
    holder_api = holder.api
    monkeypatch.setattr("session_pool.time.monotonic", clock.monotonic)
    errors: list[BaseException] = []
    leases: list[Any] = []

    def acquire() -> None:
        try:
            leases.append(pool.acquire())
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    waiter = threading.Thread(target=acquire, daemon=True)
    waiter.start()
    # Acquiring the condition blocks until the waiter parks on it and
    # releases it, so the release below cannot precede the wait.
    assert clock.waiter_parked.wait(timeout=5)
    with pool._cond:
        release_thread = threading.Thread(target=holder.release, daemon=True)
        release_thread.start()
        clock.advance(10)
    release_thread.join(timeout=5)
    waiter.join(timeout=5)
    assert not release_thread.is_alive()
    assert not waiter.is_alive()
    assert leases == []
    assert [type(e) for e in errors] == [ConnectionError]
    assert "pool exhausted" in str(errors[0])
    assert pool.idle_count == 1
    with pool.acquire() as api:
        assert api is holder_api
    pool.shutdown()
    assert holder_api.close_calls == 1


def test_pool_expired_waiter_does_not_reserve_late_freed_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        created.append(api)
        return api

    clock = FakeClock()
    pool = SessionPool(factory, size=1, wait_seconds=5)
    holder = pool.acquire()
    holder_api = holder.api
    monkeypatch.setattr("session_pool.time.monotonic", clock.monotonic)
    errors: list[BaseException] = []
    leases: list[Any] = []

    def acquire() -> None:
        try:
            leases.append(pool.acquire())
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    waiter = threading.Thread(target=acquire, daemon=True)
    waiter.start()
    assert clock.waiter_parked.wait(timeout=5)
    holder.invalidate()
    with pool._cond:
        release_thread = threading.Thread(target=holder.release, daemon=True)
        release_thread.start()
        clock.advance(10)
    release_thread.join(timeout=5)
    waiter.join(timeout=5)
    assert not release_thread.is_alive()
    assert not waiter.is_alive()
    assert leases == []
    assert [type(e) for e in errors] == [ConnectionError]
    assert "pool exhausted" in str(errors[0])
    assert created == [holder_api]
    assert pool.slots_used == 0
    with pool.acquire() as api:
        assert api is not holder_api
        assert created == [holder_api, api]
    pool.shutdown()


def test_pool_factory_failure_frees_reserved_slot() -> None:
    attempts = 0

    def factory() -> FakeApi:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("cannot start")
        return FakeApi()

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    with pytest.raises(RuntimeError, match="cannot start"):
        pool.acquire()
    with pool.acquire() as api:
        assert isinstance(api, FakeApi)
    pool.shutdown()


def test_pool_quarantines_slot_when_factory_cleanup_unconfirmed() -> None:
    def factory() -> FakeApi:
        error = RuntimeError("cannot start")
        setattr(error, "stop_confirmed", False)
        raise error

    pool = SessionPool(factory, size=1, wait_seconds=0.1)
    with pytest.raises(RuntimeError, match="cannot start"):
        pool.acquire()
    assert pool.slots_used == 1
    assert pool.quarantined_count == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    pool.shutdown()


def test_pool_single_release_only() -> None:
    pool = SessionPool(FakeApi, size=1, wait_seconds=0.2)
    lease = pool.acquire()
    api = lease.api
    lease.release()
    lease.release()
    assert pool.idle_count == 1
    with pool.acquire() as again:
        assert again is api
    pool.shutdown()
    assert api.close_calls == 1


def test_pool_shutdown_wakes_waiter_stops_idle_and_disposes_active_on_return() -> None:
    pool = SessionPool(FakeApi, size=2, wait_seconds=5)
    idle_lease = pool.acquire()
    idle_api = idle_lease.api
    active_lease = pool.acquire()
    active_api = active_lease.api
    idle_lease.release()

    waiter_error: list[BaseException] = []

    def wait_for_lease() -> None:
        try:
            # Fill both slots: one idle was just released, so consume it first.
            with pool.acquire():
                try:
                    pool.acquire()
                except BaseException as exc:  # noqa: BLE001 - asserted below
                    waiter_error.append(exc)
        except BaseException as exc:  # noqa: BLE001
            waiter_error.append(exc)

    waiter = threading.Thread(target=wait_for_lease)
    waiter.start()
    time.sleep(0.1)
    pool.shutdown()
    waiter.join(timeout=5)
    assert not waiter.is_alive()
    assert [type(e) for e in waiter_error] == [ConnectionError]
    assert "shut down" in str(waiter_error[0])
    assert idle_api.close_calls == 1
    with pytest.raises(ConnectionError, match="shut down"):
        pool.acquire()
    active_lease.release()
    assert active_api.close_calls == 1
    pool.shutdown()
    assert idle_api.close_calls == 1
    assert active_api.close_calls == 1


def test_pool_quarantines_slot_when_stop_cannot_be_confirmed() -> None:
    made: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi(close_ok=False)
        made.append(api)
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    lease = pool.acquire()
    lease.api.invalidated = True
    lease.release()
    assert made[0].close_calls == 1
    assert pool.quarantined_count == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert len(made) == 1
    pool.shutdown()


@pytest.mark.parametrize(
    ("close_kwargs", "expected_slots", "expected_quarantined"),
    [
        ({"close_ok": True}, 0, 0),
        ({"close_ok": False}, 1, 1),
        ({"close_raises": True}, 1, 1),
    ],
)
def test_pool_shutdown_during_creation_rejects_lease_handoff(
    close_kwargs: dict[str, Any], expected_slots: int, expected_quarantined: int
) -> None:
    entered = threading.Event()
    unblock = threading.Event()
    created: list[FakeApi] = []

    def factory() -> FakeApi:
        entered.set()
        assert unblock.wait(timeout=5)
        api = FakeApi(**close_kwargs)
        created.append(api)
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    errors: list[BaseException] = []
    leases: list[Any] = []

    def acquire() -> None:
        try:
            leases.append(pool.acquire())
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    thread = threading.Thread(target=acquire)
    thread.start()
    assert entered.wait(timeout=5)
    pool.shutdown()
    unblock.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert leases == []
    assert [type(e) for e in errors] == [ConnectionError]
    assert "shut down" in str(errors[0])
    assert len(created) == 1
    assert created[0].close_calls == 1
    assert pool.slots_used == expected_slots
    assert pool.quarantined_count == expected_quarantined


@pytest.mark.parametrize(
    ("close_kwargs", "expected_slots", "expected_quarantined"),
    [
        ({"close_ok": True}, 0, 0),
        ({"close_ok": False}, 1, 1),
        ({"close_raises": True}, 1, 1),
    ],
)
def test_pool_shutdown_winning_at_grant_boundary_rejects_checkout(
    close_kwargs: dict[str, Any], expected_slots: int, expected_quarantined: int
) -> None:
    factory_entered = threading.Event()
    allow_factory_return = threading.Event()
    created: list[FakeApi] = []

    def factory() -> FakeApi:
        factory_entered.set()
        assert allow_factory_return.wait(timeout=5)
        api = FakeApi(**close_kwargs)
        created.append(api)
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    errors: list[BaseException] = []
    leases: list[Any] = []

    def acquire() -> None:
        try:
            leases.append(pool.acquire())
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    thread = threading.Thread(target=acquire)
    thread.start()
    assert factory_entered.wait(timeout=5)
    # Hold the condition so acquire parks entering the grant critical section,
    # after factory returns. shutdown() re-enters it from this thread and so
    # commits before the grant can.
    with pool._cond:
        allow_factory_return.set()
        pool.shutdown()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert leases == []
    assert [type(e) for e in errors] == [ConnectionError]
    assert "shut down" in str(errors[0])
    assert len(created) == 1
    assert created[0].close_calls == 1
    assert pool.slots_used == expected_slots
    assert pool.quarantined_count == expected_quarantined


def test_pool_grant_committed_before_shutdown_defers_cleanup_until_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grant_entered = threading.Event()
    allow_grant = threading.Event()
    created: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        created.append(api)
        return api

    class BlockingLease(Lease):
        def __init__(self, pool: SessionPool, api: Any) -> None:
            grant_entered.set()
            assert allow_grant.wait(timeout=5)
            super().__init__(pool, api)

    monkeypatch.setattr("session_pool.Lease", BlockingLease)
    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    errors: list[BaseException] = []
    leases: list[Any] = []

    def acquire() -> None:
        try:
            leases.append(pool.acquire())
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    thread = threading.Thread(target=acquire)
    thread.start()
    assert grant_entered.wait(timeout=5)

    def shutdown() -> None:
        pool.shutdown()

    shutdown_thread = threading.Thread(target=shutdown)
    shutdown_thread.start()
    # Grant construction is the commit point: it must hold the condition, so
    # shutdown cannot acquire it or close the pool until the grant commits.
    probe_acquired = pool._cond.acquire(blocking=False)
    if probe_acquired:
        pool._cond.release()
    allow_grant.set()
    thread.join(timeout=5)
    shutdown_thread.join(timeout=5)
    assert not thread.is_alive()
    assert not shutdown_thread.is_alive()
    assert errors == []
    assert len(leases) == 1
    assert leases[0].api is created[0]
    assert created[0].close_calls == 0
    leases[0].release()
    assert created[0].close_calls == 1
    assert pool.slots_used == 0
    assert pool.quarantined_count == 0
    assert not probe_acquired


def test_pool_quarantines_when_close_raises() -> None:
    made: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi(close_raises=True)
        made.append(api)
        return api

    pool = SessionPool(factory, size=1, wait_seconds=0.2)
    lease = pool.acquire()
    lease.invalidate()
    lease.release()
    assert pool.quarantined_count == 1
    with pytest.raises(ConnectionError, match="pool exhausted"):
        pool.acquire()
    assert len(made) == 1
    pool.shutdown()


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({}, (2, 1.0)),
        ({"BLOOMBERG_SYNC_POOL_SIZE": "3", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "2.5"}, (3, 2.5)),
        ({"BLOOMBERG_SYNC_POOL_SIZE": "0", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "0"}, (2, 1.0)),
        (
            {"BLOOMBERG_SYNC_POOL_SIZE": "-1", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "-2"},
            (2, 1.0),
        ),
        (
            {"BLOOMBERG_SYNC_POOL_SIZE": "abc", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "abc"},
            (2, 1.0),
        ),
        (
            {"BLOOMBERG_SYNC_POOL_SIZE": "2.5", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "inf"},
            (2, 1.0),
        ),
        (
            {"BLOOMBERG_SYNC_POOL_SIZE": "", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": ""},
            (2, 1.0),
        ),
        ({"BLOOMBERG_SYNC_POOL_SIZE": 4, "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": 2}, (4, 2.0)),
        (
            {"BLOOMBERG_SYNC_POOL_SIZE": "5", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "nan"},
            (5, 1.0),
        ),
        (
            {"BLOOMBERG_SYNC_POOL_WAIT_SECONDS": str(threading.TIMEOUT_MAX)},
            (2, float(threading.TIMEOUT_MAX)),
        ),
        (
            {"BLOOMBERG_SYNC_POOL_WAIT_SECONDS": str(threading.TIMEOUT_MAX * 2)},
            (2, 1.0),
        ),
    ],
)
def test_resolve_pool_settings(config: dict[str, Any], expected: tuple[int, float]) -> None:
    result = resolve_pool_settings(config)
    assert result == expected
    assert isinstance(result[0], int)
    assert isinstance(result[1], float)


def test_pool_creation_starts_no_sessions() -> None:
    calls: list[bool] = []

    def factory() -> FakeApi:
        calls.append(True)
        return FakeApi()

    pool = SessionPool(factory, size=2, wait_seconds=1)
    assert calls == []
    assert pool.closed is False
    assert pool.size == 2
    assert pool.wait_seconds == 1.0
    pool.shutdown()
    assert calls == []
    assert pool.closed is True

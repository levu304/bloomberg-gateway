import logging
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def _is_invalidated(api: Any) -> bool:
    return bool(getattr(api, "invalidated", False) or getattr(api, "_invalidated", False))


def _stop_unconfirmed(api: Any) -> bool:
    # Retained refresh/receive-abort stop failures: a later cleanup stop
    # confirming stop cannot clear quarantine for a pooled wrapper.
    return bool(
        getattr(api, "_refresh_stop_unconfirmed", False)
        or getattr(api, "_abort_stop_unconfirmed", False)
    )


def _close(api: Any) -> bool:
    close = getattr(api, "close", None)
    if not callable(close):
        return True
    try:
        result = close()
    except Exception:
        logger.exception("Failed to stop Bloomberg session discarded by pool")
        return False
    return True if result is None else bool(result)


class Lease:
    """Exclusive lease; release once, even on double release."""

    def __init__(self, pool: "SessionPool", api: Any) -> None:
        self._pool = pool
        self.api = api
        self._released = False
        self._forced_invalidate = False

    def __enter__(self) -> Any:
        return self.api

    def __exit__(self, *args: Any) -> None:
        self.release()

    def invalidate(self) -> None:
        self._forced_invalidate = True

    def release(self) -> None:
        self._pool._release(self)


class SessionPool:
    """Lazy bounded pool of exclusive synchronous sessions.

    Slots count idle, leased, reserved, and quarantined (unconfirmed-stop)
    sessions. Native creation/stop never runs under the pool lock.
    """

    def __init__(
        self,
        factory: Callable[[], Any],
        *,
        size: int = 2,
        wait_seconds: float = 1.0,
    ) -> None:
        self._factory = factory
        self._size = size
        self._wait_seconds = float(wait_seconds)
        self._cond = threading.Condition()
        self._idle: list[Any] = []
        self._slots_used = 0
        self._quarantined = 0
        self._closed = False

    @property
    def size(self) -> int:
        return self._size

    @property
    def wait_seconds(self) -> float:
        return self._wait_seconds

    @property
    def closed(self) -> bool:
        with self._cond:
            return self._closed

    @property
    def idle_count(self) -> int:
        with self._cond:
            return len(self._idle)

    @property
    def quarantined_count(self) -> int:
        with self._cond:
            return self._quarantined

    @property
    def slots_used(self) -> int:
        with self._cond:
            return self._slots_used

    def acquire(self) -> Lease:
        deadline = time.monotonic() + self._wait_seconds
        waited = False
        while True:
            with self._cond:
                if self._closed:
                    raise ConnectionError("Bloomberg session pool is shut down")
                # After any wait, the original deadline wins over a late
                # wakeup: a capacity change is not a grant to an expired waiter.
                if waited and time.monotonic() >= deadline:
                    raise ConnectionError("Bloomberg session pool exhausted: no session available")
                if self._idle:
                    return Lease(self, self._idle.pop())
                if self._slots_used < self._size:
                    self._slots_used += 1
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ConnectionError("Bloomberg session pool exhausted: no session available")
                waited = True
                self._cond.wait(remaining)
        try:
            api = self._factory()
        except BaseException as exc:
            with self._cond:
                # Factory reports stop_confirmed=False when cleanup after native
                # session creation could not confirm stop; quarantine the slot.
                if getattr(exc, "stop_confirmed", True):
                    self._slots_used -= 1
                else:
                    self._quarantined += 1
                    logger.error(
                        "Bloomberg session slot quarantined after unconfirmed stop; "
                        "restart required to recover capacity"
                    )
                self._cond.notify_all()
            raise
        # Commit the grant under the same lock as the shutdown check so
        # shutdown either wins before the lease exists or loses to it.
        with self._cond:
            if not self._closed:
                return Lease(self, api)
        ok = _close(api)
        with self._cond:
            if ok:
                self._slots_used -= 1
            else:
                self._quarantined += 1
                logger.error(
                    "Bloomberg session slot quarantined after unconfirmed stop; "
                    "restart required to recover capacity"
                )
            self._cond.notify_all()
        raise ConnectionError("Bloomberg session pool is shut down")

    def _release(self, lease: Lease) -> None:
        with self._cond:
            if lease._released:
                return
            lease._released = True
            healthy = (
                not self._closed
                and not lease._forced_invalidate
                and not _is_invalidated(lease.api)
                and not _stop_unconfirmed(lease.api)
            )
            if healthy:
                self._idle.append(lease.api)
                self._cond.notify_all()
                return
        # Capture before cleanup (outside the lock): a later confirmed stop
        # cannot clear quarantine from a failed pooled refresh/abort stop.
        stop_unconfirmed = _stop_unconfirmed(lease.api)
        ok = _close(lease.api)
        with self._cond:
            if ok and not stop_unconfirmed:
                self._slots_used -= 1
            else:
                self._quarantined += 1
                logger.error(
                    "Bloomberg session slot quarantined after unconfirmed stop; "
                    "restart required to recover capacity"
                )
            self._cond.notify_all()

    def shutdown(self) -> None:
        with self._cond:
            if self._closed:
                return
            self._closed = True
            idle = self._idle
            self._idle = []
            self._cond.notify_all()
        failed = sum(0 if _close(api) else 1 for api in idle)
        with self._cond:
            self._slots_used -= len(idle) - failed
            self._quarantined += failed
            if failed:
                logger.error(
                    "Bloomberg session slot quarantined after unconfirmed stop; "
                    "restart required to recover capacity"
                )
            self._cond.notify_all()

    def __enter__(self) -> "SessionPool":
        return self

    def __exit__(self, *args: Any) -> None:
        self.shutdown()

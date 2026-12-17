"""Daily Bloomberg quota guard: LIMIT detection, breaker, optional budget.

Terminal-independent (stdlib only) like ``session_pool.py``. State is
per-process in-memory: breaker and consumed hits reset on process restart
and roll over lazily at the next process-local midnight.
"""

import json
import math
import threading
from collections.abc import Callable, Sized
from datetime import date, datetime, time, timedelta
from typing import Any, Optional, Union


class QuotaExceededError(ConnectionError):
    """Bloomberg daily hit quota exhausted (LIMIT responseError)."""


def _is_limit_category(value: Any) -> bool:
    return isinstance(value, str) and value.strip().upper() == "LIMIT"


def _dict_is_limit(payload: dict[Any, Any]) -> bool:
    for key, value in payload.items():
        if not isinstance(key, str):
            continue
        lowered = key.lower()
        if lowered == "responseerror":
            return is_quota_limit(value)
        if lowered == "category":
            return _is_limit_category(value)
    return False


def _element_is_limit(element: Any) -> bool:
    has_element = getattr(element, "hasElement", None)
    get_element = getattr(element, "getElement", None)
    if not callable(has_element) or not callable(get_element):
        return False
    try:
        if not has_element("category"):
            return False
        return _is_limit_category(get_element("category").getValue())
    except Exception:
        return False


def is_quota_limit(payload: Any) -> bool:
    """True when a responseError payload's category is LIMIT.

    Tolerant of the shapes consumers actually hold: parsed ``toPy()``
    dicts, element trees (``hasElement``/``getElement``), messages with
    only ``toPy()``, and JSON strings. Anything else is not a limit.
    """
    if isinstance(payload, dict):
        return _dict_is_limit(payload)
    if isinstance(payload, str):
        text = payload.strip()
        if text[:1] in ("{", "["):
            try:
                return is_quota_limit(json.loads(text))
            except ValueError:
                return False
        return False
    if isinstance(payload, (list, tuple)):
        return any(is_quota_limit(item) for item in payload)

    has_element = getattr(payload, "hasElement", None)
    get_element = getattr(payload, "getElement", None)
    if callable(has_element) and callable(get_element):
        try:
            if has_element("responseError") and _element_is_limit(get_element("responseError")):
                return True
            if has_element("category") and _element_is_limit(payload):
                return True
        except Exception:
            pass
    to_py = getattr(payload, "toPy", None)
    if callable(to_py):
        try:
            converted = to_py()
        except Exception:
            return False
        if converted is not payload:
            return is_quota_limit(converted)
    return False


def raise_if_quota_limit(payload: Any) -> None:
    """Raise QuotaExceededError when the payload is a LIMIT responseError."""
    if is_quota_limit(payload):
        raise QuotaExceededError("Bloomberg daily quota exceeded (LIMIT responseError)")


def _count(values: Union[str, bytes, Sized, None]) -> int:
    if values is None:
        return 0
    if isinstance(values, (str, bytes)):
        return 1
    return len(values)


def refdata_weight(tickers: Union[str, Sized, None], fields: Union[str, Sized, None]) -> int:
    """Hit weight for refdata/index-field requests: tickers x fields."""
    return _count(tickers) * _count(fields)


def bulk_weight(tickers: Union[str, Sized, None], fields: Union[str, Sized, None]) -> int:
    """Nominal hit weight for bulk requests: tickers x fields."""
    return _count(tickers) * _count(fields)


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


_PERIOD_DAYS: dict[str, int] = {
    "D": 1,
    "DAILY": 1,
    "W": 7,
    "WEEKLY": 7,
    "M": 30,
    "MONTHLY": 30,
    "Q": 91,
    "QUARTERLY": 91,
    "S": 182,
    "SEMI_ANNUALLY": 182,
    "SEMI_ANNUAL": 182,
    "SEMIANNUALLY": 182,
    "Y": 365,
    "YEARLY": 365,
    "ANNUAL": 365,
    "ANNUALLY": 365,
}


def estimated_periods(
    start_date: Any = None,
    end_date: Any = None,
    periodicity: Any = None,
) -> int:
    """Estimated data periods in an inclusive date range, rounded up.

    Defaults to daily (the HistoricalDataRequest default); unknown or
    unparseable inputs estimate a single period.
    """
    start = _parse_date(start_date)
    end = _parse_date(end_date)
    if start is None or end is None:
        return 1
    days = max(1, (end - start).days + 1)
    key = str(periodicity).strip().upper().replace(" ", "_") if periodicity else "DAILY"
    step = _PERIOD_DAYS.get(key, 1)
    return -(-days // step)


def historical_weight(
    tickers: Union[str, Sized, None],
    fields: Union[str, Sized, None],
    start_date: Any = None,
    end_date: Any = None,
    periodicity: Any = None,
) -> int:
    """Hit weight for historical requests: tickers x fields x periods."""
    return _count(tickers) * _count(fields) * estimated_periods(start_date, end_date, periodicity)


class QuotaGuard:
    """Thread-safe daily breaker plus optional hit-budget admission."""

    def __init__(
        self,
        budget: Optional[int] = None,
        *,
        enabled: bool = True,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._budget = budget
        self._enabled = enabled
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now().astimezone())
        self._lock = threading.Lock()
        self._day: Optional[date] = None
        self._tripped_on: Optional[date] = None
        self._consumed = 0

    @property
    def budget(self) -> Optional[int]:
        return self._budget

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _rollover_locked(self, now: datetime) -> date:
        today = now.date()
        if self._day != today:
            self._day = today
            self._consumed = 0
            if self._tripped_on is not None and self._tripped_on < today:
                self._tripped_on = None
        return today

    @property
    def consumed(self) -> int:
        with self._lock:
            self._rollover_locked(self._clock())
            return self._consumed

    @property
    def tripped(self) -> bool:
        with self._lock:
            today = self._rollover_locked(self._clock())
            return self._tripped_on is not None and self._tripped_on == today

    def admit(self, weight: int) -> bool:
        """Consume ``weight`` hits when admitted; never consume on refusal."""
        weight = max(0, weight)
        with self._lock:
            today = self._rollover_locked(self._clock())
            if not self._enabled:
                return True
            if self._tripped_on is not None and self._tripped_on == today:
                return False
            if self._budget is None or weight == 0:
                return True
            if weight > self._budget - self._consumed:
                return False
            self._consumed += weight
            return True

    def trip(self) -> None:
        """Trip the breaker until the next process-local midnight."""
        with self._lock:
            today = self._rollover_locked(self._clock())
            if self._enabled:
                self._tripped_on = today

    def remaining(self) -> Optional[int]:
        """Hits left today, or None in breaker-only/disabled mode."""
        with self._lock:
            self._rollover_locked(self._clock())
            if not self._enabled or self._budget is None:
                return None
            return self._budget - self._consumed

    def reset_at(self, when: Optional[datetime] = None) -> datetime:
        """Next local midnight after ``when`` (default: now)."""
        now = when if when is not None else self._clock()
        tomorrow = now.date() + timedelta(days=1)
        return datetime.combine(tomorrow, time.min, tzinfo=now.tzinfo)

    def reset_at_iso(self, when: Optional[datetime] = None) -> str:
        return self.reset_at(when).isoformat()

    def retry_after_seconds(self, when: Optional[datetime] = None) -> int:
        now = when if when is not None else self._clock()
        return max(0, math.ceil((self.reset_at(now) - now).total_seconds()))

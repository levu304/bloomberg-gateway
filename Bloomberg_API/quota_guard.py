"""Daily Bloomberg quota guard: LIMIT detection, breaker, optional budget.

Terminal-independent (stdlib only) like ``session_pool.py``. State is
per-process in-memory: breaker and consumed hits reset on process restart
and roll over lazily at the next process-local midnight.
"""

import json
import logging
import math
import threading
from collections.abc import Callable, Iterable, Sized
from datetime import date, datetime, time, timedelta
from typing import Any, Optional, Union

logger = logging.getLogger(__name__)


class QuotaExceededError(ConnectionError):
    """Bloomberg daily hit quota exhausted (LIMIT responseError)."""


# The serving process registers its guard here (app.py) so downstream
# consumers can gate the LIMIT raise on the kill-switch without threading
# the guard through every signature. No active guard means enabled.
_active_guard: Optional["QuotaGuard"] = None


def set_active_quota_guard(guard: Optional["QuotaGuard"]) -> None:
    global _active_guard
    _active_guard = guard


def quota_guard_enabled() -> bool:
    return _active_guard is None or _active_guard.enabled


def _is_limit_category(value: Any) -> bool:
    return isinstance(value, str) and value.strip().upper() == "LIMIT"


# shortcut: provisionally any LIMIT counts except workflow-review class
# (-4002 / WORKFLOW_REVIEW_NEEDED); tighten to an enumerated allowlist
# when terminal capture (task 5.1) lists the daily-exhaustion codes.
_WORKFLOW_REVIEW_CODE = -4002


def _is_workflow_review(values: Iterable[Any]) -> bool:
    for value in values:
        if isinstance(value, bool):
            continue
        try:
            if value == _WORKFLOW_REVIEW_CODE:
                return True
        except Exception:
            continue
        if isinstance(value, str) and (
            value.strip() == str(_WORKFLOW_REVIEW_CODE) or "WORKFLOW" in value.upper()
        ):
            return True
    return False


def _error_dict_is_quota(payload: dict[Any, Any]) -> bool:
    category: Any = None
    identifying: list[Any] = []
    for key, value in payload.items():
        if not isinstance(key, str):
            continue
        lowered = key.lower()
        if lowered == "category":
            category = value
        elif lowered in ("subcategory", "sub_category", "code", "message"):
            identifying.append(value)
    return _is_limit_category(category) and not _is_workflow_review(identifying)


def _dict_is_limit(payload: dict[Any, Any]) -> bool:
    # Key-order independent: a nested responseError is authoritative and a
    # leading non-LIMIT category never masks it (and vice versa).
    nested = [
        value
        for key, value in payload.items()
        if isinstance(key, str) and key.lower() == "responseerror"
    ]
    if nested:
        return any(is_quota_limit(value) for value in nested)
    return _error_dict_is_quota(payload)


def _element_value(element: Any, name: str) -> tuple[bool, Any]:
    """(ok, value); access failures are logged and reported as not-ok."""
    try:
        if not element.hasElement(name):
            return True, None
        return True, element.getElement(name).getValue()
    except Exception:
        logger.warning(
            "quota classifier: responseError element %r unreadable; treating as non-quota",
            name,
            exc_info=True,
        )
        return False, None


def _element_is_limit(element: Any) -> bool:
    has_element = getattr(element, "hasElement", None)
    get_element = getattr(element, "getElement", None)
    if not callable(has_element) or not callable(get_element):
        return False
    ok, category = _element_value(element, "category")
    if not ok or category is None:
        return False
    if not _is_limit_category(category):
        return False
    identifying: list[Any] = []
    for name in ("subcategory", "subCategory", "code", "message"):
        ok, value = _element_value(element, name)
        if not ok:
            return False
        if value is not None:
            identifying.append(value)
    return not _is_workflow_review(identifying)


def is_quota_limit(payload: Any) -> bool:
    """True when a responseError is a daily-exhaustion LIMIT.

    Category ``LIMIT`` counts unless identifying fields mark it as a
    non-exhaustion workflow-review limit (provisional; see task 5.1).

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
            logger.warning(
                "quota classifier: element access failed; treating as non-quota",
                exc_info=True,
            )
    to_py = getattr(payload, "toPy", None)
    if callable(to_py):
        try:
            converted = to_py()
        except Exception:
            logger.warning(
                "quota classifier: toPy() failed; treating as non-quota",
                exc_info=True,
            )
            return False
        if converted is not payload:
            return is_quota_limit(converted)
    return False


def raise_if_quota_limit(payload: Any, enabled: Optional[bool] = None) -> None:
    """Raise QuotaExceededError when the payload is a daily-exhaustion LIMIT.

    ``enabled=None`` follows the active guard's kill-switch: disabled
    means no raise, so consumers keep their legacy LIMIT handling.
    """
    if enabled is None:
        enabled = quota_guard_enabled()
    if enabled and is_quota_limit(payload):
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
    return refdata_weight(tickers, fields)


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
        if budget is not None and (
            isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0
        ):
            raise ValueError("budget must be None or a positive integer")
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

    @staticmethod
    def _reset_at_from(now: datetime) -> datetime:
        tomorrow = now.date() + timedelta(days=1)
        return datetime.combine(tomorrow, time.min, tzinfo=now.tzinfo)

    def reset_at(self, when: Optional[datetime] = None) -> datetime:
        """Next local midnight after ``when`` (default: now)."""
        now = when if when is not None else self._clock()
        return self._reset_at_from(now)

    def reset_at_iso(self, when: Optional[datetime] = None) -> str:
        return self.reset_at(when).isoformat()

    def retry_after_seconds(self, when: Optional[datetime] = None) -> int:
        now = when if when is not None else self._clock()
        return max(0, math.ceil((self._reset_at_from(now) - now).total_seconds()))

    def reset_info(self, when: Optional[datetime] = None) -> tuple[datetime, int]:
        """(reset_at, Retry-After seconds) from a single clock read."""
        now = when if when is not None else self._clock()
        reset_at = self._reset_at_from(now)
        retry_after = max(0, math.ceil((reset_at - now).total_seconds()))
        return reset_at, retry_after

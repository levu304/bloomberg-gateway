"""Quota guard unit tests: breaker, budget admission, weights, classifier."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest
from quota_guard import (
    QuotaExceededError,
    QuotaGuard,
    bulk_weight,
    estimated_periods,
    historical_weight,
    is_quota_limit,
    raise_if_quota_limit,
    refdata_weight,
    set_active_quota_guard,
)
from utils import resolve_quota_settings

Day0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)


class _Clock:
    def __init__(self, now: datetime = Day0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, days: int = 1) -> None:
        self.now += timedelta(days=days)


class _El:
    """Minimal element fake: hasElement/getElement/getValue tree."""

    def __init__(
        self, name: str, value: Any = None, children: Optional[list["_El"]] = None
    ) -> None:
        self._name = name
        self._value = value
        self._children = children or []

    def hasElement(self, name: Any) -> bool:
        return any(c._name == str(name) for c in self._children)

    def getElement(self, name: Any) -> "_El":
        for c in self._children:
            if c._name == str(name):
                return c
        return _El(str(name))

    def getValue(self) -> Any:
        return self._value


def _guard(budget: Optional[int] = None, enabled: bool = True) -> QuotaGuard:
    return QuotaGuard(budget=budget, enabled=enabled, clock=_Clock())


# --- resolve_quota_settings ---------------------------------------------------


def test_resolve_quota_settings_defaults_to_breaker_only() -> None:
    # WHY: seat cap unknown until WAPI sizing; unset must never invent a budget.
    assert resolve_quota_settings({}) == (None, True)
    assert resolve_quota_settings({"BLOOMBERG_DAILY_HIT_BUDGET": ""}) == (None, True)
    assert resolve_quota_settings({"BLOOMBERG_DAILY_HIT_BUDGET": None}) == (None, True)


@pytest.mark.parametrize("raw", ["0", "-5", "abc", "12.5", " ", True])
def test_resolve_quota_settings_invalid_budget_falls_back_without_raising(raw: Any) -> None:
    assert resolve_quota_settings({"BLOOMBERG_DAILY_HIT_BUDGET": raw}) == (None, True)


def test_resolve_quota_settings_positive_budget_and_kill_switch() -> None:
    assert resolve_quota_settings({"BLOOMBERG_DAILY_HIT_BUDGET": " 250 "}) == (250, True)
    cfg = {"BLOOMBERG_DAILY_HIT_BUDGET": "250", "BLOOMBERG_QUOTA_GUARD_ENABLED": "off"}
    assert resolve_quota_settings(cfg) == (250, False)
    assert resolve_quota_settings({"BLOOMBERG_QUOTA_GUARD_ENABLED": " OFF "}) == (None, False)
    assert resolve_quota_settings({"BLOOMBERG_QUOTA_GUARD_ENABLED": "on"}) == (None, True)
    assert resolve_quota_settings({"BLOOMBERG_QUOTA_GUARD_ENABLED": 123}) == (None, True)


# --- QuotaGuard admission -----------------------------------------------------


def test_admission_consumes_weight_and_refuses_over_budget_without_consuming() -> None:
    guard = _guard(budget=10)
    assert guard.admit(6) is True
    assert guard.remaining() == 4
    assert guard.admit(5) is False
    assert guard.remaining() == 4  # refusal must not consume
    assert guard.admit(4) is True
    assert guard.remaining() == 0
    assert guard.admit(0) is True  # weight-0 admits at zero remaining
    assert guard.admit(1) is False


def test_disabled_budget_admits_everything_and_counts_nothing() -> None:
    guard = _guard(budget=None)
    assert guard.admit(999_999) is True
    assert guard.remaining() is None
    assert guard.consumed == 0


def test_trip_refuses_all_weights_until_rollover() -> None:
    clock = _Clock()
    guard = QuotaGuard(budget=10, enabled=True, clock=clock)
    assert guard.admit(3) is True
    guard.trip()
    assert guard.tripped is True
    assert guard.admit(0) is False
    assert guard.admit(1) is False
    clock.advance()
    assert guard.tripped is False
    assert guard.remaining() == 10  # consumed reset with the breaker
    assert guard.admit(10) is True


def test_rollover_resets_consumed_at_local_midnight() -> None:
    clock = _Clock()
    guard = QuotaGuard(budget=5, enabled=True, clock=clock)
    assert guard.admit(5) is True
    assert guard.admit(1) is False
    clock.now = datetime(2026, 12, 17, 23, 59, 59, tzinfo=timezone.utc)
    assert guard.admit(1) is False  # same local date: still exhausted
    clock.advance(days=1)
    assert guard.admit(5) is True


def test_disabled_guard_bypasses_admission_and_tripping() -> None:
    guard = _guard(budget=1, enabled=False)
    assert guard.admit(100) is True
    guard.trip()
    assert guard.tripped is False
    assert guard.admit(100) is True


def test_concurrent_admits_never_overshoot_budget() -> None:
    guard = _guard(budget=100)

    def attempt() -> bool:
        return guard.admit(10)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _i: attempt(), range(20)))
    assert results.count(True) == 10
    assert guard.remaining() == 0


def test_reset_at_is_next_local_midnight_and_retry_after_counts_seconds() -> None:
    guard = QuotaGuard(budget=None, enabled=True, clock=_Clock())
    assert guard.reset_at().isoformat() == "2026-12-18T00:00:00+00:00"
    assert guard.retry_after_seconds() == 14 * 3600


def test_quota_exceeded_error_is_connection_error() -> None:
    # WHY: routes and pool discard semantics key off ConnectionError; the
    # quota error must slot in before it, not beside it.
    assert issubclass(QuotaExceededError, ConnectionError)


# --- weights ------------------------------------------------------------------


def test_refdata_and_bulk_weights_count_duplicates_as_supplied() -> None:
    assert refdata_weight(["ACB", "ACB"], ["PX_LAST", "VOLUME"]) == 4
    assert bulk_weight(["ACB"], ["F1", "F2", "F3"]) == 3
    assert refdata_weight([], ["PX_LAST"]) == 0


def test_historical_weight_multiplies_estimated_periods_rounded_up() -> None:
    # 2024-01-01..2024-01-07 inclusive = 7 daily periods.
    assert estimated_periods("20240101", "20240107") == 7
    assert historical_weight(["A", "B"], ["PX_LAST"], "20240101", "20240107") == 14
    # Weekly over 8 inclusive days rounds up to 2 periods.
    assert estimated_periods("20240101", "20240108", "WEEKLY") == 2
    assert historical_weight(["A"], ["F1", "F2"], "20240101", "20240108", "W") == 4
    # Monthly over a 30-day range is a single period.
    assert estimated_periods("2024-01-01", "2024-01-30", "MONTHLY") == 1
    # Missing/unparseable dates estimate the minimum single period.
    assert estimated_periods(None, None) == 1
    assert estimated_periods("soon", "later") == 1


# --- LIMIT classifier ---------------------------------------------------------


def test_classifier_detects_limit_category_in_dict_shapes() -> None:
    assert is_quota_limit({"responseError": {"category": "LIMIT", "code": 1}}) is True
    assert is_quota_limit({"category": "LIMIT"}) is True
    assert is_quota_limit({"responseError": {"category": "limit"}}) is True
    assert is_quota_limit('{"responseError": {"category": "LIMIT"}}') is True


def test_classifier_detects_limit_category_in_element_tree() -> None:
    msg = _El(
        "msg",
        children=[_El("responseError", children=[_El("category", "LIMIT")])],
    )
    assert is_quota_limit(msg) is True


@pytest.mark.parametrize(
    "payload",
    [
        {"responseError": {"category": "OTHER"}},
        {"responseError": "bad ticker"},
        "bad ticker",
        {"results": {"category": "support_data"}},
        {},
        None,
        42,
    ],
)
def test_classifier_ignores_non_limit_payloads(payload: Any) -> None:
    # WHY: non-LIMIT responseError keeps legacy behavior (spec scenario);
    # a stray "category" outside responseError is data, not an error signal.
    assert is_quota_limit(payload) is False


def test_classifier_tolerates_broken_element_values() -> None:
    class _Bad(_El):
        def getValue(self) -> Any:
            raise ValueError("boom")

    msg = _El("msg", children=[_El("responseError", children=[_Bad("category", "LIMIT")])])
    assert is_quota_limit(msg) is False


def test_workflow_review_limit_is_not_daily_exhaustion() -> None:
    # WHY: the 2026-12-17 terminal probe returned LIMIT/WORKFLOW_REVIEW_NEEDED
    # on every refdata request; treating it as exhaustion would false-trip the
    # breaker for a full day.
    payload = {
        "responseError": {
            "category": "LIMIT",
            "subcategory": "WORKFLOW_REVIEW_NEEDED",
            "code": -4002,
            "message": "workflow review needed",
        }
    }
    assert is_quota_limit(payload) is False
    assert is_quota_limit({"responseError": {"category": "LIMIT", "code": -4002}}) is False


def test_daily_exhaustion_limit_is_quota() -> None:
    payload = {
        "responseError": {
            "category": "LIMIT",
            "subcategory": "DAILY_LIMIT_REACHED",
            "message": "daily limit reached",
        }
    }
    assert is_quota_limit(payload) is True


def test_mixed_order_dict_non_limit_category_never_masks_nested_response_error() -> None:
    # WHY: dict key order must not hide a nested exhaustion responseError
    # behind an unrelated leading category key.
    payload = {
        "category": "OTHER",
        "responseError": {"category": "LIMIT", "subcategory": "DAILY_LIMIT_REACHED"},
    }
    assert is_quota_limit(payload) is True


def test_workflow_review_limit_in_element_tree_is_not_quota() -> None:
    msg = _El(
        "msg",
        children=[
            _El(
                "responseError",
                children=[
                    _El("category", "LIMIT"),
                    _El("subcategory", "WORKFLOW_REVIEW_NEEDED"),
                    _El("code", -4002),
                ],
            )
        ],
    )
    assert is_quota_limit(msg) is False


def test_broken_element_is_logged_miss(caplog: pytest.LogCaptureFixture) -> None:
    class _Bad(_El):
        def getValue(self) -> Any:
            raise ValueError("boom")

    msg = _El("msg", children=[_El("responseError", children=[_Bad("category", "LIMIT")])])
    with caplog.at_level(logging.WARNING, logger="quota_guard"):
        assert is_quota_limit(msg) is False
    assert any(
        "quota" in record.getMessage().lower() or "element" in record.getMessage().lower()
        for record in caplog.records
    )


def test_raise_if_quota_limit_gated_by_active_guard() -> None:
    payload = {"responseError": {"category": "LIMIT", "subcategory": "DAILY_LIMIT_REACHED"}}
    set_active_quota_guard(QuotaGuard(enabled=False))
    try:
        raise_if_quota_limit(payload)  # disabled: legacy handling, no raise
        with pytest.raises(QuotaExceededError):
            set_active_quota_guard(QuotaGuard(enabled=True))
            raise_if_quota_limit(payload)
    finally:
        set_active_quota_guard(None)


@pytest.mark.parametrize("bad_budget", [0, -1, True, 1.5, "10"])
def test_guard_constructor_rejects_non_positive_budget(bad_budget: Any) -> None:
    with pytest.raises(ValueError):
        QuotaGuard(budget=bad_budget)


def test_reset_info_reads_clock_once() -> None:
    calls: list[int] = []

    def clock() -> datetime:
        calls.append(1)
        # Second read would cross midnight; pair must stay on one read.
        return Day0 if len(calls) == 1 else Day0 + timedelta(days=1)

    guard = QuotaGuard(budget=None, enabled=True, clock=clock)
    reset_at, retry_after = guard.reset_info()
    assert len(calls) == 1
    assert reset_at.isoformat() == "2026-12-18T00:00:00+00:00"
    assert retry_after == 14 * 3600


def test_classifier_reads_message_topy_when_no_element_tree() -> None:
    class _Msg:
        def hasElement(self, _name: Any) -> bool:
            return False

        def toPy(self) -> Any:
            return {"responseError": {"category": "LIMIT"}}

    assert is_quota_limit(_Msg()) is True

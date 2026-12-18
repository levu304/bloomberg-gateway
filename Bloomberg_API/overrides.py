import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from pytz import UnknownTimeZoneError, timezone

PRSV_COLS: list[str] = [
    "raw",
    "has_date",
    "cache",
    "cache_days",
    "col_maps",
    "keep_one",
    "price_only",
    "port",
    "log",
    "timeout",
    "sess",
]

ELEMENTS: list[str] = [
    "periodicityAdjustment",
    "periodicitySelection",
    "currency",
    "nonTradingDayFillOption",
    "nonTradingDayFillMethod",
    "maxDataPoints",
    "returnEIDs",
    "returnRelativeDate",
    "overrideOption",
    "pricingOption",
    "adjustmentNormal",
    "adjustmentAbnormal",
    "adjustmentSplit",
    "adjustmentFollowDPDF",
    "calendarCodeOverride",
]

ELEM_KEYS: dict[str, str] = dict(
    PeriodAdj="periodicityAdjustment",
    PerAdj="periodicityAdjustment",
    Period="periodicitySelection",
    Per="periodicitySelection",
    Currency="currency",
    Curr="currency",
    FX="currency",
    Days="nonTradingDayFillOption",
    Fill="nonTradingDayFillMethod",
    Points="maxDataPoints",
    # 'returnEIDs', 'returnRelativeDate',
    Quote="overrideOption",
    QuoteType="pricingOption",
    QtTyp="pricingOption",
    CshAdjNormal="adjustmentNormal",
    CshAdjAbnormal="adjustmentAbnormal",
    CapChg="adjustmentSplit",
    UseDPDF="adjustmentFollowDPDF",
    Calendar="calendarCodeOverride",
)

ELEM_VALS: dict[str, dict[Any, Any]] = dict(
    periodicityAdjustment=dict(
        A="ACTUAL",
        C="CALENDAR",
        F="FISCAL",
    ),
    periodicitySelection=dict(
        D="DAILY", W="WEEKLY", M="MONTHLY", Q="QUARTERLY", S="SEMI_ANNUALLY", Y="YEARLY"
    ),
    nonTradingDayFillOption=dict(
        N="NON_TRADING_WEEKDAYS",
        W="NON_TRADING_WEEKDAYS",
        Weekdays="NON_TRADING_WEEKDAYS",
        C="ALL_CALENDAR_DAYS",
        A="ALL_CALENDAR_DAYS",
        All="ALL_CALENDAR_DAYS",
        T="ACTIVE_DAYS_ONLY",
        Trading="ACTIVE_DAYS_ONLY",
    ),
    nonTradingDayFillMethod=dict(
        C="PREVIOUS_VALUE",
        P="PREVIOUS_VALUE",
        Previous="PREVIOUS_VALUE",
        B="NIL_VALUE",
        Blank="NIL_VALUE",
        NA="NIL_VALUE",
    ),
    overrideOption=dict(
        A="OVERRIDE_OPTION_GPA",
        G="OVERRIDE_OPTION_GPA",
        Average="OVERRIDE_OPTION_GPA",
        C="OVERRIDE_OPTION_CLOSE",
        Close="OVERRIDE_OPTION_CLOSE",
    ),
    pricingOption=dict(
        P="PRICING_OPTION_PRICE",
        Price="PRICING_OPTION_PRICE",
        Y="PRICING_OPTION_YIELD",
        Yield="PRICING_OPTION_YIELD",
    ),
)


# --- request-input validation (bound-ticker-field-inputs) ---

MAX_TICKERS = 100
MAX_FIELDS = 100
MAX_EVENT_TYPES = 10
MAX_DURATION_SECONDS = 2592000
MAX_INTERVAL_MINUTES = 1440
MAX_RANGE_DAYS = 30
# String length caps (shared by Flask routes and MCP tools): list elements
# and override values are short tokens; free-text parameters may be longer.
MAX_LIST_ELEMENT_CHARS = 256
MAX_OVERRIDE_VALUE_CHARS = 256
MAX_FREE_TEXT_CHARS = 4096

_ELEMENT_KEYS: frozenset[str] = frozenset(ELEM_KEYS) | frozenset(ELEM_KEYS.values())
REFDATA_ALLOWED_KEYS: frozenset[str] = _ELEMENT_KEYS | frozenset(PRSV_COLS) | {"DVD_Start_Dt"}
INTRADAY_ALLOWED_KEYS: frozenset[str] = _ELEMENT_KEYS | {
    "start_datetime",
    "end_datetime",
    "interval",
    "duration",
    "tz",
    "adjust",
}


def _validate_list(values: Sequence[str], name: str, cap: int, *, required: bool) -> None:
    if required and not values:
        raise ValueError(f"{name}: at least 1 required")
    if len(values) > cap:
        raise ValueError(f"{name}: at most {cap} allowed, got {len(values)}")
    if any(not value.strip() for value in values):
        raise ValueError(f"{name}: values must not be blank")
    if any(len(value) > MAX_LIST_ELEMENT_CHARS for value in values):
        raise ValueError(f"{name}: elements at most {MAX_LIST_ELEMENT_CHARS} characters allowed")


def validate_tickers(tickers: Sequence[str]) -> None:
    """Raise ValueError unless 1..MAX_TICKERS tickers are supplied."""
    _validate_list(tickers, "tickers", MAX_TICKERS, required=True)


def validate_indices(indices: Sequence[str]) -> None:
    """Raise ValueError unless 1..MAX_TICKERS indices are supplied."""
    _validate_list(indices, "indices", MAX_TICKERS, required=True)


def validate_fields(fields: Sequence[str]) -> None:
    """Raise ValueError unless 1..MAX_FIELDS fields are supplied."""
    _validate_list(fields, "fields", MAX_FIELDS, required=True)


def validate_field_ids(field_ids: Sequence[str]) -> None:
    """Raise ValueError unless 1..MAX_FIELDS field ids are supplied.

    Errors name ``field_ids`` (the MCP ``bloomberg_get_field_info`` parameter),
    not ``fields``.
    """
    _validate_list(field_ids, "field_ids", MAX_FIELDS, required=True)


def validate_event_types(event_types: Sequence[str], *, required: bool = False) -> None:
    """Raise ValueError when more than MAX_EVENT_TYPES event types are supplied.

    With ``required=True``, an empty list is also rejected.
    """
    _validate_list(event_types, "eventTypes", MAX_EVENT_TYPES, required=required)


def _validate_keys(keys: Iterable[str], allowed: frozenset[str]) -> None:
    for key in keys:
        if key not in allowed:
            raise ValueError(f"unknown parameter: {key}")


def validate_refdata_keys(keys: Iterable[str]) -> None:
    """Raise ValueError naming the first key outside the RefData allowlist."""
    _validate_keys(keys, REFDATA_ALLOWED_KEYS)


def validate_intraday_keys(keys: Iterable[str]) -> None:
    """Raise ValueError naming the first key outside the intraday allowlist."""
    _validate_keys(keys, INTRADAY_ALLOWED_KEYS)


def validate_text_param(value: Any, name: str) -> None:
    """Raise ValueError naming ``name`` when a free-text value is over-length.

    Non-string values (including ``None`` for missing Flask query params)
    pass: required/blank rules stay with the caller or pydantic model.
    """
    if isinstance(value, str) and len(value) > MAX_FREE_TEXT_CHARS:
        raise ValueError(f"{name}: at most {MAX_FREE_TEXT_CHARS} characters allowed")


def validate_override_values(overrides: Mapping[str, Any]) -> None:
    """Raise ValueError naming the override key for unsupported value types.

    Allowed scalars: strings (within the length cap), booleans, integers,
    and finite floats. Containers and null reject instead of being coerced
    downstream, which would hide caller errors. Flask query values are
    always strings, so they keep their current behavior.
    """
    for key, value in overrides.items():
        if isinstance(value, str):
            if len(value) > MAX_OVERRIDE_VALUE_CHARS:
                raise ValueError(f"{key}: at most {MAX_OVERRIDE_VALUE_CHARS} characters allowed")
        elif isinstance(value, bool) or isinstance(value, int):
            continue
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"{key}: must be a finite number, got {value!r}")
        else:
            raise ValueError(f"{key}: unsupported override value type {type(value).__name__}")


def parse_int_param(value: Any, name: str) -> int:
    """Convert a query value to int, raising ValueError naming the parameter."""
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: must be an integer, got {value!r}") from None


INTRADAY_DATETIME_FMT = "%Y-%m-%dT%H:%M:%S"


def validate_intraday_window(params: Mapping[str, Any]) -> None:
    """Validate interval/duration, each supplied datetime, ``tz``, and range.

    Each supplied ``start_datetime``/``end_datetime`` must parse as
    ``YYYY-MM-DDTHH:MM:SS`` (one-sided windows included); a supplied ``tz``
    must be a non-blank pytz-resolvable name — the same rules the intraday
    handlers apply downstream. The 30-day range check runs only when both
    datetimes parse. An explicit ``end_datetime`` before ``start_datetime``
    is reversed and rejects naming ``end_datetime``; equal timestamps and
    one-sided windows keep existing behavior.
    """
    if "interval" in params:
        interval = parse_int_param(params["interval"], "interval")
        if not 1 <= interval <= MAX_INTERVAL_MINUTES:
            raise ValueError(
                f"interval: must be between 1 and {MAX_INTERVAL_MINUTES}, got {interval}"
            )
    if "duration" in params:
        duration = parse_int_param(params["duration"], "duration")
        if duration > MAX_DURATION_SECONDS:
            raise ValueError(f"duration: at most {MAX_DURATION_SECONDS} allowed, got {duration}")
        if duration < 1:
            raise ValueError(f"duration: at least 1 allowed, got {duration}")
    parsed: dict[str, datetime] = {}
    for name in ("start_datetime", "end_datetime"):
        if name not in params:
            continue
        value = params[name]
        try:
            parsed[name] = datetime.strptime(str(value), INTRADAY_DATETIME_FMT)
        except ValueError:
            raise ValueError(f"{name}: must match YYYY-MM-DDTHH:MM:SS, got {value!r}") from None
    if "tz" in params:
        tz_value = params["tz"]
        tz_text = str(tz_value).strip() if tz_value is not None else ""
        if not tz_text:
            raise ValueError(f"tz: must be a non-blank timezone name, got {tz_value!r}")
        try:
            timezone(tz_text)
        except UnknownTimeZoneError:
            raise ValueError(f"tz: unknown timezone {tz_value!r}") from None
    if "start_datetime" in parsed and "end_datetime" in parsed:
        if parsed["end_datetime"] < parsed["start_datetime"]:
            raise ValueError("end_datetime: must not precede start_datetime")
        if parsed["end_datetime"] - parsed["start_datetime"] > timedelta(days=MAX_RANGE_DAYS):
            raise ValueError(f"start_datetime/end_datetime range exceeds {MAX_RANGE_DAYS} days")


def proc_ovrds(**kwargs: Any) -> Iterator[tuple[str, Any]]:
    """
    Bloomberg overrides
    Args:
        **kwargs: overrides
    Returns:
        list of tuples
    Examples:
        >>> list(proc_ovrds(DVD_Start_Dt='20180101'))
        [('DVD_Start_Dt', '20180101')]
        >>> list(proc_ovrds(DVD_Start_Dt='20180101', cache=True, has_date=True))
        [('DVD_Start_Dt', '20180101')]
    """
    excluded = list(ELEM_KEYS.keys()) + list(ELEM_KEYS.values()) + PRSV_COLS
    for k, v in kwargs.items():
        if k not in excluded:
            yield k, v


def proc_elms(**kwargs: Any) -> Iterator[tuple[str, Any]]:
    """
    Bloomberg overrides for elements
    Args:
        **kwargs: overrides
    Returns:
        list of tuples
    Examples:
        >>> list(proc_elms(PerAdj='A', Per='W'))
        [('periodicityAdjustment', 'ACTUAL'), ('periodicitySelection', 'WEEKLY')]
        >>> list(proc_elms(Days='A', Fill='B'))
        [('nonTradingDayFillOption', 'ALL_CALENDAR_DAYS'), ('nonTradingDayFillMethod', 'NIL_VALUE')]
        >>> list(proc_elms(CshAdjNormal=False, CshAdjAbnormal=True))
        [('adjustmentNormal', False), ('adjustmentAbnormal', True)]
        >>> list(proc_elms(Per='W', Quote='Average', start_date='2018-01-10'))
        [('periodicitySelection', 'WEEKLY'), ('overrideOption', 'OVERRIDE_OPTION_GPA')]
        >>> list(proc_elms(QuoteType='Y'))
        [('pricingOption', 'PRICING_OPTION_YIELD')]
        >>> list(proc_elms(QuoteType='Y', cache=True))
        [('pricingOption', 'PRICING_OPTION_YIELD')]
    """
    included = list(ELEM_KEYS.keys()) + list(ELEM_KEYS.values())
    for k, v in kwargs.items():
        if (k in included) and (k not in PRSV_COLS):
            yield ELEM_KEYS.get(k, k), ELEM_VALS.get(ELEM_KEYS.get(k, k), dict()).get(v, v)

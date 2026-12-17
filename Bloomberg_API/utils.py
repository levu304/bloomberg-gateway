import math
import threading
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Optional

import pandas as pd


def resolve_env(config: Mapping[str, Any]) -> str:
    # Exact "production" only; unset/empty/unknown fall back to development (issue #10).
    return "production" if config.get("ENV") == "production" else "development"


def resolve_pool_settings(config: Mapping[str, Any]) -> tuple[int, float]:
    """Return (pool size, checkout wait seconds); invalid values use defaults."""
    size = 2
    raw_size = config.get("BLOOMBERG_SYNC_POOL_SIZE")
    try:
        if not isinstance(raw_size, bool):
            parsed_size = int(str(raw_size).strip())
            if parsed_size > 0:
                size = parsed_size
    except (TypeError, ValueError):
        pass
    wait = 1.0
    raw_wait = config.get("BLOOMBERG_SYNC_POOL_WAIT_SECONDS")
    try:
        if not isinstance(raw_wait, bool):
            parsed_wait = float(str(raw_wait).strip())
            if math.isfinite(parsed_wait) and 0 < parsed_wait <= threading.TIMEOUT_MAX:
                wait = parsed_wait
    except (TypeError, ValueError):
        pass
    return size, wait


def resolve_quota_settings(config: Mapping[str, Any]) -> tuple[Optional[int], bool]:
    """Return (daily hit budget or None, guard enabled); invalid never raises."""
    budget: Optional[int] = None
    raw_budget = config.get("BLOOMBERG_DAILY_HIT_BUDGET")
    try:
        if not isinstance(raw_budget, bool):
            parsed_budget = int(str(raw_budget).strip())
            if parsed_budget > 0:
                budget = parsed_budget
    except (TypeError, ValueError):
        pass
    enabled = str(config.get("BLOOMBERG_QUOTA_GUARD_ENABLED", "")).strip().lower() != "off"
    return budget, enabled


def fmt_dt(dt: Any, fmt: str = "%Y-%m-%d") -> str:
    """
    Format date string
    Args:
        dt: any date format
        fmt: output date format
    Returns:
        str: date format
    Examples:
        >>> fmt_dt(dt='2018-12')
        '2018-12-01'
        >>> fmt_dt(dt='2018-12-31', fmt='%Y%m%d')
        '20181231'
    """
    return pd.Timestamp(dt).strftime(fmt)


def flatten(
    iterable: Any, maps: Optional[dict[Any, Any]] = None, unique: bool = False
) -> list[Any]:
    """
    Flatten any array of items to list
    Args:
        iterable: any array or value
        maps: map items to values
        unique: drop duplicates
    Returns:
        list: flattened list
    References:
        https://stackoverflow.com/a/40857703/1332656
    Examples:
        >>> flatten('abc')
        ['abc']
        >>> flatten(1)
        [1]
        >>> flatten(1.)
        [1.0]
        >>> flatten(['ab', 'cd', ['xy', 'zz']])
        ['ab', 'cd', 'xy', 'zz']
        >>> flatten(['ab', ['xy', 'zz']], maps={'xy': '0x'})
        ['ab', '0x', 'zz']
    """
    if iterable is None:
        return []
    if maps is None:
        maps = dict()

    if isinstance(iterable, (str, int, float)):
        return [maps.get(iterable, iterable)]

    x = [maps.get(item, item) for item in _to_gen_(iterable)]
    return list(set(x)) if unique else x


def _to_gen_(iterable: Iterable[Any]) -> Iterator[Any]:
    """
    Recursively iterate lists and tuples
    """
    for elm in iterable:
        if isinstance(elm, Iterable) and not isinstance(elm, (str, bytes)):
            yield from _to_gen_(elm)
        else:
            yield elm

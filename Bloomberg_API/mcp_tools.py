"""MCP tool handlers over the pooled ``ApiBB`` layer (no FastMCP here).

Sync handlers materialize results inside a pool lease and release before
formatting; intraday handlers mirror the Flask routes (transient ``ApiBB``,
awaited call, ``close()`` in ``finally``). Errors raise ``ToolError`` with a
``validation`` / ``connection`` / ``upstream`` classification prefix.
"""

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from typing import Any, Literal, Optional, Protocol, Union, cast

import pandas as pd
from mcp.server.fastmcp.exceptions import ToolError
from overrides import (
    parse_int_param,
    validate_event_types,
    validate_field_ids,
    validate_fields,
    validate_indices,
    validate_intraday_keys,
    validate_intraday_window,
    validate_override_values,
    validate_refdata_keys,
    validate_text_param,
    validate_tickers,
)
from pydantic import BaseModel, ConfigDict, Field
from pytz import AmbiguousTimeError, NonExistentTimeError, UnknownTimeZoneError, timezone
from utils import fmt_dt

ResponseFormat = Literal["json", "markdown"]
ToolOutput = Union[list[Any], dict[str, Any], str]

UPSTREAM_FAILURE_PREFIX = "Failed to open //blp/"
DEFAULT_MAX_ROWS = 100
DEFAULT_MAX_CHARS = 20000
# Safe floor for MCP_MAX_CHARS: above the longest complete truncation
# notice, so a complete notice fits even when no row (or header) fits.
MIN_MAX_CHARS = 128
INTRADAY_CONCURRENCY_LIMIT = 2

logger = logging.getLogger(__name__)

# One semaphore/limiter per event loop per role: a module-level object would
# bind to the first loop that waits on it and break when reused under a
# different loop. The two roles are deliberately distinct objects: the
# tool-call gate bounds admitted transient ApiBB constructions, while the
# native-session limiter bounds live process_intra sessions inside each
# admitted call. Sharing one object would deadlock (gate holds both
# permits, workers wait).
_intraday_semaphore: Optional[asyncio.Semaphore] = None
_intraday_semaphore_loop: Optional[asyncio.AbstractEventLoop] = None
_native_session_limiter: Optional["NativeSessionLimiter"] = None
_native_session_limiter_loop: Optional[asyncio.AbstractEventLoop] = None


class NativeSessionLimiter:
    """Shared two-permit limiter on live native intraday sessions.

    Owned by the MCP server (one per event loop, shared by the bar and
    tick handlers, passed through ``ApiBB.get_bar_data`` /
    ``get_tick_data`` to the fan-out in
    ``BloombergApi.get_intraday_data``): each worker acquires before
    ``process_intra`` creates a native session and returns the permit
    only after confirmed cleanup. An unconfirmed stop quarantines the
    permit — its native session may still be live — until process
    restart, mirroring the session pool's stop-confirmation policy.
    Quarantine wakes waiters with a connection error when no healthy
    permit remains; new work then fails fast without creating a session.
    """

    def __init__(self, permits: int = INTRADAY_CONCURRENCY_LIMIT) -> None:
        self._permits = permits
        self._available = permits
        self._quarantined = 0
        self._waiters: list[asyncio.Future[None]] = []

    @property
    def quarantined_count(self) -> int:
        """Permits held by unconfirmed stops until restart."""
        return self._quarantined

    async def acquire(self) -> None:
        """Take one healthy permit, waiting while capacity can return.

        Raises ConnectionError immediately when every permit is
        quarantined, and wakes with the same error if the last healthy
        permit is quarantined while this caller waits.
        """
        if self._available == 0 and self._quarantined >= self._permits:
            raise ConnectionError(
                "intraday native session capacity quarantined after unconfirmed stop; "
                "restart required to recover capacity"
            )
        while self._available == 0:
            fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._waiters.append(fut)
            try:
                await fut
            except BaseException:
                if fut in self._waiters:
                    self._waiters.remove(fut)
                raise
            if self._available == 0 and self._quarantined >= self._permits:
                raise ConnectionError(
                    "intraday native session capacity quarantined after unconfirmed stop; "
                    "restart required to recover capacity"
                )
        self._available -= 1

    def release(self) -> None:
        """Return one confirmed-cleanup permit and wake one waiter."""
        self._available += 1
        self._wake_one()

    def quarantine(self) -> None:
        """Hold one permit out of circulation until restart; log and wake.

        Mirrors the session pool: an unconfirmed stop leaves a possibly
        live session, so the permit never returns in this process.
        Waiters wake only when no healthy permit can ever return (all
        quarantined); otherwise they keep waiting on remaining capacity.
        """
        self._quarantined += 1
        logger.error(
            "Intraday native session permit quarantined after unconfirmed stop; "
            "restart required to recover capacity"
        )
        if self._quarantined >= self._permits:
            self._wake_all()

    def _wake_one(self) -> None:
        while self._waiters:
            fut = self._waiters.pop(0)
            if not fut.done():
                fut.set_result(None)
                return

    def _wake_all(self) -> None:
        waiters, self._waiters = self._waiters, []
        for fut in waiters:
            if not fut.done():
                fut.set_result(None)


def _native_session_slot() -> NativeSessionLimiter:
    """Shared two-permit limiter on live native intraday sessions.

    One limiter per event loop, shared by the bar and tick handlers and
    passed through ``ApiBB.get_bar_data``/``get_tick_data`` to the fan-out
    in ``BloombergApi.get_intraday_data``: each worker acquires before
    ``process_intra`` creates a native session and releases after its
    confirmed cleanup (``quarantine`` on unconfirmed stop). So
    overlapping calls cap at two live confirmed-plus-quarantined
    sessions in total.
    """
    global _native_session_limiter, _native_session_limiter_loop
    loop = asyncio.get_running_loop()
    if _native_session_limiter is None or _native_session_limiter_loop is not loop:
        _native_session_limiter = NativeSessionLimiter(INTRADAY_CONCURRENCY_LIMIT)
        _native_session_limiter_loop = loop
    return _native_session_limiter


# Server-owned native-shutdown executor (PR #88, 19.3): two workers,
# owned by the MCP server lifecycle. The two-permit admission limit
# bounds concurrent stops, so two workers always suffice while keeping
# shutdown off the synchronous tools' default executor. Set by
# ``mcp_server.build_server``; ``None`` (direct handler calls, tests)
# keeps the default-executor stop path. One process serves one server,
# so a module slot — like the limiter/semaphore — is sufficient.
_stop_executor: Optional[ThreadPoolExecutor] = None


def _current_stop_executor() -> Optional[ThreadPoolExecutor]:
    """Server-owned stop executor, or ``None`` for the default path."""
    return _stop_executor


def _set_stop_executor(executor: Optional[ThreadPoolExecutor]) -> None:
    """Register the server-owned stop executor (``None`` clears it)."""
    global _stop_executor
    _stop_executor = executor


def shutdown_stop_executor() -> None:
    """Drain and drop the server-owned stop executor, if any.

    Called by the server lifecycle after outstanding intraday work has
    settled, so no queued stop can still need a worker. Idempotent and
    safe when nothing was ever registered.
    """
    global _stop_executor
    executor, _stop_executor = _stop_executor, None
    if executor is not None:
        executor.shutdown(wait=True)


def _intraday_slot() -> asyncio.Semaphore:
    """Semaphore bounding concurrent transient intraday sessions to two."""
    global _intraday_semaphore, _intraday_semaphore_loop
    loop = asyncio.get_running_loop()
    if _intraday_semaphore is None or _intraday_semaphore_loop is not loop:
        _intraday_semaphore = asyncio.Semaphore(INTRADAY_CONCURRENCY_LIMIT)
        _intraday_semaphore_loop = loop
    return _intraday_semaphore


class PoolLike(Protocol):
    """Structural pool surface handlers need (real ``SessionPool`` or a fake)."""

    def acquire(self) -> AbstractContextManager[Any]:
        """Lease one pooled API object."""
        ...


# --- input models -------------------------------------------------------------


class _BaseInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    response_format: ResponseFormat = "json"


class ReferenceDataInput(_BaseInput):
    tickers: list[str]
    fields: list[str]
    overrides: dict[str, Any] = Field(default_factory=dict)


class HistoricalDataInput(_BaseInput):
    tickers: list[str]
    fields: list[str]
    start_date: str = Field(min_length=1)
    end_date: str = Field(min_length=1)
    adjust: Optional[str] = None


class BulkDataInput(_BaseInput):
    tickers: list[str]
    fields: list[str]
    overrides: dict[str, Any] = Field(default_factory=dict)


class IntradayBarsInput(_BaseInput):
    tickers: list[str]
    eventTypes: list[str]
    interval: Optional[int] = None
    duration: Optional[int] = None
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    tz: Optional[str] = None
    adjust: Optional[str] = None


class IntradayTicksInput(_BaseInput):
    tickers: list[str]
    eventTypes: list[str]
    duration: Optional[int] = None
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    tz: Optional[str] = None
    adjust: Optional[str] = None


class BqlInput(_BaseInput):
    expression: str = Field(min_length=1)


class SearchFieldsInput(_BaseInput):
    search: str = Field(min_length=1)


class FieldInfoInput(_BaseInput):
    field_ids: list[str] = Field(min_length=1)


class UniverseInput(_BaseInput):
    indices: list[str] = Field(min_length=1)
    fields: Optional[list[str]] = None


# --- formatting ---------------------------------------------------------------


def resolve_format_caps(config: Mapping[str, Any]) -> tuple[int, int]:
    """Return (max rows, max chars) for markdown; invalid values fall back."""
    max_rows = DEFAULT_MAX_ROWS
    try:
        raw_rows = config.get("MCP_MAX_ROWS")
        if not isinstance(raw_rows, bool):
            parsed_rows = int(str(raw_rows).strip())
            if parsed_rows > 0:
                max_rows = parsed_rows
    except (TypeError, ValueError):
        pass
    max_chars = DEFAULT_MAX_CHARS
    try:
        raw_chars = config.get("MCP_MAX_CHARS")
        if not isinstance(raw_chars, bool):
            parsed_chars = int(str(raw_chars).strip())
            if parsed_chars >= MIN_MAX_CHARS:
                max_chars = parsed_chars
    except (TypeError, ValueError):
        pass
    return max_rows, max_chars


def _rows_of(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [row if isinstance(row, dict) else {"value": row} for row in data]
    if isinstance(data, dict):
        return [{"key": key, "value": value} for key, value in data.items()]
    return [{"value": data}]


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("|", "\\|").replace("\n", " ")


def format_result(
    data: Any, response_format: ResponseFormat, max_rows: int, max_chars: int
) -> ToolOutput:
    """JSON passthrough by default; opt-in capped markdown with visible truncation."""
    if isinstance(data, pd.DataFrame):
        data = data.to_dict("records")
    if response_format == "json":
        return cast(ToolOutput, data)
    if response_format != "markdown":
        raise ValueError(f"response_format: unsupported format {response_format!r}")
    rows = _rows_of(data)
    if not rows:
        return "(no rows)"
    total = len(rows)

    def _render(shown: int) -> str:
        # Columns derive only from displayed rows; with no displayed rows
        # the header is dropped and only the complete notice remains.
        displayed = rows[:shown]
        columns: list[str] = []
        for row in displayed:
            for key in row:
                if key not in columns:
                    columns.append(key)
        lines: list[str] = []
        if displayed:
            lines.append("| " + " | ".join(_cell(col) for col in columns) + " |")
            lines.append("| " + " | ".join("---" for _ in columns) + " |")
            lines.extend(
                "| " + " | ".join(_cell(row.get(col)) for col in columns) + " |"
                for row in displayed
            )
        text = "\n".join(lines)
        if shown < total:
            notice = f"Truncated: showing {shown} of {total} rows."
            text = f"{text}\n\n{notice}" if text else notice
        return text

    # Largest shown count whose complete output (header + rows + notice)
    # fits the cap; the notice is never sliced. Caps below MIN_MAX_CHARS
    # are rejected by resolve_format_caps, so the notice-only render fits.
    for shown in range(max(0, min(total, max_rows)), -1, -1):
        text = _render(shown)
        if len(text) <= max_chars:
            return text
    return _render(0)


# --- error classification / execution helpers ---------------------------------


def _check_upstream(data: Any) -> None:
    if isinstance(data, str) and data.startswith(UPSTREAM_FAILURE_PREFIX):
        raise ToolError(f"upstream error: {data}")


def _finish(
    data: Any, response_format: ResponseFormat, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    """Format after the lease is released; caps from ``config`` or the environment."""
    _check_upstream(data)
    max_rows, max_chars = resolve_format_caps(os.environ if config is None else config)
    return format_result(data, response_format, max_rows, max_chars)


def _finish_classified(
    data: Any, response_format: ResponseFormat, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    """``_finish`` with catch-all classification: unexpected formatting errors
    surface as a generic connection tool error, traceback logged server-side."""
    try:
        return _finish(data, response_format, config)
    except ToolError:
        raise
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    except Exception:
        logger.exception("Unexpected error formatting MCP tool result")
        raise ToolError("connection error: upstream operation failed") from None


def _execute_sync(
    pool: PoolLike,
    validate: Callable[[], None],
    call: Callable[[Any], Any],
    response_format: ResponseFormat,
    config: Optional[Mapping[str, Any]] = None,
) -> ToolOutput:
    try:
        validate()
        with pool.acquire() as api:
            data = call(api)
    except ToolError:
        raise
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    except Exception:
        logger.exception("Unexpected error in MCP sync tool handler")
        raise ToolError("connection error: upstream operation failed") from None
    return _finish_classified(data, response_format, config)


# --- sync handlers ------------------------------------------------------------


def get_reference_data(
    pool: PoolLike, inp: ReferenceDataInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_tickers(inp.tickers)
        validate_fields(inp.fields)
        validate_refdata_keys(inp.overrides.keys())
        validate_override_values(inp.overrides)

    return _execute_sync(
        pool,
        validate,
        lambda api: api.get_field_data(tickers=inp.tickers, flds=inp.fields, **inp.overrides),
        inp.response_format,
        config,
    )


def get_historical_data(
    pool: PoolLike, inp: HistoricalDataInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_tickers(inp.tickers)
        validate_fields(inp.fields)
        for name, value in (("start_date", inp.start_date), ("end_date", inp.end_date)):
            try:
                fmt_dt(value)
            except ValueError as e:
                raise ValueError(f"{name}: invalid date {value!r}") from e

    return _execute_sync(
        pool,
        validate,
        lambda api: api.get_historical_data(
            tickers=inp.tickers,
            fields=inp.fields,
            start_date=inp.start_date,
            end_date=inp.end_date,
            adjust=inp.adjust,
        ),
        inp.response_format,
        config,
    )


def get_bulk_data(
    pool: PoolLike, inp: BulkDataInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_tickers(inp.tickers)
        validate_fields(inp.fields)
        validate_refdata_keys(inp.overrides.keys())
        validate_override_values(inp.overrides)

    return _execute_sync(
        pool,
        validate,
        lambda api: api.get_bulk_data(tickers=inp.tickers, flds=inp.fields, **inp.overrides),
        inp.response_format,
        config,
    )


def run_bql(
    pool: PoolLike, inp: BqlInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_text_param(inp.expression, "expression")

    return _execute_sync(
        pool,
        validate,
        lambda api: api.get_bql_data(inp.expression),
        inp.response_format,
        config,
    )


def search_fields(
    pool: PoolLike, inp: SearchFieldsInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_text_param(inp.search, "search")

    return _execute_sync(
        pool, validate, lambda api: api.field_search(inp.search), inp.response_format, config
    )


def get_field_info(
    pool: PoolLike, inp: FieldInfoInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_field_ids(inp.field_ids)

    return _execute_sync(
        pool, validate, lambda api: api.field_info(inp.field_ids), inp.response_format, config
    )


def get_universe(
    pool: PoolLike, inp: UniverseInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    """Lease only for members; optional field lookup uses a fresh lease."""
    try:
        validate_indices(inp.indices)
        if inp.fields:
            validate_fields(inp.fields)
        with pool.acquire() as api:
            members = api.getIndexMembers(inp.indices)
        data: Any = members
        if inp.fields:
            with pool.acquire() as api:
                data = api.get_field_data(tickers=members, flds=inp.fields)
    except ToolError:
        raise
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    except Exception:
        logger.exception("Unexpected error in MCP universe tool handler")
        raise ToolError("connection error: upstream operation failed") from None
    return _finish_classified(data, inp.response_format, config)


# --- intraday handlers ----------------------------------------------------------


async def _intraday(
    tickers: list[str],
    event_types: list[str],
    params: dict[str, Any],
    call: Callable[[Any], Any],
    api_factory: Optional[Callable[[], Any]],
    response_format: ResponseFormat,
    config: Optional[Mapping[str, Any]] = None,
    *,
    is_tick: bool = False,
    stop_executor: Optional[ThreadPoolExecutor] = None,
) -> ToolOutput:
    try:
        # PR #88 (19.2): normalize `tz` before validation so the trimmed
        # name is both validated and dispatched natively. Pydantic already
        # strips via the server path; handler-level inputs (direct calls)
        # must not forward a padded name the native handlers reject.
        if "tz" in params and isinstance(params["tz"], str):
            params["tz"] = params["tz"].strip()
        validate_tickers(tickers)
        validate_event_types(event_types, required=True)
        validate_intraday_keys(params.keys())
        validate_intraday_window(params)
        if "interval" in params:
            params["interval"] = parse_int_param(params["interval"], "interval")
        if "duration" in params:
            params["duration"] = parse_int_param(params["duration"], "duration")
        # PR #87 (18.2): `adjust` is recognizable on the tick boundary so it
        # fails with a named validation error instead of being silently
        # ignored by the native tick request. Bars keep honoring `adjust`.
        if is_tick and "adjust" in params:
            raise ValueError("adjust: unsupported for intraday ticks")
        # PR #87 (18.1): resolve explicit tick wall-clock times in the
        # requested (or default) timezone before any session construction,
        # so outgoing instants do not depend on the server timezone. Bars
        # keep their existing string/datetime behavior untouched.
        if is_tick and ("start_datetime" in params or "end_datetime" in params):
            _resolve_tick_window(params)
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except Exception:
        logger.exception("Unexpected error validating MCP intraday tool input")
        raise ToolError("connection error: upstream operation failed") from None
    if api_factory is None:
        from blp1 import ApiBB

        api_factory = ApiBB
    # PR #88 (19.3): route the native stop to the server-owned executor
    # when one is configured; direct handler calls without one keep the
    # default-executor path (existing tests, embedders).
    params["stop_executor"] = stop_executor
    async with _intraday_slot():
        api: Any = None
        try:
            api = api_factory()
            data = await call(api)
        except ToolError:
            raise
        except ValueError as e:
            raise ToolError(f"validation error: {e}") from e
        except ConnectionError as e:
            raise ToolError(f"connection error: {e}") from e
        except Exception:
            logger.exception("Unexpected error in MCP intraday tool handler")
            raise ToolError("connection error: upstream operation failed") from None
        finally:
            if api is not None:
                try:
                    api.close()
                except Exception:
                    logger.exception("Failed to close transient intraday session")
    return _finish_classified(data, response_format, config)


def _present(params: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if value is not None}


def _tick_zone(tz_value: Any) -> Any:
    """Requested tick timezone (default Asia/Ho_Chi_Minh) for resolution.

    ``validate_intraday_window`` already rejected blank/unknown names, so
    only a resolvable name reaches here. Resolution uses pytz (the
    intraday handlers' timezone library) rather than the system tz
    database, whose availability for IANA names is host-dependent.
    """
    return timezone(str(tz_value).strip()) if tz_value is not None else timezone("Asia/Ho_Chi_Minh")


def _resolve_tick_window(params: dict[str, Any]) -> None:
    """Resolve supplied tick endpoints to aware instants in ``params``.

    Each supplied ``start_datetime``/``end_datetime`` string is parsed as
    ``YYYY-MM-DDTHH:MM:SS`` and localized in the requested timezone
    (default ``Asia/Ho_Chi_Minh``). Ambiguous or nonexistent wall-clock
    times raise ``ValueError`` naming that parameter. A missing endpoint
    stays missing: the native handler derives it with the effective
    ``duration`` (parsed just before this runs), preserving one-sided
    rules. ``tz`` is kept in ``params`` so the native tick handler
    receives the same zone.
    """
    from datetime import datetime

    zone = _tick_zone(params.get("tz"))
    for name in ("start_datetime", "end_datetime"):
        if name not in params:
            continue
        raw = params[name]
        naive = datetime.strptime(str(raw), "%Y-%m-%dT%H:%M:%S")
        try:
            # is_dst=None raises for ambiguous/nonexistent local times;
            # is_dst=False would silently pick an offset for both.
            params[name] = zone.localize(naive, is_dst=None)
        except (AmbiguousTimeError, NonExistentTimeError) as e:
            raise ValueError(f"{name}: ambiguous or nonexistent time {raw!r} in timezone") from e
        except UnknownTimeZoneError as e:
            raise ValueError(f"tz: unknown timezone {params.get('tz')!r}") from e


async def get_intraday_bars(
    inp: IntradayBarsInput,
    api_factory: Optional[Callable[[], Any]] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> ToolOutput:
    params = _present(
        {
            "interval": inp.interval,
            "duration": inp.duration,
            "start_datetime": inp.start_datetime,
            "end_datetime": inp.end_datetime,
            "tz": inp.tz,
            "adjust": inp.adjust,
        }
    )
    return await _intraday(
        inp.tickers,
        inp.eventTypes,
        params,
        lambda api: api.get_bar_data(
            tickers=inp.tickers,
            eventTypes=inp.eventTypes,
            session_limiter=_native_session_slot(),
            **params,
        ),
        api_factory,
        inp.response_format,
        config,
        stop_executor=_current_stop_executor(),
    )


async def get_intraday_ticks(
    inp: IntradayTicksInput,
    api_factory: Optional[Callable[[], Any]] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> ToolOutput:
    params = _present(
        {
            "duration": inp.duration,
            "start_datetime": inp.start_datetime,
            "end_datetime": inp.end_datetime,
            "tz": inp.tz,
            "adjust": inp.adjust,
        }
    )
    return await _intraday(
        inp.tickers,
        inp.eventTypes,
        params,
        lambda api: api.get_tick_data(
            tickers=inp.tickers,
            eventTypes=inp.eventTypes,
            session_limiter=_native_session_slot(),
            **params,
        ),
        api_factory,
        inp.response_format,
        config,
        is_tick=True,
        stop_executor=_current_stop_executor(),
    )

"""MCP tool handlers over the pooled ``ApiBB`` layer (no FastMCP here).

Sync handlers materialize results inside a pool lease and release before
formatting; intraday handlers mirror the Flask routes (transient ``ApiBB``,
awaited call, ``close()`` in ``finally``). Errors raise ``ToolError`` with a
``validation`` / ``connection`` / ``upstream`` classification prefix.
"""

import os
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import Any, Literal, Optional, Protocol, Union, cast

import pandas as pd
from mcp.server.fastmcp.exceptions import ToolError
from overrides import (
    parse_int_param,
    validate_event_types,
    validate_fields,
    validate_indices,
    validate_intraday_keys,
    validate_intraday_window,
    validate_refdata_keys,
    validate_tickers,
)
from pydantic import BaseModel, ConfigDict, Field
from utils import fmt_dt

ResponseFormat = Literal["json", "markdown"]
ToolOutput = Union[list[Any], dict[str, Any], str]

UPSTREAM_FAILURE_PREFIX = "Failed to open //blp/"
DEFAULT_MAX_ROWS = 100
DEFAULT_MAX_CHARS = 20000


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
            if parsed_chars > 0:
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
    columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    shown = rows[:max_rows]
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in shown:
        lines.append("| " + " | ".join(_cell(row.get(col)) for col in columns) + " |")
    text = "\n".join(lines)
    truncated = len(rows) > len(shown)
    if len(text) > max_chars:
        text = text[:max_chars]
        truncated = True
    if truncated:
        text += f"\n\nTruncated: showing {len(shown)} of {len(rows)} rows."
    return text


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
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    return _finish(data, response_format, config)


# --- sync handlers ------------------------------------------------------------


def get_reference_data(
    pool: PoolLike, inp: ReferenceDataInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_tickers(inp.tickers)
        validate_fields(inp.fields)
        validate_refdata_keys(inp.overrides.keys())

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
    return _execute_sync(
        pool,
        lambda: None,
        lambda api: api.get_bql_data(inp.expression),
        inp.response_format,
        config,
    )


def search_fields(
    pool: PoolLike, inp: SearchFieldsInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    return _execute_sync(
        pool, lambda: None, lambda api: api.field_search(inp.search), inp.response_format, config
    )


def get_field_info(
    pool: PoolLike, inp: FieldInfoInput, config: Optional[Mapping[str, Any]] = None
) -> ToolOutput:
    def validate() -> None:
        validate_fields(inp.field_ids)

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
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    return _finish(data, inp.response_format, config)


# --- intraday handlers ----------------------------------------------------------


async def _intraday(
    tickers: list[str],
    event_types: list[str],
    params: dict[str, Any],
    call: Callable[[Any], Any],
    api_factory: Optional[Callable[[], Any]],
    response_format: ResponseFormat,
    config: Optional[Mapping[str, Any]] = None,
) -> ToolOutput:
    try:
        validate_tickers(tickers)
        validate_event_types(event_types)
        validate_intraday_keys(params.keys())
        validate_intraday_window(params)
        if "interval" in params:
            params["interval"] = parse_int_param(params["interval"], "interval")
        if "duration" in params:
            params["duration"] = parse_int_param(params["duration"], "duration")
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    if api_factory is None:
        from blp1 import ApiBB

        api_factory = ApiBB
    api = api_factory()
    try:
        data = await call(api)
    except ValueError as e:
        raise ToolError(f"validation error: {e}") from e
    except ConnectionError as e:
        raise ToolError(f"connection error: {e}") from e
    finally:
        api.close()
    return _finish(data, response_format, config)


def _present(params: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if value is not None}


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
        lambda api: api.get_bar_data(tickers=inp.tickers, eventTypes=inp.eventTypes, **params),
        api_factory,
        inp.response_format,
        config,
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
        lambda api: api.get_tick_data(tickers=inp.tickers, eventTypes=inp.eventTypes, **params),
        api_factory,
        inp.response_format,
        config,
    )

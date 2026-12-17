"""MCP facade entrypoint: FastMCP assembly over ``mcp_tools`` handlers.

Stdio by default; streamable-http only when explicitly selected (env
``MCP_TRANSPORT`` or ``--http``). HTTP binds loopback unless ``MCP_HOST``
says otherwise, and non-loopback binds require ``MCP_API_KEY`` (Bearer).
"""

import argparse
import asyncio
import ipaddress
import logging
import os
import secrets
from collections.abc import Mapping, Sequence
from typing import Any, Optional, cast

import mcp_tools
import uvicorn
from dotenv import dotenv_values
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp_tools import (
    BqlInput,
    BulkDataInput,
    FieldInfoInput,
    HistoricalDataInput,
    IntradayBarsInput,
    IntradayTicksInput,
    PoolLike,
    ReferenceDataInput,
    ResponseFormat,
    SearchFieldsInput,
    ToolOutput,
    UniverseInput,
)
from pydantic import ValidationError
from utils import create_session_pool

logger = logging.getLogger(__name__)

config: Mapping[str, Any] = {**dotenv_values(".env.development"), **os.environ}

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
TRANSPORTS = ("stdio", "streamable-http")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def resolve_transport(cfg: Mapping[str, Any], cli_transport: Optional[str] = None) -> str:
    """Stdio unless streamable-http is explicitly selected; CLI wins over env."""
    if cli_transport:
        return cli_transport
    raw = str(cfg.get("MCP_TRANSPORT") or "stdio").strip().lower()
    return raw if raw in TRANSPORTS else "stdio"


def resolve_host(cfg: Mapping[str, Any]) -> str:
    raw = str(cfg.get("MCP_HOST") or "").strip()
    return raw or DEFAULT_HOST


def resolve_port(cfg: Mapping[str, Any]) -> int:
    """Configured port, falling back to the default when invalid."""
    raw = cfg.get("MCP_PORT")
    if isinstance(raw, bool):
        return DEFAULT_PORT
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def resolve_api_key(cfg: Mapping[str, Any]) -> str:
    return str(cfg.get("MCP_API_KEY") or "").strip()


def is_loopback_host(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ensure_http_bind_allowed(host: str, api_key: str) -> None:
    """Refuse non-loopback HTTP binds without an API key."""
    if not is_loopback_host(host) and not api_key:
        raise RuntimeError(f"MCP_API_KEY is required to bind HTTP to non-loopback host {host!r}")


class BearerAuthMiddleware:
    """Pure-ASGI Bearer gate: rejected requests never reach the MCP app."""

    def __init__(self, app: Any, api_key: str) -> None:
        self.app = app
        self.api_key = api_key

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not self.api_key:
            await self.app(scope, receive, send)
            return
        headers = {bytes(k): bytes(v) for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", b"")
        token = auth[7:] if auth.lower().startswith(b"bearer ") else b""
        if not secrets.compare_digest(token, self.api_key.encode()):
            body = b'{"error":"unauthorized"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def build_http_app(server: FastMCP, api_key: str) -> Any:
    """Streamable-HTTP ASGI app, Bearer-gated when a key is set."""
    app = server.streamable_http_app()
    if api_key:
        return BearerAuthMiddleware(app, api_key)
    return app


def _build_model(build: Any) -> Any:
    try:
        return build()
    except ValidationError as e:
        raise ToolError(f"validation error: {e}") from e


def _register_sync_tools(server: FastMCP, pool: PoolLike) -> None:
    @server.tool(name="bloomberg_get_reference_data")
    async def bloomberg_get_reference_data(
        tickers: list[str],
        fields: list[str],
        overrides: Optional[dict[str, Any]] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Reference (snapshot) `fields` values for `tickers`, e.g. PX_LAST."""
        inp = _build_model(
            lambda: ReferenceDataInput(
                tickers=tickers,
                fields=fields,
                overrides=overrides or {},
                response_format=response_format,
            )
        )
        return await asyncio.to_thread(mcp_tools.get_reference_data, pool, inp, config)

    @server.tool(name="bloomberg_get_historical_data")
    async def bloomberg_get_historical_data(
        tickers: list[str],
        fields: list[str],
        start_date: str,
        end_date: str,
        adjust: Optional[str] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Historical daily values for `tickers`/`fields` between start and end dates."""
        inp = _build_model(
            lambda: HistoricalDataInput(
                tickers=tickers,
                fields=fields,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                response_format=response_format,
            )
        )
        return await asyncio.to_thread(mcp_tools.get_historical_data, pool, inp, config)

    @server.tool(name="bloomberg_get_bulk_data")
    async def bloomberg_get_bulk_data(
        tickers: list[str],
        fields: list[str],
        overrides: Optional[dict[str, Any]] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Bulk/block field values (e.g. INDX_MEMBERS) for `tickers`."""
        inp = _build_model(
            lambda: BulkDataInput(
                tickers=tickers,
                fields=fields,
                overrides=overrides or {},
                response_format=response_format,
            )
        )
        return await asyncio.to_thread(mcp_tools.get_bulk_data, pool, inp, config)

    @server.tool(name="bloomberg_run_bql")
    async def bloomberg_run_bql(
        expression: str, response_format: ResponseFormat = "json"
    ) -> ToolOutput:
        """Run a Bloomberg BQL `expression` and return its result set."""
        inp = _build_model(lambda: BqlInput(expression=expression, response_format=response_format))
        return await asyncio.to_thread(mcp_tools.run_bql, pool, inp, config)

    @server.tool(name="bloomberg_search_fields")
    async def bloomberg_search_fields(
        search: str, response_format: ResponseFormat = "json"
    ) -> ToolOutput:
        """Search Bloomberg field mnemonics by keyword; see bloomberg_get_field_info."""
        inp = _build_model(
            lambda: SearchFieldsInput(search=search, response_format=response_format)
        )
        return await asyncio.to_thread(mcp_tools.search_fields, pool, inp, config)

    @server.tool(name="bloomberg_get_field_info")
    async def bloomberg_get_field_info(
        field_ids: list[str], response_format: ResponseFormat = "json"
    ) -> ToolOutput:
        """Documentation (mnemonic, datatype, description) for `field_ids`."""
        inp = _build_model(
            lambda: FieldInfoInput(field_ids=field_ids, response_format=response_format)
        )
        return await asyncio.to_thread(mcp_tools.get_field_info, pool, inp, config)

    @server.tool(name="bloomberg_get_universe")
    async def bloomberg_get_universe(
        indices: list[str],
        fields: Optional[list[str]] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Members of `indices` (no INDEX suffix, e.g. VNINDEX); `fields` adds values."""
        inp = _build_model(
            lambda: UniverseInput(indices=indices, fields=fields, response_format=response_format)
        )
        return await asyncio.to_thread(mcp_tools.get_universe, pool, inp, config)


def _register_intraday_tools(server: FastMCP) -> None:
    @server.tool(name="bloomberg_get_intraday_bars")
    async def bloomberg_get_intraday_bars(
        tickers: list[str],
        eventTypes: list[str],
        interval: Optional[int] = None,
        duration: Optional[int] = None,
        start_datetime: Optional[str] = None,
        end_datetime: Optional[str] = None,
        tz: Optional[str] = None,
        adjust: Optional[str] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Intraday bars for `tickers`/`eventTypes`; `interval` is minutes per bar."""
        inp = _build_model(
            lambda: IntradayBarsInput(
                tickers=tickers,
                eventTypes=eventTypes,
                interval=interval,
                duration=duration,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                tz=tz,
                adjust=adjust,
                response_format=response_format,
            )
        )
        return await mcp_tools.get_intraday_bars(inp, config=config)

    @server.tool(name="bloomberg_get_intraday_ticks")
    async def bloomberg_get_intraday_ticks(
        tickers: list[str],
        eventTypes: list[str],
        duration: Optional[int] = None,
        start_datetime: Optional[str] = None,
        end_datetime: Optional[str] = None,
        tz: Optional[str] = None,
        adjust: Optional[str] = None,
        response_format: ResponseFormat = "json",
    ) -> ToolOutput:
        """Intraday ticks for `tickers` and `eventTypes` (TRADE, BID, ASK, ...)."""
        inp = _build_model(
            lambda: IntradayTicksInput(
                tickers=tickers,
                eventTypes=eventTypes,
                duration=duration,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                tz=tz,
                adjust=adjust,
                response_format=response_format,
            )
        )
        return await mcp_tools.get_intraday_ticks(inp, config=config)


def build_server(pool: PoolLike, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> FastMCP:
    """Assemble FastMCP with exactly the nine tier-1 tools over ``pool``."""
    server = FastMCP("bloomberg-gateway", host=host, port=port)
    _register_sync_tools(server, pool)
    _register_intraday_tools(server)
    return server


def parse_cli_args(argv: Optional[Sequence[str]] = None) -> Optional[str]:
    parser = argparse.ArgumentParser(prog="mcp_server", description="Bloomberg MCP facade")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--http",
        action="store_const",
        const="streamable-http",
        dest="transport",
        help="serve over streamable-http",
    )
    group.add_argument(
        "--stdio",
        action="store_const",
        const="stdio",
        dest="transport",
        help="serve over stdio (default)",
    )
    args = parser.parse_args(argv)
    return cast(Optional[str], args.transport)


def main(argv: Optional[Sequence[str]] = None) -> None:
    transport = resolve_transport(config, parse_cli_args(argv))
    host = resolve_host(config)
    port = resolve_port(config)
    api_key = resolve_api_key(config)
    if transport == "streamable-http":
        ensure_http_bind_allowed(host, api_key)
    pool = create_session_pool(config)
    server = build_server(pool, host=host, port=port)
    try:
        if transport == "streamable-http":
            if api_key:
                uvicorn.run(build_http_app(server, api_key), host=host, port=port)
            else:
                logger.warning(
                    "Serving MCP over HTTP on loopback %s:%s without MCP_API_KEY", host, port
                )
                server.run(transport="streamable-http")
        else:
            server.run(transport="stdio")
    finally:
        pool.shutdown()


if __name__ == "__main__":
    main()

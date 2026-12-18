"""MCP facade entrypoint: FastMCP assembly over ``mcp_tools`` handlers.

Remote-only: every startup serves streamable-http on ``MCP_HOST`` /
``MCP_PORT`` (loopback by default). Non-loopback binds require
``MCP_API_KEY`` (Bearer) and warn that traffic is plaintext HTTP unless a
TLS-terminating proxy fronts the server.
"""

import asyncio
import ipaddress
import logging
import os
import secrets
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

import mcp_tools
import uvicorn
from dotenv import dotenv_values
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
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
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# PR #88 (19.3): dedicated native-shutdown workers. The two-permit
# intraday admission limit bounds concurrent stops, so two workers
# suffice — and synchronous tools keep the loop's default executor.
STOP_EXECUTOR_WORKERS = 2


def resolve_host(cfg: Mapping[str, Any]) -> str:
    raw = str(cfg.get("MCP_HOST") or "").strip()
    return _normalize_host(raw) or DEFAULT_HOST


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


def _normalize_host(host: str) -> str:
    """Strip whitespace, lowercase, and unwrap bracketed IPv6 (``[::1]``)."""
    normalized = host.strip().lower()
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1].strip()
    return normalized


def is_loopback_host(host: str) -> bool:
    normalized = _normalize_host(host)
    if normalized in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def ensure_http_bind_allowed(host: str, api_key: str) -> None:
    """Refuse non-loopback HTTP binds without an API key."""
    if not is_loopback_host(host) and not api_key:
        raise RuntimeError(f"MCP_API_KEY is required to bind HTTP to non-loopback host {host!r}")


def log_startup_warnings(host: str, port: int, api_key: str) -> None:
    """Warn about loopback-no-key serving and non-loopback plaintext HTTP."""
    if not api_key:
        if is_loopback_host(host):
            logger.warning(
                "Serving MCP over HTTP on loopback %s:%s without MCP_API_KEY", host, port
            )
    elif not is_loopback_host(host):
        logger.warning(
            "Serving MCP over plaintext HTTP on %s:%s: credentials and data traverse "
            "unencrypted HTTP unless a TLS-terminating proxy fronts this server "
            "(or use a trusted private network)",
            host,
            port,
        )


class BearerAuthMiddleware:
    """Pure-ASGI Bearer gate: rejected requests never reach the MCP app."""

    def __init__(self, app: Any, api_key: str) -> None:
        self.app = app
        self.api_key = api_key

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not self.api_key:
            await self.app(scope, receive, send)
            return
        auth_values = [
            bytes(v) for k, v in scope.get("headers", []) if bytes(k).lower() == b"authorization"
        ]
        auth = auth_values[0] if len(auth_values) == 1 else b""
        token = auth[7:] if auth.lower().startswith(b"bearer ") else b""
        if len(auth_values) != 1 or not secrets.compare_digest(token, self.api_key.encode()):
            body = b'{"error":"unauthorized"}'
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b"Bearer"),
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
        """Historical daily `fields` values for `tickers`; dates as yyyymmdd."""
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
        """Intraday ticks for `tickers` and `eventTypes` (TRADE, BID, ASK, ...).
        `adjust` is unsupported here and rejects naming `adjust`."""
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


def _loopback_transport_security(host: str) -> Optional[TransportSecuritySettings]:
    """DNS-rebinding settings matching a loopback bind host, else ``None``.

    The SDK auto-enables protection only for exact ``127.0.0.1``/``localhost``/
    ``::1`` binds; deriving settings from any loopback host (e.g. ``127.0.0.2``)
    keeps Host/Origin validation active for every loopback bind.
    """
    if not is_loopback_host(host):
        return None
    normalized = _normalize_host(host)
    bare = f"[{normalized}]" if ":" in normalized else normalized
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[bare, f"{bare}:*"],
        allowed_origins=[f"http://{bare}", f"http://{bare}:*"],
    )


@asynccontextmanager
async def _server_lifespan(server: FastMCP) -> AsyncIterator[None]:
    """Own the dedicated stop executor for the server's lifetime.

    Startup registers it with the intraday handlers; shutdown drains
    it only after in-flight tool work has settled (the transport stops
    accepting work first), so no queued native stop can need a worker.
    """
    executor = ThreadPoolExecutor(
        max_workers=STOP_EXECUTOR_WORKERS, thread_name_prefix="mcp-native-stop"
    )
    mcp_tools._set_stop_executor(executor)
    try:
        yield
    finally:
        mcp_tools.shutdown_stop_executor()


def build_server(pool: PoolLike, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> FastMCP:
    """Assemble FastMCP with exactly the nine tier-1 tools over ``pool``."""
    server = FastMCP(
        "bloomberg-gateway",
        host=host,
        port=port,
        transport_security=_loopback_transport_security(host),
        lifespan=_server_lifespan,
    )
    _register_sync_tools(server, pool)
    _register_intraday_tools(server)
    return server


def main() -> None:
    host = resolve_host(config)
    port = resolve_port(config)
    api_key = resolve_api_key(config)
    ensure_http_bind_allowed(host, api_key)
    log_startup_warnings(host, port, api_key)
    pool = create_session_pool(config)
    server = build_server(pool, host=host, port=port)
    try:
        uvicorn.run(build_http_app(server, api_key), host=host, port=port)
    finally:
        pool.shutdown()


if __name__ == "__main__":
    main()

"""Behavioral tests for the MCP facade (add-mcp-facade changes 2.x-5.x).

Reuses the scripted fake-event harness from ``tests/test_core.py``; no live
terminal is involved.
"""

from typing import Any

import blpapi
import pytest
from session_pool import SessionPool
from test_core import (
    ScriptedAsyncSession,
    ScriptedEvent,
    ScriptedMessage,
    ScriptedSession,
    _make_api,
    _make_apibb,
    _reset_async_session,
    el,
)
from utils import create_session_pool

# --- 2.1 shared pool settings/factory ---------------------------------------


def test_create_session_pool_uses_shared_settings() -> None:
    pool = create_session_pool(
        {"BLOOMBERG_SYNC_POOL_SIZE": "3", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "0.5"}
    )
    try:
        assert isinstance(pool, SessionPool)
        assert pool.size == 3
        assert pool.wait_seconds == 0.5
    finally:
        pool.shutdown()


def test_create_session_pool_invalid_settings_fall_back() -> None:
    pool = create_session_pool(
        {"BLOOMBERG_SYNC_POOL_SIZE": "bogus", "BLOOMBERG_SYNC_POOL_WAIT_SECONDS": "-1"}
    )
    try:
        assert pool.size == 2
        assert pool.wait_seconds == 1.0
    finally:
        pool.shutdown()


# --- 2.2 BloombergApi.field_info ---------------------------------------------


def _field_info_message(field_id: str, mnemonic: str) -> ScriptedMessage:
    return ScriptedMessage(
        children=[
            el(
                "fieldData",
                children=[
                    el(
                        "",
                        children=[
                            el("id", field_id),
                            el(
                                "fieldInfo",
                                children=[
                                    el("mnemonic", mnemonic),
                                    el("description", f"{mnemonic} description"),
                                    el("datatype", "String"),
                                    el("documentation", f"{mnemonic} docs"),
                                    el(
                                        "categoryName",
                                        children=[el("", "Pricing")],
                                        is_array=True,
                                    ),
                                    el("ftype", "Character"),
                                ],
                            ),
                        ],
                    )
                ],
            )
        ]
    )


def _field_info_row(field_id: str, mnemonic: str) -> dict[str, Any]:
    return {
        "fieldId": field_id,
        "mnemonic": mnemonic,
        "description": f"{mnemonic} description",
        "datatype": "String",
        "documentation": f"{mnemonic} docs",
        "categoryName": ["Pricing"],
        "ftype": "Character",
    }


def test_field_info_success_returns_rows_and_sends_expected_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_info_message("DS002", "NAME")]),
            ScriptedEvent(blpapi.Event.RESPONSE, [_field_info_message("DS003", "PX_LAST")]),
        ]
    )
    api = _make_apibb(monkeypatch, session)

    assert api.field_info(["NAME", "PX_LAST"]) == [
        _field_info_row("DS002", "NAME"),
        _field_info_row("DS003", "PX_LAST"),
    ]
    req = session.all_requests()[0]
    assert req.request_type == "FieldInfoRequest"
    assert ("append", "id", "NAME") in req.calls
    assert ("append", "id", "PX_LAST") in req.calls
    assert ("set", "returnFieldDocumentation", True) in req.calls
    assert session.open_service_calls == ["//blp/apiflds"]
    assert api.invalidated is False


def test_field_info_request_failure_returns_collected_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession(
        [
            ScriptedEvent(blpapi.Event.PARTIAL_RESPONSE, [_field_info_message("DS002", "NAME")]),
            ScriptedEvent(
                blpapi.Event.REQUEST_STATUS,
                [ScriptedMessage(message_type="RequestFailure")],
            ),
        ]
    )
    api = _make_api(monkeypatch, session)

    assert api.field_info("NAME") == [_field_info_row("DS002", "NAME")]
    assert api.invalidated is True
    assert session.stop_calls == 1


def test_field_info_stall_raises_and_invalidates(monkeypatch: pytest.MonkeyPatch) -> None:
    events = [ScriptedEvent(blpapi.Event.TIMEOUT) for _ in range(25)]
    session = ScriptedSession(events)
    api = _make_api(monkeypatch, session)

    with pytest.raises(ConnectionError, match="timed out"):
        api.field_info(["NAME"])
    assert api.invalidated is True
    assert session.stop_calls == 1


def test_field_info_field_error_row(monkeypatch: pytest.MonkeyPatch) -> None:
    msg = ScriptedMessage(
        children=[
            el(
                "fieldData",
                children=[
                    el(
                        "",
                        children=[
                            el("id", "zz0002"),
                            el("fieldError", children=[el("message", "unknown field")]),
                        ],
                    )
                ],
            )
        ]
    )
    session = ScriptedSession([ScriptedEvent(blpapi.Event.RESPONSE, [msg])])
    api = _make_api(monkeypatch, session)

    assert api.field_info(["zz0002"]) == [{"fieldId": "zz0002", "errorMsg": "unknown field"}]


def test_field_info_empty_ids_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _make_api(monkeypatch, ScriptedSession([]))
    with pytest.raises(ValueError, match="field"):
        api.field_info([])


def test_field_info_service_open_failure_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: a service-open failure must classify as a connection failure at
    # both boundaries, never as an empty/partial success with no data.
    session = ScriptedSession([], open_service_result=False)
    api = _make_apibb(monkeypatch, session)

    with pytest.raises(ConnectionError, match="Failed to open //blp/apiflds"):
        api.field_info(["PX_LAST"])

    pool = FakePool(api)  # type: ignore[arg-type]
    with pytest.raises(ToolError, match=r"connection.*Failed to open //blp/apiflds"):
        get_field_info(pool, FieldInfoInput(field_ids=["PX_LAST"]))


def test_field_info_malformed_request_construction_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession([])
    service = session.getService("//blp/apiflds")

    def boom(request_type: str) -> Any:
        raise RuntimeError("malformed element secret")

    service.createRequest = boom  # type: ignore[method-assign]
    api = _make_api(monkeypatch, session)
    with pytest.raises(ConnectionError, match="Failed to retrieve field info"):
        api.field_info(["NAME"])
    assert api.invalidated is True


# --- 3.x/4.x mcp_tools handlers, formatter, error mapping ---------------------

import asyncio  # noqa: E402
import logging  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402
from contextlib import contextmanager  # noqa: E402

import mcp_tools  # noqa: E402
import pandas as pd  # noqa: E402
from mcp.server.fastmcp.exceptions import ToolError  # noqa: E402
from mcp_tools import (  # noqa: E402
    BqlInput,
    BulkDataInput,
    FieldInfoInput,
    HistoricalDataInput,
    IntradayBarsInput,
    IntradayTicksInput,
    ReferenceDataInput,
    SearchFieldsInput,
    UniverseInput,
    _finish,
    format_result,
    get_bulk_data,
    get_field_info,
    get_historical_data,
    get_intraday_bars,
    get_intraday_ticks,
    get_reference_data,
    get_universe,
    resolve_format_caps,
    run_bql,
    search_fields,
)


class FakeApi:
    """Records dispatched calls; pool-active flag proves lease discipline."""

    def __init__(self, pool: Any = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.active_at_call: list[bool] = []
        self.closed = False
        self.pool = pool
        self.error: Any = None
        self.string_result: Any = None

    def _record(self, name: str, kwargs: dict[str, Any]) -> Any:
        self.calls.append((name, kwargs))
        self.active_at_call.append(bool(self.pool and self.pool.active))
        if self.error is not None:
            raise self.error
        if self.string_result is not None:
            return self.string_result
        return [{"ticker": "AAA Equity", "PX_LAST": "7"}]

    def get_field_data(self, tickers: Any = None, flds: Any = None, **kw: Any) -> Any:
        return self._record("get_field_data", {"tickers": tickers, "flds": flds, **kw})

    def get_bulk_data(self, tickers: Any = None, flds: Any = None, **kw: Any) -> Any:
        return self._record("get_bulk_data", {"tickers": tickers, "flds": flds, **kw})

    def get_historical_data(
        self,
        tickers: Any = None,
        fields: Any = None,
        start_date: Any = None,
        end_date: Any = None,
        **kw: Any,
    ) -> Any:
        return self._record(
            "get_historical_data",
            {
                "tickers": tickers,
                "fields": fields,
                "start_date": start_date,
                "end_date": end_date,
                **kw,
            },
        )

    def get_bql_data(self, expression: Any = None) -> Any:
        return self._record("get_bql_data", {"expression": expression})

    def field_search(self, search_spec: Any = None) -> Any:
        return self._record("field_search", {"search_spec": search_spec})

    def field_info(self, field_ids: Any = None) -> Any:
        return self._record("field_info", {"field_ids": field_ids})

    def getIndexMembers(self, indices: Any = None) -> Any:
        result = self._record("getIndexMembers", {"indices": indices})
        if isinstance(result, list) and result and isinstance(result[0], dict):
            return ["AAA Equity", "BBB Equity"]
        return result

    async def get_bar_data(self, tickers: Any = None, eventTypes: Any = None, **kw: Any) -> Any:
        return self._record("get_bar_data", {"tickers": tickers, "eventTypes": eventTypes, **kw})

    async def get_tick_data(self, tickers: Any = None, eventTypes: Any = None, **kw: Any) -> Any:
        return self._record("get_tick_data", {"tickers": tickers, "eventTypes": eventTypes, **kw})

    def close(self) -> bool:
        self.closed = True
        return True


class FakePool:
    def __init__(self, api: FakeApi) -> None:
        self.api = api
        api.pool = self
        self.active = 0
        self.acquire_count = 0

    @contextmanager
    def acquire(self) -> Iterator[FakeApi]:
        self.acquire_count += 1
        self.active += 1
        try:
            yield self.api
        finally:
            self.active -= 1


def _fake() -> tuple[FakeApi, FakePool]:
    api = FakeApi()
    return api, FakePool(api)


def test_reference_data_dispatches_and_passes_overrides() -> None:
    api, pool = _fake()
    out = get_reference_data(
        pool,
        ReferenceDataInput(
            tickers=["AAA Equity"], fields=["PX_LAST"], overrides={"Currency": "USD"}
        ),
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.calls == [
        ("get_field_data", {"tickers": ["AAA Equity"], "flds": ["PX_LAST"], "Currency": "USD"})
    ]
    assert api.active_at_call == [True]
    assert pool.active == 0


def test_reference_data_oversized_tickers_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*tickers"):
        get_reference_data(
            pool, ReferenceDataInput(tickers=[f"T{i}" for i in range(101)], fields=["PX_LAST"])
        )
    assert api.calls == []


def test_reference_data_unknown_override_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*unknown parameter: bogus"):
        get_reference_data(
            pool, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"], overrides={"bogus": "1"})
        )
    assert api.calls == []


def test_historical_and_bulk_and_bql_and_search_and_field_info_dispatch() -> None:
    api, pool = _fake()
    get_historical_data(
        pool,
        HistoricalDataInput(
            tickers=["AAA"],
            fields=["PX_LAST"],
            start_date="20240101",
            end_date="20240131",
            adjust="dvd",
        ),
    )
    get_bulk_data(pool, BulkDataInput(tickers=["AAA"], fields=["INDX_MEMBERS"]))
    run_bql(pool, BqlInput(expression="px_last('AAA')"))
    search_fields(pool, SearchFieldsInput(search="volume"))
    get_field_info(pool, FieldInfoInput(field_ids=["PX_LAST"]))
    names = [c[0] for c in api.calls]
    assert names == [
        "get_historical_data",
        "get_bulk_data",
        "get_bql_data",
        "field_search",
        "field_info",
    ]
    assert api.calls[0][1]["adjust"] == "dvd"
    assert api.calls[2][1] == {"expression": "px_last('AAA')"}


def test_sync_handler_releases_lease_before_formatting(monkeypatch: pytest.MonkeyPatch) -> None:
    api = FakeApi()
    pool = SessionPool(lambda: api, size=1, wait_seconds=0.2)
    real_format = mcp_tools.format_result

    def formatting_acquires_slot(
        data: Any, fmt: mcp_tools.ResponseFormat, max_rows: int, max_chars: int
    ) -> Any:
        # One-slot pool: succeeds only if the handler lease was already released.
        with pool.acquire():
            return real_format(data, fmt, max_rows, max_chars)

    monkeypatch.setattr(mcp_tools, "format_result", formatting_acquires_slot)
    try:
        out = get_reference_data(pool, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))
        assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    finally:
        pool.shutdown()


def test_universe_members_only_and_with_fields() -> None:
    api, pool = _fake()
    out = get_universe(pool, UniverseInput(indices=["VNINDEX"]))
    assert out == ["AAA Equity", "BBB Equity"]
    assert [c[0] for c in api.calls] == ["getIndexMembers"]
    assert api.active_at_call == [True]  # never touched after release

    api2, pool2 = _fake()
    get_universe(pool2, UniverseInput(indices=["VNINDEX"], fields=["PX_LAST"]))
    assert [c[0] for c in api2.calls] == ["getIndexMembers", "get_field_data"]
    assert api2.calls[1][1]["tickers"] == ["AAA Equity", "BBB Equity"]
    assert api2.active_at_call == [True, True]
    assert pool2.acquire_count == 2


def test_intraday_bars_success_closes_transient() -> None:
    api, _pool = _fake()
    out = asyncio.run(
        get_intraday_bars(
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], interval=5),
            api_factory=lambda: api,
        )
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.closed is True
    assert api.calls[0][1]["interval"] == 5


def test_intraday_ticks_close_on_error_and_classify() -> None:
    api, _pool = _fake()
    api.error = ConnectionError("session down")
    with pytest.raises(ToolError, match=r"connection"):
        asyncio.run(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=lambda: api
            )
        )
    assert api.closed is True


def test_intraday_all_fail_connection_error_is_tool_error_not_empty_success() -> None:
    api, _pool = _fake()
    api.error = ConnectionError("session down")
    with pytest.raises(ToolError, match=r"connection.*session down"):
        asyncio.run(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=lambda: api
            )
        )
    assert api.closed is True


def test_intraday_empty_event_types_rejected_before_factory() -> None:
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    with pytest.raises(ToolError, match=r"validation.*eventTypes"):
        asyncio.run(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=[]), api_factory=factory
            )
        )
    assert built == []


def test_intraday_concurrency_bounded_to_two_sessions() -> None:
    state: dict[str, Any] = {"active": 0, "peak": 0}
    built: list[Any] = []

    async def run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        class BlockingApi(FakeApi):
            async def get_bar_data(
                self, tickers: Any = None, eventTypes: Any = None, **kw: Any
            ) -> Any:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
                if state["active"] == 2:
                    started.set()
                await release.wait()
                state["active"] -= 1
                return [{"ticker": "AAA Equity", "PX_LAST": "7"}]

        def factory() -> BlockingApi:
            api = BlockingApi()
            built.append(api)
            return api

        async def call() -> Any:
            return await get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
            )

        tasks = [asyncio.create_task(call()) for _ in range(5)]
        await asyncio.wait_for(started.wait(), timeout=5)
        # Excess calls wait: no extra ApiBB construction while two are active.
        assert len(built) == 2
        release.set()
        results = await asyncio.gather(*tasks)
        assert results == [[{"ticker": "AAA Equity", "PX_LAST": "7"}]] * 5
        assert state["peak"] == 2
        assert len(built) == 5

    asyncio.run(run())


def test_overlapping_bar_and_tick_fanout_shares_two_native_session_permits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (13.1): two admitted MCP calls must not each reach a per-call
    # two-session limit (four live native sessions). Both intraday tools
    # share one two-permit limiter; queued fan-out starts only after a
    # running worker's native session cleanup has completed.
    import blp1

    state: dict[str, Any] = {"events": [], "active": 0, "peak": 0, "starts": 0}
    built: list[Any] = []
    two_active: Any = None
    release_first: Any = None
    third_started: Any = None

    async def instrumented_process_intra(
        _options: Any, data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
    ) -> Any:
        state["starts"] += 1
        start_no = state["starts"]
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        state["events"].append(("start", data_type, ticker, event_type))
        if state["active"] == 2:
            two_active.set()
        if start_no == 3:
            third_started.set()
        await release_first.wait()
        state["events"].append(("stop", data_type, ticker, event_type))
        state["active"] -= 1
        return ([{"ticker": ticker, "type": event_type}], True)

    monkeypatch.setattr(blp1, "process_intra", instrumented_process_intra)
    api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

    def factory() -> Any:
        built.append(api)
        return api

    async def run() -> tuple[Any, Any]:
        nonlocal two_active, release_first, third_started
        two_active = asyncio.Event()
        release_first = asyncio.Event()
        third_started = asyncio.Event()
        bars_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA", "BBB"], eventTypes=["TRADE", "BID"]),
                api_factory=factory,
            )
        )
        ticks_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        both = asyncio.gather(bars_task, ticks_task)
        await asyncio.wait_for(two_active.wait(), timeout=5)
        # Both permits are held by running workers. No third native session
        # may start -- across either call -- until a cleanup completes.
        await asyncio.sleep(0.05)
        assert state["starts"] == 2, state["events"]
        release_first.set()
        await asyncio.wait_for(third_started.wait(), timeout=5)
        # The third start follows a stop: a permit frees only after cleanup.
        assert state["events"][2][0] == "stop", state["events"]
        return await asyncio.wait_for(both, timeout=5)

    bars, ticks = asyncio.run(run())
    assert state["peak"] == 2, state["events"]
    assert state["starts"] == 5  # 2 tickers x 2 bar event types + 1 tick fan-out
    starts = [e for e in state["events"] if e[0] == "start"]
    stops = [e for e in state["events"] if e[0] == "stop"]
    assert len(starts) == len(stops) == 5
    # Queued work waited for cleanup: the third start follows a stop.
    assert state["events"][2][0] == "stop", state["events"]
    assert len(bars) == 4
    assert len(ticks) == 1


def test_failed_and_cancelled_intraday_work_does_not_strand_native_permits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (13.3): a permit is held only across process_intra (whose finally
    # stops the native session). A failed or cancelled worker must release
    # its permit after cleanup, never strand it and never free it early --
    # otherwise later intraday calls stall or exceed the two-session cap.
    import blp1

    state: dict[str, Any] = {"events": [], "starts": 0, "active": 0, "peak": 0}
    allow_finish: Any = None
    two_started: Any = None

    async def instrumented_process_intra(
        _options: Any, data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
    ) -> Any:
        state["starts"] += 1
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        state["events"].append(("start", data_type, ticker, event_type))
        if state["starts"] == 2:
            two_started.set()
        try:
            await allow_finish.wait()
            if ticker == "BAD":
                raise ConnectionError("session down")
            return ([{"ticker": ticker, "type": event_type}], True)
        finally:
            state["events"].append(("stop", data_type, ticker, event_type))
            state["active"] -= 1

    monkeypatch.setattr(blp1, "process_intra", instrumented_process_intra)
    api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

    def factory() -> Any:
        return api

    async def run() -> None:
        nonlocal allow_finish, two_started
        allow_finish = asyncio.Event()
        two_started = asyncio.Event()
        # One failing call (all per-ticker requests fail -> connection error)
        # and one call that will be cancelled mid-flight.
        failing = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BAD"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        doomed = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await asyncio.wait_for(two_started.wait(), timeout=5)
        assert state["starts"] == 2, state["events"]
        # Cancel while both native sessions are live, then let cleanup run.
        doomed.cancel()
        allow_finish.set()
        with pytest.raises(ToolError, match=r"connection.*session down"):
            await failing
        await asyncio.gather(doomed, return_exceptions=True)
        assert doomed.cancelled()
        # A fresh call completes promptly: no permit stranded, none freed
        # before the cancelled worker's cleanup stop event.
        out = await asyncio.wait_for(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                api_factory=factory,
            ),
            timeout=5,
        )
        assert out == [{"ticker": "AAA", "type": "TRADE"}]
        assert state["peak"] <= 2, state["events"]

    asyncio.run(run())


def test_intraday_close_failure_preserves_success() -> None:
    api, _pool = _fake()

    def boom() -> bool:
        raise RuntimeError("close boom")

    api.close = boom  # type: ignore[method-assign]
    out = asyncio.run(
        get_intraday_bars(
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=lambda: api
        )
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]


def test_intraday_close_failure_preserves_classified_error() -> None:
    api, _pool = _fake()
    api.error = ConnectionError("session down")

    def boom() -> bool:
        raise RuntimeError("close boom")

    api.close = boom  # type: ignore[method-assign]
    with pytest.raises(ToolError, match=r"connection.*session down"):
        asyncio.run(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                api_factory=lambda: api,
            )
        )


def test_blank_ticker_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*tickers"):
        get_reference_data(pool, ReferenceDataInput(tickers=["  "], fields=["PX_LAST"]))
    assert api.calls == []
    assert pool.acquire_count == 0


def test_oversized_indices_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*indices"):
        get_universe(pool, UniverseInput(indices=[f"IDX{i}" for i in range(101)]))
    assert api.calls == []
    assert pool.acquire_count == 0


def test_string_length_caps_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*tickers"):
        get_reference_data(pool, ReferenceDataInput(tickers=["x" * 257], fields=["PX_LAST"]))
    assert api.calls == []
    assert pool.acquire_count == 0

    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*expression"):
        run_bql(pool, BqlInput(expression="x" * 4097))
    assert api.calls == []
    assert pool.acquire_count == 0

    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*search"):
        search_fields(pool, SearchFieldsInput(search="x" * 4097))
    assert api.calls == []
    assert pool.acquire_count == 0

    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*Currency"):
        get_reference_data(
            pool,
            ReferenceDataInput(
                tickers=["AAA"], fields=["PX_LAST"], overrides={"Currency": "x" * 257}
            ),
        )
    assert api.calls == []
    assert pool.acquire_count == 0


def test_historical_invalid_date_rejected_without_call() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*start_date"):
        get_historical_data(
            pool,
            HistoricalDataInput(
                tickers=["AAA"], fields=["PX_LAST"], start_date="bogus", end_date="20240131"
            ),
        )
    assert api.calls == []
    assert pool.acquire_count == 0


def test_finish_uses_supplied_config_caps() -> None:
    out = _finish([{"a": 1}, {"a": 2}, {"a": 3}], "markdown", {"MCP_MAX_ROWS": "1"})
    assert isinstance(out, str)
    assert "showing 1 of 3 rows" in out


def test_sync_handler_threads_config_caps_to_formatter() -> None:
    api, pool = _fake()
    api.string_result = [{"a": 1}, {"a": 2}]
    out = get_reference_data(
        pool,
        ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"], response_format="markdown"),
        {"MCP_MAX_ROWS": "1"},
    )
    assert isinstance(out, str)
    assert "showing 1 of 2 rows" in out


def test_get_index_members_upstream_string_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import blp1

    def fake_start(self: blp1.ApiBB) -> None:
        return None

    def fake_bulk(self: blp1.BloombergApi, *args: Any, **kwargs: Any) -> str:
        return "Failed to open //blp/refdata"

    monkeypatch.setattr(blp1.ApiBB, "start", fake_start)
    monkeypatch.setattr(blp1.BloombergApi, "get_bulk_data", fake_bulk)
    with pytest.raises(ConnectionError, match=r"Failed to open //blp/refdata"):
        blp1.ApiBB().getIndexMembers(["VNINDEX"])


def test_by_index_methods_raise_connection_error_on_failure_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import blp1

    bulk_calls: list[tuple[Any, ...]] = []
    downstream: list[str] = []

    def fake_bulk(self: blp1.BloombergApi, *args: Any, **kwargs: Any) -> str:
        bulk_calls.append(args)
        return "Failed to open //blp/refdata"

    def fake_downstream(name: str) -> Any:
        def _fake(self: blp1.BloombergApi, *args: Any, **kwargs: Any) -> Any:
            downstream.append(name)
            return []

        return _fake

    monkeypatch.setattr(blp1.ApiBB, "start", lambda self: None)
    monkeypatch.setattr(blp1.BloombergApi, "get_bulk_data", fake_bulk)
    monkeypatch.setattr(blp1.BloombergApi, "get_field_data", fake_downstream("field"))
    monkeypatch.setattr(blp1.BloombergApi, "get_historical_data", fake_downstream("hist"))
    api = blp1.ApiBB()
    calls: list[Callable[[], Any]] = [
        lambda: api.get_historical_data_by_index(["VNINDEX"], ["PX_LAST"], "20240101", "20240102"),
        lambda: api.get_field_data_by_index(["VNINDEX"], ["PX_LAST"]),
        lambda: api.get_bulk_data_by_index(["VNINDEX"], ["PX_LAST"]),
    ]
    for call in calls:
        with pytest.raises(ConnectionError, match=r"Failed to open //blp/refdata"):
            call()
    # One bulk fetch per method (the shared helper); no downstream call ran.
    assert len(bulk_calls) == 3
    assert downstream == []


@pytest.mark.parametrize(
    "bulk_rows",
    [
        [{"ticker": "VNINDEX INDEX"}],
        [{"Member Ticker and Exchange Code": None}],
        [],
    ],
    ids=["missing-key", "null-value", "empty"],
)
def test_index_member_malformed_rows_raise_connection_error(
    monkeypatch: pytest.MonkeyPatch, bulk_rows: Any
) -> None:
    import blp1

    downstream: list[str] = []

    def fake_downstream(name: str) -> Any:
        def _fake(self: blp1.BloombergApi, *args: Any, **kwargs: Any) -> Any:
            downstream.append(name)
            return []

        return _fake

    async def fake_intraday(self: blp1.BloombergApi, *args: Any, **kwargs: Any) -> Any:
        downstream.append("intraday")
        return []

    monkeypatch.setattr(blp1.ApiBB, "start", lambda self: None)
    monkeypatch.setattr(blp1.BloombergApi, "get_bulk_data", lambda self, *a, **k: bulk_rows)
    monkeypatch.setattr(blp1.BloombergApi, "get_field_data", fake_downstream("field"))
    monkeypatch.setattr(blp1.BloombergApi, "get_historical_data", fake_downstream("hist"))
    monkeypatch.setattr(blp1.BloombergApi, "get_intraday_data", fake_intraday)
    api = blp1.ApiBB()
    with pytest.raises(ConnectionError):
        api.getIndexMembers(["VNINDEX"])
    calls: list[Callable[[], Any]] = [
        lambda: api.get_historical_data_by_index(["VNINDEX"], ["PX_LAST"], "20240101", "20240102"),
        lambda: api.get_field_data_by_index(["VNINDEX"], ["PX_LAST"]),
        lambda: api.get_bulk_data_by_index(["VNINDEX"], ["PX_LAST"]),
        lambda: asyncio.run(api.get_tick_data_by_index(["VNINDEX"], ["TRADE"])),
        lambda: asyncio.run(api.get_bar_data_by_index(["VNINDEX"], ["TRADE"])),
    ]
    for call in calls:
        with pytest.raises(ConnectionError):
            call()
    assert downstream == []


def test_universe_malformed_member_rows_surface_connection_tool_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import blp1

    monkeypatch.setattr(blp1.ApiBB, "start", lambda self: None)
    monkeypatch.setattr(
        blp1.BloombergApi, "get_bulk_data", lambda self, *a, **k: [{"ticker": "VNINDEX INDEX"}]
    )
    pool = FakePool(blp1.ApiBB())  # type: ignore[arg-type]
    with pytest.raises(ToolError, match=r"connection"):
        get_universe(pool, UniverseInput(indices=["VNINDEX"]))


def test_field_info_oversized_field_ids_named_and_no_lease() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*field_ids"):
        get_field_info(pool, FieldInfoInput(field_ids=[f"F{i}" for i in range(101)]))
    assert pool.acquire_count == 0
    assert api.calls == []


def test_field_info_blank_field_ids_named_and_no_lease() -> None:
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*field_ids"):
        get_field_info(pool, FieldInfoInput(field_ids=["PX_LAST", ""]))
    assert pool.acquire_count == 0
    assert api.calls == []


def test_field_search_service_open_failure_raises_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession([], open_service_result=False)
    api = _make_apibb(monkeypatch, session)
    with pytest.raises(ConnectionError, match=r"Failed to open //blp/apiflds"):
        api.field_search("volume")


def test_search_fields_service_open_failure_is_connection_tool_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = ScriptedSession([], open_service_result=False)
    api = _make_apibb(monkeypatch, session)
    pool = FakePool(api)  # type: ignore[arg-type]
    with pytest.raises(ToolError, match=r"connection.*Failed to open //blp/apiflds"):
        search_fields(pool, SearchFieldsInput(search="volume"))


def test_intraday_invalid_window_rejected_before_factory() -> None:
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    with pytest.raises(ToolError, match=r"validation.*interval"):
        asyncio.run(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], interval=0),
                api_factory=factory,
            )
        )
    assert built == []


def test_formatter_json_passthrough_and_dataframe_records() -> None:
    rows = [{"a": 1, "b": "x|y"}]
    assert format_result(rows, "json", 100, 20000) == rows
    frame = pd.DataFrame([{"a": 1}, {"a": 2}])
    assert format_result(frame, "json", 100, 20000) == [{"a": 1}, {"a": 2}]


def test_formatter_markdown_small_result() -> None:
    out = format_result([{"ticker": "AAA", "PX_LAST": 7}], "markdown", 100, 20000)
    assert isinstance(out, str)
    assert "| ticker | PX_LAST |" in out
    assert "| AAA | 7 |" in out
    assert "Truncated" not in out


def test_formatter_markdown_row_cap_visible_truncation() -> None:
    rows = [{"n": i} for i in range(5)]
    out = format_result(rows, "markdown", 2, 20000)
    assert isinstance(out, str)
    assert "Truncated" in out and "5" in out
    assert "| 0 |" in out and "| 4 |" not in out


def test_formatter_markdown_char_cap_visible_truncation() -> None:
    rows = [{"n": "x" * 50} for _ in range(20)]
    out = format_result(rows, "markdown", 100, 120)
    assert isinstance(out, str)
    assert "Truncated" in out and "20" in out


def test_formatter_markdown_escapes_header_names() -> None:
    out = format_result([{"a|b": 1, "c\nd": 2}], "markdown", 100, 20000)
    assert isinstance(out, str)
    assert "| a\\|b | c d |" in out
    assert "| a|b |" not in out


def test_formatter_markdown_char_cap_notice_counts_only_present_rows() -> None:
    rows = [{"n": "x" * 50} for _ in range(20)]
    out = format_result(rows, "markdown", 100, 120)
    assert isinstance(out, str)
    present = out.count("x" * 50)
    assert present == 1
    assert f"showing {present} of 20 rows" in out


def test_formatter_markdown_char_cap_is_hard_bound_including_notice() -> None:
    rows = [{"n": "x" * 50} for _ in range(20)]
    out = format_result(rows, "markdown", 100, 100)
    assert isinstance(out, str)
    assert len(out) <= 100
    present = out.count("x" * 50)
    assert f"showing {present} of 20 rows" in out


def test_resolve_format_caps_fallbacks() -> None:
    assert resolve_format_caps({}) == (100, 20000)
    assert resolve_format_caps({"MCP_MAX_ROWS": "bogus", "MCP_MAX_CHARS": "-3"}) == (100, 20000)
    assert resolve_format_caps({"MCP_MAX_ROWS": "5", "MCP_MAX_CHARS": "500"}) == (5, 500)


def test_resolve_format_caps_subfloor_chars_falls_back() -> None:
    for cap in ("10", "30", "45", "127"):
        assert resolve_format_caps({"MCP_MAX_CHARS": cap}) == (100, 20000)
    assert resolve_format_caps({"MCP_MAX_CHARS": "128"}) == (100, 128)


def test_formatter_tiny_cap_keeps_complete_notice_and_drops_header() -> None:
    rows = [{"n": "x" * 50} for _ in range(20)]
    out = format_result(rows, "markdown", 100, 100)
    assert isinstance(out, str)
    assert out == "Truncated: showing 0 of 20 rows."
    assert len(out) <= 100


def test_formatter_subfloor_caps_resolve_to_default_and_keep_notice() -> None:
    for cap in (10, 30, 45):
        _rows_cap, resolved_chars = resolve_format_caps({"MCP_MAX_CHARS": str(cap)})
        out = format_result(
            [{"n": "x" * 21000} for _ in range(20)], "markdown", 100, resolved_chars
        )
        assert isinstance(out, str)
        assert len(out) <= resolved_chars
        assert "Truncated: showing 0 of 20 rows." in out


def test_formatter_columns_derive_only_from_displayed_rows() -> None:
    rows = [{"a": 1}, {"a": 2}, {"a": 3, "omitted_only": 9}]
    out = format_result(rows, "markdown", 2, 20000)
    assert isinstance(out, str)
    assert out.splitlines()[0] == "| a |"
    assert "omitted_only" not in out
    assert "showing 2 of 3 rows" in out


def test_error_classification_value_connection_upstream() -> None:
    api, pool = _fake()
    api.error = ValueError("fields: at least 1 required")
    with pytest.raises(ToolError, match=r"validation.*fields"):
        get_reference_data(pool, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))

    api2, pool2 = _fake()
    api2.error = ConnectionError("pool exhausted")
    with pytest.raises(ToolError, match=r"connection"):
        get_reference_data(pool2, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))

    api3, pool3 = _fake()
    api3.string_result = "Failed to open //blp/refdata"
    with pytest.raises(ToolError, match=r"upstream.*Failed to open //blp/refdata"):
        get_reference_data(pool3, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))


def test_sync_unexpected_exception_classified_generic_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    api, pool = _fake()
    api.error = RuntimeError("secret internal detail")
    with caplog.at_level(logging.ERROR, logger="mcp_tools"):
        with pytest.raises(ToolError, match=r"connection error: upstream operation failed") as exc:
            get_reference_data(pool, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))
    assert "secret internal detail" not in str(exc.value)
    assert "secret internal detail" in caplog.text
    assert "RuntimeError" in caplog.text


def test_intraday_unexpected_exception_classified_generic_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    api, _pool = _fake()
    api.error = RuntimeError("secret internal detail")
    with caplog.at_level(logging.ERROR, logger="mcp_tools"):
        with pytest.raises(ToolError, match=r"connection error: upstream operation failed") as exc:
            asyncio.run(
                get_intraday_bars(
                    IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                    api_factory=lambda: api,
                )
            )
    assert "secret internal detail" not in str(exc.value)
    assert "secret internal detail" in caplog.text
    assert api.closed is True


def test_pool_exhausted_is_connection_error_without_call() -> None:
    api = FakeApi()
    pool = SessionPool(lambda: api, size=1, wait_seconds=0.05)
    try:
        with pool.acquire():
            with pytest.raises(ToolError, match=r"connection"):
                get_reference_data(pool, ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"]))
        assert api.calls == []
    finally:
        pool.shutdown()


# --- 5.x mcp_server entrypoint, transport, auth -------------------------------

import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from mcp_server import (  # noqa: E402
    BearerAuthMiddleware,
    build_http_app,
    build_server,
    ensure_http_bind_allowed,
    resolve_host,
    resolve_port,
)
from starlette.testclient import TestClient  # noqa: E402

TIER1_TOOLS = {
    "bloomberg_get_reference_data",
    "bloomberg_get_historical_data",
    "bloomberg_get_bulk_data",
    "bloomberg_get_intraday_bars",
    "bloomberg_get_intraday_ticks",
    "bloomberg_run_bql",
    "bloomberg_search_fields",
    "bloomberg_get_field_info",
    "bloomberg_get_universe",
}


def test_server_registers_exactly_nine_tier1_tools() -> None:
    _api, pool = _fake()
    server = build_server(pool)
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == TIER1_TOOLS
    assert all(tool.description for tool in tools)


def test_resolve_port_fallbacks() -> None:
    assert resolve_port({}) == 8080
    assert resolve_port({"MCP_PORT": "bogus"}) == 8080
    assert resolve_port({"MCP_PORT": "99999"}) == 8080
    assert resolve_port({"MCP_PORT": "0"}) == 8080
    assert resolve_port({"MCP_PORT": "9000"}) == 9000


def test_resolve_host() -> None:
    assert resolve_host({}) == "127.0.0.1"
    assert resolve_host({"MCP_HOST": "0.0.0.0"}) == "0.0.0.0"


def test_entrypoint_has_no_stdio_path() -> None:
    root = Path(__file__).resolve().parent.parent
    source = (root / "Bloomberg_API" / "mcp_server.py").read_text()
    lowered = source.lower()
    assert "stdio" not in lowered
    assert "resolve_transport" not in source
    assert "MCP_TRANSPORT" not in source
    assert "--http" not in source
    assert "--stdio" not in source


def test_nonloopback_without_key_refused_loopback_allowed() -> None:
    with pytest.raises(RuntimeError, match="MCP_API_KEY is required"):
        ensure_http_bind_allowed("0.0.0.0", "")
    ensure_http_bind_allowed("127.0.0.1", "")
    ensure_http_bind_allowed("localhost", "")
    ensure_http_bind_allowed("0.0.0.0", "secret")


def test_bearer_middleware_blocks_and_passes() -> None:
    reached: list[str] = []

    async def fake_app(scope: Any, receive: Any, send: Any) -> None:
        reached.append(scope["path"])
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    client = TestClient(BearerAuthMiddleware(fake_app, "secret"))
    denied = client.get("/mcp")
    assert denied.status_code == 401
    assert denied.headers.get("www-authenticate") == "Bearer"
    wrong = client.get("/mcp", headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401
    assert wrong.headers.get("www-authenticate") == "Bearer"

    # Non-ASCII token bytes must be a clean 401, not a compare_digest TypeError.
    async def call_non_ascii() -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b""}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "path": "/mcp",
            "headers": [(b"authorization", b"Bearer caf\xff")],
        }
        await BearerAuthMiddleware(fake_app, "secret")(scope, receive, send)
        return sent

    sent = asyncio.run(call_non_ascii())
    assert sent[0]["status"] == 401
    assert (b"www-authenticate", b"Bearer") in sent[0]["headers"]
    assert reached == []
    ok = client.get("/mcp", headers={"Authorization": "Bearer secret"})
    assert ok.status_code == 200 and ok.text == "ok"
    assert reached == ["/mcp"]


def test_bearer_middleware_rejects_duplicate_authorization_both_orders() -> None:
    reached: list[str] = []

    async def fake_app(scope: Any, receive: Any, send: Any) -> None:
        reached.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def call_with(headers: list[tuple[bytes, bytes]]) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b""}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        scope = {"type": "http", "path": "/mcp", "headers": headers}
        await BearerAuthMiddleware(fake_app, "secret")(scope, receive, send)
        return sent

    valid_first = [(b"authorization", b"Bearer secret"), (b"authorization", b"Bearer wrong")]
    valid_second = [(b"authorization", b"Bearer wrong"), (b"authorization", b"Bearer secret")]
    for headers in (valid_first, valid_second):
        sent = asyncio.run(call_with(headers))
        assert sent[0]["status"] == 401
        assert (b"www-authenticate", b"Bearer") in sent[0]["headers"]
    assert reached == []


def test_loopback_host_variants_normalized() -> None:
    from mcp_server import _loopback_transport_security, is_loopback_host

    for host in ("LOCALHOST", "[::1]", " localhost ", "::1", "127.0.0.2"):
        assert is_loopback_host(host)
        ensure_http_bind_allowed(host, "")
    assert not is_loopback_host("0.0.0.0")
    ipv6 = _loopback_transport_security("[::1]")
    assert ipv6 is not None
    assert ipv6.allowed_hosts == ["[::1]", "[::1]:*"]
    assert ipv6.allowed_origins == ["http://[::1]", "http://[::1]:*"]
    named = _loopback_transport_security("LOCALHOST")
    assert named is not None
    assert named.allowed_hosts == ["localhost", "localhost:*"]


def _mcp_init_payload() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    }


def test_nonloopback_startup_warns_plaintext(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    from mcp_server import log_startup_warnings

    with caplog.at_level(logging.WARNING, logger="mcp_server"):
        log_startup_warnings("0.0.0.0", 8080, "secret")
    assert "plaintext" in caplog.text
    assert "TLS" in caplog.text


def test_loopback_no_key_startup_warning_retained(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    from mcp_server import log_startup_warnings

    with caplog.at_level(logging.WARNING, logger="mcp_server"):
        log_startup_warnings("127.0.0.1", 8080, "")
    assert "without MCP_API_KEY" in caplog.text


def test_http_app_bearer_gate_on_real_mcp_app() -> None:
    _api, pool = _fake()
    app = build_http_app(build_server(pool), "secret")
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://127.0.0.1:8080", raise_server_exceptions=False) as client:
        denied = client.post("/mcp", json=_mcp_init_payload(), headers=headers)
        assert denied.status_code == 401
        allowed = client.post(
            "/mcp", json=_mcp_init_payload(), headers={**headers, "Authorization": "Bearer secret"}
        )
        assert allowed.status_code == 200
        assert "bloomberg-gateway" in allowed.text


def test_http_app_loopback_without_key_starts() -> None:
    _api, pool = _fake()
    app = build_http_app(build_server(pool), "")
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://127.0.0.1:8080", raise_server_exceptions=False) as client:
        resp = client.post("/mcp", json=_mcp_init_payload(), headers=headers)
        assert resp.status_code == 200


def test_http_app_nondefault_loopback_rejects_foreign_host_and_origin() -> None:
    api, pool = _fake()
    app = build_http_app(build_server(pool, host="127.0.0.2"), "")
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://127.0.0.2:8080", raise_server_exceptions=False) as client:
        foreign_host = client.post(
            "/mcp",
            json=_mcp_init_payload(),
            headers={**headers, "Host": "evil.example:8080"},
        )
        assert foreign_host.status_code == 421
        foreign_origin = client.post(
            "/mcp",
            json=_mcp_init_payload(),
            headers={**headers, "Origin": "https://evil.example"},
        )
        assert foreign_origin.status_code == 403
        assert api.calls == []
        allowed = client.post("/mcp", json=_mcp_init_payload(), headers=headers)
        assert allowed.status_code == 200


def test_mcp_docs_are_remote_only_with_tls_guidance() -> None:
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text()
    env_example = (root / "Bloomberg_API" / ".env.example").read_text()
    for doc in (readme, env_example):
        assert "stdio" not in doc.lower()
        assert "MCP_TRANSPORT" not in doc
    assert "http://127.0.0.1:8080/mcp" in readme
    assert "TLS-terminating" in readme
    assert "TLS-terminating" in env_example
    for doc in (readme, env_example):
        assert "long random" in doc
        assert "32 characters" in doc
        assert "rate-limit" in doc
        assert "rejected authentication" in doc


def test_http_launch_handshake_lists_tier1_tools() -> None:
    import socket
    import subprocess

    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    root = Path(__file__).resolve().parent.parent
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "ENV": "test", "MCP_HOST": "127.0.0.1", "MCP_PORT": str(port)}
    env.pop("MCP_API_KEY", None)
    env.pop("MCP_TRANSPORT", None)
    proc = subprocess.Popen(
        [sys.executable, "mcp_server.py"],
        cwd=str(root / "Bloomberg_API"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    async def handshake() -> list[str]:
        url = f"http://127.0.0.1:{port}/mcp"
        last_error: Exception = RuntimeError("server never became ready")
        for _ in range(50):
            if proc.poll() is not None:
                raise RuntimeError(f"mcp_server exited early with code {proc.returncode}")
            try:
                async with streamable_http_client(url) as (read, write, _session_id):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        return [t.name for t in tools.tools]
            except Exception as e:  # server not listening yet
                last_error = e
                await asyncio.sleep(0.2)
        raise last_error

    try:
        assert set(asyncio.run(handshake())) == TIER1_TOOLS
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=10)


# --- 12.x review round 6: host bind, field-info, intraday time validation ----


def test_resolve_host_normalizes_bracketed_ipv6_for_bind() -> None:
    # WHY: "[::1]" is not a bindable host; the listener must receive "::1"
    # while Host/Origin allowlists keep the bracketed form (12.1).
    assert resolve_host({"MCP_HOST": "[::1]"}) == "::1"
    assert resolve_host({"MCP_HOST": " [LOCALHOST] "}) == "localhost"
    assert resolve_host({"MCP_HOST": "LOCALHOST"}) == "localhost"
    assert resolve_host({"MCP_HOST": " ::1 "}) == "::1"
    assert resolve_host({"MCP_HOST": "127.0.0.1"}) == "127.0.0.1"
    assert resolve_host({"MCP_HOST": "0.0.0.0"}) == "0.0.0.0"
    assert resolve_host({}) == "127.0.0.1"


@pytest.mark.parametrize(
    ("handler", "inp", "param"),
    [
        (
            get_intraday_bars,
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], start_datetime="soon"),
            "start_datetime",
        ),
        (
            get_intraday_bars,
            IntradayBarsInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                end_datetime="2024-01-01 00:00:00",
            ),
            "end_datetime",
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(
                tickers=["AAA"], eventTypes=["TRADE"], start_datetime="2024-13-01T00:00:00"
            ),
            "start_datetime",
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(tickers=["AAA"], eventTypes=["TRADE"], end_datetime=""),
            "end_datetime",
        ),
        (
            get_intraday_bars,
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], tz=""),
            "tz",
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(tickers=["AAA"], eventTypes=["TRADE"], tz="   "),
            "tz",
        ),
        (
            get_intraday_bars,
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], tz="Bogus/Zone"),
            "tz",
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(tickers=["AAA"], eventTypes=["TRADE"], tz="Bogus/Zone"),
            "tz",
        ),
    ],
)
def test_intraday_bad_datetime_or_tz_rejected_before_factory(
    handler: Any, inp: Any, param: str
) -> None:
    # WHY: malformed time input must fail as validation before a slot or
    # session exists; downstream would otherwise misclassify it (12.3).
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    with pytest.raises(ToolError, match=rf"validation.*{param}"):
        asyncio.run(handler(inp, api_factory=factory))
    assert built == []


@pytest.mark.parametrize(
    ("handler", "inp"),
    [
        (
            get_intraday_bars,
            IntradayBarsInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                start_datetime="2024-01-01T00:00:00",
                end_datetime="2024-01-02T00:00:00",
                tz="Asia/Ho_Chi_Minh",
            ),
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                start_datetime="2024-01-01T00:00:00",
                tz="UTC",
            ),
        ),
        (
            get_intraday_bars,
            IntradayBarsInput(
                tickers=["AAA"], eventTypes=["TRADE"], end_datetime="2024-01-02T00:00:00"
            ),
        ),
    ],
)
def test_intraday_valid_datetime_and_tz_reach_factory(handler: Any, inp: Any) -> None:
    # WHY (18.1): bars forward datetime strings unchanged; ticks forward
    # timezone-aware instants resolved in `tz` before session construction.
    from datetime import datetime

    api, _pool = _fake()
    out = asyncio.run(handler(inp, api_factory=lambda: api))
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.closed is True
    forwarded = api.calls[0][1]
    if handler is get_intraday_ticks:
        for name in ("start_datetime", "end_datetime"):
            raw = getattr(inp, name)
            if raw is not None:
                resolved = forwarded[name]
                assert isinstance(resolved, datetime)
                assert resolved.tzinfo is not None
                assert resolved.replace(tzinfo=None) == datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S")
    else:
        if inp.start_datetime is not None:
            assert forwarded["start_datetime"] == inp.start_datetime
        if inp.end_datetime is not None:
            assert forwarded["end_datetime"] == inp.end_datetime
    if inp.tz is not None:
        assert forwarded["tz"] == inp.tz


# --- 14.x PR #84 follow-up: reversed windows + unconfirmed-stop quarantine ----


@pytest.mark.parametrize("handler", [get_intraday_bars, get_intraday_ticks])
def test_intraday_reversed_window_rejected_before_factory(handler: Any) -> None:
    # WHY (14.3): end before start is invalid input, not an empty result;
    # reject naming end_datetime before capacity or session construction.
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    if handler is get_intraday_bars:
        inp: Any = IntradayBarsInput(
            tickers=["AAA"],
            eventTypes=["TRADE"],
            start_datetime="2024-01-02T00:00:00",
            end_datetime="2024-01-01T00:00:00",
        )
    else:
        inp = IntradayTicksInput(
            tickers=["AAA"],
            eventTypes=["TRADE"],
            start_datetime="2024-01-02T00:00:00",
            end_datetime="2024-01-01T00:00:00",
        )
    with pytest.raises(ToolError, match=r"validation.*end_datetime"):
        asyncio.run(handler(inp, api_factory=factory))
    assert built == []


@pytest.mark.parametrize(
    ("handler", "inp"),
    [
        (
            get_intraday_bars,
            IntradayBarsInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                start_datetime="2024-01-01T00:00:00",
                end_datetime="2024-01-01T00:00:00",
            ),
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                start_datetime="2024-01-01T00:00:00",
                end_datetime="2024-01-01T00:00:00",
            ),
        ),
        (
            get_intraday_bars,
            IntradayBarsInput(
                tickers=["AAA"], eventTypes=["TRADE"], start_datetime="2024-01-02T00:00:00"
            ),
        ),
        (
            get_intraday_ticks,
            IntradayTicksInput(
                tickers=["AAA"], eventTypes=["TRADE"], end_datetime="2024-01-01T00:00:00"
            ),
        ),
    ],
)
def test_intraday_equal_and_one_sided_windows_reach_factory(handler: Any, inp: Any) -> None:
    # WHY (14.3): only explicit reversed windows reject; equal timestamps
    # and one-sided defaults keep existing behavior.
    api, _pool = _fake()
    out = asyncio.run(handler(inp, api_factory=lambda: api))
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.closed is True


def _reset_native_limiter() -> None:
    # Each quarantine test needs a fresh process-lifetime limiter: the
    # module limiter is per event loop, and asyncio.run may hand back the
    # same loop object across tests in this file.
    mcp_tools._native_session_limiter = None
    mcp_tools._native_session_limiter_loop = None
    mcp_tools._intraday_semaphore = None
    mcp_tools._intraday_semaphore_loop = None


def test_unconfirmed_stop_quarantines_one_permit_and_preserves_result(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _reset_native_limiter()
    # WHY (14.1/14.2): unconfirmed stop must not mask success and must not
    # free the permit for reuse (the session may still live); the one
    # remaining healthy permit keeps serving, alone.
    import blp1

    async def run() -> dict[str, Any]:
        release = asyncio.Event()
        later_started = asyncio.Event()
        state: dict[str, Any] = {"starts": 0, "active": 0, "peak": 0}

        async def fake_process_intra(
            _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
        ) -> Any:
            state["starts"] += 1
            if state["starts"] == 1:
                return ([{"ticker": ticker, "type": event_type}], False)
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            later_started.set()
            await release.wait()
            state["active"] -= 1
            return ([{"ticker": ticker, "type": event_type}], True)

        monkeypatch.setattr(blp1, "process_intra", fake_process_intra)
        api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

        def factory() -> Any:
            return api

        first = await get_intraday_bars(
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
        )
        assert first == [{"ticker": "AAA", "type": "TRADE"}]
        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.wait_for(later_started.wait(), timeout=2)
        await asyncio.sleep(0.05)
        # Only the one healthy permit can run: no second new native session.
        assert state["starts"] == 2, state
        release.set()
        bars, ticks = await asyncio.gather(bar_task, tick_task)
        assert bars == [{"ticker": "BBB", "type": "TRADE"}]
        assert ticks == [{"ticker": "CCC", "type": ["TRADE"]}]
        return state

    with caplog.at_level(logging.ERROR, logger="mcp_tools"):
        state = asyncio.run(run())
    assert state["starts"] == 3
    assert state["peak"] == 1
    assert "quarantined" in caplog.text
    assert "restart" in caplog.text


def test_both_permits_quarantined_queued_and_new_work_fail_without_session(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _reset_native_limiter()
    # WHY (14.1/14.2): with both permits quarantined, queued and new native
    # work fail as connection errors without creating a session; restart
    # is the only recovery. The admitted call keeps its successful data.
    import blp1

    async def run() -> tuple[Any, Any, int]:
        release = asyncio.Event()
        two_started = asyncio.Event()
        state: dict[str, Any] = {"starts": 0}

        async def fake_process_intra(
            _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
        ) -> Any:
            state["starts"] += 1
            if state["starts"] == 2:
                two_started.set()
            await release.wait()
            return ([{"ticker": ticker, "type": event_type}], False)

        monkeypatch.setattr(blp1, "process_intra", fake_process_intra)
        api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

        def factory() -> Any:
            return api

        first = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA", "BBB"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await asyncio.wait_for(two_started.wait(), timeout=2)
        queued = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.sleep(0.05)
        assert state["starts"] == 2, state
        release.set()
        first_result = await asyncio.wait_for(first, timeout=2)
        queued_results = await asyncio.gather(queued, return_exceptions=True)
        with pytest.raises(ToolError, match=r"connection"):
            await asyncio.wait_for(
                get_intraday_bars(
                    IntradayBarsInput(tickers=["CCC"], eventTypes=["TRADE"]),
                    api_factory=factory,
                ),
                timeout=2,
            )
        return first_result, queued_results, state["starts"]

    with caplog.at_level(logging.ERROR, logger="mcp_tools"):
        first_result, queued_results, starts = asyncio.run(run())
    assert first_result == [
        {"ticker": "AAA", "type": "TRADE"},
        {"ticker": "BBB", "type": "TRADE"},
    ]
    assert isinstance(queued_results[0], ToolError)
    assert "connection" in str(queued_results[0])
    assert starts == 2
    assert "quarantined" in caplog.text
    assert "restart" in caplog.text


def test_unconfirmed_stop_after_error_preserves_original_and_quarantines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_native_limiter()
    # WHY (14.1/14.2): the original classified error wins over the stop
    # failure; its quarantined permit stays out of circulation while the
    # healthy permit serves the next call.
    import blp1

    mode = {"fail": True}

    async def run() -> int:
        state: dict[str, Any] = {"starts": 0}

        async def fake_process_intra(
            _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
        ) -> Any:
            state["starts"] += 1
            if mode["fail"]:
                outcome = _kwargs.get("stop_outcome")
                if isinstance(outcome, dict):
                    outcome["stop_confirmed"] = False
                raise ConnectionError("session down")
            return ([{"ticker": ticker, "type": event_type}], True)

        monkeypatch.setattr(blp1, "process_intra", fake_process_intra)
        api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))
        with pytest.raises(ToolError, match=r"connection.*session down"):
            await get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                api_factory=lambda: api,
            )
        mode["fail"] = False
        out = await get_intraday_bars(
            IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]), api_factory=lambda: api
        )
        assert out == [{"ticker": "BBB", "type": "TRADE"}]
        return int(state["starts"])

    assert asyncio.run(run()) == 2


def test_unconfirmed_stop_on_cancellation_quarantines_permit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_native_limiter()
    # WHY (14.1/14.2): cancellation propagates and cleanup still decides
    # the permit: unconfirmed stop after cancel quarantines it, and the
    # remaining healthy permit serves the next call.
    import blp1

    async def run() -> int:
        release = asyncio.Event()
        started = asyncio.Event()
        state: dict[str, Any] = {"starts": 0, "stops": 0}

        async def fake_process_intra(
            _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
        ) -> Any:
            state["starts"] += 1
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                state["stops"] += 1
                outcome = _kwargs.get("stop_outcome")
                if isinstance(outcome, dict):
                    outcome["stop_confirmed"] = False
                raise
            return ([{"ticker": ticker, "type": event_type}], True)

        monkeypatch.setattr(blp1, "process_intra", fake_process_intra)
        api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

        def factory() -> Any:
            return api

        doomed = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        doomed.cancel()
        await asyncio.gather(doomed, return_exceptions=True)
        assert doomed.cancelled()
        assert state["stops"] == 1
        release.set()
        out = await asyncio.wait_for(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            ),
            timeout=2,
        )
        assert out == [{"ticker": "CCC", "type": ["TRADE"]}]
        return int(state["starts"])

    assert asyncio.run(run()) == 2


def test_confirmed_stop_after_error_restores_both_permits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_native_limiter()
    # WHY (14.1): confirmed cleanup restores capacity in full: after a
    # confirmed-stop failure, two concurrent calls both get native
    # sessions again (not just the one remaining permit).
    import blp1

    async def run() -> dict[str, Any]:
        release = asyncio.Event()
        two_active = asyncio.Event()
        state: dict[str, Any] = {"starts": 0, "active": 0, "peak": 0}

        async def fake_process_intra(
            _options: Any, _data_type: Any, ticker: Any, event_type: Any, **_kwargs: Any
        ) -> Any:
            state["starts"] += 1
            if state["starts"] == 1:
                outcome = _kwargs.get("stop_outcome")
                if isinstance(outcome, dict):
                    outcome["stop_confirmed"] = True
                raise ConnectionError("session down")
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            if state["active"] == 2:
                two_active.set()
            await release.wait()
            state["active"] -= 1
            return ([{"ticker": ticker, "type": event_type}], True)

        monkeypatch.setattr(blp1, "process_intra", fake_process_intra)
        api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

        def factory() -> Any:
            return api

        with pytest.raises(ToolError, match=r"connection.*session down"):
            await get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
            )
        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.wait_for(two_active.wait(), timeout=2)
        release.set()
        await asyncio.gather(bar_task, tick_task)
        return state

    state = asyncio.run(run())
    assert state["starts"] == 3
    assert state["peak"] == 2


# --- 15.1 real native coroutine through MCP fan-out ---------------------------


async def _wait_for_condition(predicate: Any, timeout: float = 2.0) -> None:
    # Synchronization by loop turns, not elapsed time: yields until the
    # condition holds, bounded by wait_for at call sites via deadline loop.
    async def _poll() -> None:
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(_poll(), timeout=timeout)


def _real_native_api(monkeypatch: pytest.MonkeyPatch) -> Any:
    api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))
    return api


def _release_native_session(index: int) -> None:
    # The scripted session received the handler bound method; its __self__
    # is the Intraday*EventHandler whose bEnd releases process_intra.
    handler = ScriptedAsyncSession.instances[index].handler.__self__
    handler.bEnd = True


def test_real_native_cancelled_unconfirmed_stop_leaves_one_permit(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (15.1): cancellation after native startup must propagate, and
    # its unconfirmed stop must quarantine exactly one permit across bar
    # and tick fan-out, through the real process_intra coroutine. The
    # holder (15.2), not exception metadata, carries the outcome on 3.10.
    _reset_native_limiter()
    import blp1  # noqa: F401  (real process_intra: intentionally unpatched)

    async def run() -> dict[str, Any]:
        started = asyncio.Event()
        _reset_async_session(monkeypatch, [], stop_result=False, started_event=started)
        api = _real_native_api(monkeypatch)
        _reset_async_session(monkeypatch, [], stop_result=False, started_event=started)

        def factory() -> Any:
            return api

        doomed = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        doomed.cancel()
        await asyncio.gather(doomed, return_exceptions=True)
        assert doomed.cancelled()
        assert ScriptedAsyncSession.instances[0].stop_calls == 1
        limiter = mcp_tools._native_session_slot()
        assert limiter.quarantined_count == 1

        # Healthy stop from here: overlapping bar+tick may use only the
        # one remaining permit, so exactly one new native session starts.
        monkeypatch.setattr(ScriptedAsyncSession, "stop_result", True)
        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 2)
        for _ in range(10):
            await asyncio.sleep(0)
        assert len(ScriptedAsyncSession.instances) == 2
        _release_native_session(1)
        # The queued fan-out may start only after the first cleanup:
        # its native session appears with the first already stopped.
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 3)
        assert ScriptedAsyncSession.instances[1].stop_calls == 1
        _release_native_session(2)
        await asyncio.wait_for(asyncio.gather(bar_task, tick_task), timeout=2)
        return {"instances": len(ScriptedAsyncSession.instances)}

    with caplog.at_level(logging.ERROR, logger="mcp_tools"):
        state = asyncio.run(run())
    assert state["instances"] == 3
    assert "quarantined" in caplog.text
    assert "restart" in caplog.text


def test_real_native_cancelled_confirmed_stop_restores_both_permits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (15.1): confirmed cleanup after cancellation restores full
    # capacity: overlapping bar and tick fan-out both start native
    # sessions again, concurrently.
    _reset_native_limiter()

    async def run() -> int:
        started = asyncio.Event()
        _reset_async_session(monkeypatch, [], stop_result=True, started_event=started)
        api = _real_native_api(monkeypatch)
        _reset_async_session(monkeypatch, [], stop_result=True, started_event=started)

        def factory() -> Any:
            return api

        doomed = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        doomed.cancel()
        await asyncio.gather(doomed, return_exceptions=True)
        assert doomed.cancelled()
        assert ScriptedAsyncSession.instances[0].stop_calls == 1
        assert mcp_tools._native_session_slot().quarantined_count == 0

        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 3)
        # Both new sessions are live before either is released.
        assert len(ScriptedAsyncSession.instances) == 3
        _release_native_session(1)
        _release_native_session(2)
        await asyncio.wait_for(asyncio.gather(bar_task, tick_task), timeout=2)
        return len(ScriptedAsyncSession.instances)

    assert asyncio.run(run()) == 3


def test_real_native_queued_cancellation_does_not_spend_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (15.1): a worker cancelled while waiting for a permit never
    # created a session and must not spend or corrupt capacity; after
    # the running pair cleans up confirmed, both permits serve again.
    _reset_native_limiter()

    async def run() -> int:
        _reset_async_session(monkeypatch, [], stop_result=True)
        api = _real_native_api(monkeypatch)
        _reset_async_session(monkeypatch, [], stop_result=True)

        def factory() -> Any:
            return api

        first = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA", "BBB"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 2)
        queued = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        limiter = mcp_tools._native_session_slot()
        await _wait_for_condition(lambda: len(limiter._waiters) >= 1)
        queued.cancel()
        await asyncio.gather(queued, return_exceptions=True)
        assert queued.cancelled()
        assert len(ScriptedAsyncSession.instances) == 2
        assert limiter.quarantined_count == 0

        _release_native_session(0)
        _release_native_session(1)
        await asyncio.wait_for(first, timeout=2)

        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["DDD"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["EEE"], eventTypes=["TRADE"]), api_factory=factory
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 4)
        assert len(ScriptedAsyncSession.instances) == 4
        _release_native_session(2)
        _release_native_session(3)
        await asyncio.wait_for(asyncio.gather(bar_task, tick_task), timeout=2)
        return len(ScriptedAsyncSession.instances)

    assert asyncio.run(run()) == 4


@pytest.mark.parametrize(
    "start_mode,stop_mode",
    [
        ("false", "confirmed"),
        ("false", "false"),
        ("false", "raise"),
        ("raise", "confirmed"),
        ("raise", "false"),
        ("raise", "raise"),
    ],
)
def test_real_native_startup_failure_stops_once_and_settles_permit(
    monkeypatch: pytest.MonkeyPatch, start_mode: str, stop_mode: str
) -> None:
    # WHY (16.1): through the real fan-out + native coroutine, a startup
    # failure after construction gets one stop attempt; the startup
    # failure surfaces as the tool connection error, confirmed stop
    # restores both permits, unconfirmed stop quarantines exactly one.
    _reset_native_limiter()
    confirmed = stop_mode == "confirmed"

    async def run() -> dict[str, Any]:
        _reset_async_session(
            monkeypatch,
            [],
            start_async_result=start_mode != "false",
            start_async_raises=(RuntimeError("start boom") if start_mode == "raise" else None),
            stop_result=stop_mode != "false",
            stop_raises=RuntimeError("stop boom") if stop_mode == "raise" else None,
        )
        api = _real_native_api(monkeypatch)
        _reset_async_session(
            monkeypatch,
            [],
            start_async_result=start_mode != "false",
            start_async_raises=(RuntimeError("start boom") if start_mode == "raise" else None),
            stop_result=stop_mode != "false",
            stop_raises=RuntimeError("stop boom") if stop_mode == "raise" else None,
        )

        def factory() -> Any:
            return api

        with pytest.raises(ToolError, match=r"connection"):
            await get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        assert len(ScriptedAsyncSession.instances) == 1
        assert ScriptedAsyncSession.instances[0].stop_calls == 1
        limiter = mcp_tools._native_session_slot()
        assert limiter.quarantined_count == (0 if confirmed else 1)

        # Healthy cleanup from here proves recovery vs quarantine: with
        # recovery both permits run concurrently; quarantined, only one.
        monkeypatch.setattr(ScriptedAsyncSession, "stop_result", True)
        monkeypatch.setattr(ScriptedAsyncSession, "stop_raises", None)
        monkeypatch.setattr(ScriptedAsyncSession, "start_async_result", True)
        monkeypatch.setattr(ScriptedAsyncSession, "start_async_raises", None)
        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        want = 3 if confirmed else 2
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= want)
        for _ in range(10):
            await asyncio.sleep(0)
        assert len(ScriptedAsyncSession.instances) == want
        _release_native_session(1)
        if confirmed:
            _release_native_session(2)
        else:
            await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 3)
            assert ScriptedAsyncSession.instances[1].stop_calls == 1
            _release_native_session(2)
        await asyncio.wait_for(asyncio.gather(bar_task, tick_task), timeout=2)
        return {
            "instances": len(ScriptedAsyncSession.instances),
            "quarantined": limiter.quarantined_count,
        }

    state = asyncio.run(run())
    assert state["instances"] == 3
    assert state["quarantined"] == (0 if confirmed else 1)


def test_real_native_slow_shutdown_does_not_stall_unrelated_or_settle_early_on_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (16.2): blocking stop() runs off the event loop, so an unrelated
    # request completes while shutdown is pending. Cancelling the
    # intraday call during shutdown (repeatedly) must not release its
    # permit early or discard the outcome; settlement happens exactly
    # once when cleanup finishes. Synchronization via threading gates,
    # never elapsed sleeps.
    import threading

    _reset_native_limiter()

    async def run() -> dict[str, Any]:
        stop_gate = threading.Event()
        stop_entered = threading.Event()
        started = asyncio.Event()
        _reset_async_session(
            monkeypatch,
            [],
            stop_result=True,
            started_event=started,
            stop_gate=stop_gate,
            stop_entered=stop_entered,
        )
        api = _real_native_api(monkeypatch)
        _reset_async_session(
            monkeypatch,
            [],
            stop_result=True,
            started_event=started,
            stop_gate=stop_gate,
            stop_entered=stop_entered,
        )

        def factory() -> Any:
            return api

        doomed = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2)
        # Drive fetch to completion so process_intra enters stop().
        _release_native_session(0)
        # Wait (without blocking the loop) until stop() is held open.
        while not stop_entered.is_set():
            await asyncio.sleep(0)
        limiter = mcp_tools._native_session_slot()
        assert limiter.quarantined_count == 0

        # Unrelated sync-style request on this loop completes while
        # shutdown is still pending: the loop is not blocked by stop().
        unrelated = asyncio.create_task(asyncio.sleep(0, result="ok"))
        assert await asyncio.wait_for(unrelated, timeout=2) == "ok"
        assert not doomed.done()

        # Repeated cancellation during shutdown: permit stays held
        # (no early release, no quarantine yet), cleanup task survives.
        doomed.cancel()
        doomed.cancel()
        for _ in range(10):
            await asyncio.sleep(0)
        assert not doomed.done()
        assert limiter.quarantined_count == 0
        assert len(ScriptedAsyncSession.instances) == 1

        # Let shutdown finish confirmed: original call settles exactly
        # once (cancelled outcome preserved), capacity fully restored.
        stop_gate.set()
        await asyncio.gather(doomed, return_exceptions=True)
        assert doomed.cancelled()
        assert ScriptedAsyncSession.instances[0].stop_calls == 1
        assert limiter.quarantined_count == 0

        monkeypatch.setattr(ScriptedAsyncSession, "stop_gate", None)
        monkeypatch.setattr(ScriptedAsyncSession, "stop_entered", None)
        monkeypatch.setattr(ScriptedAsyncSession, "stop_result", True)
        bar_task = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["BBB"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        tick_task = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 3)
        assert len(ScriptedAsyncSession.instances) == 3
        _release_native_session(1)
        _release_native_session(2)
        await asyncio.wait_for(asyncio.gather(bar_task, tick_task), timeout=2)
        return {"instances": len(ScriptedAsyncSession.instances)}

    assert asyncio.run(run()) == {"instances": 3}


# --- 19.3 PR #88 follow-up: shutdown isolated from saturated default workers --


@pytest.mark.parametrize("stop_confirmed", [True, False])
def test_saturated_default_executor_shutdown_is_isolated_and_permits_settle(
    monkeypatch: pytest.MonkeyPatch, stop_confirmed: bool
) -> None:
    # WHY (19.3): synchronous MCP tools run on the loop's default
    # executor; if every worker is busy, a native stop queued there
    # cannot start until a sync tool finishes. The server-owned stop
    # executor must start shutdown while both blockers are still held,
    # hold the permit until the stop outcome is known, then restore it
    # (confirmed) or quarantine it (unconfirmed). Deterministic:
    # threading events/gates only, never elapsed sleeps.
    import threading
    from concurrent.futures import ThreadPoolExecutor

    _reset_native_limiter()

    async def run() -> dict[str, Any]:
        from mcp_server import _server_lifespan

        stop_gate = threading.Event()
        stop_entered = threading.Event()
        release_blockers = threading.Event()
        blocker_entered = [threading.Event(), threading.Event()]

        def _block(index: int) -> int:
            blocker_entered[index].set()
            release_blockers.wait(timeout=10)
            return index

        loop = asyncio.get_running_loop()
        # Saturate this loop's default executor (the production sync-tool
        # pool) with two blocking workers. nest_asyncio reuses loops
        # across tests and 3.11 forbids restoring ``None``, so teardown
        # must drain every queued future and only shut the executor
        # down once the loop can no longer schedule on it — otherwise
        # later tests fail with "cannot schedule new futures".
        saturated = ThreadPoolExecutor(max_workers=2, thread_name_prefix="saturated-default")
        previous_executor = getattr(loop, "_default_executor", None)
        loop.set_default_executor(saturated)
        blockers = [loop.run_in_executor(None, _block, index) for index in range(2)]
        started = asyncio.Event()
        try:
            await _wait_for_condition(lambda: all(event.is_set() for event in blocker_entered))
            _reset_async_session(
                monkeypatch,
                [],
                stop_result=stop_confirmed,
                started_event=started,
                stop_gate=stop_gate,
                stop_entered=stop_entered,
            )
            api = _real_native_api(monkeypatch)
            _reset_async_session(
                monkeypatch,
                [],
                stop_result=stop_confirmed,
                started_event=started,
                stop_gate=stop_gate,
                stop_entered=stop_entered,
            )

            def factory() -> Any:
                return api

            _unused_api, pool = _fake()
            server = build_server(pool)
            async with _server_lifespan(server):
                assert mcp_tools._current_stop_executor() is not None
                limiter = mcp_tools._native_session_slot()
                assert limiter._available == 2
                doomed = asyncio.create_task(
                    get_intraday_bars(
                        IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]),
                        api_factory=factory,
                    )
                )
                await asyncio.wait_for(started.wait(), timeout=2)
                doomed.cancel()
                try:
                    await _wait_for_condition(lambda: stop_entered.is_set(), timeout=2)
                    # Shutdown started on server-owned capacity while every
                    # default-executor worker is still blocked.
                    assert not release_blockers.is_set()
                    assert not any(blocker.done() for blocker in blockers)
                    assert not doomed.done()
                    assert limiter.quarantined_count == 0
                    assert limiter._available == 1
                finally:
                    stop_gate.set()
                    release_blockers.set()
                    await asyncio.gather(doomed, return_exceptions=True)
                assert doomed.cancelled()
                assert ScriptedAsyncSession.instances[0].stop_calls == 1
                assert limiter.quarantined_count == (0 if stop_confirmed else 1)
                assert limiter._available == (2 if stop_confirmed else 1)
                state = {
                    "quarantined": limiter.quarantined_count,
                    "available": limiter._available,
                }
            assert mcp_tools._current_stop_executor() is None
            return state
        finally:
            release_blockers.set()
            stop_gate.set()
            await asyncio.gather(*blockers, return_exceptions=True)
            # Restore the prior default executor BEFORE queueing any
            # further work and WITHOUT shutting the saturated pool down
            # yet: pending run_in_executor callbacks from finished
            # coroutines may still be queued on this loop and would
            # trip "cannot schedule new futures" if the pool died first.
            # 3.11 rejects ``None``; where no pool existed before, keep
            # the (now idle) executor installed and leave its shutdown
            # to loop close / process exit.
            if previous_executor is not None:
                loop.set_default_executor(previous_executor)
                saturated.shutdown(wait=True)

    expected = {
        "quarantined": 0 if stop_confirmed else 1,
        "available": 2 if stop_confirmed else 1,
    }
    assert asyncio.run(run()) == expected


# --- 17.x PR #86 follow-up: responseError rejection + worker cancellation ----


@pytest.mark.parametrize("handler", ["bars", "ticks"])
def test_intraday_all_response_error_is_sanitized_connection_tool_error(
    monkeypatch: pytest.MonkeyPatch, handler: str
) -> None:
    # WHY (17.1): every native request rejected via responseError must
    # surface as a sanitized connection tool error with no data rows and
    # no raw upstream payload -- through the real process_intra coroutine
    # and MCP fan-out, not a fake ApiBB.
    _reset_native_limiter()
    secret = "rejected-secret-payload"
    msg = ScriptedMessage(
        py_value={"responseError": secret},
        payload={"responseError": secret},
    )
    events = [ScriptedEvent(blpapi.Event.RESPONSE, [msg])]
    _reset_async_session(monkeypatch, events)
    api = _real_native_api(monkeypatch)
    _reset_async_session(monkeypatch, events)

    def factory() -> Any:
        return api

    inp: Any = (
        IntradayBarsInput(tickers=["AAA", "BBB"], eventTypes=["TRADE"])
        if handler == "bars"
        else IntradayTicksInput(tickers=["AAA", "BBB"], eventTypes=["TRADE"])
    )
    tool = get_intraday_bars if handler == "bars" else get_intraday_ticks
    with pytest.raises(ToolError, match=r"connection") as excinfo:
        asyncio.run(tool(inp, api_factory=factory))
    assert secret not in str(excinfo.value)


def test_intraday_valid_empty_response_is_successful_empty_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (17.1): a successful native response with no rows is valid empty
    # data: the tool returns a successful empty result, not an error.
    _reset_native_limiter()
    msg = ScriptedMessage(
        py_value={"barData": {"barTickData": []}},
        payload={"barData": {"barTickData": []}},
    )
    events = [ScriptedEvent(blpapi.Event.RESPONSE, [msg])]
    _reset_async_session(monkeypatch, events)
    api = _real_native_api(monkeypatch)
    _reset_async_session(monkeypatch, events)

    def factory() -> Any:
        return api

    out = asyncio.run(
        get_intraday_bars(
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"]), api_factory=factory
        )
    )
    assert out == []


def test_fanout_one_worker_cancelled_propagates_without_sibling_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (17.2): when one fan-out worker is cancelled while a sibling
    # returns data, the shared call must propagate cancellation after
    # cleanup and permit settlement -- never flatten sibling rows into a
    # result. Drives the real process_intra coroutine through MCP fan-out
    # with synchronization events, not elapsed sleeps.
    _reset_native_limiter()

    async def run() -> dict[str, Any]:
        _reset_async_session(monkeypatch, [], stop_result=True)
        api = _real_native_api(monkeypatch)
        _reset_async_session(monkeypatch, [], stop_result=True)

        def factory() -> Any:
            return api

        call = asyncio.create_task(
            get_intraday_bars(
                IntradayBarsInput(tickers=["AAA", "BBB"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        # Both workers hold native sessions. Release the sibling and let
        # its worker fully return data (session stopped) before
        # cancelling, so the cancelled worker coexists with returned
        # sibling data -- the call must still propagate cancellation
        # instead of returning that data.
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 2)
        _release_native_session(1)
        await _wait_for_condition(lambda: ScriptedAsyncSession.instances[1].stop_calls == 1)
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        assert call.cancelled()
        # Both native sessions stopped exactly once (cleanup ran).
        assert len(ScriptedAsyncSession.instances) == 2
        assert all(inst.stop_calls == 1 for inst in ScriptedAsyncSession.instances)
        limiter = mcp_tools._native_session_slot()
        assert limiter.quarantined_count == 0
        # Confirmed cleanup restored both permits: a fresh call completes.
        follow = asyncio.create_task(
            get_intraday_ticks(
                IntradayTicksInput(tickers=["CCC"], eventTypes=["TRADE"]),
                api_factory=factory,
            )
        )
        await _wait_for_condition(lambda: len(ScriptedAsyncSession.instances) >= 3)
        _release_native_session(2)
        out = await asyncio.wait_for(follow, timeout=2)
        assert out == []
        return {"instances": len(ScriptedAsyncSession.instances)}

    assert asyncio.run(run()) == {"instances": 3}


def test_fanout_cancelled_worker_never_returns_sibling_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (17.2): direct fan-out regression with one worker raising
    # CancelledError and a sibling returning data: get_intraday_data must
    # propagate cancellation before flattening, and settle each permit
    # exactly once (confirmed stop restores capacity).
    import blp1

    _reset_native_limiter()

    async def cancelling_process_intra(
        _options: Any, _data_type: Any, ticker: Any, _event_type: Any, **kwargs: Any
    ) -> Any:
        stop_outcome = kwargs.get("stop_outcome")
        if ticker == "AAA":
            raise asyncio.CancelledError()
        if isinstance(stop_outcome, dict):
            stop_outcome["stop_confirmed"] = True
        return ([{"ticker": ticker, "row": 1}], True)

    monkeypatch.setattr(blp1, "process_intra", cancelling_process_intra)
    api = _make_apibb(monkeypatch, ScriptedSession(start_result=True))

    async def run() -> None:
        limiter = mcp_tools._native_session_slot()
        with pytest.raises(asyncio.CancelledError):
            await api.get_intraday_data("tick", ["AAA", "BBB"], ["TRADE"], session_limiter=limiter)
        # Both permits settled exactly once: no quarantine, capacity back.
        assert limiter.quarantined_count == 0
        assert limiter._available == 2

    asyncio.run(run())


# --- 18.x PR #87 follow-up: tick timestamps, tick adjust, override types -----


def _capturing_factory(captured: list[FakeApi]) -> Any:
    api = FakeApi()
    captured.append(api)
    return lambda: api


@pytest.mark.parametrize(
    ("tz_name", "start", "end", "duration", "expected_start_utc", "expected_end_utc"),
    [
        (
            "America/New_York",
            "2024-01-01T09:00:00",
            "2024-01-01T10:00:00",
            None,
            "2024-01-01T14:00:00+00:00",
            "2024-01-01T15:00:00+00:00",
        ),
        (
            "Asia/Ho_Chi_Minh",
            "2024-01-01T09:00:00",
            "2024-01-01T10:00:00",
            None,
            "2024-01-01T02:00:00+00:00",
            "2024-01-01T03:00:00+00:00",
        ),
        (
            "America/New_York",
            "2024-01-01T09:00:00",
            None,
            3600,
            "2024-01-01T14:00:00+00:00",
            "2024-01-01T15:00:00+00:00",
        ),
        (
            "UTC",
            None,
            "2024-01-01T10:00:00",
            1800,
            "2024-01-01T09:30:00+00:00",
            "2024-01-01T10:00:00+00:00",
        ),
    ],
)
def test_tick_explicit_timestamps_resolve_in_requested_tz(
    tz_name: str,
    start: Any,
    end: Any,
    duration: Any,
    expected_start_utc: str,
    expected_end_utc: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (18.1): outgoing tick instants must be the wall-clock times in
    # `tz`, independent of the server timezone; a missing endpoint is
    # derived with the effective duration. Asserted on the datetimes the
    # native tick handler puts on the request (real process_intra path).
    from datetime import datetime, timezone

    _reset_native_limiter()
    msg = ScriptedMessage(
        py_value={"tickData": {"tickData": []}}, payload={"tickData": {"tickData": []}}
    )
    events = [
        ScriptedEvent(
            blpapi.Event.SESSION_STATUS, [ScriptedMessage(message_type="SessionStarted")]
        ),
        ScriptedEvent(
            blpapi.Event.SERVICE_STATUS,
            [ScriptedMessage(message_type="ServiceOpened", correlation_value="AAA")],
        ),
        ScriptedEvent(blpapi.Event.RESPONSE, [msg]),
    ]
    _reset_async_session(monkeypatch, events)
    api = _real_native_api(monkeypatch)
    _reset_async_session(monkeypatch, events)

    inp = IntradayTicksInput(
        tickers=["AAA"],
        eventTypes=["TRADE"],
        start_datetime=start,
        end_datetime=end,
        duration=duration,
        tz=tz_name,
    )
    out = asyncio.run(get_intraday_ticks(inp, api_factory=lambda: api))
    assert out == []
    sent = ScriptedAsyncSession.instances[0].sent_requests
    assert len(sent) == 1
    values = sent[0].set_values()
    assert values["startDateTime"].astimezone(timezone.utc).isoformat() == expected_start_utc
    assert values["endDateTime"].astimezone(timezone.utc).isoformat() == expected_end_utc
    assert values["startDateTime"].tzinfo is not None
    _ = datetime  # keep import surface minimal for linters


def test_tick_default_timezone_is_asia_ho_chi_minh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY (18.1): with no `tz`, the default zone Asia/Ho_Chi_Minh applies,
    # so 09:00 local is 02:00 UTC regardless of server timezone.
    from datetime import timezone

    _reset_native_limiter()
    msg = ScriptedMessage(
        py_value={"tickData": {"tickData": []}}, payload={"tickData": {"tickData": []}}
    )
    events = [
        ScriptedEvent(
            blpapi.Event.SESSION_STATUS, [ScriptedMessage(message_type="SessionStarted")]
        ),
        ScriptedEvent(
            blpapi.Event.SERVICE_STATUS,
            [ScriptedMessage(message_type="ServiceOpened", correlation_value="AAA")],
        ),
        ScriptedEvent(blpapi.Event.RESPONSE, [msg]),
    ]
    _reset_async_session(monkeypatch, events)
    api = _real_native_api(monkeypatch)
    _reset_async_session(monkeypatch, events)
    inp = IntradayTicksInput(
        tickers=["AAA"],
        eventTypes=["TRADE"],
        start_datetime="2024-01-01T09:00:00",
    )
    asyncio.run(get_intraday_ticks(inp, api_factory=lambda: api))
    values = ScriptedAsyncSession.instances[0].sent_requests[0].set_values()
    assert (
        values["startDateTime"].astimezone(timezone.utc).isoformat() == "2024-01-01T02:00:00+00:00"
    )


@pytest.mark.parametrize(
    ("start", "end", "param"),
    [
        ("2024-11-03T01:30:00", None, "start_datetime"),
        (None, "2024-11-03T01:30:00", "end_datetime"),
        ("2024-03-10T02:30:00", None, "start_datetime"),
        (None, "2024-03-10T02:30:00", "end_datetime"),
    ],
)
def test_tick_ambiguous_or_nonexistent_rejected_before_factory(
    start: Any, end: Any, param: str
) -> None:
    # WHY (18.1): an ambiguous/nonexistent wall-clock time has no single
    # instant; reject naming that parameter before any session exists.
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    inp = IntradayTicksInput(
        tickers=["AAA"],
        eventTypes=["TRADE"],
        start_datetime=start,
        end_datetime=end,
        tz="America/New_York",
    )
    with pytest.raises(ToolError, match=rf"validation.*{param}"):
        asyncio.run(get_intraday_ticks(inp, api_factory=factory))
    assert built == []


def test_tick_adjust_rejected_before_factory() -> None:
    # WHY (18.2): tick `adjust` is unsupported natively; it must fail as a
    # named validation error naming `adjust`, not be silently ignored.
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    inp = IntradayTicksInput(tickers=["AAA"], eventTypes=["TRADE"], adjust="all")
    with pytest.raises(ToolError, match=r"validation.*adjust"):
        asyncio.run(get_intraday_ticks(inp, api_factory=factory))
    assert built == []


def test_bar_adjust_still_forwarded() -> None:
    # WHY (18.1/18.2): bars keep honoring `adjust`; only ticks reject it.
    api, _pool = _fake()
    out = asyncio.run(
        get_intraday_bars(
            IntradayBarsInput(tickers=["AAA"], eventTypes=["TRADE"], adjust="all"),
            api_factory=lambda: api,
        )
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.calls[0][1]["adjust"] == "all"


def test_bar_datetime_strings_forwarded_unchanged() -> None:
    # WHY (18.1): bar datetime behavior is preserved: MCP forwards the
    # strings (and tz) exactly as supplied.
    api, _pool = _fake()
    out = asyncio.run(
        get_intraday_bars(
            IntradayBarsInput(
                tickers=["AAA"],
                eventTypes=["TRADE"],
                start_datetime="2024-01-01T09:00:00",
                end_datetime="2024-01-01T10:00:00",
                tz="America/New_York",
            ),
            api_factory=lambda: api,
        )
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    forwarded = api.calls[0][1]
    assert forwarded["start_datetime"] == "2024-01-01T09:00:00"
    assert forwarded["end_datetime"] == "2024-01-01T10:00:00"
    assert forwarded["tz"] == "America/New_York"


@pytest.mark.parametrize(
    "bad_value",
    [{"nested": 1}, ["a"], None, float("inf"), float("-inf"), float("nan")],
)
def test_reference_override_non_scalar_rejected_before_lease(bad_value: Any) -> None:
    # WHY (18.3): containers, null, and non-finite numbers are caller
    # errors; reject naming the key before any pool lease is acquired.
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*Currency"):
        get_reference_data(
            pool,
            ReferenceDataInput(
                tickers=["AAA"], fields=["PX_LAST"], overrides={"Currency": bad_value}
            ),
        )
    assert api.calls == []
    assert pool.acquire_count == 0


@pytest.mark.parametrize(
    "bad_value",
    [{"nested": 1}, ["a"], None, float("inf"), float("-inf"), float("nan")],
)
def test_bulk_override_non_scalar_rejected_before_lease(bad_value: Any) -> None:
    # WHY (18.3): same scalar rule on the bulk path, before leasing.
    api, pool = _fake()
    with pytest.raises(ToolError, match=r"validation.*Currency"):
        get_bulk_data(
            pool,
            BulkDataInput(tickers=["AAA"], fields=["PX_LAST"], overrides={"Currency": bad_value}),
        )
    assert api.calls == []
    assert pool.acquire_count == 0


@pytest.mark.parametrize("good_value", ["USD", True, False, 0, 42, -7, 1.5, -0.25, 0.0])
def test_reference_override_scalars_still_work(good_value: Any) -> None:
    # WHY (18.3): supported scalars pass validation unchanged.
    api, pool = _fake()
    out = get_reference_data(
        pool,
        ReferenceDataInput(tickers=["AAA"], fields=["PX_LAST"], overrides={"Currency": good_value}),
    )
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.calls[0][1]["Currency"] == good_value


@pytest.mark.parametrize("handler", [get_intraday_bars, get_intraday_ticks])
@pytest.mark.parametrize(
    "window",
    [
        {},
        {"start_datetime": "2024-01-01T09:00:00"},
        {"end_datetime": "2024-01-01T10:00:00"},
        {
            "start_datetime": "2024-01-01T09:00:00",
            "end_datetime": "2024-01-01T10:00:00",
        },
    ],
)
def test_intraday_whitespace_padded_tz_normalized_before_dispatch(
    handler: Any, window: dict[str, Any]
) -> None:
    # WHY (19.2): validation strips `tz` only to check it, so without
    # normalization the padded name reaches native dispatch and fails
    # there (UnknownTimeZoneError) even for windows with no explicit
    # endpoints. Normalize once before validation; the same trimmed
    # value is dispatched. model_construct bypasses pydantic's own
    # string stripping so this test exercises the handler, not the model.
    api, _pool = _fake()
    base: dict[str, Any] = {
        "tickers": ["AAA"],
        "eventTypes": ["TRADE"],
        "interval": None,
        "duration": None,
        "start_datetime": None,
        "end_datetime": None,
        "adjust": None,
        "response_format": "json",
        "tz": "  America/New_York  ",
    }
    base.update(window)
    model = IntradayBarsInput if handler is get_intraday_bars else IntradayTicksInput
    inp = model.model_construct(**base)
    out = asyncio.run(handler(inp, api_factory=lambda: api))
    assert out == [{"ticker": "AAA Equity", "PX_LAST": "7"}]
    assert api.calls[0][1]["tz"] == "America/New_York"


@pytest.mark.parametrize("handler", [get_intraday_bars, get_intraday_ticks])
@pytest.mark.parametrize("bad_tz", ["   ", "  Bogus/Zone  "])
def test_intraday_blank_or_unknown_padded_tz_rejected_before_factory(
    handler: Any, bad_tz: str
) -> None:
    # WHY (19.2): normalization must not weaken validation: blank and
    # unknown zones still fail naming `tz` before any session exists.
    built: list[FakeApi] = []

    def factory() -> FakeApi:
        api = FakeApi()
        built.append(api)
        return api

    base: dict[str, Any] = {
        "tickers": ["AAA"],
        "eventTypes": ["TRADE"],
        "interval": None,
        "duration": None,
        "start_datetime": None,
        "end_datetime": None,
        "adjust": None,
        "response_format": "json",
        "tz": bad_tz,
    }
    model = IntradayBarsInput if handler is get_intraday_bars else IntradayTicksInput
    inp = model.model_construct(**base)
    with pytest.raises(ToolError, match=r"validation.*tz"):
        asyncio.run(handler(inp, api_factory=factory))
    assert built == []


def test_http_app_bracketed_ipv6_rejects_foreign_host_and_origin() -> None:
    api, pool = _fake()
    app = build_http_app(build_server(pool, host="[::1]"), "")
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url="http://[::1]:8080", raise_server_exceptions=False) as client:
        allowed = client.post("/mcp", json=_mcp_init_payload(), headers=headers)
        assert allowed.status_code == 200
        foreign_host = client.post(
            "/mcp",
            json=_mcp_init_payload(),
            headers={**headers, "Host": "evil.example:8080"},
        )
        assert foreign_host.status_code == 421
        foreign_origin = client.post(
            "/mcp",
            json=_mcp_init_payload(),
            headers={**headers, "Origin": "https://evil.example"},
        )
        assert foreign_origin.status_code == 403
        assert api.calls == []


def test_http_launch_bracketed_ipv6_handshake_and_foreign_rejected() -> None:
    import socket
    import subprocess

    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    probe = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        probe.bind(("::1", 0))
        port = probe.getsockname()[1]
    except OSError:
        pytest.skip("IPv6 loopback unavailable on this host")
    finally:
        probe.close()

    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "ENV": "test", "MCP_HOST": "[::1]", "MCP_PORT": str(port)}
    env.pop("MCP_API_KEY", None)
    env.pop("MCP_TRANSPORT", None)
    proc = subprocess.Popen(
        [sys.executable, "mcp_server.py"],
        cwd=str(root / "Bloomberg_API"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    async def handshake() -> list[str]:
        url = f"http://[::1]:{port}/mcp"
        last_error: Exception = RuntimeError("server never became ready")
        for _ in range(50):
            if proc.poll() is not None:
                raise RuntimeError(f"mcp_server exited early with code {proc.returncode}")
            try:
                async with streamable_http_client(url) as (read, write, _session_id):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        return [t.name for t in tools.tools]
            except Exception as e:  # server not listening yet
                last_error = e
                await asyncio.sleep(0.2)
        raise last_error

    try:
        assert set(asyncio.run(handshake())) == TIER1_TOOLS
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=10)

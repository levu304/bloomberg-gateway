import asyncio
import threading
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, ClassVar

import app as app_module
import pandas as pd
import pytest
from flask import jsonify
from flask.testing import FlaskClient
from quota_guard import QuotaExceededError, QuotaGuard
from session_pool import SessionPool
from stock_info_1 import StockInfoReportGenerator
from utils import resolve_pool_settings


class FakeApiBB:
    """Canned ApiBB: each method returns a marker naming the method called."""

    instances: ClassVar[list["FakeApiBB"]] = []

    def __init__(self) -> None:
        self.invalidated = False
        self.closed = False
        self.start_calls = 0
        FakeApiBB.instances.append(self)

    def start(self) -> None:
        self.start_calls += 1

    def close(self) -> bool:
        self.closed = True
        return True

    def field_search(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "field_search"}

    def getIndexMembers(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "getIndexMembers"}

    def get_field_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_field_data"}

    def get_bulk_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_bulk_data"}

    def get_historical_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_historical_data"}

    async def get_bar_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_bar_data"}

    async def get_tick_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_tick_data"}

    def get_historical_data_by_index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_historical_data_by_index"}

    def get_field_data_by_index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_field_data_by_index"}

    def get_bulk_data_by_index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_bulk_data_by_index"}

    async def get_bar_data_by_index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_bar_data_by_index"}

    async def get_tick_data_by_index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_tick_data_by_index"}

    def get_bql_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"method": "get_bql_data"}


class FakeReportGenerator:
    def __init__(self, api: Any) -> None:
        self.api = api

    async def generate_stock_info_report(self) -> dict[str, Any]:
        return {"method": "generate_stock_info_report"}


def _install_test_pool(monkeypatch: pytest.MonkeyPatch, size: int = 2) -> SessionPool:
    FakeApiBB.instances = []

    def factory() -> Any:
        api = getattr(app_module, "ApiBB")()
        api.start()
        return api

    pool = SessionPool(factory, size=size, wait_seconds=0.2)
    monkeypatch.setattr(app_module, "session_pool", pool)
    return pool


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[FlaskClient]:
    monkeypatch.setattr(app_module, "ApiBB", FakeApiBB)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    pool = _install_test_pool(monkeypatch)
    with app_module.app.test_client() as test_client:
        yield test_client
    pool.shutdown()


ROUTE_CASES: list[tuple[str, str]] = [
    ("/getFieldSearch?search=volume", "field_search"),
    ("/getIndexMember/VNINDEX", "getIndexMembers"),
    ("/getField?tickers=ACB&fields=PX_LAST", "get_field_data"),
    ("/getBulk?tickers=ACB&fields=PX_LAST", "get_bulk_data"),
    ("/getSedol?tickers=ACB", "get_field_data"),
    (
        "/getHistorical?tickers=ACB&fields=PX_LAST&start_date=20240101&end_date=20240102",
        "get_historical_data",
    ),
    ("/getBar?tickers=ACB&eventTypes=TRADE", "get_bar_data"),
    ("/getTick?tickers=ACB&eventTypes=TRADE", "get_tick_data"),
    (
        "/getIndexHistorical?indices=VNINDEX&fields=PX_LAST&start_date=20240101&end_date=20240102",
        "get_historical_data_by_index",
    ),
    ("/getIndexField?indices=VNINDEX&fields=PX_LAST", "get_field_data_by_index"),
    ("/getIndexBulk?indices=VNINDEX&fields=PX_LAST", "get_bulk_data_by_index"),
    ("/getIndexBar?indices=VNINDEX&eventTypes=TRADE", "get_bar_data"),
    ("/getIndexTick?indices=VNINDEX&eventTypes=TRADE", "get_tick_data"),
    ("/ACB/vwap?start_time=09:00:00", "get_field_data"),
    ("/getInfo", "generate_stock_info_report"),
    ("/getBQL?expression=PX_LAST", "get_bql_data"),
]


@pytest.mark.parametrize(("path", "method"), ROUTE_CASES)
def test_route_returns_canned_data(client: FlaskClient, path: str, method: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert response.get_json() == {"method": method}


class CountingApiBB(FakeApiBB):
    """FakeApiBB recording calls to the four validated data methods."""

    calls: list[str] = []
    last_kwargs: dict[str, Any] = {}

    def get_field_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append("get_field_data")
        return {"method": "get_field_data"}

    def get_bulk_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append("get_bulk_data")
        return {"method": "get_bulk_data"}

    async def get_bar_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append("get_bar_data")
        type(self).last_kwargs = kwargs
        return {"method": "get_bar_data"}

    async def get_tick_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        type(self).calls.append("get_tick_data")
        type(self).last_kwargs = kwargs
        return {"method": "get_tick_data"}


def _counting_client(monkeypatch: pytest.MonkeyPatch) -> FlaskClient:
    CountingApiBB.calls = []
    CountingApiBB.last_kwargs = {}
    monkeypatch.setattr(app_module, "ApiBB", CountingApiBB)
    _install_test_pool(monkeypatch)
    return app_module.app.test_client()


def _repeated(name: str, count: int) -> str:
    return "&".join(f"{name}=T{i}" for i in range(count))


def test_get_field_oversized_tickers_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get(f"/getField?{_repeated('tickers', 101)}&fields=PX_LAST")
    assert response.status_code == 400
    assert "tickers" in str(response.get_json())
    assert CountingApiBB.calls == []


def test_get_field_empty_tickers_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get("/getField?fields=PX_LAST")
    assert response.status_code == 400
    assert CountingApiBB.calls == []


def test_get_field_oversized_fields_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get(f"/getField?tickers=ACB&{_repeated('fields', 101)}")
    assert response.status_code == 400
    assert "fields" in str(response.get_json())
    assert CountingApiBB.calls == []


def test_get_tick_oversized_event_types_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get(f"/getTick?tickers=ACB&{_repeated('eventTypes', 11)}")
    assert response.status_code == 400
    assert CountingApiBB.calls == []


def test_get_field_unknown_override_key_rejected_known_keys_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    rejected = counted.get("/getField?tickers=ACB&fields=PX_LAST&NotARealField=1")
    assert rejected.status_code == 400
    assert "NotARealField" in str(rejected.get_json())
    assert CountingApiBB.calls == []

    accepted = counted.get("/getField?tickers=ACB&fields=PX_LAST&DVD_Start_Dt=20180101&Per=W")
    assert accepted.status_code == 200
    assert CountingApiBB.calls == ["get_field_data"]


def test_get_bar_unknown_parameter_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get("/getBar?tickers=ACB&eventTypes=TRADE&foo=bar")
    assert response.status_code == 400
    assert "foo" in str(response.get_json())
    assert CountingApiBB.calls == []


def test_get_tick_duration_over_cap_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get("/getTick?tickers=ACB&eventTypes=TRADE&duration=2592001")
    assert response.status_code == 400
    assert CountingApiBB.calls == []


def test_get_bar_malformed_interval_rejected_with_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get("/getBar?tickers=ACB&eventTypes=TRADE&interval=abc")
    assert response.status_code == 400
    assert "interval" in str(response.get_json())
    assert CountingApiBB.calls == []


BAD_INTRADAY_PARAMS: list[tuple[str, str]] = [
    ("interval", "abc"),
    ("interval", ""),
    ("interval", "0"),
    ("interval", "1441"),
    ("duration", "abc"),
    ("duration", "0"),
    ("duration", "-3600"),
]


@pytest.mark.parametrize("route", ["/getBar", "/getTick"])
@pytest.mark.parametrize(("name", "value"), BAD_INTRADAY_PARAMS)
def test_intraday_bad_interval_duration_rejected_before_upstream(
    monkeypatch: pytest.MonkeyPatch, route: str, name: str, value: str
) -> None:
    counted = _counting_client(monkeypatch)
    response = counted.get(f"{route}?tickers=ACB&eventTypes=TRADE&{name}={value}")
    assert response.status_code == 400
    assert name in str(response.get_json())
    assert CountingApiBB.calls == []


@pytest.mark.parametrize(
    ("route", "method", "query", "expected"),
    [
        ("/getBar", "get_bar_data", "interval=5&duration=3600", {"interval": 5, "duration": 3600}),
        (
            "/getTick",
            "get_tick_data",
            "interval=5&duration=3600",
            {"interval": 5, "duration": 3600},
        ),
        ("/getBar", "get_bar_data", "interval=1", {"interval": 1}),
        ("/getBar", "get_bar_data", "interval=1440", {"interval": 1440}),
        ("/getTick", "get_tick_data", "interval=1", {"interval": 1}),
        ("/getTick", "get_tick_data", "interval=1440", {"interval": 1440}),
        ("/getBar", "get_bar_data", "", {}),
        ("/getTick", "get_tick_data", "", {}),
    ],
)
def test_intraday_valid_interval_duration_forwarded_as_int(
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    method: str,
    query: str,
    expected: dict[str, int],
) -> None:
    counted = _counting_client(monkeypatch)
    suffix = f"&{query}" if query else ""
    response = counted.get(f"{route}?tickers=ACB&eventTypes=TRADE{suffix}")
    assert response.status_code == 200
    assert CountingApiBB.calls == [method]
    for key, want in expected.items():
        assert CountingApiBB.last_kwargs[key] == want
        assert isinstance(CountingApiBB.last_kwargs[key], int)
    for absent in ("interval", "duration"):
        if absent not in expected:
            assert absent not in CountingApiBB.last_kwargs


def test_get_bar_range_over_30_days_rejected_within_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counted = _counting_client(monkeypatch)
    rejected = counted.get(
        "/getBar?tickers=ACB&eventTypes=TRADE"
        "&start_datetime=2024-01-01T00:00:00&end_datetime=2024-03-01T00:00:00"
    )
    assert rejected.status_code == 400
    assert CountingApiBB.calls == []

    accepted = counted.get(
        "/getBar?tickers=ACB&eventTypes=TRADE"
        "&start_datetime=2024-01-01T00:00:00&end_datetime=2024-01-31T00:00:00"
    )
    assert accepted.status_code == 200
    assert CountingApiBB.calls == ["get_bar_data"]


def test_route_value_error_is_returned_as_json_string(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RaisingApiBB(FakeApiBB):
        def field_search(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            raise ValueError("bad search")

    monkeypatch.setattr(app_module, "ApiBB", RaisingApiBB)

    response = client.get("/getFieldSearch?search=x")

    assert response.status_code == 200
    assert response.get_json() == "bad search"


def test_route_connection_error_is_returned_as_json_string(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RaisingApiBB(FakeApiBB):
        def field_search(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            raise ConnectionError("Field search timed out waiting for Bloomberg response")

    monkeypatch.setattr(app_module, "ApiBB", RaisingApiBB)

    response = client.get("/getFieldSearch?search=x")

    assert response.status_code == 200
    assert response.get_json() == "Field search timed out waiting for Bloomberg response"


def test_sync_route_reuses_one_pooled_instance_across_repeated_calls(
    client: FlaskClient,
) -> None:
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200
    assert len(FakeApiBB.instances) == 1
    assert FakeApiBB.instances[0].start_calls == 1


def test_sync_route_validation_failure_creates_no_pooled_session(
    client: FlaskClient,
) -> None:
    response = client.get("/getField?fields=PX_LAST")
    assert response.status_code == 400
    assert FakeApiBB.instances == []


def test_sync_route_checkout_exhaustion_uses_connection_error_response(
    client: FlaskClient,
) -> None:
    pool: SessionPool = app_module.session_pool
    lease = pool.acquire()
    second = pool.acquire()
    try:
        response = client.get("/getField?tickers=ACB&fields=PX_LAST")
        assert response.status_code == 200
        assert "pool exhausted" in str(response.get_json())
        assert len(FakeApiBB.instances) == 2
    finally:
        lease.release()
        second.release()


def test_sync_route_releases_lease_after_work_exception(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FlakyApiBB(FakeApiBB):
        calls = 0

        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            type(self).calls += 1
            if type(self).calls == 1:
                raise ConnectionError("boom")
            return {"method": "get_field_data"}

    FlakyApiBB.calls = 0
    monkeypatch.setattr(app_module, "ApiBB", FlakyApiBB)
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").get_json() == "boom"
    pool: SessionPool = app_module.session_pool
    assert pool.idle_count == 1
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200
    assert FlakyApiBB.calls == 2


def test_sync_route_releases_lease_after_serialization_failure(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class UnserializableApiBB(FakeApiBB):
        calls = 0

        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            type(self).calls += 1
            if type(self).calls == 1:
                return {"bad": object()}
            return {"method": "get_field_data"}

    UnserializableApiBB.calls = 0
    monkeypatch.setattr(app_module, "ApiBB", UnserializableApiBB)
    response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 500
    pool: SessionPool = app_module.session_pool
    assert pool.idle_count == 1
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200


_SYNC_POOLED_CASES: list[tuple[str, str]] = [
    ("/getFieldSearch?search=volume", "field_search"),
    ("/getIndexMember/VNINDEX", "getIndexMembers"),
    ("/getField?tickers=ACB&fields=PX_LAST", "get_field_data"),
    ("/getBulk?tickers=ACB&fields=PX_LAST", "get_bulk_data"),
    ("/getSedol?tickers=ACB", "get_field_data"),
    (
        "/getHistorical?tickers=ACB&fields=PX_LAST&start_date=20240101&end_date=20240102",
        "get_historical_data",
    ),
    (
        "/getIndexHistorical?indices=VNINDEX&fields=PX_LAST&start_date=20240101&end_date=20240102",
        "get_historical_data_by_index",
    ),
    ("/getIndexField?indices=VNINDEX&fields=PX_LAST", "get_field_data_by_index"),
    ("/getIndexBulk?indices=VNINDEX&fields=PX_LAST", "get_bulk_data_by_index"),
    ("/ACB/vwap?start_time=09:00:00", "get_field_data"),
    ("/getBQL?expression=PX_LAST", "get_bql_data"),
]


@pytest.mark.parametrize(("path", "method"), _SYNC_POOLED_CASES)
def test_sync_route_releases_lease_before_blocked_serialization(
    monkeypatch: pytest.MonkeyPatch, path: str, method: str
) -> None:
    entered = threading.Event()
    allow_finish = threading.Event()

    def blocking_jsonify(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        allow_finish.wait(timeout=5)
        return jsonify(*args, **kwargs)

    monkeypatch.setattr(app_module, "ApiBB", FakeApiBB)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    monkeypatch.setattr(app_module, "jsonify", blocking_jsonify)
    pool = _install_test_pool(monkeypatch, size=1)
    result: dict[str, Any] = {}

    def run_request() -> None:
        with app_module.app.test_client() as test_client:
            response = test_client.get(path)
            result["status"] = response.status_code
            result["json"] = response.get_json()

    thread = threading.Thread(target=run_request)
    thread.start()
    try:
        assert entered.wait(timeout=5)
        with pool.acquire() as api:
            assert api is FakeApiBB.instances[0]
    finally:
        allow_finish.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert result == {"status": 200, "json": {"method": method}}
    pool.shutdown()


def test_direct_intraday_route_bypasses_pool_and_closes_wrapper(
    client: FlaskClient,
) -> None:
    pool: SessionPool = app_module.session_pool
    response = client.get("/getBar?tickers=ACB&eventTypes=TRADE")
    assert response.status_code == 200
    assert pool.slots_used == 0
    assert len(FakeApiBB.instances) == 1
    assert FakeApiBB.instances[0].closed is True


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/getIndexBar?indices=VNINDEX&eventTypes=TRADE", "get_bar_data"),
        ("/getIndexTick?indices=VNINDEX&eventTypes=TRADE", "get_tick_data"),
    ],
)
def test_index_intraday_releases_lookup_lease_before_blocked_fanout(
    monkeypatch: pytest.MonkeyPatch, path: str, method: str
) -> None:
    started = threading.Event()
    allow_finish = threading.Event()

    class BlockingApiBB(FakeApiBB):
        async def get_bar_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            started.set()
            allow_finish.wait(timeout=5)
            return {"method": "get_bar_data"}

        async def get_tick_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            started.set()
            allow_finish.wait(timeout=5)
            return {"method": "get_tick_data"}

    monkeypatch.setattr(app_module, "ApiBB", BlockingApiBB)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    pool = _install_test_pool(monkeypatch, size=1)
    result: dict[str, Any] = {}

    def run_request() -> None:
        with app_module.app.test_client() as test_client:
            response = test_client.get(path)
            result["status"] = response.status_code
            result["json"] = response.get_json()

    thread = threading.Thread(target=run_request)
    thread.start()
    try:
        assert started.wait(timeout=5)
        with pool.acquire() as api:
            assert api is FakeApiBB.instances[0]
            api.invalidated = True
        # Releasing the poisoned lookup lease closed the pooled wrapper;
        # fan-out must run on a separate transient wrapper, still blocked.
        assert FakeApiBB.instances[0].closed is True
        assert len(FakeApiBB.instances) == 2
        assert FakeApiBB.instances[1] is not FakeApiBB.instances[0]
        assert FakeApiBB.instances[1].closed is False
    finally:
        allow_finish.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert result == {"status": 200, "json": {"method": method}}
    assert FakeApiBB.instances[1].closed is True
    pool.shutdown()


@pytest.mark.parametrize(
    "path",
    ["/getIndexBar?eventTypes=TRADE", "/getIndexTick?eventTypes=TRADE"],
)
def test_index_intraday_missing_indices_rejected_before_checkout(
    client: FlaskClient, path: str
) -> None:
    pool: SessionPool = app_module.session_pool
    response = client.get(path)
    assert response.status_code == 200
    assert response.get_json() == "Please provide index(es)!"
    assert FakeApiBB.instances == []
    assert pool.slots_used == 0


@pytest.mark.parametrize(
    "path",
    [
        "/getIndexHistorical?fields=PX_LAST&start_date=20240101&end_date=20240102",
        "/getIndexField?fields=PX_LAST",
        "/getIndexBulk?fields=PX_LAST",
    ],
)
def test_sync_index_missing_indices_rejected_before_checkout_when_pool_unavailable(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    pool: SessionPool = app_module.session_pool
    checkout_calls: list[int] = []
    original_acquire = pool.acquire

    def counting_acquire(*args: Any, **kwargs: Any) -> Any:
        checkout_calls.append(1)
        return original_acquire(*args, **kwargs)

    monkeypatch.setattr(pool, "acquire", counting_acquire)
    lease = pool.acquire()
    second = pool.acquire()
    checkout_calls.clear()
    try:
        response = client.get(path)
    finally:
        lease.release()
        second.release()
    assert response.status_code == 200
    assert response.get_json() == "Please provide index(es)!"
    assert checkout_calls == []


@pytest.mark.parametrize(
    ("path", "method"),
    [
        (
            "/getIndexField?indices=VNINDEX&fields=PX_LAST&on_abnormal=forwarded",
            "get_field_data_by_index",
        ),
        (
            "/getIndexBulk?indices=VNINDEX&fields=PX_LAST&on_abnormal=forwarded",
            "get_bulk_data_by_index",
        ),
    ],
)
def test_index_reference_forwarded_on_abnormal_returns_normal_and_reuses_pool(
    client: FlaskClient, path: str, method: str
) -> None:
    pool: SessionPool = app_module.session_pool
    for _ in range(2):
        response = client.get(path)
        assert response.status_code == 200
        assert response.get_json() == {"method": method}
    assert len(FakeApiBB.instances) == 1
    assert pool.idle_count == 1


def _report_field_rows() -> list[dict[str, Any]]:
    return [
        {
            "ticker": "ACB VN Equity",
            "MARKET_STATUS": "ACTV",
            "NAME": "Asia Commercial Bank",
            "LISTING_DATE": "2000-01-01",
            "ID_ISIN": "ISIN-ACB",
            "FISN": "ACB Fisn",
            "EXCH_CODE": "HCM CITY EXCH",
            "ISSUE_DT": "",
            "MATURITY": "",
        },
        {
            "ticker": "BOND1",
            "MARKET_STATUS": None,
            "NAME": "",
            "LISTING_DATE": "2010-01-01",
            "ID_ISIN": "ISIN-BOND",
            "FISN": "BondCo Ltd",
            "EXCH_CODE": "HANOI",
            "ISSUE_DT": "",
            "MATURITY": "2030-01-01",
        },
    ]


def test_get_info_releases_bond_lease_while_fireant_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bond_done = threading.Event()
    allow_fireant = threading.Event()

    class ReportApiBB(FakeApiBB):
        def get_bql_data(self, *args: Any, **kwargs: Any) -> Any:
            bond_done.set()
            return [{"ID": "BOND1"}]

        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            return _report_field_rows()

    async def blocked_stock_info(self: Any, session: Any) -> pd.DataFrame:
        while not allow_fireant.is_set():
            await asyncio.sleep(0.01)
        return pd.DataFrame([{"symbol": "ACB", "exchange": "HSX", "ID": "ACB VN Equity"}])

    monkeypatch.setattr(app_module, "ApiBB", ReportApiBB)
    monkeypatch.setattr(StockInfoReportGenerator, "get_stock_cw_info", blocked_stock_info)
    pool = _install_test_pool(monkeypatch, size=1)
    result: dict[str, Any] = {}

    def run_request() -> None:
        with app_module.app.test_client() as test_client:
            response = test_client.get("/getInfo")
            result["status"] = response.status_code
            result["json"] = response.get_json()

    thread = threading.Thread(target=run_request)
    thread.start()
    try:
        assert bond_done.wait(timeout=5)
        with pool.acquire() as api:
            assert api is FakeApiBB.instances[0]
    finally:
        allow_fireant.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert result["status"] == 200
    by_symbol = {record["Symbol"]: record for record in result["json"]}
    assert set(by_symbol) == {"ACB", "BOND1"}
    assert by_symbol["ACB"]["Exchange"] == "HSX"
    assert by_symbol["ACB"]["Min Qty"] == 100
    assert by_symbol["ACB"]["Company Name"] == "Asia Commercial Bank"
    assert by_symbol["BOND1"]["Exchange"] == "HNX"
    assert by_symbol["BOND1"]["Company Name"] == "BondCo Ltd"
    pool.shutdown()


@pytest.mark.parametrize("fail_at", ["bond", "field"])
def test_get_info_releases_lease_on_bloomberg_error(
    monkeypatch: pytest.MonkeyPatch, fail_at: str
) -> None:
    class FailingReportApiBB(FakeApiBB):
        def get_bql_data(self, *args: Any, **kwargs: Any) -> Any:
            if fail_at == "bond":
                self.invalidated = True
                raise ConnectionError("bond boom")
            return [{"ID": "BOND1"}]

        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            if fail_at == "field":
                self.invalidated = True
                raise ConnectionError("field boom")
            return _report_field_rows()

    async def instant_stock_info(self: Any, session: Any) -> pd.DataFrame:
        return pd.DataFrame([{"symbol": "ACB", "exchange": "HSX", "ID": "ACB VN Equity"}])

    monkeypatch.setattr(app_module, "ApiBB", FailingReportApiBB)
    monkeypatch.setattr(StockInfoReportGenerator, "get_stock_cw_info", instant_stock_info)
    pool = _install_test_pool(monkeypatch, size=1)
    with app_module.app.test_client() as test_client:
        response = test_client.get("/getInfo")
    assert response.status_code == 200
    assert response.get_json() == f"{fail_at} boom"
    assert FakeApiBB.instances[0].closed is True
    assert pool.slots_used == 0
    with pool.acquire() as api:
        assert api is not FakeApiBB.instances[0]
    pool.shutdown()


def test_above_timeout_wait_fallback_exhaustion_uses_connection_error_path(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _size, fallback = resolve_pool_settings(
        {"BLOOMBERG_SYNC_POOL_WAIT_SECONDS": str(threading.TIMEOUT_MAX * 2)}
    )
    assert fallback == 1.0
    pool = SessionPool(app_module._create_pooled_api, size=1, wait_seconds=fallback)
    monkeypatch.setattr(app_module, "session_pool", pool)
    with pool.acquire():
        response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 200
    assert "pool exhausted" in str(response.get_json())
    assert len(FakeApiBB.instances) == 1
    pool.shutdown()


def test_pooled_factory_failure_unconfirmed_stop_quarantines_slot(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingApiBB(FakeApiBB):
        def start(self) -> None:
            raise ConnectionError("Failed to start Bloomberg session")

        def close(self) -> bool:
            self.closed = True
            return False

    monkeypatch.setattr(app_module, "ApiBB", FailingApiBB)
    pool = SessionPool(app_module._create_pooled_api, size=1, wait_seconds=0.1)
    monkeypatch.setattr(app_module, "session_pool", pool)
    response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 200
    assert "Failed to start" in str(response.get_json())
    assert FakeApiBB.instances[0].closed is True
    assert pool.slots_used == 1
    assert pool.quarantined_count == 1


def test_pooled_route_after_failed_start_confirmed_close_uses_fresh_session(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FlakyApiBB(FakeApiBB):
        attempts: ClassVar[int] = 0

        def start(self) -> None:
            type(self).attempts += 1
            if type(self).attempts == 1:
                raise ConnectionError("Failed to start Bloomberg session")
            super().start()

    monkeypatch.setattr(app_module, "ApiBB", FlakyApiBB)
    pool = SessionPool(app_module._create_pooled_api, size=1, wait_seconds=0.1)
    monkeypatch.setattr(app_module, "session_pool", pool)
    response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 200
    assert "Failed to start" in str(response.get_json())
    assert FakeApiBB.instances[0].closed is True
    assert pool.slots_used == 0
    assert pool.quarantined_count == 0
    response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 200
    assert response.get_json() == {"method": "get_field_data"}
    assert len(FakeApiBB.instances) == 2
    assert FakeApiBB.instances[1] is not FakeApiBB.instances[0]
    pool.shutdown()


def test_pooled_route_after_pool_shutdown_returns_connection_error(
    client: FlaskClient,
) -> None:
    pool: SessionPool = app_module.session_pool
    pool.shutdown()
    response = client.get("/getField?tickers=ACB&fields=PX_LAST")
    assert response.status_code == 200
    assert "shut down" in str(response.get_json())
    assert FakeApiBB.instances == []


def test_poisoned_session_never_reused_by_later_route_call(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class PoisonApiBB(FakeApiBB):
        def get_field_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            self.invalidated = True
            return {"method": "get_field_data"}

    monkeypatch.setattr(app_module, "ApiBB", PoisonApiBB)
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200
    assert len(FakeApiBB.instances) == 1
    assert FakeApiBB.instances[0].closed is True
    assert client.get("/getField?tickers=ACB&fields=PX_LAST").status_code == 200
    assert len(FakeApiBB.instances) == 2
    assert FakeApiBB.instances[1] is not FakeApiBB.instances[0]
    assert FakeApiBB.instances[1].closed is True


def test_repeated_mixed_route_traffic_respects_pool_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    class MixedApiBB(FakeApiBB):
        active = 0
        peak = 0
        lock = threading.Lock()

        def _tracked(self, name: str) -> dict[str, Any]:
            with type(self).lock:
                type(self).active += 1
                type(self).peak = max(type(self).peak, type(self).active)
            try:
                time.sleep(0.02)
                return {"method": name}
            finally:
                with type(self).lock:
                    type(self).active -= 1

        def get_field_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return self._tracked("get_field_data")

        def get_bulk_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return self._tracked("get_bulk_data")

        def field_search(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return self._tracked("field_search")

    MixedApiBB.active = 0
    MixedApiBB.peak = 0
    monkeypatch.setattr(app_module, "ApiBB", MixedApiBB)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    pool = _install_test_pool(monkeypatch, size=2)
    paths = [
        "/getField?tickers=ACB&fields=PX_LAST",
        "/getBulk?tickers=ACB&fields=PX_LAST",
        "/getFieldSearch?search=volume",
    ]
    errors: list[BaseException] = []

    def hit(path: str) -> None:
        try:
            with app_module.app.test_client() as thread_client:
                for _ in range(3):
                    response = thread_client.get(path)
                    if response.status_code != 200:
                        errors.append(AssertionError(f"{path} -> {response.status_code}"))
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=hit, args=(paths[i % len(paths)],)) for i in range(9)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert errors == []
    assert MixedApiBB.peak <= 2
    assert len(FakeApiBB.instances) <= 2
    assert pool.slots_used <= 2
    pool.shutdown()


def test_production_main_shuts_down_pool_on_normal_termination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_serve(*args: Any, **kwargs: Any) -> None:
        calls.append("serve")

    class FakePool:
        def shutdown(self) -> None:
            calls.append("shutdown")

    monkeypatch.setattr(app_module, "serve", fake_serve)
    monkeypatch.setattr(app_module, "session_pool", FakePool())
    monkeypatch.setattr(app_module, "env", "production")
    app_module.main()
    assert calls == ["serve", "shutdown"]


# --- quota guard route integration (bloomberg-quota-guard) ---------------------

_QUOTA_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=timezone.utc)


def _quota_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    budget: int | None = None,
    enabled: bool = True,
    api_class: type[FakeApiBB] = FakeApiBB,
) -> tuple[FlaskClient, QuotaGuard, SessionPool]:
    monkeypatch.setattr(app_module, "ApiBB", api_class)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    pool = _install_test_pool(monkeypatch)
    guard = QuotaGuard(budget=budget, enabled=enabled, clock=lambda: _QUOTA_NOW)
    monkeypatch.setattr(app_module, "quota_guard", guard)
    return app_module.app.test_client(), guard, pool


def _assert_429_shape(response: Any) -> None:
    assert response.status_code == 429
    assert response.get_json() == {
        "error": "bloomberg_daily_quota_exceeded",
        "reset_at": "2026-12-18T00:00:00+00:00",
    }
    assert response.headers["Retry-After"] == str(14 * 3600)


def test_tripped_breaker_refuses_weight_zero_route_without_lease_or_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: field search weighs 0 yet must still hard-refuse while tripped,
    # spending no pool slot and creating no Bloomberg session.
    client, guard, pool = _quota_client(monkeypatch)
    guard.trip()
    response = client.get("/getFieldSearch?search=volume")
    _assert_429_shape(response)
    assert FakeApiBB.instances == []
    assert pool.slots_used == 0
    assert pool.idle_count == 0
    pool.shutdown()


def test_over_budget_refdata_refused_without_consuming_or_leasing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, guard, pool = _quota_client(monkeypatch, budget=5)
    response = client.get("/getField?tickers=A&tickers=B&fields=F1&fields=F2&fields=F3")
    _assert_429_shape(response)
    assert guard.remaining() == 5
    assert FakeApiBB.instances == []
    assert pool.slots_used == 0
    pool.shutdown()


def test_in_budget_refdata_admitted_and_consumes_weight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, guard, pool = _quota_client(monkeypatch, budget=10)
    response = client.get("/getField?tickers=A&tickers=B&fields=F1&fields=F2&fields=F3")
    assert response.status_code == 200
    assert response.get_json() == {"method": "get_field_data"}
    assert guard.remaining() == 4
    pool.shutdown()


def test_tripping_request_itself_returns_429_and_trips_breaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class QuotaApiBB(FakeApiBB):
        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            raise QuotaExceededError("Bloomberg daily quota exceeded (LIMIT)")

    client, guard, pool = _quota_client(monkeypatch, api_class=QuotaApiBB)
    response = client.get("/getField?tickers=A&fields=PX_LAST")
    _assert_429_shape(response)
    assert guard.tripped is True
    # Follow-up weight-0 request refused before any new session is created.
    instances = len(FakeApiBB.instances)
    follow = client.get("/getBQL?expression=x")
    _assert_429_shape(follow)
    assert len(FakeApiBB.instances) == instances
    pool.shutdown()


def test_validation_400_precedes_quota_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    client, guard, pool = _quota_client(monkeypatch, budget=10)
    guard.trip()
    response = client.get("/getField?fields=PX_LAST")  # no tickers: validation wins
    assert response.status_code == 400
    pool.shutdown()


def test_guard_disabled_restores_legacy_behavior(monkeypatch: pytest.MonkeyPatch) -> None:
    class QuotaApiBB(FakeApiBB):
        def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
            raise QuotaExceededError("Bloomberg daily quota exceeded (LIMIT)")

    client, guard, pool = _quota_client(monkeypatch, budget=1, enabled=False, api_class=QuotaApiBB)
    # Legacy: ConnectionError (quota subclass) surfaces as the 200 string.
    response = client.get("/getField?tickers=A&fields=PX_LAST")
    assert response.status_code == 200
    assert response.get_json() == "Bloomberg daily quota exceeded (LIMIT)"
    assert guard.tripped is False
    pool.shutdown()


def test_guard_disabled_admits_over_budget_weight(monkeypatch: pytest.MonkeyPatch) -> None:
    client, guard, pool = _quota_client(monkeypatch, budget=1, enabled=False)
    response = client.get("/getField?tickers=A&tickers=B&fields=F1&fields=F2")
    assert response.status_code == 200
    assert guard.consumed == 0  # disabled guard counts nothing
    pool.shutdown()


@pytest.mark.parametrize(
    "path",
    [
        "/getBar?tickers=ACB&eventTypes=TRADE",
        "/getTick?tickers=ACB&eventTypes=TRADE",
        "/getBQL?expression=x",
        "/getFieldSearch?search=volume",
        "/getIndexMember/VNINDEX",
        "/ACB/vwap?start_time=09:00:00",
        "/getInfo",
    ],
)
def test_tripped_breaker_refuses_weight_zero_routes(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    client, guard, pool = _quota_client(monkeypatch)
    guard.trip()
    response = client.get(path)
    _assert_429_shape(response)
    assert pool.slots_used == 0
    pool.shutdown()


# --- quota remediation: full route matrix + historical validation -------------


@pytest.mark.parametrize(("path", "_method"), ROUTE_CASES)
def test_tripped_breaker_refuses_all_sixteen_routes(
    monkeypatch: pytest.MonkeyPatch, path: str, _method: str
) -> None:
    # WHY: breaker coverage is seat-wide; any route slipping the gate would
    # keep spending pool slots and sends into an exhausted seat.
    client, guard, pool = _quota_client(monkeypatch)
    guard.trip()
    response = client.get(path)
    _assert_429_shape(response)
    assert FakeApiBB.instances == []
    assert pool.slots_used == 0
    pool.shutdown()


@pytest.mark.parametrize(
    ("path", "budget", "expected_remaining"),
    [
        # refdata: 2 tickers x 3 fields = 6
        ("/getField?tickers=A&tickers=B&fields=F1&fields=F2&fields=F3", 10, 4),
        # historical: 2 x 1 x 7 daily periods = 14
        (
            "/getHistorical?tickers=A&tickers=B&fields=F1&start_date=20240101&end_date=20240107",
            20,
            6,
        ),
        # index historical: 1 x 1 x 2 daily periods = 2
        (
            "/getIndexHistorical?indices=VNINDEX&fields=F1&start_date=20240101&end_date=20240102",
            10,
            8,
        ),
        # bulk: 1 x 3 = 3 nominal
        ("/getBulk?tickers=A&fields=F1&fields=F2&fields=F3", 10, 7),
        # index bulk: 1 x 2 = 2 nominal
        ("/getIndexBulk?indices=VNINDEX&fields=F1&fields=F2", 10, 8),
        # Sedol: 2 tickers x 4 fixed fields = 8
        ("/getSedol?tickers=A&tickers=B", 10, 2),
        # index field: 1 x 3 = 3
        ("/getIndexField?indices=VNINDEX&fields=F1&fields=F2&fields=F3", 10, 7),
        # historical weekly periodicity over 8 inclusive days: 1 x 1 x 2 = 2
        (
            "/getHistorical?tickers=A&fields=F1&start_date=20240101&end_date=20240108"
            "&periodicitySelection=WEEKLY",
            10,
            8,
        ),
    ],
)
def test_weighted_routes_consume_expected_budget(
    monkeypatch: pytest.MonkeyPatch, path: str, budget: int, expected_remaining: int
) -> None:
    client, guard, pool = _quota_client(monkeypatch, budget=budget)
    response = client.get(path)
    assert response.status_code == 200
    assert guard.remaining() == expected_remaining
    pool.shutdown()


def test_historical_periodicity_selection_forwarded_downstream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _CapturingApi(FakeApiBB):
        def get_historical_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"method": "get_historical_data"}

    client, guard, pool = _quota_client(monkeypatch, budget=10, api_class=_CapturingApi)
    response = client.get(
        "/getHistorical?tickers=A&fields=F1&start_date=20240101&end_date=20240108"
        "&periodicitySelection=WEEKLY"
    )
    assert response.status_code == 200
    assert captured.get("periodicitySelection") == "WEEKLY"
    pool.shutdown()


@pytest.mark.parametrize(
    "path",
    [
        "/getHistorical?fields=PX_LAST&start_date=20240101&end_date=20240102",
        "/getHistorical?tickers=A&start_date=20240101&end_date=20240102",
        "/getHistorical?tickers=A&fields=F1&start_date=banana&end_date=20240102",
        "/getHistorical?tickers=A&fields=F1&start_date=20240101&end_date=banana",
        "/getIndexHistorical?indices=VNINDEX&fields=F1&start_date=banana&end_date=20240102",
        "/getIndexHistorical?indices=VNINDEX&start_date=20240101&end_date=20240102",
    ],
)
def test_malformed_historical_input_400_before_admission_even_while_tripped(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    # WHY: validation precedes admission on historical routes too, so bad
    # input is never masked by a 429 and never consumes budget.
    client, guard, pool = _quota_client(monkeypatch, budget=10)
    guard.trip()
    before = guard.remaining()
    response = client.get(path)
    assert response.status_code == 400
    assert guard.remaining() == before
    assert FakeApiBB.instances == []
    assert pool.slots_used == 0
    pool.shutdown()

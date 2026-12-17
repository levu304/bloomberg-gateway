from collections.abc import Iterator
from typing import Any

import app as app_module
import pytest
from flask.testing import FlaskClient


class FakeApiBB:
    """Canned ApiBB: each method returns a marker naming the method called."""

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


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[FlaskClient]:
    monkeypatch.setattr(app_module, "ApiBB", FakeApiBB)
    monkeypatch.setattr(app_module, "StockInfoReportGenerator", FakeReportGenerator)
    with app_module.app.test_client() as test_client:
        yield test_client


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
    ("/getIndexBar?indices=VNINDEX&eventTypes=TRADE", "get_bar_data_by_index"),
    ("/getIndexTick?indices=VNINDEX&eventTypes=TRADE", "get_tick_data_by_index"),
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

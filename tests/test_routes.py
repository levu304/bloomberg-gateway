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

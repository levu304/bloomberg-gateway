import importlib.util
import types
from pathlib import Path
from typing import Any

import overrides
import pandas as pd
import pytest
import utils as bb_utils

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = types.ModuleType(name)
    spec.loader.exec_module(module)
    return module


handle_utils = _load("handle_utils", ROOT / "Handle_BB_API" / "utils.py")
hist_by_ticker = _load("hist_by_ticker", ROOT / "Handle_BB_API" / "historical_data_by-ticker.py")
field_search_module = _load("field_search_module", ROOT / "Handle_BB_API" / "field_search.py")
bulk_module = _load("bulk_module", ROOT / "Handle_BB_API" / "bulk_data_by_ticker.py")
hist_index_module = _load(
    "hist_index_module", ROOT / "Handle_BB_API" / "historical_data_by_index.py"
)
bar_module = _load("bar_module", ROOT / "Handle_BB_API" / "bar_data_by_ticker.py")


class FakeResponse:
    def __init__(self, data: Any) -> None:
        self._data = data

    def json(self) -> Any:
        return self._data


def test_fmt_dt() -> None:
    assert bb_utils.fmt_dt(dt="2018-12") == "2018-12-01"
    assert bb_utils.fmt_dt(dt="2018-12-31", fmt="%Y%m%d") == "20181231"


def test_flatten_and_to_gen_bloomberg_utils() -> None:
    assert bb_utils.flatten("abc") == ["abc"]
    assert bb_utils.flatten(1) == [1]
    assert bb_utils.flatten(["ab", ["xy", "zz"]]) == ["ab", "xy", "zz"]
    assert bb_utils.flatten(["ab", ["xy", "zz"]], maps={"xy": "0x"}) == ["ab", "0x", "zz"]
    assert bb_utils.flatten(None) == []
    assert list(bb_utils._to_gen_([1, [2, [3]]])) == [1, 2, 3]


def test_flatten_handle_utils() -> None:
    assert handle_utils.flatten(["ab", ["cd"]]) == ["ab", "cd"]
    assert handle_utils.flatten("abc") == ["abc"]
    assert handle_utils.flatten(None) == []
    assert list(handle_utils._to_gen_(["a", ["b"]])) == ["a", "b"]


def test_proc_elms_maps_keys_and_values() -> None:
    assert list(overrides.proc_elms(PerAdj="A", Per="W")) == [
        ("periodicityAdjustment", "ACTUAL"),
        ("periodicitySelection", "WEEKLY"),
    ]
    assert list(overrides.proc_elms(Days="A", Fill="B")) == [
        ("nonTradingDayFillOption", "ALL_CALENDAR_DAYS"),
        ("nonTradingDayFillMethod", "NIL_VALUE"),
    ]
    assert list(overrides.proc_elms(QuoteType="Y", cache=True)) == [
        ("pricingOption", "PRICING_OPTION_YIELD")
    ]


def test_proc_ovrds_excludes_preserved_and_element_keys() -> None:
    assert list(overrides.proc_ovrds(DVD_Start_Dt="20180101")) == [("DVD_Start_Dt", "20180101")]
    assert list(overrides.proc_ovrds(DVD_Start_Dt="20180101", cache=True, has_date=True)) == [
        ("DVD_Start_Dt", "20180101")
    ]
    assert list(overrides.proc_ovrds(Per="W")) == []


def test_handle_field_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        field_search_module.requests,
        "get",
        lambda url, params=None: FakeResponse([{"id": "PX_LAST"}]),
    )
    result = field_search_module.field_search(123)
    assert result.to_dict("records") == [{"id": "PX_LAST"}]


def test_handle_bulk_data(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"ticker": "ACB", "field": "PX_LAST", "value": 10}]
    monkeypatch.setattr(bulk_module.requests, "get", lambda url, params=None: FakeResponse(rows))
    result = bulk_module.get_bulk_data_by_ticker(["ACB"], ["PX_LAST"])
    assert result.loc["ACB", "value"] == 10


def test_handle_historical_by_ticker(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"ticker": "ACB", "date": "2024-01-01", "PX_LAST": 10}]
    monkeypatch.setattr(hist_by_ticker.requests, "get", lambda url, params=None: FakeResponse(rows))
    result = hist_by_ticker.get_historical_data_by_ticker(
        ["ACB"], ["PX_LAST"], "20240101", "20240102"
    )
    assert result.loc["2024-01-01", ("ACB", "PX_LAST")] == 10


def test_handle_historical_by_index(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"ticker": "ACB", "date": "2024-01-01", "PX_LAST": 10}]
    monkeypatch.setattr(
        hist_index_module.requests, "get", lambda url, params=None: FakeResponse(rows)
    )
    result = hist_index_module.get_historical_data_by_index(
        ["VNINDEX"], "PX_LAST", "20240101", "20240102"
    )
    assert result.loc["2024-01-01", ("ACB", "PX_LAST")] == 10


def test_handle_bar_data(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {
            "ticker": "ACB",
            "time": "2024-01-01T09:00:00+07:00",
            "type": "TRADE",
            "open": 10.0,
        }
    ]
    monkeypatch.setattr(bar_module.requests, "get", lambda url, params=None: FakeResponse(rows))
    result = bar_module.get_bar_data_by_ticker(
        ["ACB"], ["TRADE"], "2024-01-01T09:00:00", "2024-01-02T09:00:00", tz="Asia/Ho_Chi_Minh"
    )
    assert "TRADE" in result
    assert result["TRADE"].iloc[0, 0] == 10.0


def test_pandas_round_trip_sanity() -> None:
    frame = pd.DataFrame([{"a": 1}])
    assert frame["a"].iloc[0] == 1

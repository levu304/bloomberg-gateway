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


# --- request-input-validation helpers (bound-ticker-field-inputs) ---


def test_validate_tickers_at_cap_ok_over_cap_and_empty_rejected() -> None:
    overrides.validate_tickers(["T"] * overrides.MAX_TICKERS)
    with pytest.raises(ValueError, match="tickers"):
        overrides.validate_tickers(["T"] * (overrides.MAX_TICKERS + 1))
    with pytest.raises(ValueError, match="tickers"):
        overrides.validate_tickers([])


def test_validate_fields_at_cap_ok_over_cap_and_empty_rejected() -> None:
    overrides.validate_fields(["F"] * overrides.MAX_FIELDS)
    with pytest.raises(ValueError, match="fields"):
        overrides.validate_fields(["F"] * (overrides.MAX_FIELDS + 1))
    with pytest.raises(ValueError, match="fields"):
        overrides.validate_fields([])


def test_validate_event_types_at_cap_ok_over_cap_rejected() -> None:
    overrides.validate_event_types(["TRADE"] * overrides.MAX_EVENT_TYPES)
    overrides.validate_event_types([])
    with pytest.raises(ValueError, match="eventTypes"):
        overrides.validate_event_types(["TRADE"] * (overrides.MAX_EVENT_TYPES + 1))
    with pytest.raises(ValueError, match="eventTypes"):
        overrides.validate_event_types([], required=True)


def test_validate_refdata_keys_known_accepted_unknown_rejected() -> None:
    overrides.validate_refdata_keys(["DVD_Start_Dt", "Per", "periodicitySelection", "cache"])
    with pytest.raises(ValueError, match="NotARealField"):
        overrides.validate_refdata_keys(["NotARealField"])


def test_validate_intraday_keys_known_accepted_unknown_rejected() -> None:
    overrides.validate_intraday_keys(["start_datetime", "end_datetime", "interval", "Per"])
    with pytest.raises(ValueError, match="foo"):
        overrides.validate_intraday_keys(["foo"])


def test_parse_int_param_converts_and_rejects_malformed() -> None:
    assert overrides.parse_int_param("5", "interval") == 5
    assert overrides.parse_int_param(5, "interval") == 5
    with pytest.raises(ValueError, match="interval"):
        overrides.parse_int_param("abc", "interval")


def test_validate_intraday_window_duration_cap_and_malformed() -> None:
    overrides.validate_intraday_window({"duration": "3600", "interval": "5"})
    overrides.validate_intraday_window({"duration": str(overrides.MAX_DURATION_SECONDS)})
    with pytest.raises(ValueError, match="duration"):
        overrides.validate_intraday_window({"duration": str(overrides.MAX_DURATION_SECONDS + 1)})
    with pytest.raises(ValueError, match="interval"):
        overrides.validate_intraday_window({"interval": "abc"})
    with pytest.raises(ValueError, match="duration"):
        overrides.validate_intraday_window({"duration": "abc"})


def test_validate_intraday_window_interval_and_duration_bounds() -> None:
    # WHY: blp1 documents interval 1..1440 minutes; duration<=0 yields empty/inverted window.
    overrides.validate_intraday_window({"interval": "1"})
    overrides.validate_intraday_window({"interval": str(overrides.MAX_INTERVAL_MINUTES)})
    overrides.validate_intraday_window({"duration": "1"})
    for bad in ({"interval": "0"}, {"interval": "-5"}, {"interval": "1441"}):
        with pytest.raises(ValueError, match="interval"):
            overrides.validate_intraday_window(bad)
    for bad in ({"duration": "0"}, {"duration": "-3600"}):
        with pytest.raises(ValueError, match="duration"):
            overrides.validate_intraday_window(bad)


def test_validate_intraday_window_range_bound() -> None:
    overrides.validate_intraday_window(
        {"start_datetime": "2024-01-01T00:00:00", "end_datetime": "2024-01-31T00:00:00"}
    )
    with pytest.raises(ValueError, match="start_datetime"):
        overrides.validate_intraday_window(
            {"start_datetime": "2024-01-01T00:00:00", "end_datetime": "2024-03-01T00:00:00"}
        )
    # Round 6 (12.3): each supplied bound must parse, even one-sided; the
    # offending parameter is named.
    with pytest.raises(ValueError, match="start_datetime"):
        overrides.validate_intraday_window(
            {"start_datetime": "soon", "end_datetime": "2024-03-01T00:00:00"}
        )
    with pytest.raises(ValueError, match="end_datetime"):
        overrides.validate_intraday_window({"end_datetime": "2024-01-01 00:00:00"})
    # Valid one-sided windows pass.
    overrides.validate_intraday_window({"start_datetime": "2024-01-01T00:00:00"})
    overrides.validate_intraday_window({"end_datetime": "2024-01-31T00:00:00"})


def test_validate_intraday_window_reversed_explicit_window_rejected() -> None:
    # WHY (14.3): end before start is invalid input, not an empty result;
    # naming end_datetime lets both entrypoints reject before session work.
    # Equal timestamps and one-sided windows keep existing behavior.
    with pytest.raises(ValueError, match="end_datetime"):
        overrides.validate_intraday_window(
            {"start_datetime": "2024-01-02T00:00:00", "end_datetime": "2024-01-01T00:00:00"}
        )
    overrides.validate_intraday_window(
        {"start_datetime": "2024-01-01T00:00:00", "end_datetime": "2024-01-01T00:00:00"}
    )
    overrides.validate_intraday_window({"start_datetime": "2024-01-02T00:00:00"})
    overrides.validate_intraday_window({"end_datetime": "2024-01-01T00:00:00"})


def test_validate_intraday_window_tz_must_resolve() -> None:
    # WHY: downstream tz resolution raises UnknownTimeZoneError; reject blank
    # and unknown names as validation naming tz before any session (12.3).
    overrides.validate_intraday_window({"tz": "Asia/Ho_Chi_Minh"})
    overrides.validate_intraday_window({"tz": "UTC"})
    overrides.validate_intraday_window({})
    for bad in ("", "   ", "Bogus/Zone", None):
        with pytest.raises(ValueError, match="tz"):
            overrides.validate_intraday_window({"tz": bad})


def test_resolve_env_defaults_to_development_unless_production() -> None:
    # WHY: fresh clones have no ENV and no .env.development; importing app/blp1 must
    # not crash, and only the exact production value may switch behavior.
    assert bb_utils.resolve_env({}) == "development"
    assert bb_utils.resolve_env({"ENV": ""}) == "development"
    assert bb_utils.resolve_env({"ENV": None}) == "development"
    assert bb_utils.resolve_env({"ENV": "development"}) == "development"
    assert bb_utils.resolve_env({"ENV": "test"}) == "development"
    assert bb_utils.resolve_env({"ENV": "staging"}) == "development"
    assert bb_utils.resolve_env({"ENV": "productionn"}) == "development"
    assert bb_utils.resolve_env({"ENV": "production"}) == "production"

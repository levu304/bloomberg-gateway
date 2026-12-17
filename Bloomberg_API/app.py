import os
from typing import Any, Union

from blp1 import ApiBB
from dotenv import dotenv_values
from flask import Flask, Response, jsonify, request
from overrides import (
    parse_int_param,
    validate_event_types,
    validate_fields,
    validate_historical_dates,
    validate_intraday_keys,
    validate_intraday_window,
    validate_refdata_keys,
    validate_tickers,
)

# from stock_info import StockInfoReportGenerator
from quota_guard import (
    QuotaExceededError,
    QuotaGuard,
    bulk_weight,
    historical_weight,
    refdata_weight,
    set_active_quota_guard,
)
from session_pool import SessionPool
from stock_info_1 import StockInfoReportGenerator
from utils import resolve_env, resolve_pool_settings, resolve_quota_settings
from waitress import serve

config = {**dotenv_values(".env.development"), **os.environ}

env = resolve_env(config)

app = Flask(__name__)


class _LeaseApiProxy:
    """Each Bloomberg call leases separately, so report awaits hold no slot."""

    def __init__(self, pool: SessionPool) -> None:
        self._pool = pool

    def get_bql_data(self, *args: Any, **kwargs: Any) -> Any:
        with self._pool.acquire() as api:
            return api.get_bql_data(*args, **kwargs)

    def get_field_data(self, *args: Any, **kwargs: Any) -> Any:
        with self._pool.acquire() as api:
            return api.get_field_data(*args, **kwargs)


def _create_pooled_api() -> ApiBB:
    api = ApiBB()
    try:
        api.start()
    except BaseException as exc:
        try:
            confirmed = api.close()
        except Exception:
            confirmed = False
        # Pool quarantines reserved slot when stop after native creation unconfirmed.
        try:
            setattr(exc, "stop_confirmed", confirmed)
        except Exception:
            pass
        raise
    return api


_pool_size, _pool_wait_seconds = resolve_pool_settings(config)
session_pool = SessionPool(_create_pooled_api, size=_pool_size, wait_seconds=_pool_wait_seconds)

_quota_budget, _quota_enabled = resolve_quota_settings(config)
quota_guard = QuotaGuard(budget=_quota_budget, enabled=_quota_enabled)
set_active_quota_guard(quota_guard)


def _quota_refusal() -> Response:
    reset_at, retry_after = quota_guard.reset_info()
    response = jsonify(
        {
            "error": "bloomberg_daily_quota_exceeded",
            "reset_at": reset_at.isoformat(),
        }
    )
    response.status_code = 429
    response.headers["Retry-After"] = str(retry_after)
    return response


def _quota_error_response(exc: QuotaExceededError) -> Response:
    # Kill-switch: disabled guard restores legacy ConnectionError handling.
    if not quota_guard.enabled:
        return jsonify(str(exc))
    quota_guard.trip()
    return _quota_refusal()


@app.route("/getFieldSearch", methods=["GET"])
def field_search() -> Response:
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.field_search(request.args.get("search", type=str))
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getIndexMember/<string:index_name>", methods=["GET"])
def get_index_member(index_name: str) -> Response:
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.getIndexMembers(index_name)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getField", methods=["GET"])
def get_field_data() -> Union[Response, tuple[Response, int]]:
    tickers = request.args.getlist("tickers")
    fields = request.args.getlist("fields")

    # Get all the other optional parameters
    optional_params = {
        key: value for key, value in request.args.items() if key not in ["tickers", "fields"]
    }
    try:
        validate_tickers(tickers)
        validate_fields(fields)
        validate_refdata_keys(optional_params.keys())
        if not quota_guard.admit(refdata_weight(tickers, fields)):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_field_data(tickers=tickers, flds=fields, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getBulk", methods=["GET"])
def get_bulk_data() -> Union[Response, tuple[Response, int]]:
    tickers = request.args.getlist("tickers")
    fields = request.args.getlist("fields")

    # Get all the other optional parameters
    optional_params = {
        key: value for key, value in request.args.items() if key not in ["tickers", "fields"]
    }

    # Call the API with all parameters
    try:
        validate_tickers(tickers)
        validate_fields(fields)
        validate_refdata_keys(optional_params.keys())
        if not quota_guard.admit(bulk_weight(tickers, fields)):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_bulk_data(tickers=tickers, flds=fields, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getSedol", methods=["GET"])
def get_sedol() -> Response:
    tickers = request.args.getlist("tickers")
    fields = ["SEDOL1_#_WITH_ISO_CODE", "ID_ISIN", "TICKER", "PX_LAST"]

    try:
        if not quota_guard.admit(refdata_weight(tickers, fields)):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_field_data(tickers=tickers, flds=fields)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getHistorical", methods=["GET"])
def get_historical_data() -> Union[Response, tuple[Response, int]]:
    tickers = request.args.getlist("tickers", type=str)
    fields = request.args.getlist("fields", type=str)
    start_date = request.args.get("start_date", type=str)
    end_date = request.args.get("end_date", type=str)
    adjust = request.args.get("adjust", type=str, default=None)
    periodicity = request.args.get("periodicitySelection", type=str, default=None)

    try:
        validate_tickers(tickers)
        validate_fields(fields)
        validate_historical_dates(start_date, end_date)
        if not quota_guard.admit(
            historical_weight(tickers, fields, start_date, end_date, periodicity)
        ):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_historical_data(
                tickers=tickers,
                fields=fields,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                **({"periodicitySelection": periodicity} if periodicity is not None else {}),
            )
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getBar", methods=["GET"])
async def get_bar_data() -> Union[Response, tuple[Response, int]]:
    api: Union[ApiBB, None] = None

    # Mandatory parameters
    tickers = request.args.getlist("tickers", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)

    # Optional parameters
    optional_params: dict[str, Any] = {
        key: request.args.get(key) for key in request.args if key not in ["tickers", "eventTypes"]
    }

    # Await the async method
    try:
        validate_tickers(tickers)
        validate_event_types(eventTypes)
        validate_intraday_keys(optional_params.keys())
        validate_intraday_window(optional_params)
        if "interval" in optional_params:
            optional_params["interval"] = parse_int_param(optional_params["interval"], "interval")
        if "duration" in optional_params:
            optional_params["duration"] = parse_int_param(optional_params["duration"], "duration")
        if not quota_guard.admit(0):
            return _quota_refusal()
        api = ApiBB()
        data = await api.get_bar_data(tickers=tickers, eventTypes=eventTypes, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    finally:
        if api is not None:
            api.close()


@app.route("/getTick", methods=["GET"])
async def get_tick_data_route() -> Union[Response, tuple[Response, int]]:
    api: Union[ApiBB, None] = None

    # Mandatory parameters
    tickers = request.args.getlist("tickers", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)

    # Optional parameters
    optional_params: dict[str, Any] = {
        key: request.args.get(key) for key in request.args if key not in ["tickers", "eventTypes"]
    }

    # Await the async method
    try:
        validate_tickers(tickers)
        validate_event_types(eventTypes)
        validate_intraday_keys(optional_params.keys())
        validate_intraday_window(optional_params)
        if "interval" in optional_params:
            optional_params["interval"] = parse_int_param(optional_params["interval"], "interval")
        if "duration" in optional_params:
            optional_params["duration"] = parse_int_param(optional_params["duration"], "duration")
        if not quota_guard.admit(0):
            return _quota_refusal()
        api = ApiBB()
        data = await api.get_tick_data(tickers=tickers, eventTypes=eventTypes, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    finally:
        if api is not None:
            api.close()


@app.route("/getIndexHistorical", methods=["GET"])
def get_historical_data_by_index() -> Union[Response, tuple[Response, int]]:
    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")
    start_date = request.args.get("start_date", type=str)
    end_date = request.args.get("end_date", type=str)
    adjust = request.args.get("adjust", type=str, default=None)
    periodicity = request.args.get("periodicitySelection", type=str, default=None)

    if not indices:
        return jsonify("Please provide index(es)!")
    try:
        validate_tickers(indices)
        validate_fields(fields)
        validate_historical_dates(start_date, end_date)
        if not quota_guard.admit(
            historical_weight(indices, fields, start_date, end_date, periodicity)
        ):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_historical_data_by_index(
                indices=indices,
                fields=fields,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                **({"periodicitySelection": periodicity} if periodicity is not None else {}),
            )
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getIndexField", methods=["GET"])
def get_field_data_by_index() -> Response:
    # Mandatory parameters
    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")

    # Optional parameters
    optional_params = {
        key: request.args.get(key) for key in request.args if key not in ["indices", "fields"]
    }

    # Call the method with all parameters
    if not indices:
        return jsonify("Please provide index(es)!")
    try:
        if not quota_guard.admit(refdata_weight(indices, fields)):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_field_data_by_index(indices=indices, flds=fields, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getIndexBulk", methods=["GET"])
def get_bulk_data_by_index() -> Response:
    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")

    # Optional parameters
    optional_params = {
        key: request.args.get(key) for key in request.args if key not in ["indices", "fields"]
    }

    # Call the method with all parameters
    if not indices:
        return jsonify("Please provide index(es)!")
    try:
        if not quota_guard.admit(bulk_weight(indices, fields)):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_bulk_data_by_index(indices=indices, flds=fields, **optional_params)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getIndexBar", methods=["GET"])
async def get_bar_data_by_index() -> Response:
    indices = request.args.getlist("indices", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)
    start_datetime = request.args.get("start_datetime", type=str, default=None)
    end_datetime = request.args.get("end_datetime", type=str, default=None)
    interval = request.args.get("interval", default=1, type=int)
    tz = request.args.get("tz", default="Asia/Ho_Chi_Minh", type=str)
    duration = request.args.get("duration", default=140, type=int)

    if not indices:
        return jsonify("Please provide index(es)!")
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            members = api.getIndexMembers(indices)
        # Fan-out must not use the released pooled wrapper.
        transient = ApiBB()
        try:
            data = await transient.get_bar_data(
                tickers=members,
                eventTypes=eventTypes,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                interval=interval,
                duration=duration,
                tz=tz,
            )
        finally:
            transient.close()
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getIndexTick", methods=["GET"])
async def get_tick_data_by_index() -> Response:
    indices = request.args.getlist("indices", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)
    start_datetime = request.args.get("start_datetime", type=str, default=None)
    end_datetime = request.args.get("end_datetime", type=str, default=None)
    tz = request.args.get("tz", default="Asia/Ho_Chi_Minh", type=str)
    duration = request.args.get("duration", default=140, type=int)

    if not indices:
        return jsonify("Please provide index(es)!")
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            members = api.getIndexMembers(indices)
        # Fan-out must not use the released pooled wrapper.
        transient = ApiBB()
        try:
            data = await transient.get_tick_data(
                tickers=members,
                eventTypes=eventTypes,
                start_datetime=start_datetime,
                end_datetime=end_datetime,
                duration=duration,
                tz=tz,
            )
        finally:
            transient.close()
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/<string:ticker>/vwap", methods=["GET"])
def get_ticker_vwap_by_time(ticker: str) -> Response:
    start_time = request.args.get("start_time", type=str, default=None)
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_field_data(
                ticker + " VN Equity", flds="EQY_WEIGHTED_AVG_PX", VWAP_START_TIME=start_time
            )
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getInfo", methods=["GET"])
async def get_stock_info() -> Response:
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        report_generator = StockInfoReportGenerator(_LeaseApiProxy(session_pool))
        return jsonify(await report_generator.generate_stock_info_report())
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


@app.route("/getBQL", methods=["GET"])
def get_bql() -> Response:
    expression = request.args.get("expression", type=str)
    try:
        if not quota_guard.admit(0):
            return _quota_refusal()
        with session_pool.acquire() as api:
            data = api.get_bql_data(expression)
        return jsonify(data)
    except QuotaExceededError as c:
        return _quota_error_response(c)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))


def main() -> None:
    try:
        if env == "development":
            app.run(debug=False, host="0.0.0.0", port=5555)
        else:
            serve(app, host="0.0.0.0", port=5000, threads=27)
    finally:
        session_pool.shutdown()


if __name__ == "__main__":
    main()

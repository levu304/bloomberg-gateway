import os
from typing import Any, Union

from blp1 import ApiBB
from dotenv import dotenv_values
from flask import Flask, Response, jsonify, request
from overrides import (
    parse_int_param,
    validate_event_types,
    validate_fields,
    validate_intraday_keys,
    validate_intraday_window,
    validate_refdata_keys,
    validate_tickers,
)

# from stock_info import StockInfoReportGenerator
from stock_info_1 import StockInfoReportGenerator
from waitress import serve

config = {**dotenv_values(".env.development"), **os.environ}

env = "development"

if config["ENV"] == "production":
    env = config["ENV"]

app = Flask(__name__)


@app.route("/getFieldSearch", methods=["GET"])
def field_search() -> Response:
    api = ApiBB()
    try:
        search_text = request.args.get("search", type=str)
        data = api.field_search(search_text)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexMember/<string:index_name>", methods=["GET"])
def get_index_member(index_name: str) -> Response:
    api = ApiBB()
    try:
        data = api.getIndexMembers(index_name)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getField", methods=["GET"])
def get_field_data() -> Union[Response, tuple[Response, int]]:
    api = ApiBB()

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
        data = api.get_field_data(tickers=tickers, flds=fields, **optional_params)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getBulk", methods=["GET"])
def get_bulk_data() -> Union[Response, tuple[Response, int]]:
    api = ApiBB()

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
        data = api.get_bulk_data(tickers=tickers, flds=fields, **optional_params)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getSedol", methods=["GET"])
def get_sedol() -> Response:
    api = ApiBB()

    tickers = request.args.getlist("tickers")
    fields = ["SEDOL1_#_WITH_ISO_CODE", "ID_ISIN", "TICKER", "PX_LAST"]

    try:
        data = api.get_field_data(tickers=tickers, flds=fields)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getHistorical", methods=["GET"])
def get_historical_data() -> Response:
    api = ApiBB()

    tickers = request.args.getlist("tickers", type=str)
    fields = request.args.getlist("fields", type=str)
    start_date = request.args.get("start_date", type=str)
    end_date = request.args.get("end_date", type=str)
    adjust = request.args.get("adjust", type=str, default=None)

    try:
        data = api.get_historical_data(
            tickers=tickers, fields=fields, start_date=start_date, end_date=end_date, adjust=adjust
        )
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getBar", methods=["GET"])
async def get_bar_data() -> Union[Response, tuple[Response, int]]:
    api = ApiBB()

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
        data = await api.get_bar_data(tickers=tickers, eventTypes=eventTypes, **optional_params)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getTick", methods=["GET"])
async def get_tick_data_route() -> Union[Response, tuple[Response, int]]:
    api = ApiBB()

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
        data = await api.get_tick_data(tickers=tickers, eventTypes=eventTypes, **optional_params)
    except ValueError as e:
        return jsonify(str(e)), 400
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexHistorical", methods=["GET"])
def get_historical_data_by_index() -> Response:
    api = ApiBB()

    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")
    start_date = request.args.get("start_date", type=str)
    end_date = request.args.get("end_date", type=str)
    adjust = request.args.get("adjust", type=str, default=None)

    try:
        data = api.get_historical_data_by_index(
            indices=indices, fields=fields, start_date=start_date, end_date=end_date, adjust=adjust
        )
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexField", methods=["GET"])
def get_field_data_by_index() -> Response:
    api = ApiBB()

    # Mandatory parameters
    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")

    # Optional parameters
    optional_params = {
        key: request.args.get(key) for key in request.args if key not in ["indices", "fields"]
    }

    # Call the method with all parameters
    try:
        data = api.get_field_data_by_index(indices=indices, flds=fields, **optional_params)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexBulk", methods=["GET"])
def get_bulk_data_by_index() -> Response:
    api = ApiBB()

    indices = request.args.getlist("indices", type=str)
    fields = request.args.getlist("fields")

    # Optional parameters
    optional_params = {
        key: request.args.get(key) for key in request.args if key not in ["indices", "fields"]
    }

    # Call the method with all parameters
    try:
        data = api.get_bulk_data_by_index(indices=indices, flds=fields, **optional_params)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexBar", methods=["GET"])
async def get_bar_data_by_index() -> Response:
    api = ApiBB()

    indices = request.args.getlist("indices", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)
    start_datetime = request.args.get("start_datetime", type=str, default=None)
    end_datetime = request.args.get("end_datetime", type=str, default=None)
    interval = request.args.get("interval", default=1, type=int)
    tz = request.args.get("tz", default="Asia/Ho_Chi_Minh", type=str)
    duration = request.args.get("duration", default=140, type=int)

    try:
        data = await api.get_bar_data_by_index(
            indices=indices,
            eventTypes=eventTypes,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            interval=interval,
            duration=duration,
            tz=tz,
        )
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getIndexTick", methods=["GET"])
async def get_tick_data_by_index() -> Response:
    api = ApiBB()

    indices = request.args.getlist("indices", type=str)
    eventTypes = request.args.getlist("eventTypes", type=str)
    start_datetime = request.args.get("start_datetime", type=str, default=None)
    end_datetime = request.args.get("end_datetime", type=str, default=None)
    tz = request.args.get("tz", default="Asia/Ho_Chi_Minh", type=str)
    duration = request.args.get("duration", default=140, type=int)

    try:
        data = await api.get_tick_data_by_index(
            indices=indices,
            eventTypes=eventTypes,
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            duration=duration,
            tz=tz,
        )
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/<string:ticker>/vwap", methods=["GET"])
def get_ticker_vwap_by_time(ticker: str) -> Response:
    api = ApiBB()

    start_time = request.args.get("start_time", type=str, default=None)
    # end_time = request.args.get('end_time', type=str, default=None)
    # HH:mm:ss
    try:
        data = api.get_field_data(
            ticker + " VN Equity", flds="EQY_WEIGHTED_AVG_PX", VWAP_START_TIME=start_time
        )
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getInfo", methods=["GET"])
async def get_stock_info() -> Response:
    api = ApiBB()
    try:
        report_generator = StockInfoReportGenerator(api)
        data = await report_generator.generate_stock_info_report()
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


@app.route("/getBQL", methods=["GET"])
def get_bql() -> Response:
    api = ApiBB()
    expression = request.args.get("expression", type=str)
    try:
        data = api.get_bql_data(expression)
    except ValueError as e:
        return jsonify(str(e))
    except ConnectionError as c:
        return jsonify(str(c))
    else:
        return jsonify(data)


if __name__ == "__main__":
    if env == "development":
        app.run(debug=False, host="0.0.0.0", port=5555)
    else:
        serve(app, host="0.0.0.0", port=5000, threads=27)

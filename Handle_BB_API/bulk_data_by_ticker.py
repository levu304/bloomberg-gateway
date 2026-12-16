from typing import Any

import pandas as pd
import requests


def get_bulk_data_by_ticker(tickers: list[str], fields: list[str], **kwargs: Any) -> pd.DataFrame:
    payload = {"tickers": tickers, "fields": fields}
    payload.update(kwargs)
    r = requests.get("http://172.25.4.3:5555/getBulk", params=payload)
    _data = r.json()

    res = pd.DataFrame(_data)

    return res.set_index(["ticker", "field"]).droplevel(axis=0, level=1).rename_axis(index=None)


if __name__ == "__main__":
    tickers = ["VC7 VN Equity"]
    fields = ["DVD_HIST_ALL"]
    data = get_bulk_data_by_ticker(tickers, fields)

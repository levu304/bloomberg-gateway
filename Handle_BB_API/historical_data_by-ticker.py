from typing import Any, cast

import pandas as pd
import requests
import utils


def get_historical_data_by_ticker(
    tickers: list[str], fields: list[str], start_date: str, end_date: str, **kwargs: Any
) -> pd.DataFrame:
    payload = {"tickers": tickers, "fields": fields, "start_date": start_date, "end_date": end_date}
    payload.update(kwargs)

    r = requests.get("http://172.25.4.3:5000/getHistorical", params=payload)
    _data = r.json()
    res: Any = pd.DataFrame(_data)

    return cast(
        pd.DataFrame,
        res.set_index(["ticker", "date"])
        .unstack(level=0)
        .rename_axis(index=None, columns=[None, None])
        .swaplevel(0, 1, axis=1)
        .reindex(columns=utils.flatten(tickers), level=0)
        .reindex(columns=utils.flatten(fields), level=1),
    )


if __name__ == "__main__":
    tickers = ["E1VFVN30 TB Equity"]
    fields = ["PX_LAST"]
    start_date = "20240602"  # Format:yyyymmdd
    end_date = "20240603"
    data = get_historical_data_by_ticker(tickers, fields, start_date, end_date, adjust="-")

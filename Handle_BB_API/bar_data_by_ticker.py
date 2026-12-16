from typing import Any, Optional, cast

import pandas as pd
import requests
import utils


def get_bar_data_by_ticker(
    tickers: list[str],
    eventTypes: list[str],
    start_datetime: Optional[str],
    end_datetime: Optional[str],
    **kwargs: Any,
) -> dict[Any, pd.DataFrame]:
    """
    Bloomberg historical intraday tick / bar data
    Args:
        tickers: ticker(s) name
        eventTypes: str or list, one or combinations of
            bar: [TRADE, BID, ASK, BID_BEST, ASK_BEST, BEST_BID, BEST_ASK]
        adjust: `all`, `dvd`, `normal`, `abn` (=abnormal), `split`, `-` or None
                exact match of above words will adjust for corresponding events
                Case 0: `-` no adjustment for dividend or split
                Case 1: `dvd` or `normal|abn` will adjust for all dividends except splits
                Case 2: `split` will adjust for splits and ignore all dividends
                Case 3: `all` == `dvd|split` == adjust for all
                Case 4: None == Bloomberg default OR use kwargs
    kwargs:
        start_datetime: {string} format "yyyy-mm-ddThh:mm:ss"
        end_datetime: {string} format "yyyy-mm-ddThh:mm:ss". If omitted, the request
        will default to current time
        interval: {int: 1 to 1440}: Sets the length of each time bar in the response in minutes.
        If omitted, the request will default to 1 minute
        duration: time period of data (in days). If omitted, the request will default to 140 days
        tz: timezone. If omitted, 'Asia/Ho_Chi_Minh' will be used.
    """
    payload = {
        "tickers": tickers,
        "eventTypes": eventTypes,
        "start_datetime": start_datetime,
        "end_datetime": end_datetime,
    }
    payload.update(kwargs)
    r = requests.get("http://172.25.4.3:5555/getBar", params=payload)
    data: Any = r.json()

    res = pd.DataFrame(data)
    res.time = pd.to_datetime(res.time)
    tz = kwargs.get("tz", "Asia/Ho_Chi_Minh")

    data = {}
    for typ in res.type.unique():
        data[typ] = (
            res[res.type == typ]
            .drop(columns="type")
            .set_index(["ticker", "time"])
            .unstack(level=0)
            .rename_axis(index=None, columns=[None, None])
            .swaplevel(0, 1, axis=1)
            .tz_convert(tz)
            .reindex(columns=utils.flatten(tickers), level=0)
            .reindex(columns=utils.flatten(res.head().columns), level=1)
        )

    return cast(dict[Any, pd.DataFrame], data)


if __name__ == "__main__":
    tickers = ["LGC VM Equity"]
    eventTypes = ["TRADE"]
    start_datatime = "2023-12-20T14:15:00"
    end_datetime = "2023-12-22T14:46:00"
    data = get_bar_data_by_ticker(tickers, eventTypes, start_datatime, end_datetime)

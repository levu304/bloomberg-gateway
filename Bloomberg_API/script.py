import asyncio
import time
from collections.abc import Callable, Coroutine, Iterator
from datetime import date, timedelta
from typing import Any

import nest_asyncio
import numpy as np
import pandas as pd
from blp1 import ApiBB


def daterange(start_date: date, end_date: date) -> Iterator[date]:
    for n in range(int((end_date - start_date).days)):
        yield start_date + timedelta(n)


def decor(f: Callable[[], Coroutine[Any, Any, None]]) -> Callable[[], Coroutine[Any, Any, None]]:
    async def _fn() -> None:
        starttime = time.time()
        await f()
        print(
            "child function run time is ",
            (time.time() - starttime) / 60,
            "min",
        )

    return _fn


nest_asyncio.apply()


api = ApiBB()

start_date = date(2023, 10, 21)
end_date = date(2024, 2, 29)
indices = "VNINDEX"


@decor
async def get_index_tick() -> None:
    members_list = api.getIndexMembers(indices)
    # split the list into sublist with max lenght of each sublist is 30

    types = ["BID", "ASK"]

    for single_date in daterange(start_date, end_date):
        week_day = single_date.weekday()
        if week_day > 5:
            continue
        date = single_date.strftime("%Y-%m-%d")
        start_datetime = date + "T9:00:00"
        end_datetime = date + "T14:45:00"

        for t in types:
            members_sublist = np.array_split(members_list, round(len(members_list) / 30))
            res = []
            for members in members_sublist:
                data = await api.get_intraday_data(
                    data_type="tick",
                    tickers=members,
                    eventTypes=t,
                    start_datetime=start_datetime,
                    end_datetime=end_datetime,
                    tz="Asia/Ho_Chi_Minh",
                )

                for sublist in data:
                    res.extend(sublist)

            df = pd.DataFrame(res)
            path = r"C:\Users\ulam\Desktop\bid_ask\hose\{}-{}.csv".format(date, t)
            df.to_csv(path)


if __name__ == "__main__":
    print("Start")
    asyncio.run(get_index_tick())

from typing import Any

import pandas as pd
import requests


def field_search(search: Any) -> pd.DataFrame:
    if not isinstance(search, str):
        search = str(search)

    payload = {"search": search}
    r = requests.get("http://172.25.4.3:5555/getFieldSearch", params=payload)
    data = r.json()
    res = pd.DataFrame(data)

    return res


if __name__ == "__main__":
    search = "volume"
    info = field_search(search)

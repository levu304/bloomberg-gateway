import utils

import requests
import pandas as pd


def get_historical_data_by_index(index, fields, start_date, end_date, **kwargs):
    if isinstance(fields, str):
        fields = [fields]

    payload = {'indices': index, 'fields': fields, 'start_date': start_date, 'end_date': end_date}
    payload.update(kwargs)

    r = requests.get('http://172.25.4.3:5000/getIndexHistorical', params=payload)
    data = r.json()

    res = pd.DataFrame(data)
    tickers = set(res.ticker)

    res.date = pd.DataFrame(res.date)
    temp = (res.set_index(['ticker', 'date']).unstack(level=0)
            .rename_axis(index=None, columns=[None, None]).swaplevel(0, 1, axis=1)
            .reindex(columns=utils.flatten(tickers), level=0)
            .reindex(columns=utils.flatten(fields), level=1))

    return temp


if __name__ == '__main__':
    index = ['VNINDEX', 'VHINDEX', 'VHUINDEX']
    fields = ['PX_OPEN', 'PX_HIGH', 'PX_LOW', 'PX_LAST']
    start_date = '20200101'  # Format:yyyymmdd
    end_date = '20230705'
    data = get_historical_data_by_index(index, fields, start_date, end_date)

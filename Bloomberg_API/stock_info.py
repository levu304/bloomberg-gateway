import json
from datetime import date
from typing import Any, cast

import pandas as pd
import requests


def get_field_by_ticker(tickers: list[str], flds: list[str], **kwargs: Any) -> pd.DataFrame:
    payload = {"tickers": tickers, "fields": flds}
    payload.update(kwargs)

    r = requests.get("http://172.25.4.3:5555/getField", params=payload)
    _data = r.json()
    res = pd.DataFrame(_data)

    return res


class StockInfoReportGenerator:
    """
    A class to generate a stock information report including stocks, CWs, and bonds.

    Attributes:
        min_quantity (dict): Minimum required quantity for each exchange.
    """

    def __init__(self, api_bb: Any) -> None:
        """
        Initializes the StockInfoReportGenerator with minimum quantity requirements for exchanges.
        """
        self.min_quantity = {"HSX": 100, "HNX": 10, "UPCOM": 100, "INDICES": 1, "OTC": 100}
        self.api_bb = api_bb
        self.trade_date = date.today().strftime("%Y%m%d")

    @staticmethod
    def get_stock_cw_info() -> pd.DataFrame:
        """
        Retrieves stock and CW information from an external API.

        Returns:
            pd.DataFrame: DataFrame containing stock and CW information.
        """
        url = "https://api.fireant.vn/instruments"
        resp = requests.get(url)
        stock_info_list = json.loads(resp.text)

        df = pd.DataFrame(stock_info_list)
        df["ID"] = df["symbol"] + " VN Equity"
        return df

    @staticmethod
    def get_product_code(ticker: str) -> str:
        """
        Determines the product code ('ETF' or 'ST') based on the ticker prefix.

        Args:
            ticker (str): Ticker symbol.

        Returns:
            str: 'ETF' if the ticker starts with 'E1V' or 'FUE', otherwise 'ST'.
        """
        if ticker.startswith(("E1V", "FUE")):
            return "ETF"
        else:
            return "ST"

    @staticmethod
    def format_date(date_: Any) -> str:
        """
        Formats a date object into '%Y%m%d' string format.

        Args:
            date_ (datetime.date or pd.Timestamp): Date object to format.

        Returns:
            str or np.nan: Formatted date string or NaN if input date is NaN.
        """
        if pd.isnull(date_):
            return ""
        else:
            return cast(str, date_.strftime("%Y%m%d"))

    def generate_stock_info_report(self) -> list[dict[str, Any]]:
        """
        Generates a comprehensive stock information report.

        Returns:
            list of dict: List of dictionaries, each representing a row of the report.
        """
        instrument_list = self.get_stock_cw_info()
        bond_list = pd.DataFrame(
            self.api_bb.get_bql_data(
                expression="""get(id)for(filter(bondsuniv('active',INCLUDEPRELIMINARYSECURITIES='Y',INCLUDEPRIVATESECURITIES='Y',INCLUDENONBLOOMBERGVERIFIEDBONDS='Y'),CNTRY_OF_RISK=='VN'))"""
            )
        )

        info_df = pd.DataFrame(
            columns=[
                "BB_Ticker",
                "Date",
                "Product Code",
                "Company Code",
                "Company Name",
                "Chinese Name",
                "Min Qty",
                "Currency Code",
                "Security ID",
                "Security Code",
                "Market",
                "Exchange",
                "Symbol",
                "Symbolsfx",
                "Start Date",
                "Expiry Date",
                "Counter Status",
                "Security Type",
                "ISIN Code",
                "Status",
                "Remark",
            ]
        )
        info_df["BB_Ticker"] = pd.concat([instrument_list.ID, bond_list.ID])
        bb_info = pd.DataFrame(
            self.api_bb.get_field_data(
                tickers=info_df["BB_Ticker"].tolist(),
                flds=[
                    "MARKET_STATUS",
                    "NAME",
                    "LISTING_DATE",
                    "ID_ISIN",
                    "FISN",
                    "EXCH_CODE",
                    "ISSUE_DT",
                    "MATURITY",
                ],
            )
        )

        qualified_bonds = bb_info[bb_info["MARKET_STATUS"].isna()]["ticker"].tolist()
        qualified_instruments = bb_info[bb_info["MARKET_STATUS"].isin(["ACTV", "PRNA"])][
            "ticker"
        ].tolist()
        qualified_tickers = qualified_instruments + qualified_bonds

        info_df = info_df[info_df["BB_Ticker"].isin(qualified_tickers)]
        info_df["Product Code"] = info_df["BB_Ticker"].apply(self.get_product_code)
        info_df["Security Code"] = info_df["BB_Ticker"].str.split().str[0]
        info_df["Symbol"] = info_df["Security Code"]
        info_df["Company Code"] = info_df["Security Code"] + ".VN"
        info_df["Currency Code"] = "VND"
        info_df["Market"] = "VN"
        info_df["Counter Status"] = "N"
        info_df["Security Type"] = "S"
        info_df["Status"] = "A"

        bb_info.set_index("ticker", inplace=True)
        bb_info = bb_info.loc[qualified_tickers]
        info_df.set_index("BB_Ticker", inplace=True)
        instrument_list.set_index("ID", inplace=True)

        info_df.loc[qualified_bonds, "Exchange"] = bb_info.loc[qualified_bonds, "EXCH_CODE"]
        info_df["Exchange"] = info_df["Exchange"].map(
            {
                "HANOI": "HNX",
                "HCM CITY EXCH": "HSX",
                "HANOI HCM CITY EXCH": "HSX",
                "HCM CITY EXCH HANOI": "HSX",
            }
        )
        info_df.loc[qualified_instruments, "Exchange"] = instrument_list.loc[
            qualified_instruments, "exchange"
        ]

        info_df["Min Qty"] = info_df["Exchange"].map(self.min_quantity)
        info_df[["Start Date", "Expiry Date", "ISIN Code"]] = bb_info[
            ["LISTING_DATE", "MATURITY", "ID_ISIN"]
        ]

        info_df.loc[qualified_instruments, "Company Name"] = bb_info.loc[
            qualified_instruments, "NAME"
        ]
        info_df.loc[qualified_bonds, "Company Name"] = bb_info.loc[qualified_bonds, "FISN"]
        info_df["Company Name"] = info_df["Company Name"].fillna(info_df["Symbol"])
        info_df["Date"] = self.trade_date
        info_df = info_df.fillna("")

        return cast(list[dict[str, Any]], info_df.to_dict(orient="records"))


# Example usage:
if __name__ == "__main__":
    from blp1 import ApiBB

    api = ApiBB()
    report_generator = StockInfoReportGenerator(api)
    report_data = report_generator.generate_stock_info_report()

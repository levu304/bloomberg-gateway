import asyncio
from datetime import date
from typing import Any, ClassVar, cast

import aiohttp
import pandas as pd


class StockInfoReportGenerator:
    """
    A class to generate a stock information report asynchronously, including stocks, CWs, and bonds.
    """

    MIN_QUANTITY: ClassVar[dict[str, int]] = {
        "HSX": 100,
        "HNX": 10,
        "UPCOM": 100,
        "INDICES": 1,
        "OTC": 100,
    }

    def __init__(self, api_bb: Any) -> None:
        """
        Initializes the StockInfoReportGenerator with the Bloomberg API client.
        """
        self.api_bb = api_bb
        self.trade_date = date.today().strftime("%Y%m%d")

    @staticmethod
    async def fetch_data(url: str, session: aiohttp.ClientSession) -> list[dict[str, Any]]:
        """
        Fetches data asynchronously from a given URL.

        Args:
            url (str): The API endpoint URL.
            session (aiohttp.ClientSession): The aiohttp session for making requests.

        Returns:
            List[Dict]: The JSON response from the API.
        """
        async with session.get(url) as response:
            response.raise_for_status()
            return cast(list[dict[str, Any]], await response.json())

    @staticmethod
    def get_product_code(ticker: str) -> str:
        """
        Determines the product code ('ETF' or 'ST') based on the ticker prefix.

        Args:
            ticker (str): Ticker symbol.

        Returns:
            str: 'ETF' if the ticker starts with 'E1V' or 'FUE', otherwise 'ST'.
        """
        return "ETF" if ticker.startswith(("E1V", "FUE")) else "ST"

    async def get_stock_cw_info(self, session: aiohttp.ClientSession) -> pd.DataFrame:
        """
        Retrieves stock and CW information asynchronously from an external API.

        Args:
            session (aiohttp.ClientSession): The aiohttp session for making requests.

        Returns:
            pd.DataFrame: DataFrame containing stock and CW information.
        """
        url = "https://api.fireant.vn/instruments"
        stock_info_list = await self.fetch_data(url, session)
        df = pd.DataFrame(stock_info_list)
        df["ID"] = df["symbol"] + " VN Equity"
        return df

    async def get_bond_info(self) -> pd.DataFrame:
        """
        Retrieves bond information using the Bloomberg API.

        Returns:
            pd.DataFrame: DataFrame containing bond information.
        """
        bond_list = pd.DataFrame(
            self.api_bb.get_bql_data(
                expression="""
            get(id)for(filter(bondsuniv('active',INCLUDEPRELIMINARYSECURITIES='Y',INCLUDEPRIVATESECURITIES='Y',
            INCLUDENONBLOOMBERGVERIFIEDBONDS='Y'),CNTRY_OF_RISK=='VN'))
        """
            )
        )
        return bond_list

    def fetch_bb_info(self, tickers: list[str]) -> pd.DataFrame:
        """
        Fetches Bloomberg field data for a list of tickers.

        Args:
            tickers (List[str]): List of Bloomberg tickers.

        Returns:
            pd.DataFrame: DataFrame with Bloomberg field data.
        """
        fields = [
            "MARKET_STATUS",
            "NAME",
            "LISTING_DATE",
            "ID_ISIN",
            "FISN",
            "EXCH_CODE",
            "ISSUE_DT",
            "MATURITY",
        ]
        return pd.DataFrame(self.api_bb.get_field_data(tickers=tickers, flds=fields))

    def filter_qualified_tickers(self, bb_info: pd.DataFrame) -> tuple[list[Any], list[Any]]:
        """
        Filters the tickers based on market status.

        Args:
            bb_info (pd.DataFrame): DataFrame containing Bloomberg field data.

        Returns:
            tuple: (List of qualified tickers, List of qualified bonds).
        """
        qualified_bonds = bb_info[bb_info["MARKET_STATUS"].isnull()]["ticker"].tolist()
        qualified_instruments = bb_info[bb_info["MARKET_STATUS"].isin(["ACTV", "PRNA"])][
            "ticker"
        ].tolist()
        return qualified_instruments + qualified_bonds, qualified_bonds

    def prepare_info_df(
        self, instrument_list: pd.DataFrame, bond_list: pd.DataFrame
    ) -> pd.DataFrame:
        """
        Initializes and prepares the info DataFrame with stock and bond data.

        Args:
            instrument_list (pd.DataFrame): DataFrame containing stock/CW information.
            bond_list (pd.DataFrame): DataFrame containing bond information.

        Returns:
            pd.DataFrame: Initialized info DataFrame.
        """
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
        info_df["BB_Ticker"] = pd.concat([instrument_list["ID"], bond_list["ID"]])
        return info_df

    async def generate_stock_info_report(self) -> list[dict[str, Any]]:
        """
        Generates a comprehensive stock information report asynchronously.

        Returns:
            List[Dict]: List of dictionaries, each representing a row of the report.
        """
        async with aiohttp.ClientSession() as session:
            instrument_list, bond_list = await asyncio.gather(
                self.get_stock_cw_info(session), self.get_bond_info()
            )

        info_df = self.prepare_info_df(instrument_list, bond_list)

        bb_info = self.fetch_bb_info(tickers=info_df["BB_Ticker"].tolist())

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

        info_df["Min Qty"] = info_df["Exchange"].map(self.MIN_QUANTITY)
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


# Usage example:
if __name__ == "__main__":
    from blp1 import ApiBB

    api = ApiBB()
    report_generator = StockInfoReportGenerator(api)
    report = asyncio.run(report_generator.generate_stock_info_report())

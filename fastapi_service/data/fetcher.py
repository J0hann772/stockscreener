"""
Модуль для работы с Yahoo Finance.
"""
import pandas as pd
import yfinance as yf

from .cache import RedisCache


class DataFetcher:
    """
    Загрузка исторических котировок с Yahoo Finance с кэшированием в Redis.
    """

    def __init__(self, cache: RedisCache | None = None):
        self.cache = cache or RedisCache()

    def fetch(self, ticker: str, period: str = "12mo") -> pd.DataFrame:
        """
        Загружает исторические данные для заданного тикера и периода.

        Сначала проверяет кэш Redis. Если данные есть — возвращает их.
        Если данных нет — скачивает через yfinance, сохраняет в кэш и возвращает.

        Args:
            ticker (str): тикер акции (например, "AAPL").
            period (str, optional): период загрузки данных (по умолчанию "12mo").

        Returns:
            pd.DataFrame: исторические котировки с колонками:
                    Open, High, Low, Close, Adj Close, Volume.

        Raises:
            ValueError: если данные не найдены для указанного тикера.
        """
        cached = self.cache.get(ticker, period)
        if cached is not None:
            return cached

        data = yf.download(
            ticker,
            period=period,
            interval="1d",
            progress=False)

        if data.empty:
            raise ValueError(f"No data for ticker {ticker}")

        self.cache.set(ticker, period, data)

        return data

#pylint too-few-public-methods 9.33

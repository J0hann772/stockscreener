"""
Модуль для загрузки рыночных данных с Yahoo Finance.

Использует Redis-кэш для ускорения повторных запросов.
"""
from typing import Optional

import pandas as pd
import yfinance as yf

from .cache import RedisCache


class DataFetcher:
    """
    Загрузчик исторических котировок с Yahoo Finance.

    Сначала проверяет Redis-кэш. Если данных нет — скачивает
    через yfinance и сохраняет в кэш.

    Attributes:
        cache (RedisCache): экземпляр кэша Redis.
    """

    def __init__(self, cache: Optional[RedisCache] = None):
        self.cache: RedisCache = cache if cache is not None else RedisCache()

    def fetch(self, ticker: str, period: str = "12mo") -> pd.DataFrame:
        """
        Загружает исторические данные для тикера.

        Сначала проверяет кэш Redis. Если данные есть — возвращает их.
        Если данных нет — скачивает через yfinance, сохраняет в кэш и возвращает.
        """
        cached = self.cache.get(ticker, period)
        if cached is not None:
            return cached

        data = yf.download(
            ticker,
            period=period,
            interval="1d",
            progress=False,
        )

        if data.empty:
            raise ValueError(f"No data for ticker {ticker}")

        self.cache.set(ticker, period, data)

        return data

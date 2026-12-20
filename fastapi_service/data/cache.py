"""
Модуль для работы с Redis кэшем.

Кэширует рыночные данные (DataFrame и JSON-объекты) в Redis с TTL,
чтобы не дёргать Yahoo Finance и MOEX ISS API при каждом запросе.
"""
import json
import os
import pickle
from typing import Any, Optional

import redis


class RedisCache:
    """
    Кэш на основе Redis для хранения рыночных данных.

    Сериализует DataFrame/объекты Python через pickle и хранит их
    в Redis с автоматическим удалением по TTL (по умолчанию 15 минут).
    Также поддерживает JSON-ключи для списков тикеров и справочной информации.

    Attributes:
        client (redis.Redis): клиент подключения к Redis.
        ttl (int): время жизни кэша в секундах (по умолчанию 900).
    """

    def __init__(self, client: Optional[redis.Redis] = None, ttl: int = 900):
        """Создаёт подключение к Redis (или использует переданный клиент)."""
        if client is not None:
            self.client = client
        else:
            redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
            self.client = redis.from_url(redis_url, decode_responses=False)
        self.ttl: int = ttl

    def _make_key(
        self,
        ticker: str,
        period: str,
        market: Optional[str] = None,
        tf: Optional[str] = None,
    ) -> str:
        """
        Формирует ключ для хранения данных в Redis.

        При market=None и tf=None возвращает legacy-формат "market:{ticker}:{period}"
        для обратной совместимости с существующими тестами.
        """
        if market is None and tf is None:
            return f"market:{ticker}:{period}"
        mkt = (market or "US").upper()
        sym = ticker.upper()
        timeframe = tf or "1d"
        return f"market:{mkt}:{sym}:{period}:{timeframe}"

    def get(
        self,
        ticker: str,
        period: str,
        market: Optional[str] = None,
        tf: Optional[str] = None,
    ) -> Optional[Any]:
        """Получает объект из Redis по ключу (fail-open при RedisError)."""
        key = self._make_key(ticker, period, market=market, tf=tf)
        try:
            cached = self.client.get(key)
        except redis.RedisError:
            return None

        if cached is None:
            return None

        return pickle.loads(cached)

    def set(
        self,
        ticker: str,
        period: str,
        data: Any,
        market: Optional[str] = None,
        tf: Optional[str] = None,
        ttl: Optional[int] = None,
    ) -> None:
        """Сохраняет объект в Redis с TTL (fail-open при RedisError)."""
        key = self._make_key(ticker, period, market=market, tf=tf)
        effective_ttl = ttl if ttl is not None else self.ttl
        try:
            self.client.setex(key, effective_ttl, pickle.dumps(data))
        except redis.RedisError:
            pass

    def get_json(self, key: str) -> Optional[Any]:
        """Получает JSON-значение из Redis по произвольному ключу."""
        try:
            cached = self.client.get(key)
        except redis.RedisError:
            return None

        if cached is None:
            return None

        if isinstance(cached, bytes):
            cached = cached.decode("utf-8")
        return json.loads(cached)

    def set_json(self, key: str, value: Any, ttl: int) -> None:
        """Сохраняет JSON-значение в Redis с TTL."""
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        try:
            self.client.setex(key, ttl, payload)
        except redis.RedisError:
            pass

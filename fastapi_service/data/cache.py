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

    def incr_daily_metric(self, metric: str, amount: int = 1) -> None:
        """Инкрементирует дневной счётчик нагрузки в Redis (TTL 30 дней, fail-open)."""
        from datetime import datetime, timezone

        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        key = f"ops:stats:{day}:{metric}"
        try:
            pipe = self.client.pipeline()
            pipe.incrby(key, amount)
            pipe.expire(key, 60 * 60 * 24 * 30)
            pipe.execute()
        except Exception:
            pass

    def push_ops_event(self, event: dict, max_items: int = 50) -> None:
        """Добавляет запись о событии (бэктест/пакет/скринер) в ограниченный список Redis."""
        try:
            payload = json.dumps(event, ensure_ascii=False).encode("utf-8")
            pipe = self.client.pipeline()
            pipe.lpush("ops:events", payload)
            pipe.ltrim("ops:events", 0, max_items - 1)
            pipe.execute()
        except Exception:
            pass

    def get_ops_summary(self, days: int = 7) -> dict:
        """Возвращает статистику нагрузки API за сегодня и за последние N дней."""
        from datetime import datetime, timedelta, timezone

        metrics = (
            "moex_calls",
            "moex_cache_hits",
            "yahoo_calls",
            "yahoo_cache_hits",
            "yahoo_errors",
            "backtest_runs",
            "batch_runs",
            "screener_runs",
        )
        now = datetime.now(timezone.utc)
        today_str = now.strftime("%Y-%m-%d")
        today: dict = {m: 0 for m in metrics}
        week: dict = {m: 0 for m in metrics}
        daily = []
        events = []
        keys_count = 0

        try:
            for d in range(days):
                day_str = (now - timedelta(days=d)).strftime("%Y-%m-%d")
                row = {"date": day_str}
                vals = self.client.mget([f"ops:stats:{day_str}:{m}" for m in metrics])
                for m, raw in zip(metrics, vals):
                    n = int(raw) if raw is not None else 0
                    row[m] = n
                    week[m] += n
                    if day_str == today_str:
                        today[m] = n
                daily.append(row)

            raw_events = self.client.lrange("ops:events", 0, 29) or []
            for item in raw_events:
                if isinstance(item, bytes):
                    item = item.decode("utf-8")
                events.append(json.loads(item))
            keys_count = int(self.client.dbsize())
        except Exception:
            pass

        def _hit_rate(hits: int, calls: int) -> float:
            total = hits + calls
            return round(hits / total * 100.0, 1) if total > 0 else 0.0

        return {
            "today_date": today_str,
            "today": today,
            "week": week,
            "cache_hit_rate_today": {
                "moex": _hit_rate(today["moex_cache_hits"], today["moex_calls"]),
                "yahoo": _hit_rate(today["yahoo_cache_hits"], today["yahoo_calls"]),
            },
            "daily": daily,
            "events": events,
            "redis_keys": keys_count,
        }

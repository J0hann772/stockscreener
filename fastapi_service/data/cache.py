"""
Модуль для работы с Redis кэшем
"""
import pickle
import os
import redis


class RedisCache:
    """
    Класс RedisCache кэширует объекты Python в Redis с TTL и и сериализует через pickle.
    """
    def __init__(self):
        self.client = redis.Redis(
            host=os.getenv("REDIS_HOST", "redis"), #может добавить в .env.fastapi?
            port=int(os.getenv("REDIS_PORT", "6379")),
            db=0,
            decode_responses=False)
        self.ttl = 900

    def _make_key(self, ticker, period):
        """
        Формирует ключ для хранения данных в Redis.

        Args:
            ticker (str): тикер акции.
            period (str): период данных.

        Returns:
            str: ключ в формате "market:{ticker}:{period}.
        """

        return f"market:{ticker}:{period}"

    def get(self, ticker, period):
        """
        Получает объект из Redis по ключу.

        Args:
            ticker (str): тикер акции.
            period (str): период данных.

        Returns:
            object | None: десериализованный объект Python, либо None если ключ отсутствует.
        """

        key = self._make_key(ticker, period)
        cached = self.client.get(key)

        if cached is None:
            return None

        return pickle.loads(cached)

    def set(self, ticker, period, data):
        """
        Сохраняет объект в Redis с TTL.

        Args:
            ticker (str): тикер акции
            period (str): период данных
            data (object): объект Python
        """
        key = self._make_key(ticker, period)

        self.client.setex(key, self.ttl, pickle.dumps(data))

from typing import Any, Dict, List

from pydantic import BaseModel


class AnalyzeRequest(BaseModel):
    tickers: List[str]
    # ожидается, что внутри будет описание условий стратегии, например:
    # { "conditions": [ { "indicator": "RSI", "operator": ">", "value": 30, "params": {"length": 14} }, ... ] }
    strategy_config: Dict[str, Any]


class TickerResult(BaseModel):
    ticker: str
    matched: bool
    # значения индикаторов, необходимые для проверки условий (last/prev).
    indicators: Dict[str, Any]


class AnalyzeResponse(BaseModel):
    # тикеры, для которых выполнены ВСЕ условия стратегии (AND).
    matched: List[str]
    # результаты по каждому тикеру из запроса.
    details: List[TickerResult]
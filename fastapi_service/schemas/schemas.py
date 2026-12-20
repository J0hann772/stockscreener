from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class AnalyzeRequest(BaseModel):
    tickers: List[str]
    strategy_config: Dict[str, Any]
    market: str = "US"
    ticker_markets: Optional[Dict[str, str]] = None


class ConditionResult(BaseModel):
    label: str
    indicator: str
    params: Dict[str, Any]
    operator: str
    threshold: Optional[float] = None
    compare_to: Optional[str] = None
    value: Optional[float] = None
    passed: bool
    group_type: str  # "must" | "or"
    group_id: Optional[int] = None
    error: Optional[str] = None


class TickerResult(BaseModel):
    ticker: str
    market: Optional[str] = None
    matched: bool
    conditions: List[ConditionResult] = []
    error: Optional[str] = None


class AnalyzeResponse(BaseModel):
    matched: List[str]
    details: List[TickerResult]


class BacktestRequest(BaseModel):
    ticker: str
    market: str = "MOEX"
    period: str = "3y"
    tf: str = "1d"
    strategy_config: Dict[str, Any]
    take_profit_pct: float = 10.0
    stop_loss_pct: float = 5.0
    trailing_stop_pct: float = 0.0
    max_hold_bars: int = 20
    commission_pct: float = 0.05
    slippage_pct: float = 0.05
    initial_capital: float = 100000.0


class BatchBacktestRequest(BaseModel):
    tickers: List[str]
    ticker_markets: Dict[str, str] = {}
    period: str = "3y"
    tf: str = "1d"
    strategy_config: Dict[str, Any]
    take_profit_pct: float = 10.0
    stop_loss_pct: float = 5.0
    trailing_stop_pct: float = 0.0
    max_hold_bars: int = 20
    commission_pct: float = 0.05
    slippage_pct: float = 0.05
    initial_capital: float = 100000.0
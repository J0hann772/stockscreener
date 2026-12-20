"""
Честный движок бэктеста торговых стратегий (без заглядывания в будущее / Lookahead Bias).

Правила симуляции:
- Условие входа проверяется по закрытию свечи t (Close[t]).
- Вход в длинную позицию происходит на открытии следующей свечи t+1 (Open[t+1]).
- Комиссия учитывается как на вход, так и на выход (commission_pct).
- Внутри свечи приоритет проверки консервативный: сначала Stop-Loss (с учётом гэпа вниз),
  затем Take-Profit, затем ограничение по числу баров (max_hold_bars).
- Всегда рассчитывается бенчмарк Buy & Hold за тот же период.
"""
import math
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from .analyze_engine import (
    MAX_CONDITIONS,
    MAX_OR_GROUPS,
    _compute_indicator_series,
    _indicator_cache_key,
    _parse_strategy_config,
)


def _format_bar_time(idx: Any, intraday: bool = False) -> Any:
    if intraday:
        ts = pd.Timestamp(idx)
        return int(ts.timestamp())
    if hasattr(idx, "date"):
        return str(idx.date())
    return str(idx)[:10]


def _format_date_label(idx: Any, intraday: bool = False) -> str:
    ts = pd.Timestamp(idx)
    if intraday:
        return ts.strftime("%Y-%m-%d %H:%M")
    return ts.strftime("%Y-%m-%d")


def _condition_mask(
    cond: Dict[str, Any],
    df: pd.DataFrame,
    series_cache: Dict[str, pd.Series],
) -> pd.Series:
    """Строит булеву маску срабатывания одного условия по всем свечам DataFrame."""
    false_mask = pd.Series(False, index=df.index)
    indicator = (cond.get("indicator") or "").strip()
    operator = (cond.get("operator") or "").strip().lower()
    params = cond.get("params") or {}

    if not indicator or not operator:
        return false_mask

    key1 = _indicator_cache_key(indicator, params)
    if key1 not in series_cache:
        series_cache[key1] = _compute_indicator_series(indicator, df, params)
    s1 = series_cache[key1].reindex(df.index)

    compare_to = (cond.get("compare_to_indicator") or "").strip()
    if compare_to and operator in ("cross_up", "cross_down", ">", "<"):
        compare_params = cond.get("compare_to_params") or {}
        key2 = _indicator_cache_key(compare_to, compare_params)
        if key2 not in series_cache:
            series_cache[key2] = _compute_indicator_series(compare_to, df, compare_params)
        s2 = series_cache[key2].reindex(df.index)
        if operator == ">":
            return (s1 > s2).fillna(False)
        if operator == "<":
            return (s1 < s2).fillna(False)
        prev1 = s1.shift(1)
        prev2 = s2.shift(1)
        if operator == "cross_up":
            return ((prev1 <= prev2) & (s1 > s2)).fillna(False)
        return ((prev1 >= prev2) & (s1 < s2)).fillna(False)

    try:
        threshold = float(cond.get("value"))
    except (TypeError, ValueError):
        return false_mask

    if operator == ">":
        return (s1 > threshold).fillna(False)
    if operator == "<":
        return (s1 < threshold).fillna(False)
    if operator == "=":
        return ((s1 - threshold).abs() <= 1e-6).fillna(False)
    if operator == "cross_up":
        return ((s1.shift(1) <= threshold) & (s1 > threshold)).fillna(False)
    if operator == "cross_down":
        return ((s1.shift(1) >= threshold) & (s1 < threshold)).fillna(False)

    return false_mask


def build_entry_signals(
    df: pd.DataFrame,
    strategy_config: Dict[str, Any],
) -> pd.Series:
    """Формирует итоговую булеву серию сигналов на вход (AND + OR-группы)."""
    required_conds, optional_groups = _parse_strategy_config(strategy_config)

    total_conds = len(required_conds) + sum(
        len(g.get("conditions") or []) for g in optional_groups
    )
    if total_conds > MAX_CONDITIONS:
        raise ValueError(f"Слишком много условий (максимум {MAX_CONDITIONS})")
    if len(optional_groups) > MAX_OR_GROUPS:
        raise ValueError(f"Слишком много OR-групп (максимум {MAX_OR_GROUPS})")
    if total_conds == 0:
        return pd.Series(False, index=df.index)

    series_cache: Dict[str, pd.Series] = {}
    signal = pd.Series(True, index=df.index)

    for cond in required_conds:
        signal = signal & _condition_mask(cond, df, series_cache)

    for group in optional_groups:
        group_conds = group.get("conditions") or []
        if not group_conds:
            continue
        group_mask = pd.Series(False, index=df.index)
        for cond in group_conds:
            group_mask = group_mask | _condition_mask(cond, df, series_cache)
        signal = signal & group_mask

    return signal.fillna(False)


def build_exit_signals(
    df: pd.DataFrame,
    strategy_config: Dict[str, Any],
) -> pd.Series:
    """Формирует булеву серию сигналов на продажу (OR по exit_conditions)."""
    exit_conds = strategy_config.get("exit_conditions") or []
    if not isinstance(exit_conds, list) or not exit_conds:
        return pd.Series(False, index=df.index)

    series_cache: Dict[str, pd.Series] = {}
    signal = pd.Series(False, index=df.index)
    for cond in exit_conds[:MAX_CONDITIONS]:
        if isinstance(cond, dict):
            signal = signal | _condition_mask(cond, df, series_cache)
    return signal.fillna(False)


def _compute_ema_overlay(df: pd.DataFrame, span: int = 20, intraday: bool = False) -> List[Dict[str, Any]]:
    ema = df["Close"].ewm(span=span, adjust=False).mean()
    out: List[Dict[str, Any]] = []
    for idx, val in ema.items():
        if pd.isna(val) or math.isnan(float(val)):
            continue
        out.append({"time": _format_bar_time(idx, intraday=intraday), "value": round(float(val), 4)})
    return out


def _exit_reason_label(reason: str) -> str:
    return {
        "take_profit": "Take-Profit",
        "stop_loss": "Stop-Loss",
        "trailing_stop": "Трейлинг-стоп",
        "signal_exit": "Сигнал выхода",
        "max_hold": "Таймаут",
        "end_of_period": "Конец периода",
    }.get(reason, reason)


def run_backtest(
    df: pd.DataFrame,
    strategy_config: Dict[str, Any],
    ticker: str,
    market: str = "MOEX",
    period: str = "3y",
    tf: str = "1d",
    take_profit_pct: float = 10.0,
    stop_loss_pct: float = 5.0,
    trailing_stop_pct: float = 0.0,
    max_hold_bars: int = 20,
    commission_pct: float = 0.05,
    slippage_pct: float = 0.0,
    initial_capital: float = 100000.0,
) -> Dict[str, Any]:
    """Выполняет честную симуляцию стратегии на исторических OHLCV-данных."""
    if df is None or df.empty or len(df) < 5:
        raise ValueError("Недостаточно исторических данных для бэктеста")

    tf_norm = (tf or "1d").strip().lower()
    intraday = tf_norm in ("1h", "4h")

    work = df.copy()
    work = work.dropna(subset=["Open", "High", "Low", "Close"]).sort_index()
    work = work[~work.index.duplicated(keep="last")]
    if len(work) < 5:
        raise ValueError("Недостаточно исторических данных для бэктеста")

    signals = build_entry_signals(work, strategy_config).tolist()
    exit_signals = build_exit_signals(work, strategy_config).tolist()

    opens = work["Open"].astype(float).tolist()
    highs = work["High"].astype(float).tolist()
    lows = work["Low"].astype(float).tolist()
    closes = work["Close"].astype(float).tolist()
    volumes = work["Volume"].fillna(0).astype(float).tolist() if "Volume" in work.columns else [0.0] * len(work)
    times = [_format_bar_time(idx, intraday=intraday) for idx in work.index]
    date_labels = [_format_date_label(idx, intraday=intraday) for idx in work.index]

    comm = max(0.0, float(commission_pct)) / 100.0
    slip = max(0.0, float(slippage_pct)) / 100.0
    tp_mult = 1.0 + max(0.0, float(take_profit_pct)) / 100.0 if take_profit_pct and take_profit_pct > 0 else None
    sl_mult = 1.0 - max(0.0, float(stop_loss_pct)) / 100.0 if stop_loss_pct and stop_loss_pct > 0 else None
    trail_mult = 1.0 - max(0.0, float(trailing_stop_pct)) / 100.0 if trailing_stop_pct and trailing_stop_pct > 0 else None
    max_bars = max(1, int(max_hold_bars)) if max_hold_bars and max_hold_bars > 0 else None

    capital = float(initial_capital)
    first_close = closes[0] if closes[0] > 0 else 1.0

    in_pos = False
    entry_idx = 0
    entry_price = 0.0
    peak_price = 0.0
    entry_capital = 0.0
    shares = 0.0
    tp_price: Optional[float] = None
    sl_price: Optional[float] = None

    trades: List[Dict[str, Any]] = []
    markers: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []

    peak_equity = capital
    max_drawdown_pct = 0.0

    n = len(work)
    for i in range(n):
        # 1. Проверяем вход на Open[i], если на закрытии i-1 был сигнал
        if not in_pos and i > 0 and signals[i - 1]:
            op = opens[i]
            if op > 0:
                in_pos = True
                entry_idx = i
                entry_price = op * (1.0 + slip)
                peak_price = entry_price
                entry_capital = capital
                shares = (capital * (1.0 - comm)) / entry_price
                tp_price = entry_price * tp_mult if tp_mult is not None else None
                sl_price = entry_price * sl_mult if sl_mult is not None else None

                markers.append({
                    "time": times[i],
                    "position": "belowBar",
                    "color": "#22c55e",
                    "shape": "arrowUp",
                    "text": "Вход",
                })

        # 2. Проверяем выход из позиции
        exit_price: Optional[float] = None
        exit_reason: Optional[str] = None
        if in_pos:
            # Консервативный порядок: Stop-Loss → Трейлинг-стоп → Сигнал выхода (Open[i]) → Take-Profit → Таймаут
            trail_price = peak_price * trail_mult if trail_mult is not None else None
            if sl_price is not None and lows[i] <= sl_price:
                exit_price = opens[i] if opens[i] < sl_price else sl_price
                exit_reason = "stop_loss"
            elif trail_price is not None and i > entry_idx and lows[i] <= trail_price:
                exit_price = opens[i] if opens[i] < trail_price else trail_price
                exit_reason = "trailing_stop"
            elif i > entry_idx and exit_signals[i - 1]:
                exit_price = opens[i]
                exit_reason = "signal_exit"
            elif tp_price is not None and highs[i] >= tp_price:
                exit_price = opens[i] if opens[i] > tp_price else tp_price
                exit_reason = "take_profit"
            elif max_bars is not None and (i - entry_idx + 1) >= max_bars:
                exit_price = closes[i]
                exit_reason = "max_hold"
            elif i == n - 1:
                exit_price = closes[i]
                exit_reason = "end_of_period"

            if exit_price is not None and exit_reason is not None:
                exit_price = exit_price * (1.0 - slip)
                proceeds = shares * exit_price * (1.0 - comm)
                pnl = proceeds - entry_capital
                ret_pct = (proceeds / entry_capital - 1.0) * 100.0 if entry_capital > 0 else 0.0
                capital = proceeds

                trades.append({
                    "entry_time": times[entry_idx],
                    "exit_time": times[i],
                    "entry_label": date_labels[entry_idx],
                    "exit_label": date_labels[i],
                    "entry_price": round(entry_price, 4),
                    "exit_price": round(exit_price, 4),
                    "hold_bars": i - entry_idx + 1,
                    "return_pct": round(ret_pct, 2),
                    "pnl": round(pnl, 2),
                    "exit_reason": exit_reason,
                    "exit_reason_label": _exit_reason_label(exit_reason),
                })

                is_win = pnl >= 0
                markers.append({
                    "time": times[i],
                    "position": "aboveBar",
                    "color": "#22c55e" if is_win else "#ef4444",
                    "shape": "arrowDown",
                    "text": "TP" if exit_reason == "take_profit" else ("SL" if exit_reason == "stop_loss" else "Выход"),
                })

                in_pos = False
                shares = 0.0
                tp_price = None
                sl_price = None
                peak_price = 0.0
            else:
                # Обновляем максимум цены только после проверки выхода (без lookahead внутри свечи)
                if highs[i] > peak_price:
                    peak_price = highs[i]

        # 3. Текущая оценка капитала (equity curve) и просадка
        current_equity = shares * closes[i] * (1.0 - slip) * (1.0 - comm) if in_pos else capital
        bh_equity = initial_capital * (closes[i] / first_close)

        if current_equity > peak_equity:
            peak_equity = current_equity
        if peak_equity > 0:
            dd_pct = (current_equity / peak_equity - 1.0) * 100.0
            if dd_pct < max_drawdown_pct:
                max_drawdown_pct = dd_pct

        equity_curve.append({
            "time": times[i],
            "strategy": round(current_equity, 2),
            "buy_hold": round(bh_equity, 2),
        })

    # Метрики
    total_return_pct = (capital / initial_capital - 1.0) * 100.0 if initial_capital > 0 else 0.0
    buy_and_hold_pct = (closes[-1] / first_close - 1.0) * 100.0
    trades_count = len(trades)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    win_rate_pct = (len(wins) / trades_count * 100.0) if trades_count > 0 else 0.0
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    if gross_loss > 0:
        profit_factor: Optional[float] = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0:
        profit_factor = 99.9
    else:
        profit_factor = 0.0

    expectancy_pct = (
        sum(t["return_pct"] for t in trades) / trades_count if trades_count > 0 else 0.0
    )
    avg_hold_bars = (
        sum(t["hold_bars"] for t in trades) / trades_count if trades_count > 0 else 0.0
    )
    avg_win_pct = sum(t["return_pct"] for t in wins) / len(wins) if wins else 0.0
    avg_loss_pct = sum(t["return_pct"] for t in losses) / len(losses) if losses else 0.0
    risk_reward_ratio = round(avg_win_pct / abs(avg_loss_pct), 2) if avg_loss_pct < 0 else 0.0

    max_loss_streak = 0
    current_streak = 0
    for t in trades:
        if t["pnl"] < 0:
            current_streak += 1
            if current_streak > max_loss_streak:
                max_loss_streak = current_streak
        else:
            current_streak = 0

    low_sample_warning = trades_count < 20

    candles = [
        {
            "time": times[i],
            "open": round(opens[i], 4),
            "high": round(highs[i], 4),
            "low": round(lows[i], 4),
            "close": round(closes[i], 4),
        }
        for i in range(n)
    ]
    volume_series = [
        {
            "time": times[i],
            "value": round(volumes[i], 0),
            "color": "rgba(34, 197, 94, 0.35)" if closes[i] >= opens[i] else "rgba(239, 68, 68, 0.35)",
        }
        for i in range(n)
    ]

    return {
        "ticker": ticker.upper(),
        "market": market.upper(),
        "currency": "RUB" if market.upper() == "MOEX" else "USD",
        "period": period,
        "tf": tf_norm,
        "is_intraday": intraday,
        "bars_count": n,
        "from_date": date_labels[0],
        "to_date": date_labels[-1],
        "metrics": {
            "total_return_pct": round(total_return_pct, 2),
            "buy_and_hold_pct": round(buy_and_hold_pct, 2),
            "win_rate_pct": round(win_rate_pct, 1),
            "trades_count": trades_count,
            "wins_count": len(wins),
            "losses_count": len(losses),
            "max_drawdown_pct": round(max_drawdown_pct, 2),
            "max_loss_streak": max_loss_streak,
            "profit_factor": profit_factor,
            "expectancy_pct": round(expectancy_pct, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "risk_reward_ratio": risk_reward_ratio,
            "low_sample_warning": low_sample_warning,
            "slippage_pct": round(max(0.0, float(slippage_pct)), 4),
            "trailing_stop_pct": round(max(0.0, float(trailing_stop_pct)), 4),
            "avg_hold_bars": round(avg_hold_bars, 1),
            "initial_capital": round(initial_capital, 2),
            "final_capital": round(capital, 2),
        },
        "candles": candles,
        "volume": volume_series,
        "ema20": _compute_ema_overlay(work, span=20, intraday=intraday),
        "markers": markers,
        "equity_curve": equity_curve,
        "trades": trades,
    }

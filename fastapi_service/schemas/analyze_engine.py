import pandas as pd
import pandas_ta as ta
import yfinance as yf
import asyncio
import inspect
import json
import math
from typing import Any, Dict, List, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor


def _normalize_conditions(strategy_config: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not strategy_config:
        return []

    conditions = strategy_config.get("conditions")
    if isinstance(conditions, list):
        return conditions

    required = {"indicator", "operator", "value"}
    if required.issubset(set(strategy_config.keys())):
        return [strategy_config]

    return []

def _indicator_cache_key(indicator: str, params: Dict[str, Any]) -> str:
    indicator = (indicator or "").strip()
    if not params:
        return indicator
    # cортировка ключей важна для стабильности хеша
    params_json = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return f"{indicator}:{params_json}"

def _series_tail_two(series: pd.Series) -> Tuple[Optional[float], Optional[float]]:
    s = series.dropna()
    if s.empty:
        return None, None
    last = float(s.iloc[-1])
    prev = float(s.iloc[-2]) if len(s) >= 2 else None
    return prev, last

def _evaluate_condition(last_prev: Tuple[Optional[float], Optional[float]], operator: str, threshold: Any) -> bool:
    prev, last = last_prev
    if last is None:
        return False

    try:
        threshold_f = float(threshold)
    except (TypeError, ValueError):
        return False

    op = (operator or "").strip().lower()

    if op == ">":
        return last > threshold_f
    if op == "<":
        return last < threshold_f
    if op == "=":
        return math.isclose(last, threshold_f, rel_tol=1e-9, abs_tol=1e-12)
    if op == "cross_up":
        # cтрогое пересечение снизу вверх
        return prev is not None and prev < threshold_f and last > threshold_f
    if op == "cross_down":
        # cтрогое пересечение сверху вниз
        return prev is not None and prev > threshold_f and last < threshold_f

    return False

def _resolve_input_series(df: pd.DataFrame, param_name: str) -> Optional[pd.Series]:
    p = (param_name or "").strip().lower()
    # маппинг возможных названий колонок
    col_map = {
        "close": ["Close", "Adj Close"],
        "adj_close": ["Adj Close", "Close"],
        "open": ["Open"],
        "high": ["High"],
        "low": ["Low"],
        "volume": ["Volume"]
    }
    
    possible_cols = col_map.get(p, [])
    for col in possible_cols:
        if col in df.columns:
            return df[col]
    return None

def _compute_indicator_series(indicator_name: str, df: pd.DataFrame, params: Dict[str, Any]) -> pd.Series:
    indicator_name = (indicator_name or "").strip()
    name_norm = indicator_name.lower()
    
    fn = getattr(ta, name_norm, None)
    if fn is None or not callable(fn):
        raise ValueError(f"Unsupported indicator: {indicator_name}")

    # подготовка аргументов
    # стратегия: пытаемся подать основные цены (close, high, low, volume) первыми позиционными аргументами,
    # так как большинство функций TA либы ожидают именно их в таком порядке.
    kwargs = dict(params)
    
    # попытка автоматически подставить серии данных, если они не переданы явно в params
    # это эвристика, так как сигнатуры в pandas_ta могут отличаться
    if 'close' not in kwargs and 'Close' in df.columns:
        # многие функции принимают close первым аргументом
        pass 

    try:
        # пробуем вызвать с явной передачей колонок, если функция их ожидает по имени
        # но надежнее всего для pandas_ta часто работает передача позиционно: fn(close, length=...)
        
        # получаем сигнатуру для анализа
        sig = inspect.signature(fn)
        final_args = []
        final_kwargs = dict(kwargs)
        
        has_positional_filled = False
        
        # простая эвристика: если первый аргумент не передан в kwargs, берем Close
        param_names = list(sig.parameters.keys())
        if param_names:
            first_param = param_names[0]
            # если первый параметр не передан явно и он похож на цену
            if first_param not in final_kwargs:
                series = _resolve_input_series(df, first_param)
                if series is not None:
                    # передаем как позиционный аргумент (часто требуется для TA)
                    final_args.append(series)
                    has_positional_filled = True
        
        # добавляем остальные параметры из config
        out = fn(*final_args, **final_kwargs)
        
    except TypeError as e:
        # Фолбэк: пробуем передать Close явно первым аргументом
        if "Close" in df.columns:
            try:
                out = fn(df["Close"], **params)
            except Exception:
                raise ValueError(f"Failed to compute {indicator_name}: {str(e)}")
        elif "Adj Close" in df.columns:
            try:
                out = fn(df["Adj Close"], **params)
            except Exception:
                raise ValueError(f"Failed to compute {indicator_name}: {str(e)}")
        else:
            raise ValueError(f"No price data found for {indicator_name}")

    # нормализация вывода (Series или DataFrame)
    if isinstance(out, pd.DataFrame):
        # возвращаем первую колонку, обычно это сам индикатор
        return out.iloc[:, 0]
    if isinstance(out, pd.Series):
        return out
    if isinstance(out, (list, tuple)) and len(out) > 0:
        item = out[0]
        if isinstance(item, pd.DataFrame):
            return item.iloc[:, 0]
        if isinstance(item, pd.Series):
            return item
            
    raise ValueError(f"Unsupported indicator output format for {indicator_name}")

def _fetch_ohlc_sync(ticker: str) -> pd.DataFrame:
    """Синхронная функция загрузки, будет вызвана в потоке."""
    try:
        df = yf.download(
            ticker,
            period="6mo",
            interval="1d",
            progress=False,
            threads=False,
            auto_adjust=False,
            timeout=10
        )
        
        if df is None or df.empty:
            return pd.DataFrame()

        # обработка MultiIndex колонок (частая проблема yfinance)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(-1)
        
        # убеждаемся, что есть нужные колонки
        required_cols = {"Open", "High", "Low", "Close", "Volume"}
        if not required_cols.issubset(df.columns):
            return pd.DataFrame()

        return df.dropna(how="all")
    except Exception:
        return pd.DataFrame()

async def analyze_tickers_async(tickers: List[str], strategy_config: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
    conditions = _normalize_conditions(strategy_config)
    results: List[Dict[str, Any]] = []
    matched: List[str] = []

    # используем пул потоков для неблокирующего IO
    loop = asyncio.get_event_loop()
    executor = ThreadPoolExecutor(max_workers=5)

    for ticker in tickers:
        # загрузка данных в отдельном потоке
        df = await loop.run_in_executor(executor, _fetch_ohlc_sync, ticker)
        
        if df.empty or len(df) < 2:
            results.append({"ticker": ticker, "matched": False, "indicators": {}, "error": "No data"})
            continue

        indicators: Dict[str, Any] = {}
        indicator_series_cache: Dict[str, pd.Series] = {}
        all_ok = True
        error_msg = None

        for cond in conditions:
            indicator = cond.get("indicator")
            operator = cond.get("operator")
            value = cond.get("value")
            params = cond.get("params") or {}

            if not indicator or operator is None:
                all_ok = False
                continue

            cache_key = _indicator_cache_key(str(indicator), params)
            
            try:
                series = indicator_series_cache.get(cache_key)
                if series is None:
                    # вычисление тоже лучше вынести в поток, если оно тяжелое, но для простоты оставим здесь
                    # или можно обернуть в run_in_executor, если вычисления сложные
                    series = _compute_indicator_series(str(indicator), df, params)
                    indicator_series_cache[cache_key] = series

                prev, last = _series_tail_two(series)
                indicators[cache_key] = {"prev": prev, "last": last}
                
                ok = _evaluate_condition((prev, last), str(operator), value)
                if not ok:
                    all_ok = False
                    # можно прервать цикл early exit, если нужно оптимизировать
                    # break 
            except Exception as e:
                indicators[cache_key] = {"prev": None, "last": None, "error": str(e)}
                all_ok = False
                error_msg = str(e)
                # продолжаем проверять другие условия или ломаем? Обычно ломаем для этого тикера
                # break 

        result_entry = {"ticker": ticker, "matched": all_ok, "indicators": indicators}
        if error_msg:
            result_entry["error"] = error_msg
            
        results.append(result_entry)
        if all_ok:
            matched.append(ticker)

    return matched, results

from fastapi import FastAPI, Depends, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from auth.service import verify_internal_key
from data.providers import (
    TF_MAP,
    YahooProvider,
    get_market_data_service,
    normalize_market,
)
from schemas.schemas import AnalyzeRequest, AnalyzeResponse, BacktestRequest, BatchBacktestRequest, TickerResult
from worker import run_analysis_task
from celery.result import AsyncResult
from logger import setup_logging, get_logger
import yfinance as yf
import pandas as pd
import math
import asyncio
import concurrent.futures
import json
import os
import redis

setup_logging()
logger = get_logger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000", "http://django:8000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# ── Redis-клиент для кэша ────────────────────────────────────────────────────
_redis_client = None


def get_redis():
    global _redis_client
    if _redis_client is None:
        url = os.getenv("REDIS_URL", "redis://redis:6379/0")
        _redis_client = redis.from_url(url, decode_responses=True)
    return _redis_client


def _df_to_chart_payload(df: pd.DataFrame, ticker: str, market: str, tf: str, is_intraday: bool) -> dict:
    """Конвертирует OHLCV DataFrame в формат Lightweight Charts."""
    candles, volume = [], []
    for idx, row in df.iterrows():
        try:
            if is_intraday or tf == "4h":
                time_val = int(pd.Timestamp(idx).timestamp())
            else:
                time_val = str(idx.date()) if hasattr(idx, "date") else str(idx)

            o = float(row.get("Open", row.get("open", 0)) or 0)
            h = float(row.get("High", row.get("high", 0)) or 0)
            l = float(row.get("Low", row.get("low", 0)) or 0)
            c = float(row.get("Close", row.get("close", 0)) or 0)
            v = float(row.get("Volume", row.get("volume", 0)) or 0)

            if any(math.isnan(x) for x in [o, h, l, c]):
                continue

            candles.append({
                "time": time_val,
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(c, 4),
            })
            volume.append({
                "time": time_val,
                "value": round(v, 0),
                "color": "#22c55e" if c >= o else "#ef4444",
            })
        except Exception:
            continue

    return {
        "ticker": ticker.upper(),
        "market": market,
        "currency": "RUB" if market == "MOEX" else "USD",
        "tf": tf,
        "candles": candles,
        "volume": volume,
    }


@app.post("/analyze/")
async def analyze(request: AnalyzeRequest, _=Depends(verify_internal_key)):
    """Ставит задачу на анализ в очередь Celery. Возвращает task_id."""
    logger.info(
        "Запуск анализа: %d тикеров (market=%s), стратегия: %s",
        len(request.tickers),
        request.market,
        list(request.strategy_config.keys())[:2],
    )
    task = run_analysis_task.delay(
        request.tickers,
        request.strategy_config,
        request.market,
        request.ticker_markets,
    )
    logger.debug("Задача создана: task_id=%s", task.id)
    return {"task_id": task.id, "status": "pending"}


@app.get("/analyze/status/{task_id}")
async def analyze_status(task_id: str, _=Depends(verify_internal_key)):
    """Возвращает статус задачи из Celery. Если задача готова, возвращает результат."""
    task_result = AsyncResult(task_id)
    if task_result.ready():
        if task_result.successful():
            result = task_result.result
            matched = result.get("matched", [])
            logger.info("Анализ завершён task_id=%s: найдено %d тикеров", task_id, len(matched))
            detail_models = [TickerResult(**d) for d in result.get("details", [])]
            return {
                "status": "completed",
                "result": AnalyzeResponse(
                    matched=matched,
                    details=detail_models,
                ).dict(),
            }
        else:
            logger.error("Задача task_id=%s завершилась с ошибкой: %s", task_id, task_result.result)
            return {"status": "failed", "error": str(task_result.result)}
    return {"status": "pending"}


@app.get("/chart-data/{ticker}")
async def chart_data(
    ticker: str,
    tf: str = Query(default="1d", description="Таймфрейм: 5m, 30m, 1h, 4h, 1d, 1w, 1mo"),
    market: str = Query(default="US", description="Биржа: MOEX или US"),
    period: str = Query(default=None),
    interval: str = Query(default=None),
):
    """
    OHLCV данные для Lightweight Charts.
    Поддерживает MOEX (через MOEX ISS API) и US (через Yahoo Finance).
    Кэшируется в Redis по ключу биржи/тикера/таймфрейма.
    """
    mkt = normalize_market(market, default="US")
    tf = tf.lower()
    if tf not in TF_MAP:
        tf = "1d"

    yf_period, yf_interval, ttl = TF_MAP[tf]
    is_intraday = yf_interval not in ("1d", "1wk", "1mo")

    cache_key = (
        f"chart:MOEX:{ticker.upper()}:{tf}"
        if mkt == "MOEX"
        else f"chart:{ticker.upper()}:{tf}"
    )

    # 1. Пробуем отдать из кэша
    try:
        cached = get_redis().get(cache_key)
        if cached:
            data = json.loads(cached)
            data.setdefault("market", mkt)
            data.setdefault("currency", "RUB" if mkt == "MOEX" else "USD")
            return data
    except Exception:
        pass

    loop = asyncio.get_running_loop()

    # 2. Загружаем данные выбранного рынка
    if mkt == "MOEX":
        try:
            service = get_market_data_service()
            df = await loop.run_in_executor(
                None,
                lambda: service.get_ohlcv(ticker.upper(), market="MOEX", period=yf_period, tf=tf),
            )
        except Exception as e:
            logger.error("Ошибка загрузки MOEX %s tf=%s: %s", ticker, tf, e)
            return {
                "error": str(e),
                "market": "MOEX",
                "currency": "RUB",
                "candles": [],
                "volume": [],
            }

        if df is None or df.empty:
            logger.warning("Нет данных MOEX для %s tf=%s", ticker, tf)
            return {
                "error": "No data",
                "market": "MOEX",
                "currency": "RUB",
                "candles": [],
                "volume": [],
            }

        result = _df_to_chart_payload(df, ticker, "MOEX", tf, is_intraday)
    else:
        def _download_yahoo():
            with YahooProvider._semaphore:
                return yf.download(
                    ticker,
                    period=yf_period,
                    interval=yf_interval,
                    progress=False,
                    threads=False,
                    auto_adjust=True,
                )

        try:
            df = await loop.run_in_executor(None, _download_yahoo)
        except Exception as e:
            logger.error("Ошибка загрузки данных %s tf=%s: %s", ticker, tf, e)
            return {
                "error": str(e),
                "market": "US",
                "currency": "USD",
                "candles": [],
                "volume": [],
            }

        if df is None or df.empty:
            logger.warning("Нет данных для %s tf=%s", ticker, tf)
            return {
                "error": "No data",
                "market": "US",
                "currency": "USD",
                "candles": [],
                "volume": [],
            }

        if hasattr(df.columns, "get_level_values"):
            df.columns = df.columns.get_level_values(0)

        if tf == "4h":
            df = df.resample("4h").agg({
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum",
            }).dropna(subset=["Close"])

        result = _df_to_chart_payload(df, ticker, "US", tf, is_intraday)

    # 3. Сохраняем в Redis
    try:
        get_redis().setex(cache_key, ttl, json.dumps(result))
    except Exception:
        pass

    return result


@app.get("/stock-info/{ticker}")
async def stock_info(
    ticker: str,
    market: str = Query(default="US", description="Биржа: MOEX или US"),
):
    """
    Возвращает информацию об акции с MOEX ISS API или Yahoo Finance.
    Кэшируется в Redis (5 мин для MOEX, 10 мин для US).
    """
    mkt = normalize_market(market, default="US")
    sym = ticker.strip().upper()
    loop = asyncio.get_running_loop()

    if mkt == "MOEX":
        try:
            service = get_market_data_service()
            return await asyncio.wait_for(
                loop.run_in_executor(None, lambda: service.get_stock_info(sym, market="MOEX")),
                timeout=15.0,
            )
        except LookupError:
            raise HTTPException(status_code=404, detail=f"Тикер «{sym}» не найден на MOEX")
        except asyncio.TimeoutError:
            raise HTTPException(status_code=504, detail="Превышено время ожидания данных от MOEX ISS")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    cache_key = f"stockinfo:US:{sym}"
    try:
        cached = get_redis().get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:
        pass

    def _fetch_info():
        with YahooProvider._semaphore:
            t = yf.Ticker(sym)
            return t.info

    try:
        with concurrent.futures.ThreadPoolExecutor() as pool:
            info = await asyncio.wait_for(
                loop.run_in_executor(pool, _fetch_info),
                timeout=20.0,
            )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Превышено время ожидания данных от Yahoo Finance")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    if not info or (not info.get("symbol") and not info.get("shortName")):
        raise HTTPException(status_code=404, detail="Тикер не найден")

    def safe(v, default="—"):
        if v is None or v == "":
            return default
        return v

    def fmt_num(v):
        if v is None:
            return "—"
        if isinstance(v, (int, float)):
            if v >= 1_000_000_000_000:
                return f"{v / 1_000_000_000_000:.2f} трлн"
            if v >= 1_000_000_000:
                return f"{v / 1_000_000_000:.2f} млрд"
            if v >= 1_000_000:
                return f"{v / 1_000_000:.2f} млн"
        return str(v)

    SECTOR_MAP = {
        "Technology": "Технологии",
        "Financial Services": "Финансы",
        "Healthcare": "Здравоохранение",
        "Consumer Cyclical": "Потребительский (цикл.)",
        "Consumer Defensive": "Потребительский (защ.)",
        "Industrials": "Промышленность",
        "Communication Services": "Телекоммуникации",
        "Energy": "Энергетика",
        "Utilities": "Коммунальные услуги",
        "Real Estate": "Недвижимость",
        "Basic Materials": "Сырьё и материалы",
    }

    price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")

    payload = {
        "market": "US",
        "symbol": safe(info.get("symbol"), sym),
        "name": safe(info.get("longName") or info.get("shortName"), sym),
        "sector": SECTOR_MAP.get(info.get("sector", ""), safe(info.get("sector"))),
        "industry": safe(info.get("industry")),
        "country": safe(info.get("country")),
        "currency": safe(info.get("currency"), "USD"),
        "exchange": safe(info.get("exchange")),
        "website": safe(info.get("website")),
        "description": safe(info.get("longBusinessSummary")),
        "price": price,
        "previous_close": safe(info.get("previousClose")),
        "open": safe(info.get("open")),
        "day_low": safe(info.get("dayLow")),
        "day_high": safe(info.get("dayHigh")),
        "week_52_low": safe(info.get("fiftyTwoWeekLow")),
        "week_52_high": safe(info.get("fiftyTwoWeekHigh")),
        "volume": fmt_num(info.get("volume")),
        "avg_volume": fmt_num(info.get("averageVolume")),
        "market_cap": fmt_num(info.get("marketCap")),
        "enterprise_value": fmt_num(info.get("enterpriseValue")),
        "pe_ratio": safe(info.get("trailingPE")),
        "forward_pe": safe(info.get("forwardPE")),
        "peg_ratio": safe(info.get("trailingPegRatio")),
        "ps_ratio": safe(info.get("priceToSalesTrailing12Months")),
        "pb_ratio": safe(info.get("priceToBook")),
        "ev_ebitda": safe(info.get("enterpriseToEbitda")),
        "revenue": fmt_num(info.get("totalRevenue")),
        "gross_profit": fmt_num(info.get("grossProfits")),
        "ebitda": fmt_num(info.get("ebitda")),
        "net_income": fmt_num(info.get("netIncomeToCommon")),
        "eps": safe(info.get("trailingEps")),
        "earnings_growth": safe(info.get("earningsGrowth")),
        "revenue_growth": safe(info.get("revenueGrowth")),
        "dividend_rate": safe(info.get("dividendRate")),
        "dividend_yield": f"{round(info.get('dividendYield', 0) * 100, 2)}%" if info.get("dividendYield") else "—",
        "payout_ratio": safe(info.get("payoutRatio")),
        "profit_margin": f"{round(info.get('profitMargins', 0) * 100, 2)}%" if info.get("profitMargins") else "—",
        "gross_margin": f"{round(info.get('grossMargins', 0) * 100, 2)}%" if info.get("grossMargins") else "—",
        "operating_margin": f"{round(info.get('operatingMargins', 0) * 100, 2)}%" if info.get("operatingMargins") else "—",
        "roe": f"{round(info.get('returnOnEquity', 0) * 100, 2)}%" if info.get("returnOnEquity") else "—",
        "roa": f"{round(info.get('returnOnAssets', 0) * 100, 2)}%" if info.get("returnOnAssets") else "—",
        "total_cash": fmt_num(info.get("totalCash")),
        "total_debt": fmt_num(info.get("totalDebt")),
        "debt_to_equity": safe(info.get("debtToEquity")),
        "current_ratio": safe(info.get("currentRatio")),
        "beta": safe(info.get("beta")),
        "shares_outstanding": fmt_num(info.get("sharesOutstanding")),
        "held_by_insiders": f"{round(info.get('heldPercentInsiders', 0) * 100, 2)}%" if info.get("heldPercentInsiders") else "—",
        "held_by_institutions": f"{round(info.get('heldPercentInstitutions', 0) * 100, 2)}%" if info.get("heldPercentInstitutions") else "—",
        "recommendation": safe(info.get("recommendationKey")),
        "target_price": safe(info.get("targetMeanPrice")),
        "analyst_count": safe(info.get("numberOfAnalystOpinions")),
    }

    try:
        get_redis().setex(cache_key, 600, json.dumps(payload))
    except Exception:
        pass

    return payload


@app.get("/validate-ticker/{ticker}")
async def validate_ticker(
    ticker: str,
    market: str = Query(default="MOEX", description="Биржа: MOEX или US"),
):
    """Проверяет существование тикера на выбранной бирже."""
    mkt = normalize_market(market, default="MOEX")
    sym = ticker.strip().upper()
    loop = asyncio.get_running_loop()
    service = get_market_data_service()
    try:
        valid = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: service.validate_ticker(sym, market=mkt)),
            timeout=10.0,
        )
    except Exception as e:
        logger.warning("Ошибка валидации тикера %s (%s): %s", sym, mkt, e)
        return {"ticker": sym, "market": mkt, "valid": True, "warning": str(e)}
    return {"ticker": sym, "market": mkt, "valid": bool(valid)}


@app.post("/analyze-one/")
async def analyze_one(request: dict, _=Depends(verify_internal_key)):
    """Анализирует один тикер по стратегии. Используется на странице акции."""
    ticker = request.get("ticker")
    strategy_config = request.get("strategy_config")
    market = normalize_market(request.get("market"), default="US")
    if not ticker or not strategy_config:
        raise HTTPException(status_code=400, detail="ticker и strategy_config обязательны")

    from schemas.analyze_engine import analyze_tickers_async
    matched, details = await analyze_tickers_async([ticker], strategy_config, default_market=market)
    return {"matched": matched, "details": details}


@app.post("/backtest/")
async def backtest(request: BacktestRequest, _=Depends(verify_internal_key)):
    """Выполняет честный исторический бэктест стратегии по одному тикеру."""
    sym = request.ticker.strip().upper()
    mkt = normalize_market(request.market, default="MOEX")
    allowed_periods = {"1y", "2y", "3y", "5y"}
    period = request.period if request.period in allowed_periods else "3y"
    allowed_tfs = {"1h", "4h", "1d", "1w"}
    tf = (request.tf or "1d").strip().lower()
    if tf not in allowed_tfs:
        tf = "1d"
    # Ограничиваем глубину истории для внутридневных ТФ (лимиты бесплатных API)
    if tf == "1h" and period not in ("1y",):
        period = "1y"
    elif tf == "4h" and period in ("3y", "5y"):
        period = "2y"

    if not sym:
        raise HTTPException(status_code=400, detail="Укажите тикер")

    loop = asyncio.get_running_loop()
    service = get_market_data_service()

    try:
        df = await asyncio.wait_for(
            loop.run_in_executor(
                None,
                lambda: service.get_ohlcv(sym, market=mkt, period=period, tf=tf),
            ),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Превышено время ожидания данных от биржи")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка загрузки данных: {e}")

    if df is None or df.empty:
        raise HTTPException(status_code=404, detail=f"Нет исторических данных для {sym} ({mkt})")

    from schemas.backtest_engine import run_backtest

    try:
        import time as _t
        t0 = _t.perf_counter()
        result = await loop.run_in_executor(
            None,
            lambda: run_backtest(
                df=df,
                strategy_config=request.strategy_config,
                ticker=sym,
                market=mkt,
                period=period,
                tf=tf,
                take_profit_pct=request.take_profit_pct,
                stop_loss_pct=request.stop_loss_pct,
                trailing_stop_pct=request.trailing_stop_pct,
                max_hold_bars=request.max_hold_bars,
                commission_pct=request.commission_pct,
                slippage_pct=request.slippage_pct,
                initial_capital=request.initial_capital,
            ),
        )
        from datetime import datetime, timezone
        service.cache.incr_daily_metric("backtest_runs")
        service.cache.push_ops_event({
            "ts": datetime.now(timezone.utc).strftime("%d.%m %H:%M:%S"),
            "type": "backtest",
            "target": sym,
            "market": mkt,
            "tf": tf,
            "period": period,
            "trades": result["metrics"]["trades_count"],
            "elapsed_ms": int((_t.perf_counter() - t0) * 1000),
        })
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Ошибка бэктеста %s (%s): %s", sym, mkt, e)
        raise HTTPException(status_code=500, detail=f"Ошибка расчёта бэктеста: {e}")

    return result


@app.post("/backtest-batch/")
async def backtest_batch(request: BatchBacktestRequest, _=Depends(verify_internal_key)):
    """Пакетный бэктест стратегии по списку тикеров (равные доли капитала, общий Redis-кэш)."""
    import time as _time

    t0 = _time.perf_counter()
    raw_tickers = []
    seen = set()
    for t in (request.tickers or []):
        sym = (t or "").strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            raw_tickers.append(sym)
        if len(raw_tickers) >= 30:
            break

    if not raw_tickers:
        raise HTTPException(status_code=400, detail="Список тикеров пуст")

    allowed_periods = {"1y", "2y", "3y", "5y"}
    period = request.period if request.period in allowed_periods else "3y"
    allowed_tfs = {"1h", "4h", "1d", "1w"}
    tf = (request.tf or "1d").strip().lower()
    if tf not in allowed_tfs:
        tf = "1d"
    if tf == "1h" and period != "1y":
        period = "1y"
    elif tf == "4h" and period in ("3y", "5y"):
        period = "2y"

    market_map = {(k or "").strip().upper(): (v or "").strip().upper() for k, v in (request.ticker_markets or {}).items()}
    loop = asyncio.get_running_loop()
    service = get_market_data_service()
    sem = asyncio.Semaphore(5)

    from schemas.backtest_engine import run_backtest

    async def _run_one(sym: str):
        mkt = normalize_market(market_map.get(sym), default="MOEX")
        async with sem:
            try:
                df = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        lambda: service.get_ohlcv(sym, market=mkt, period=period, tf=tf),
                    ),
                    timeout=18.0,
                )
            except Exception as e:
                return {"ok": False, "ticker": sym, "market": mkt, "error": str(e)}

            if df is None or df.empty or len(df) < 5:
                return {"ok": False, "ticker": sym, "market": mkt, "error": "Недостаточно данных"}

            try:
                res = await loop.run_in_executor(
                    None,
                    lambda: run_backtest(
                        df=df,
                        strategy_config=request.strategy_config,
                        ticker=sym,
                        market=mkt,
                        period=period,
                        tf=tf,
                        take_profit_pct=request.take_profit_pct,
                        stop_loss_pct=request.stop_loss_pct,
                        trailing_stop_pct=request.trailing_stop_pct,
                        max_hold_bars=request.max_hold_bars,
                        commission_pct=request.commission_pct,
                        slippage_pct=request.slippage_pct,
                        initial_capital=100000.0,
                    ),
                )
                m = res["metrics"]
                return {
                    "ok": True,
                    "ticker": sym,
                    "market": mkt,
                    "currency": res["currency"],
                    "bars_count": res["bars_count"],
                    "total_return_pct": m["total_return_pct"],
                    "buy_and_hold_pct": m["buy_and_hold_pct"],
                    "diff_pct": round(m["total_return_pct"] - m["buy_and_hold_pct"], 2),
                    "win_rate_pct": m["win_rate_pct"],
                    "max_drawdown_pct": m["max_drawdown_pct"],
                    "max_loss_streak": m["max_loss_streak"],
                    "trades_count": m["trades_count"],
                    "profit_factor": m["profit_factor"],
                    "risk_reward_ratio": m["risk_reward_ratio"],
                    "avg_hold_bars": m["avg_hold_bars"],
                }
            except Exception as e:
                return {"ok": False, "ticker": sym, "market": mkt, "error": str(e)}

    raw_results = await asyncio.gather(*[_run_one(s) for s in raw_tickers])
    results = [r for r in raw_results if r.get("ok")]
    errors = [{"ticker": r["ticker"], "market": r["market"], "error": r["error"]} for r in raw_results if not r.get("ok")]

    # Сортируем от лучшей доходности к худшей
    results.sort(key=lambda x: x["total_return_pct"], reverse=True)

    initial_capital = float(request.initial_capital or 100000.0)
    tested_count = len(results)
    if tested_count > 0:
        avg_ret = sum(r["total_return_pct"] for r in results) / tested_count
        avg_bh = sum(r["buy_and_hold_pct"] for r in results) / tested_count
        avg_wr = sum(r["win_rate_pct"] for r in results) / tested_count
        avg_dd = sum(r["max_drawdown_pct"] for r in results) / tested_count
        total_trades = sum(r["trades_count"] for r in results)
        max_loss_streak = max((r["max_loss_streak"] for r in results), default=0)
        profitable_count = sum(1 for r in results if r["total_return_pct"] > 0)
        beat_bh_count = sum(1 for r in results if r["total_return_pct"] >= r["buy_and_hold_pct"])
        final_capital = initial_capital * (1.0 + avg_ret / 100.0)
        bh_final_capital = initial_capital * (1.0 + avg_bh / 100.0)
        markets_present = sorted({r["market"] for r in results})
    else:
        avg_ret = avg_bh = avg_wr = avg_dd = 0.0
        total_trades = max_loss_streak = profitable_count = beat_bh_count = 0
        final_capital = bh_final_capital = initial_capital
        markets_present = []

    elapsed_ms = int((_time.perf_counter() - t0) * 1000)

    from datetime import datetime, timezone
    service.cache.incr_daily_metric("batch_runs")
    service.cache.push_ops_event({
        "ts": datetime.now(timezone.utc).strftime("%d.%m %H:%M:%S"),
        "type": "batch",
        "target": f"{tested_count} тик.",
        "market": "/".join(markets_present) if markets_present else "—",
        "tf": tf,
        "period": period,
        "trades": total_trades,
        "elapsed_ms": elapsed_ms,
    })

    return {
        "period": period,
        "tf": tf,
        "markets_present": markets_present,
        "mixed_currencies": len(markets_present) > 1,
        "summary": {
            "tested_count": tested_count,
            "failed_count": len(errors),
            "profitable_count": profitable_count,
            "beat_bh_count": beat_bh_count,
            "avg_return_pct": round(avg_ret, 2),
            "avg_buy_hold_pct": round(avg_bh, 2),
            "avg_diff_pct": round(avg_ret - avg_bh, 2),
            "avg_win_rate_pct": round(avg_wr, 1),
            "avg_drawdown_pct": round(avg_dd, 2),
            "max_loss_streak": max_loss_streak,
            "low_sample_warning": total_trades < 20,
            "slippage_pct": round(max(0.0, float(request.slippage_pct)), 4),
            "total_trades": total_trades,
            "initial_capital": round(initial_capital, 2),
            "final_capital": round(final_capital, 2),
            "bh_final_capital": round(bh_final_capital, 2),
            "elapsed_ms": elapsed_ms,
        },
        "results": results,
        "errors": errors,
    }


@app.get("/ops-stats/")
async def ops_stats(_=Depends(verify_internal_key)):
    """Внутренняя сводка нагрузки API и последних запусков для страницы администратора."""
    service = get_market_data_service()
    return service.cache.get_ops_summary(days=7)

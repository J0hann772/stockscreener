from fastapi import FastAPI, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from auth.service import verify_internal_key
from schemas.schemas import AnalyzeRequest, AnalyzeResponse, TickerResult
from worker import run_analysis_task
from celery.result import AsyncResult
import yfinance as yf
import math

app = FastAPI()

# CORSMiddleware нужен чтобы Django-фронтенд мог запрашивать данные у FastAPI
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000", "http://django:8000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.post("/analyze/")
async def analyze(request: AnalyzeRequest, _=Depends(verify_internal_key)):
    """Ставит задачу на анализ в очередь Celery. Возвращает task_id."""
    task = run_analysis_task.delay(request.tickers, request.strategy_config)
    return {"task_id": task.id, "status": "pending"}


@app.get("/analyze/status/{task_id}")
async def analyze_status(task_id: str, _=Depends(verify_internal_key)):
    """Возвращает статус задачи из Celery. Если задача готова, возвращает результат."""
    task_result = AsyncResult(task_id)
    if task_result.ready():
        if task_result.successful():
            result = task_result.result
            detail_models = [TickerResult(**d) for d in result.get("details", [])]
            return {
                "status": "completed",
                "result": AnalyzeResponse(
                    matched=result.get("matched", []),
                    details=detail_models,
                ).dict(),
            }
        else:
            return {"status": "failed", "error": str(task_result.result)}
    return {"status": "pending"}


@app.get("/chart-data/{ticker}")
async def chart_data(
    ticker: str,
    period: str = Query(default="1y", description="Период: 1mo, 3mo, 6mo, 1y, 2y"),
    interval: str = Query(default="1d", description="Интервал: 1d, 1wk, 60m, 15m"),
):
    """
    Возвращает OHLCV данные для тикера в формате Lightweight Charts.
    
    Открытый endpoint (без авторизации) — данные публичны.
    Django-фронтенд запрашивает их из браузера напрямую.
    """
    try:
        df = yf.download(
            ticker,
            period=period,
            interval=interval,
            progress=False,
            threads=False,
            auto_adjust=True,
        )
    except Exception as e:
        return {"error": str(e), "candles": [], "volume": []}

    if df is None or df.empty:
        return {"error": "No data", "candles": [], "volume": []}

    # Нормализуем MultiIndex если есть
    if hasattr(df.columns, "get_level_values"):
        df.columns = df.columns.get_level_values(0)

    candles = []
    volume = []

    for idx, row in df.iterrows():
        try:
            # Дата → строка YYYY-MM-DD (для дневных) или UNIX timestamp (для интрадей)
            if hasattr(idx, "date"):
                time_val = str(idx.date())
            else:
                time_val = str(idx)

            o = float(row.get("Open", row.get("open", 0)) or 0)
            h = float(row.get("High", row.get("high", 0)) or 0)
            l = float(row.get("Low", row.get("low", 0)) or 0)
            c = float(row.get("Close", row.get("close", 0)) or 0)
            v = float(row.get("Volume", row.get("volume", 0)) or 0)

            # Пропускаем строки с NaN
            if any(math.isnan(x) for x in [o, h, l, c]):
                continue

            candles.append({"time": time_val, "open": round(o, 4), "high": round(h, 4),
                            "low": round(l, 4), "close": round(c, 4)})
            volume.append({"time": time_val, "value": round(v, 0),
                           "color": "#22c55e" if c >= o else "#ef4444"})
        except Exception:
            continue

    return {"ticker": ticker, "candles": candles, "volume": volume}
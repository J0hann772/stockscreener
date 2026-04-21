from fastapi import FastAPI, Depends, HTTPException
from auth.service import verify_internal_key
from schemas.schemas import AnalyzeRequest, AnalyzeResponse, TickerResult
from worker import run_analysis_task
from celery.result import AsyncResult

app = FastAPI()

@app.post("/analyze/")
async def analyze(request: AnalyzeRequest, _=Depends(verify_internal_key)):
    """
    Ставит задачу на анализ в очередь Celery.
    Возвращает task_id.
    """
    task = run_analysis_task.delay(request.tickers, request.strategy_config)
    return {"task_id": task.id, "status": "pending"}

@app.get("/analyze/status/{task_id}")
async def analyze_status(task_id: str, _=Depends(verify_internal_key)):
    """
    Возвращает статус задачи из Celery.
    Если задача готова, возвращает результат.
    """
    task_result = AsyncResult(task_id)
    if task_result.ready():
        if task_result.successful():
            result = task_result.result
            detail_models = [TickerResult(**d) for d in result.get("details", [])]
            return {"status": "completed", "result": AnalyzeResponse(matched=result.get("matched", []), details=detail_models).dict()}
        else:
            return {"status": "failed", "error": str(task_result.result)}
    return {"status": "pending"}
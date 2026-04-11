from fastapi import FastAPI

app = FastAPI(title="Stock Screener API", version="0.1.0")

@app.get("/")
def root():
    return {"message": "Stock Screener API is working"}

@app.get("/stocks")
def get_stocks():
    return {"stocks": ["AAPL", "GOOGL", "MSFT"]}
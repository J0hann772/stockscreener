"""
Единый слой провайдеров рыночных данных (MOEX ISS API + Yahoo Finance US).

Обеспечивает:
- Нормализацию OHLCV DataFrame (Open/High/Low/Close/Volume, DatetimeIndex).
- Общий Redis-кэш для анализа, графиков, информации об акциях и валидации тикеров.
- Ограничение параллельных запросов к Yahoo Finance (Semaphore).
- Верифицированный HTTPS к MOEX ISS API с сертификатом Минцифры РФ (SSL_CERT_FILE).
"""
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

import httpx
import pandas as pd
import yfinance as yf

from .cache import RedisCache

logger = logging.getLogger(__name__)

SUPPORTED_MARKETS = ("MOEX", "US")

MOEX_TOP_20: List[str] = [
    "SBER", "GAZP", "LKOH", "YDEX", "T",
    "ROSN", "NVTK", "GMKN", "PLZL", "TATN",
    "SNGS", "CHMF", "NLMK", "MTSS", "MAGN",
    "ALRS", "AFLT", "MOEX", "VTBR", "HEAD",
]

MOEX_ISS_BASE = "https://iss.moex.com/iss"
MOEX_SECURITIES_CACHE_KEY = "moex:tqbr:securities"
MOEX_SECURITIES_CACHE_TTL = 21600  # 6 часов

# tf_id -> (yfinance period, yfinance interval, TTL кэша в секундах)
TF_MAP: Dict[str, Tuple[str, str, int]] = {
    "5m":  ("7d",  "5m",  300),
    "30m": ("60d", "30m", 600),
    "1h":  ("2y",  "1h",  1800),
    "4h":  ("2y",  "1h",  3600),
    "1d":  ("5y",  "1d",  3600),
    "1w":  ("10y", "1wk", 86400),
    "1mo": ("max", "1mo", 86400),
}

TF_CACHE_TTL: Dict[str, int] = {tf: vals[2] for tf, vals in TF_MAP.items()}

# tf_id -> (MOEX ISS interval, lookback_days or None для расчёта из period, resample_rule)
MOEX_TF_MAP: Dict[str, Tuple[int, Optional[int], Optional[str]]] = {
    "5m":  (1,  5,    "5min"),
    "30m": (10, 30,   "30min"),
    "1h":  (60, 180,  None),
    "4h":  (60, 365,  "4h"),
    "1d":  (24, None, None),
    "1w":  (7,  3650, None),
    "1mo": (31, 7300, None),
}

PERIOD_DAYS: Dict[str, int] = {
    "1mo": 40,
    "3mo": 100,
    "6mo": 200,
    "1y": 380,
    "12mo": 380,
    "2y": 760,
    "3y": 1120,
    "5y": 1850,
    "max": 3650,
}

MOEX_SECTOR_MAP: Dict[str, str] = {
    "SBER": "Банки и финансы", "SBERP": "Банки и финансы", "T": "Банки и финансы",
    "VTBR": "Банки и финансы", "BSPB": "Банки и финансы", "CBOM": "Банки и финансы",
    "MOEX": "Финансовая инфраструктура",
    "GAZP": "Нефть и газ", "LKOH": "Нефть и газ", "ROSN": "Нефть и газ",
    "NVTK": "Нефть и газ", "TATN": "Нефть и газ", "TATNP": "Нефть и газ",
    "SNGS": "Нефть и газ", "SNGSP": "Нефть и газ", "SIBN": "Нефть и газ",
    "YDEX": "IT и интернет", "HEAD": "IT и интернет", "POSI": "IT и интернет",
    "VKCO": "IT и интернет", "OZON": "IT и интернет", "ASTR": "IT и интернет",
    "GMKN": "Металлы и добыча", "PLZL": "Металлы и добыча", "CHMF": "Металлы и добыча",
    "NLMK": "Металлы и добыча", "MAGN": "Металлы и добыча", "ALRS": "Металлы и добыча",
    "RUAL": "Металлы и добыча", "UGLD": "Металлы и добыча",
    "MTSS": "Телекоммуникации", "RTKM": "Телекоммуникации",
    "AFLT": "Транспорт", "FLOT": "Транспорт", "FESH": "Транспорт",
    "MGNT": "Ритейл", "X5": "Ритейл", "FIVE": "Ритейл", "FIXP": "Ритейл",
    "PHOR": "Химия и удобрения", "IRAO": "Электроэнергетика", "HYDR": "Электроэнергетика",
    "PIKK": "Девелопмент", "SMLT": "Девелопмент", "AFKS": "Инвестиционный холдинг",
}

SECTOR_MAP_US = {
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


def safe_val(v: Any, default: str = "—") -> Any:
    if v is None or v == "":
        return default
    return v


def fmt_num(v: Any) -> str:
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
    return str(v)


def normalize_market(market: Optional[str], default: str = "US") -> str:
    """Нормализует код биржи в MOEX или US."""
    if not market:
        return default if default in SUPPORTED_MARKETS else "US"
    m = str(market).strip().upper()
    if m in SUPPORTED_MARKETS:
        return m
    return default if default in SUPPORTED_MARKETS else "US"


def parse_ticker(raw: str, default_market: str = "US") -> Tuple[str, str]:
    """
    Разбирает строку вида 'MOEX:SBER', 'US:AAPL' или 'SBER'.

    Returns:
        Tuple[market, symbol] в верхнем регистре.
    """
    value = (raw or "").strip().upper()
    if ":" in value:
        prefix, sym = value.split(":", 1)
        if prefix in SUPPORTED_MARKETS and sym.strip():
            return prefix, sym.strip()
    return normalize_market(default_market, "US"), value


def normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Приводит DataFrame к единому формату OHLCV с отсортированным DatetimeIndex."""
    if df is None or df.empty:
        return pd.DataFrame()

    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = out.columns.get_level_values(0)

    rename_map = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    }
    out = out.rename(columns=rename_map)

    required = ["Open", "High", "Low", "Close", "Volume"]
    if not set(required).issubset(out.columns):
        return pd.DataFrame()

    out = out[required]
    for col in required:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    out.index = pd.to_datetime(out.index)
    out = out.dropna(how="all")
    out = out.dropna(subset=["Close"])
    out = out[~out.index.duplicated(keep="last")]
    out = out.sort_index()
    return out


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Ресемплирует OHLCV DataFrame на более крупный таймфрейм."""
    if df is None or df.empty:
        return pd.DataFrame()
    resampled = (
        df.resample(rule)
        .agg(
            {
                "Open": "first",
                "High": "max",
                "Low": "min",
                "Close": "last",
                "Volume": "sum",
            }
        )
        .dropna(subset=["Close"])
    )
    return resampled


def _get_verify_arg() -> Any:
    cert_file = os.getenv("SSL_CERT_FILE")
    if cert_file and os.path.exists(cert_file):
        return cert_file
    return True


class BaseMarketProvider(ABC):
    """Абстрактный провайдер рыночных данных."""

    @abstractmethod
    def fetch_ohlcv(self, ticker: str, period: str = "2y", tf: str = "1d") -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def fetch_stock_info(self, ticker: str) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def validate_ticker(self, ticker: str) -> bool:
        raise NotImplementedError


class MoexProvider(BaseMarketProvider):
    """Провайдер акций Московской биржи (режим торгов TQBR) через MOEX ISS API."""

    MAX_PAGES = 8
    PAGE_SIZE = 500

    def __init__(
        self,
        cache: Optional[RedisCache] = None,
        http_client: Optional[httpx.Client] = None,
    ):
        self.cache = cache
        self._external_client = http_client

    def _get_client(self) -> Tuple[httpx.Client, bool]:
        if self._external_client is not None:
            return self._external_client, False
        client = httpx.Client(
            timeout=10.0,
            verify=_get_verify_arg(),
            headers={"Accept": "application/json"},
        )
        return client, True

    def fetch_ohlcv(self, ticker: str, period: str = "2y", tf: str = "1d") -> pd.DataFrame:
        sym = ticker.strip().upper()
        tf_key = (tf or "1d").lower()
        if tf_key not in MOEX_TF_MAP:
            tf_key = "1d"

        interval, fixed_days, resample_rule = MOEX_TF_MAP[tf_key]
        lookback_days = fixed_days if fixed_days is not None else PERIOD_DAYS.get(period, 760)
        from_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

        url = (
            f"{MOEX_ISS_BASE}/engines/stock/markets/shares/boards/TQBR"
            f"/securities/{sym}/candles.json"
        )

        all_rows: List[List[Any]] = []
        columns: List[str] = []
        start = 0

        client, should_close = self._get_client()
        try:
            for _ in range(self.MAX_PAGES):
                resp = client.get(
                    url,
                    params={
                        "from": from_date,
                        "interval": interval,
                        "start": start,
                        "iss.meta": "off",
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
                candles = payload.get("candles") or {}
                cols = candles.get("columns") or []
                rows = candles.get("data") or []
                if not columns and cols:
                    columns = cols
                if not rows:
                    break
                all_rows.extend(rows)
                if len(rows) < self.PAGE_SIZE:
                    break
                start += len(rows)
        except Exception as exc:
            logger.error("MOEX ISS fetch_ohlcv error for %s (tf=%s): %s", sym, tf_key, exc)
            return pd.DataFrame()
        finally:
            if should_close:
                client.close()

        if not all_rows or not columns:
            return pd.DataFrame()

        df = pd.DataFrame(all_rows, columns=columns)
        if "begin" not in df.columns:
            return pd.DataFrame()

        df.index = pd.to_datetime(df["begin"])
        df = normalize_ohlcv_df(df)
        if resample_rule and not df.empty:
            df = resample_ohlcv(df, resample_rule)
            df = normalize_ohlcv_df(df)
        return df

    def fetch_stock_info(self, ticker: str) -> Dict[str, Any]:
        sym = ticker.strip().upper()
        url = (
            f"{MOEX_ISS_BASE}/engines/stock/markets/shares/boards/TQBR"
            f"/securities/{sym}.json"
        )
        client, should_close = self._get_client()
        try:
            resp = client.get(url, params={"iss.meta": "off"})
            resp.raise_for_status()
            payload = resp.json()
        finally:
            if should_close:
                client.close()

        sec_block = payload.get("securities") or {}
        sec_rows = sec_block.get("data") or []
        if not sec_rows:
            raise LookupError(f"Тикер {sym} не найден на MOEX")

        sec_cols = sec_block.get("columns") or []
        sec = dict(zip(sec_cols, sec_rows[0]))

        md_block = payload.get("marketdata") or {}
        md_rows = md_block.get("data") or []
        md_cols = md_block.get("columns") or []
        md = dict(zip(md_cols, md_rows[0])) if md_rows else {}

        price = md.get("LAST") or md.get("MARKETPRICE") or md.get("LCURRENTPRICE") or sec.get("PREVPRICE")
        name = sec.get("SECNAME") or sec.get("SHORTNAME") or sym

        return {
            "market": "MOEX",
            "symbol": safe_val(sec.get("SECID"), sym),
            "name": name,
            "sector": MOEX_SECTOR_MAP.get(sym, "Акции РФ"),
            "industry": "",
            "country": "Россия",
            "currency": "RUB",
            "exchange": "MOEX",
            "website": "—",
            "description": (
                f"Режим торгов: TQBR · "
                f"ISIN: {safe_val(sec.get('ISIN'))} · "
                f"Лот: {safe_val(sec.get('LOTSIZE'))} шт. · "
                f"Уровень листинга: {safe_val(sec.get('LISTLEVEL'))}"
            ),
            "price": price,
            "previous_close": safe_val(sec.get("PREVPRICE")),
            "open": safe_val(md.get("OPEN")),
            "day_low": safe_val(md.get("LOW")),
            "day_high": safe_val(md.get("HIGH")),
            "week_52_low": "—",
            "week_52_high": "—",
            "volume": fmt_num(md.get("VOLTODAY")),
            "avg_volume": "—",
            "market_cap": fmt_num(md.get("ISSUECAPITALIZATION")),
            "enterprise_value": "—",
            "pe_ratio": "—",
            "forward_pe": "—",
            "peg_ratio": "—",
            "ps_ratio": "—",
            "pb_ratio": "—",
            "ev_ebitda": "—",
            "revenue": "—",
            "gross_profit": "—",
            "ebitda": "—",
            "net_income": "—",
            "eps": "—",
            "earnings_growth": "—",
            "revenue_growth": "—",
            "dividend_rate": "—",
            "dividend_yield": "—",
            "payout_ratio": "—",
            "profit_margin": "—",
            "gross_margin": "—",
            "operating_margin": "—",
            "roe": "—",
            "roa": "—",
            "total_cash": "—",
            "total_debt": "—",
            "debt_to_equity": "—",
            "current_ratio": "—",
            "beta": "—",
            "shares_outstanding": fmt_num(sec.get("ISSUESIZE")),
            "held_by_insiders": "—",
            "held_by_institutions": "—",
            "recommendation": "—",
            "target_price": "—",
            "analyst_count": "—",
        }

    def get_valid_securities(self) -> List[str]:
        """Возвращает список тикеров режима TQBR с кэшированием в Redis на 6 часов."""
        if self.cache is not None:
            cached = self.cache.get_json(MOEX_SECURITIES_CACHE_KEY)
            if isinstance(cached, list) and cached:
                return cached

        url = f"{MOEX_ISS_BASE}/engines/stock/markets/shares/boards/TQBR/securities.json"
        client, should_close = self._get_client()
        try:
            resp = client.get(
                url,
                params={
                    "iss.meta": "off",
                    "iss.only": "securities",
                    "securities.columns": "SECID",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        finally:
            if should_close:
                client.close()

        rows = (payload.get("securities") or {}).get("data") or []
        secids = sorted({str(row[0]).upper() for row in rows if row and row[0]})

        if self.cache is not None and secids:
            self.cache.set_json(MOEX_SECURITIES_CACHE_KEY, secids, MOEX_SECURITIES_CACHE_TTL)

        return secids

    def validate_ticker(self, ticker: str) -> bool:
        sym = ticker.strip().upper()
        if not sym:
            return False
        secids = self.get_valid_securities()
        return sym in set(secids)


class YahooProvider(BaseMarketProvider):
    """Провайдер акций США через Yahoo Finance с ограничением параллелизма."""

    _semaphore = threading.Semaphore(3)

    def fetch_ohlcv(self, ticker: str, period: str = "2y", tf: str = "1d") -> pd.DataFrame:
        sym = ticker.strip().upper()
        tf_key = (tf or "1d").lower()
        if tf_key in TF_MAP:
            yf_period, yf_interval, _ = TF_MAP[tf_key]
            if tf_key == "1d" and period:
                yf_period = period
        else:
            yf_period, yf_interval = period or "2y", "1d"

        try:
            with self._semaphore:
                df = yf.download(
                    sym,
                    period=yf_period,
                    interval=yf_interval,
                    progress=False,
                    threads=False,
                    auto_adjust=False,
                    timeout=10,
                )
        except Exception as exc:
            logger.error("Yahoo fetch_ohlcv error for %s (tf=%s): %s", sym, tf_key, exc)
            return pd.DataFrame()

        df = normalize_ohlcv_df(df)
        if tf_key == "4h" and not df.empty:
            df = resample_ohlcv(df, "4h")
            df = normalize_ohlcv_df(df)
        return df

    def fetch_stock_info(self, ticker: str) -> Dict[str, Any]:
        sym = ticker.strip().upper()
        with self._semaphore:
            info = yf.Ticker(sym).info

        if not info or (not info.get("symbol") and not info.get("shortName")):
            raise LookupError(f"Тикер {sym} не найден")

        price = info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose")

        return {
            "market": "US",
            "symbol": safe_val(info.get("symbol"), sym),
            "name": safe_val(info.get("longName") or info.get("shortName"), sym),
            "sector": SECTOR_MAP_US.get(info.get("sector", ""), safe_val(info.get("sector"))),
            "industry": safe_val(info.get("industry")),
            "country": safe_val(info.get("country")),
            "currency": safe_val(info.get("currency"), "USD"),
            "exchange": safe_val(info.get("exchange")),
            "website": safe_val(info.get("website")),
            "description": safe_val(info.get("longBusinessSummary")),
            "price": price,
            "previous_close": safe_val(info.get("previousClose")),
            "open": safe_val(info.get("open")),
            "day_low": safe_val(info.get("dayLow")),
            "day_high": safe_val(info.get("dayHigh")),
            "week_52_low": safe_val(info.get("fiftyTwoWeekLow")),
            "week_52_high": safe_val(info.get("fiftyTwoWeekHigh")),
            "volume": fmt_num(info.get("volume")),
            "avg_volume": fmt_num(info.get("averageVolume")),
            "market_cap": fmt_num(info.get("marketCap")),
            "enterprise_value": fmt_num(info.get("enterpriseValue")),
            "pe_ratio": safe_val(info.get("trailingPE")),
            "forward_pe": safe_val(info.get("forwardPE")),
            "peg_ratio": safe_val(info.get("trailingPegRatio")),
            "ps_ratio": safe_val(info.get("priceToSalesTrailing12Months")),
            "pb_ratio": safe_val(info.get("priceToBook")),
            "ev_ebitda": safe_val(info.get("enterpriseToEbitda")),
            "revenue": fmt_num(info.get("totalRevenue")),
            "gross_profit": fmt_num(info.get("grossProfits")),
            "ebitda": fmt_num(info.get("ebitda")),
            "net_income": fmt_num(info.get("netIncomeToCommon")),
            "eps": safe_val(info.get("trailingEps")),
            "earnings_growth": safe_val(info.get("earningsGrowth")),
            "revenue_growth": safe_val(info.get("revenueGrowth")),
            "dividend_rate": safe_val(info.get("dividendRate")),
            "dividend_yield": f"{round(info.get('dividendYield', 0) * 100, 2)}%" if info.get("dividendYield") else "—",
            "payout_ratio": safe_val(info.get("payoutRatio")),
            "profit_margin": f"{round(info.get('profitMargins', 0) * 100, 2)}%" if info.get("profitMargins") else "—",
            "gross_margin": f"{round(info.get('grossMargins', 0) * 100, 2)}%" if info.get("grossMargins") else "—",
            "operating_margin": f"{round(info.get('operatingMargins', 0) * 100, 2)}%" if info.get("operatingMargins") else "—",
            "roe": f"{round(info.get('returnOnEquity', 0) * 100, 2)}%" if info.get("returnOnEquity") else "—",
            "roa": f"{round(info.get('returnOnAssets', 0) * 100, 2)}%" if info.get("returnOnAssets") else "—",
            "total_cash": fmt_num(info.get("totalCash")),
            "total_debt": fmt_num(info.get("totalDebt")),
            "debt_to_equity": safe_val(info.get("debtToEquity")),
            "current_ratio": safe_val(info.get("currentRatio")),
            "beta": safe_val(info.get("beta")),
            "shares_outstanding": fmt_num(info.get("sharesOutstanding")),
            "held_by_insiders": f"{round(info.get('heldPercentInsiders', 0) * 100, 2)}%" if info.get("heldPercentInsiders") else "—",
            "held_by_institutions": f"{round(info.get('heldPercentInstitutions', 0) * 100, 2)}%" if info.get("heldPercentInstitutions") else "—",
            "recommendation": safe_val(info.get("recommendationKey")),
            "target_price": safe_val(info.get("targetMeanPrice")),
            "analyst_count": safe_val(info.get("numberOfAnalystOpinions")),
        }

    def validate_ticker(self, ticker: str) -> bool:
        sym = ticker.strip().upper()
        if not sym:
            return False
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range=5d"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        try:
            with self._semaphore:
                resp = httpx.get(url, timeout=8.0, follow_redirects=True, headers=headers)
            if resp.status_code != 200:
                return False
            data = resp.json()
            chart = data.get("chart") or {}
            if chart.get("error") is not None:
                return False
            return bool(chart.get("result"))
        except Exception:
            return True


class MarketDataService:
    """Единый фасад получения рыночных данных с общим Redis-кэшем."""

    def __init__(
        self,
        cache: Optional[RedisCache] = None,
        moex: Optional[MoexProvider] = None,
        yahoo: Optional[YahooProvider] = None,
    ):
        self.cache = cache if cache is not None else RedisCache()
        self.moex = moex if moex is not None else MoexProvider(cache=self.cache)
        self.yahoo = yahoo if yahoo is not None else YahooProvider()

    def _provider(self, market: str) -> BaseMarketProvider:
        return self.moex if market == "MOEX" else self.yahoo

    def get_ohlcv(
        self,
        ticker: str,
        market: str = "US",
        period: str = "2y",
        tf: str = "1d",
    ) -> pd.DataFrame:
        mkt = normalize_market(market, "US")
        sym = ticker.strip().upper()
        tf_key = (tf or "1d").lower()

        cached = self.cache.get(sym, period, market=mkt, tf=tf_key)
        if cached is not None:
            return cached

        df = self._provider(mkt).fetch_ohlcv(sym, period=period, tf=tf_key)
        if df is not None and not df.empty:
            ttl = TF_CACHE_TTL.get(tf_key, 3600)
            self.cache.set(sym, period, df, market=mkt, tf=tf_key, ttl=ttl)
        return df

    def get_stock_info(self, ticker: str, market: str = "US") -> Dict[str, Any]:
        mkt = normalize_market(market, "US")
        sym = ticker.strip().upper()
        cache_key = f"stockinfo:v2:{mkt}:{sym}"

        cached = self.cache.get_json(cache_key)
        if cached is not None:
            return cached

        info = self._provider(mkt).fetch_stock_info(sym)
        ttl = 300 if mkt == "MOEX" else 600
        self.cache.set_json(cache_key, info, ttl=ttl)
        return info

    def validate_ticker(self, ticker: str, market: str = "MOEX") -> bool:
        mkt = normalize_market(market, "MOEX")
        return self._provider(mkt).validate_ticker(ticker)


_service_singleton: Optional[MarketDataService] = None


def get_market_data_service() -> MarketDataService:
    """Лениво создаёт и возвращает общий экземпляр MarketDataService."""
    global _service_singleton
    if _service_singleton is None:
        _service_singleton = MarketDataService()
    return _service_singleton

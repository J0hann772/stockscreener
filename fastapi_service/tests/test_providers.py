"""
Unit-тесты для единого слоя провайдеров рыночных данных (data/providers.py)
и новых/обновлённых эндпоинтов MOEX/US в main.py.
"""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from auth.service import verify_internal_key
from data.providers import (
    MOEX_TOP_20,
    MarketDataService,
    MoexProvider,
    YahooProvider,
    normalize_market,
    normalize_ohlcv_df,
    parse_ticker,
)
from main import app


def _make_moex_rows(start_date: str, count: int):
    dates = pd.date_range(start_date, periods=count, freq="D")
    rows = []
    for i, dt in enumerate(dates):
        o = 270.0 + i * 0.1
        c = o + 0.5
        h = c + 0.3
        l = o - 0.3
        v = 100000 + i
        begin = dt.strftime("%Y-%m-%d 00:00:00")
        end = dt.strftime("%Y-%m-%d 23:59:59")
        rows.append([o, c, h, l, v * c, v, begin, end])
    return rows


def _make_ohlcv(n=30):
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    closes = 250.0 + np.arange(n) * 0.5
    return pd.DataFrame(
        {
            "Open": closes - 0.2,
            "High": closes + 0.5,
            "Low": closes - 0.5,
            "Close": closes,
            "Volume": np.full(n, 50000.0),
        },
        index=idx,
    )


class TestHelpers(unittest.TestCase):
    def test_normalize_market(self):
        self.assertEqual(normalize_market("moex"), "MOEX")
        self.assertEqual(normalize_market("US"), "US")
        self.assertEqual(normalize_market("invalid", default="MOEX"), "MOEX")
        self.assertEqual(normalize_market(None, default="US"), "US")

    def test_parse_ticker(self):
        self.assertEqual(parse_ticker("MOEX:sber"), ("MOEX", "SBER"))
        self.assertEqual(parse_ticker("US:aapl"), ("US", "AAPL"))
        self.assertEqual(parse_ticker("gazp", default_market="MOEX"), ("MOEX", "GAZP"))
        self.assertEqual(parse_ticker("MSFT", default_market="US"), ("US", "MSFT"))

    def test_normalize_ohlcv_df_multiindex_and_dedup(self):
        idx = pd.to_datetime(["2025-01-02", "2025-01-01", "2025-01-02"])
        cols = pd.MultiIndex.from_product([["Open", "High", "Low", "Close", "Volume"], ["SBER"]])
        df = pd.DataFrame(
            [
                [10, 12, 9, 11, 100],
                [9, 11, 8, 10, 90],
                [10.5, 12.5, 9.5, 11.5, 110],
            ],
            index=idx,
            columns=cols,
        )
        out = normalize_ohlcv_df(df)
        self.assertEqual(list(out.columns), ["Open", "High", "Low", "Close", "Volume"])
        self.assertEqual(len(out), 2)
        self.assertTrue(out.index.is_monotonic_increasing)
        self.assertEqual(out.iloc[-1]["Close"], 11.5)


class TestMoexProvider(unittest.TestCase):
    def test_fetch_ohlcv_paginates_over_500_rows(self):
        cols = ["open", "close", "high", "low", "value", "volume", "begin", "end"]
        page1 = _make_moex_rows("2024-01-01", 500)
        page2 = _make_moex_rows("2025-05-15", 12)

        resp1 = MagicMock()
        resp1.json.return_value = {"candles": {"columns": cols, "data": page1}}
        resp1.raise_for_status.return_value = None

        resp2 = MagicMock()
        resp2.json.return_value = {"candles": {"columns": cols, "data": page2}}
        resp2.raise_for_status.return_value = None

        mock_client = MagicMock()
        mock_client.get.side_effect = [resp1, resp2]

        provider = MoexProvider(http_client=mock_client)
        df = provider.fetch_ohlcv("sber", period="2y", tf="1d")

        self.assertEqual(mock_client.get.call_count, 2)
        self.assertEqual(len(df), 512)
        self.assertEqual(list(df.columns), ["Open", "High", "Low", "Close", "Volume"])
        self.assertTrue(df.index.is_monotonic_increasing)

    def test_fetch_ohlcv_resamples_5m_and_4h(self):
        cols = ["open", "close", "high", "low", "value", "volume", "begin", "end"]
        dates_1m = pd.date_range("2026-12-18 10:00:00", periods=10, freq="min")
        rows = [
            [100 + i, 101 + i, 102 + i, 99 + i, 1000, 10, dt.strftime("%Y-%m-%d %H:%M:%S"), dt.strftime("%Y-%m-%d %H:%M:%S")]
            for i, dt in enumerate(dates_1m)
        ]
        resp = MagicMock()
        resp.json.return_value = {"candles": {"columns": cols, "data": rows}}
        resp.raise_for_status.return_value = None

        mock_client = MagicMock()
        mock_client.get.return_value = resp

        provider = MoexProvider(http_client=mock_client)
        df = provider.fetch_ohlcv("SBER", tf="5m")
        self.assertEqual(len(df), 2)
        self.assertEqual(df.iloc[0]["Volume"], 50)

    def test_fetch_ohlcv_empty_returns_empty_df(self):
        resp = MagicMock()
        resp.json.return_value = {"candles": {"columns": [], "data": []}}
        resp.raise_for_status.return_value = None

        mock_client = MagicMock()
        mock_client.get.return_value = resp

        provider = MoexProvider(http_client=mock_client)
        df = provider.fetch_ohlcv("NOPE", tf="1d")
        self.assertTrue(df.empty)

    def test_fetch_stock_info_valid_and_missing(self):
        resp_ok = MagicMock()
        resp_ok.raise_for_status.return_value = None
        resp_ok.json.return_value = {
            "securities": {
                "columns": ["SECID", "SHORTNAME", "SECNAME", "BOARDNAME", "PREVPRICE", "ISIN", "LOTSIZE", "LISTLEVEL", "ISSUESIZE"],
                "data": [["SBER", "Сбербанк", "Сбербанк России ПАО ао", "Т+: Акции и ДР", 270.0, "RU0009029540", 1, 1, 21586948000]],
            },
            "marketdata": {
                "columns": ["OPEN", "LOW", "HIGH", "LAST", "VOLTODAY", "ISSUECAPITALIZATION"],
                "data": [[270.5, 269.0, 272.0, 271.2, 2_500_000, 5_800_000_000_000]],
            },
        }
        mock_client = MagicMock()
        mock_client.get.return_value = resp_ok

        provider = MoexProvider(http_client=mock_client)
        info = provider.fetch_stock_info("sber")
        self.assertEqual(info["market"], "MOEX")
        self.assertEqual(info["currency"], "RUB")
        self.assertEqual(info["exchange"], "MOEX")
        self.assertEqual(info["sector"], "Банки и финансы")
        self.assertEqual(info["industry"], "")
        self.assertEqual(info["price"], 271.2)
        self.assertIn("трлн", info["market_cap"])

        resp_empty = MagicMock()
        resp_empty.raise_for_status.return_value = None
        resp_empty.json.return_value = {"securities": {"columns": [], "data": []}}
        mock_client.get.return_value = resp_empty
        with self.assertRaises(LookupError):
            provider.fetch_stock_info("BADTICKER")

    def test_validate_ticker_uses_redis_cache(self):
        cache = MagicMock()
        cache.get_json.side_effect = [None, ["GAZP", "SBER"]]

        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"securities": {"columns": ["SECID"], "data": [["SBER"], ["GAZP"]]}}

        mock_client = MagicMock()
        mock_client.get.return_value = resp

        provider = MoexProvider(cache=cache, http_client=mock_client)
        self.assertTrue(provider.validate_ticker("sber"))
        self.assertFalse(provider.validate_ticker("AAPL"))
        self.assertEqual(mock_client.get.call_count, 1)
        cache.set_json.assert_called_once()


class TestMarketDataService(unittest.TestCase):
    def test_ohlcv_caches_per_market_and_skips_provider_on_hit(self):
        cache = MagicMock()
        df = _make_ohlcv()
        cache.get.side_effect = [None, df]

        moex = MagicMock(spec=MoexProvider)
        moex.fetch_ohlcv.return_value = df
        yahoo = MagicMock(spec=YahooProvider)

        service = MarketDataService(cache=cache, moex=moex, yahoo=yahoo)

        r1 = service.get_ohlcv("SBER", market="MOEX", period="2y", tf="1d")
        r2 = service.get_ohlcv("SBER", market="MOEX", period="2y", tf="1d")

        self.assertEqual(moex.fetch_ohlcv.call_count, 1)
        yahoo.fetch_ohlcv.assert_not_called()
        cache.set.assert_called_once()
        pd.testing.assert_frame_equal(r1, r2)

    def test_moex_top_20_count(self):
        self.assertEqual(len(MOEX_TOP_20), 20)


class TestMoexEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[verify_internal_key] = lambda: True

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_chart_data_moex_returns_rub_currency(self):
        df = _make_ohlcv(10)
        mock_service = MagicMock()
        mock_service.get_ohlcv.return_value = df
        with (
            patch("main.get_redis") as mock_redis,
            patch("main.get_market_data_service", return_value=mock_service),
        ):
            mock_redis.return_value.get.return_value = None
            resp = self.client.get("/chart-data/SBER?tf=1d&market=MOEX")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["market"], "MOEX")
        self.assertEqual(body["currency"], "RUB")
        self.assertEqual(len(body["candles"]), 10)

    def test_stock_info_moex_200_and_404(self):
        mock_service = MagicMock()
        mock_service.get_stock_info.return_value = {
            "market": "MOEX",
            "symbol": "SBER",
            "currency": "RUB",
            "exchange": "MOEX",
            "sector": "Банки и финансы",
            "industry": "",
        }
        with patch("main.get_market_data_service", return_value=mock_service):
            resp = self.client.get("/stock-info/SBER?market=MOEX")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["currency"], "RUB")

        mock_service.get_stock_info.side_effect = LookupError("not found")
        with patch("main.get_market_data_service", return_value=mock_service):
            resp_404 = self.client.get("/stock-info/BAD?market=MOEX")
        self.assertEqual(resp_404.status_code, 404)

    def test_validate_ticker_endpoint(self):
        mock_service = MagicMock()
        mock_service.validate_ticker.return_value = True
        with patch("main.get_market_data_service", return_value=mock_service):
            resp = self.client.get("/validate-ticker/SBER?market=MOEX")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ticker": "SBER", "market": "MOEX", "valid": True})

    def test_analyze_forwards_market_fields_to_celery(self):
        mock_task = MagicMock()
        mock_task.id = "moex-task-1"
        with patch("main.run_analysis_task.delay", return_value=mock_task) as mock_delay:
            resp = self.client.post(
                "/analyze/",
                json={
                    "tickers": ["SBER", "AAPL"],
                    "strategy_config": {},
                    "market": "MOEX",
                    "ticker_markets": {"SBER": "MOEX", "AAPL": "US"},
                },
            )
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_called_once_with(
            ["SBER", "AAPL"],
            {},
            "MOEX",
            {"SBER": "MOEX", "AAPL": "US"},
        )


if __name__ == "__main__":
    unittest.main()

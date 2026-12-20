"""
Unit-тесты для честного движка бэктеста (schemas/backtest_engine.py)
и эндпоинта POST /backtest/ в main.py.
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
from main import app
from schemas.backtest_engine import build_entry_signals, run_backtest


def _make_df(opens, highs, lows, closes, start="2025-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="D")
    return pd.DataFrame(
        {
            "Open": opens,
            "High": highs,
            "Low": lows,
            "Close": closes,
            "Volume": np.full(len(closes), 100000.0),
        },
        index=idx,
    )


class TestBacktestEngine(unittest.TestCase):
    def test_no_lookahead_entry_at_next_open_and_tp_exit(self):
        """Сигнал на закрытии бара t → вход по Open[t+1] → выход по Take-Profit."""
        # Падение на барах 0..19 → низкий RSI; затем резкий отскок
        closes = [100.0 - i * 1.5 for i in range(20)] + [80.0, 95.0, 110.0, 112.0, 115.0]
        opens = [c + 0.5 for c in closes]
        highs = [c + 2.0 for c in closes]
        lows = [c - 2.0 for c in closes]
        df = _make_df(opens, highs, lows, closes)

        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 30}
            ],
            "optional_groups": [],
        }

        signals = build_entry_signals(df, cfg)
        first_sig_idx = next(i for i, v in enumerate(signals.tolist()) if v)

        res = run_backtest(
            df=df,
            strategy_config=cfg,
            ticker="SBER",
            market="MOEX",
            period="1y",
            take_profit_pct=10.0,
            stop_loss_pct=50.0,
            max_hold_bars=30,
            commission_pct=0.05,
            initial_capital=100000.0,
        )

        self.assertGreaterEqual(res["metrics"]["trades_count"], 1)
        first_trade = res["trades"][0]
        expected_entry_date = str(df.index[first_sig_idx + 1].date())
        expected_entry_price = round(float(df["Open"].iloc[first_sig_idx + 1]), 4)
        self.assertEqual(first_trade["entry_time"], expected_entry_date)
        self.assertAlmostEqual(first_trade["entry_price"], expected_entry_price, places=4)
        self.assertEqual(res["currency"], "RUB")
        self.assertEqual(len(res["equity_curve"]), len(df))

    def test_stop_loss_priority_over_take_profit(self):
        """Если внутри одной свечи достигнуты и SL и TP — срабатывает консервативный SL."""
        closes = [100.0 - i * 2.0 for i in range(18)] + [66.0, 66.0, 66.0]
        opens = [c for c in closes]
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        # На баре 18 (вход по Open=66) свеча касается и 50 (SL) и 90 (TP)
        highs[18] = 90.0
        lows[18] = 50.0
        df = _make_df(opens, highs, lows, closes)

        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }

        res = run_backtest(
            df=df,
            strategy_config=cfg,
            ticker="GAZP",
            take_profit_pct=10.0,
            stop_loss_pct=5.0,
            max_hold_bars=10,
            commission_pct=0.05,
        )
        self.assertTrue(any(t["exit_reason"] == "stop_loss" for t in res["trades"]))

    def test_max_hold_bars_exit(self):
        """При флэте позиция закрывается по таймауту max_hold_bars."""
        closes = [100.0 - i * 1.5 for i in range(18)] + [73.0] * 10
        opens = list(closes)
        highs = [c + 0.5 for c in closes]
        lows = [c - 0.5 for c in closes]
        df = _make_df(opens, highs, lows, closes)

        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }
        res = run_backtest(
            df=df,
            strategy_config=cfg,
            ticker="LKOH",
            take_profit_pct=20.0,
            stop_loss_pct=20.0,
            max_hold_bars=3,
            commission_pct=0.0,
        )
        self.assertTrue(res["trades"])
        self.assertEqual(res["trades"][0]["exit_reason"], "max_hold")
        self.assertEqual(res["trades"][0]["hold_bars"], 3)

    def test_commission_reduces_final_capital(self):
        """Высокая комиссия даёт меньший итоговый капитал, чем нулевая."""
        closes = [100.0 - i * 1.5 for i in range(20)] + [80.0, 95.0, 105.0, 110.0, 112.0]
        opens = list(closes)
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        df = _make_df(opens, highs, lows, closes)
        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }
        r0 = run_backtest(df, cfg, "SBER", commission_pct=0.0)
        r1 = run_backtest(df, cfg, "SBER", commission_pct=0.5)
        self.assertLess(r1["metrics"]["final_capital"], r0["metrics"]["final_capital"])

    def test_slippage_worsens_prices_and_capital(self):
        """Проскальзывание завышает цену входа, занижает выход и уменьшает капитал."""
        closes = [100.0 - i * 1.5 for i in range(20)] + [80.0, 95.0, 105.0, 110.0, 112.0]
        opens = list(closes)
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        df = _make_df(opens, highs, lows, closes)
        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }
        r0 = run_backtest(df, cfg, "SBER", commission_pct=0.0, slippage_pct=0.0)
        r1 = run_backtest(df, cfg, "SBER", commission_pct=0.0, slippage_pct=0.5)
        self.assertTrue(r0["trades"] and r1["trades"])
        self.assertGreater(r1["trades"][0]["entry_price"], r0["trades"][0]["entry_price"])
        self.assertLess(r1["trades"][0]["exit_price"], r0["trades"][0]["exit_price"])
        self.assertLess(r1["metrics"]["final_capital"], r0["metrics"]["final_capital"])
        self.assertAlmostEqual(r1["metrics"]["slippage_pct"], 0.5, places=4)

    def test_loss_streak_rr_and_low_sample_warning(self):
        """Проверяет расчёт max_loss_streak, avg_win/loss, risk_reward_ratio и low_sample_warning."""
        # Падающий ряд -> серия стоп-лоссов подряд (при 18 барах сделок < 20)
        closes = [100.0 - i * 2.5 for i in range(18)]
        opens = list(closes)
        highs = [c + 0.5 for c in closes]
        lows = [c - 4.0 for c in closes]
        df = _make_df(opens, highs, lows, closes)
        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }
        res = run_backtest(df, cfg, "VTBR", take_profit_pct=20.0, stop_loss_pct=3.0, max_hold_bars=5, commission_pct=0.05)
        m = res["metrics"]
        self.assertGreaterEqual(m["losses_count"], 2)
        self.assertLess(m["trades_count"], 20)
        self.assertGreaterEqual(m["max_loss_streak"], 2)
        self.assertLess(m["avg_loss_pct"], 0.0)
        self.assertEqual(m["risk_reward_ratio"], 0.0)
        self.assertTrue(m["low_sample_warning"])
        self.assertIn("avg_win_pct", m)

        # На 22 барах сделок >= 20 -> предупреждение снимается
        closes2 = [100.0 - i * 2.5 for i in range(22)]
        df2 = _make_df(list(closes2), [c + 0.5 for c in closes2], [c - 4.0 for c in closes2], closes2)
        res2 = run_backtest(df2, cfg, "VTBR", take_profit_pct=20.0, stop_loss_pct=3.0, max_hold_bars=5, commission_pct=0.05)
        self.assertGreaterEqual(res2["metrics"]["trades_count"], 20)
        self.assertFalse(res2["metrics"]["low_sample_warning"])

    def test_close_vs_sma_and_bb_lower_signals(self):
        """Новые критерии Close > SMA и Close < BB_LOWER корректно строят маску сигналов."""
        # 25 баров плавного роста + 1 резкое падение ниже нижней полосы Боллинджера
        closes = [100.0 + i * 1.0 for i in range(25)] + [90.0, 105.0, 110.0]
        opens = list(closes)
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        df = _make_df(opens, highs, lows, closes)

        cfg_sma = {
            "required_conditions": [
                {
                    "indicator": "close",
                    "params": {},
                    "operator": ">",
                    "value": None,
                    "compare_to_indicator": "sma",
                    "compare_to_params": {"window": 10},
                }
            ],
            "optional_groups": [],
        }
        sig_sma = build_entry_signals(df, cfg_sma)
        self.assertTrue(sig_sma.iloc[20])
        self.assertFalse(sig_sma.iloc[25])

        cfg_bb = {
            "required_conditions": [
                {
                    "indicator": "close",
                    "params": {},
                    "operator": "<",
                    "value": None,
                    "compare_to_indicator": "bb_lower",
                    "compare_to_params": {"window": 10, "std": 1.5},
                }
            ],
            "optional_groups": [],
        }
        sig_bb = build_entry_signals(df, cfg_bb)
        self.assertTrue(sig_bb.iloc[25])

    def test_trailing_stop_locks_profit_on_pullback(self):
        """Трейлинг-стоп подтягивается за пиком и фиксирует прибыль при откате."""
        # Сначала боковик (нет сигнала), затем резкое падение (RSI < 40), вход по Open=80, рост до 120, откат до 104
        closes = [100.0] * 15 + [90.0, 82.0, 76.0, 80.0, 100.0, 118.0, 105.0, 102.0]
        opens = list(closes)
        highs = [c + 1.0 for c in closes]
        lows = [c - 1.0 for c in closes]
        highs[20] = 120.0
        opens[21] = 115.0
        lows[21] = 104.0
        df = _make_df(opens, highs, lows, closes)

        cfg = {
            "required_conditions": [
                {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
            ],
            "optional_groups": [],
        }

        res = run_backtest(
            df=df,
            strategy_config=cfg,
            ticker="SBER",
            take_profit_pct=0.0,
            stop_loss_pct=50.0,
            trailing_stop_pct=10.0,
            max_hold_bars=30,
            commission_pct=0.0,
            slippage_pct=0.0,
        )
        profitable_tsl = [
            t for t in res["trades"]
            if t["exit_reason"] == "trailing_stop" and t["exit_price"] > t["entry_price"]
        ]
        self.assertTrue(profitable_tsl, f"Expected profitable trailing_stop trade, got: {res['trades']}")
        self.assertAlmostEqual(profitable_tsl[0]["exit_price"], 108.0, places=2)
        self.assertAlmostEqual(res["metrics"]["trailing_stop_pct"], 10.0, places=4)


class TestBacktestEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides[verify_internal_key] = lambda: True

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_post_backtest_success_and_404(self):
        closes = [100.0 - i * 1.2 for i in range(20)] + [82.0, 92.0, 99.0, 105.0, 108.0]
        df = _make_df(closes, [c + 1 for c in closes], [c - 1 for c in closes], closes)

        mock_service = MagicMock()
        mock_service.get_ohlcv.return_value = df

        with patch("main.get_market_data_service", return_value=mock_service):
            resp = self.client.post(
                "/backtest/",
                json={
                    "ticker": "SBER",
                    "market": "MOEX",
                    "period": "3y",
                    "strategy_config": {
                        "required_conditions": [
                            {"indicator": "rsi", "params": {"length": 14}, "operator": "<", "value": 40}
                        ],
                        "optional_groups": [],
                    },
                },
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["ticker"], "SBER")
        self.assertIn("metrics", body)
        self.assertIn("candles", body)
        self.assertIn("equity_curve", body)
        self.assertIn("markers", body)

        mock_service.get_ohlcv.return_value = pd.DataFrame()
        with patch("main.get_market_data_service", return_value=mock_service):
            resp_404 = self.client.post(
                "/backtest/",
                json={"ticker": "NOPE", "market": "MOEX", "strategy_config": {}},
            )
        self.assertEqual(resp_404.status_code, 404)


if __name__ == "__main__":
    unittest.main()

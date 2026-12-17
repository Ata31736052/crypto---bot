import unittest
from unittest.mock import patch

import pandas as pd

import main


def make_frame(rows=80):
    return pd.DataFrame({
        "open_time": pd.date_range("2026-01-01", periods=rows, freq="h", tz="UTC"),
        "open": [99.5] * rows,
        "high": [101.0] * rows,
        "low": [99.0] * rows,
        "close": [100.0] * rows,
        "volume": [150.0] * rows,
        "rsi": [42.0] * rows,
        "adx": [25.0] * rows,
        "atr": [1.0] * rows,
        "atr_percent": [1.0] * rows,
        "volume_ratio": [1.5] * rows,
        "plus_di": [30.0] * rows,
        "minus_di": [15.0] * rows,
        "rsi_slope": [1.0] * rows,
        "macd_hist": [0.5] * rows,
        "macd_hist_prev": [0.2] * rows,
    })


def make_candidate(side="BUY"):
    return {
        "symbol": "ETHUSDT",
        "side": side,
        "score": 9,
        "stop_loss": 98.0 if side == "BUY" else 102.0,
        "volume_ratio": 1.5,
        "setup": "SWEEP_THEN_CHOCH_DISPLACEMENT_THEN_PULLBACK",
        "sweep_index": 70,
        "choch_index": 74,
        "evidence": {
            "liquidity_sweep": True,
            "structure_break_after_sweep": True,
            "directional_displacement": True,
            "pullback_reclaim": True,
            "fair_value_gap": True,
            "order_block": False,
            "equal_high_low_liquidity_pool": True,
            "premium_discount_location": True,
            "reversal_candle": True,
            "volume_expansion": True,
            "higher_timeframe_alignment": 0,
        },
    }


class PriceActionMainIntegrationTests(unittest.TestCase):
    def test_structural_stop_is_preserved_for_buy(self):
        levels = main.calculate_trade_levels({
            "signal": "BUY",
            "signal_mode": "PRICE_ACTION_PRO",
            "price": 100.0,
            "atr": 1.0,
            "structural_stop_loss": 98.0,
        })
        self.assertIsNotNone(levels)
        self.assertAlmostEqual(levels["stop_loss"], 98.0)
        self.assertAlmostEqual(levels["rr_tp1"], 1.8)
        self.assertAlmostEqual(levels["rr_tp2"], 2.4)

    def test_structural_stop_is_preserved_for_sell(self):
        levels = main.calculate_trade_levels({
            "signal": "SELL",
            "signal_mode": "PRICE_ACTION_PRO",
            "price": 100.0,
            "atr": 1.0,
            "structural_stop_loss": 102.0,
        })
        self.assertIsNotNone(levels)
        self.assertAlmostEqual(levels["stop_loss"], 102.0)
        self.assertAlmostEqual(levels["rr_tp1"], 1.8)
        self.assertAlmostEqual(levels["rr_tp2"], 2.4)

    def test_price_action_gate_does_not_require_30m_or_htf_data(self):
        frame = make_frame()
        signal = {
            "signal": "BUY",
            "signal_mode": "PRICE_ACTION_PRO",
            "score": 94,
            "rr_tp1": 1.8,
            "rr_tp2": 2.4,
            "price_action_evidence": make_candidate()["evidence"],
            "reasons": [],
        }
        passed, reasons, _ = main.professional_signal_quality_gate(
            signal, {"1h": frame}, None
        )
        self.assertTrue(passed, reasons)
        self.assertEqual(signal["professional_quality_breakdown"]["required_30m"], 0)
        self.assertEqual(signal["professional_quality_breakdown"]["required_htf_alignment"], 0)

    def test_price_action_gate_keeps_score_and_does_not_hard_reject_missing_adx_volume(self):
        frame = make_frame().drop(columns=["adx", "volume_ratio"])
        evidence = make_candidate()["evidence"].copy()
        evidence["volume_expansion"] = False
        signal = {
            "signal": "BUY",
            "signal_mode": "PRICE_ACTION_PRO",
            "score": 94,
            "rr_tp1": 1.8,
            "rr_tp2": 2.4,
            "price_action_evidence": evidence,
            "reasons": [],
        }
        passed, reasons, _ = main.professional_signal_quality_gate(
            signal, {"1h": frame}, None
        )
        self.assertTrue(passed, reasons)
        self.assertEqual(signal["score"], 94)
        self.assertEqual(signal["professional_quality_breakdown"]["raw_score"], 94)
        self.assertEqual(signal["professional_quality_breakdown"]["confirmation_required"], False)

    def test_analyze_one_symbol_selects_price_action_without_30m(self):
        frame = make_frame()
        data = {"1h": frame, "30m": None, "4h": None, "1d": None}
        candidate = make_candidate()

        def attach(signal):
            signal.update({
                "risk_valid": True,
                "entry": 100.0,
                "price": 100.0,
                "stop_loss": signal.get("structural_stop_loss"),
                "tp1": 103.6 if signal["signal"] == "BUY" else 96.4,
                "tp2": 104.8 if signal["signal"] == "BUY" else 95.2,
                "rr_tp1": 1.8,
                "rr_tp2": 2.4,
            })
            return signal

        with (
            patch("main.prepare_symbol_data", return_value=data),
            patch("main.get_mtf_context", return_value={}),
            patch("main.evaluate_final_signal", return_value={"signal": "NO_SIGNAL", "score": 0}),
            patch("main.score_bottom_hunter", return_value=None),
            patch("main.analyze_price_action_pro", return_value=candidate),
            patch("main.attach_trade_levels", side_effect=attach),
            patch("main.validate_risk_levels", return_value=True),
            patch("main.score_breakout_1h", return_value={"signal": "NO_SIGNAL", "score": 0}),
            patch("main.build_breakout_signal", return_value=None),
            patch("main.ENABLE_4H_SIGNALS", False),
            patch("main.ENABLE_DAILY_SIGNALS", False),
        ):
            result = main.analyze_one_symbol("ETHUSDT", None)

        self.assertTrue(result["ok"])
        self.assertIsNotNone(result["signal"])
        self.assertEqual(result["signal"]["signal_mode"], "PRICE_ACTION_PRO")
        self.assertFalse(result["signal"]["professional_quality_breakdown"]["confirmation_required"])


    def test_legacy_bottom_hunter_cannot_bypass_price_action_sequence(self):
        frame = make_frame()
        data = {"1h": frame, "30m": make_frame(40), "4h": None, "1d": None}
        legacy = {
            "signal": "BUY",
            "signal_mode": "BOTTOM_HUNTER",
            "score": 99,
            "price": 100.0,
            "atr": 1.0,
            "rsi": 42.0,
            "symbol": "ETHUSDT",
            "reasons": ["legacy RSI/Fibonacci reversal"],
            "professional_filter": "PASSED",
            "professional_quality_breakdown": {
                "raw_score": 99, "quality_points": 16, "quality_score": 100,
                "grade": "A+", "adx": 25.0, "volume_ratio": 1.5,
                "confirmations_30m": 0, "required_30m": 0,
                "htf_alignment": 0, "required_htf_alignment": 0,
                "rr_tp1": 1.8, "rr_tp2": 2.4,
            },
        }

        def attach(signal):
            signal.update({
                "risk_valid": True, "entry": 100.0, "price": 100.0,
                "stop_loss": 98.0, "tp1": 103.6, "tp2": 104.8,
                "rr_tp1": 1.8, "rr_tp2": 2.4,
            })
            return signal

        with (
            patch("main.prepare_symbol_data", return_value=data),
            patch("main.get_mtf_context", return_value={}),
            patch("main.evaluate_final_signal", return_value={"signal": "NO_SIGNAL", "score": 0}),
            patch("main.score_bottom_hunter", return_value=legacy),
            patch("main.analyze_price_action_pro", return_value=None),
            patch("main.attach_trade_levels", side_effect=attach),
            patch("main.validate_risk_levels", return_value=True),
            patch("main.professional_signal_quality_gate", return_value=(True, [], 100)),
            patch("main.score_breakout_1h", return_value={"signal": "NO_SIGNAL", "score": 0}),
            patch("main.build_breakout_signal", return_value=None),
            patch("main.ENABLE_4H_SIGNALS", False),
            patch("main.ENABLE_DAILY_SIGNALS", False),
        ):
            result = main.analyze_one_symbol("ETHUSDT", None)

        self.assertTrue(result["ok"])
        self.assertTrue(result["symbol_trace"]["reversal"]["candidate"])
        self.assertFalse(result["symbol_trace"]["reversal"]["selection_eligible"])
        self.assertIsNone(result["signal"])


if __name__ == "__main__":
    unittest.main()

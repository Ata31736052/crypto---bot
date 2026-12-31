import unittest
from unittest.mock import patch

import pandas as pd

import main


def make_1h_frame():
    rows = []
    for i in range(80):
        rows.append({
            "close": 99.5 if i < 79 else 100.0,
            "open": 99.0,
            "high": 105.0,
            "low": 98.0,
            "rsi": 30.0 if i == 78 else (32.0 if i == 79 else 29.0),
            "ema21": 99.0,
            "adx": 22.0,
            "atr": 1.0,
            "atr_percent": 1.0,
            "macd": 0.2,
            "macd_signal": 0.1,
            "macd_hist": 0.2 if i == 79 else 0.1,
            "volume_ratio": 1.2,
            "plus_di": 24.0,
            "minus_di": 18.0,
            "open_time": i,
        })
    return pd.DataFrame(rows)


def make_weak_30m_frame():
    return pd.DataFrame([{
        "rsi": 40.0,
        "macd": -0.2,
        "macd_signal": 0.1,
        "close": 98.0,
        "ema9": 99.0,
    }] * 30)


class BottomHunterOneHourIndependenceTests(unittest.TestCase):
    def score(self, df_30m=None, btc_regime=None):
        with patch(
            "main.analyze_divergence",
            return_value={"bullish_rsi": False, "bullish_macd": False},
        ):
            return main.score_bottom_hunter(
                df_1h=make_1h_frame(),
                df_30m=df_30m,
                btc_regime=btc_regime or {"combined": "NEUTRAL"},
                mtf_context={},
            )

    def test_missing_30m_does_not_block_valid_1h_bottom_hunter(self):
        signal = self.score(df_30m=None)
        self.assertIsNotNone(signal)
        self.assertEqual(signal["signal_mode"], "BOTTOM_HUNTER")
        self.assertEqual(signal["signal"], "BUY")
        self.assertEqual(main.PRO_BOTTOM_MIN_SCORE, 90)

    def test_weak_30m_is_bonus_only_and_does_not_change_1h_score(self):
        without_30m = self.score(df_30m=None)
        with_weak_30m = self.score(df_30m=make_weak_30m_frame())
        self.assertIsNotNone(without_30m)
        self.assertIsNotNone(with_weak_30m)
        self.assertEqual(without_30m["score"], with_weak_30m["score"])
        self.assertEqual(with_weak_30m["btc_bearish_reversal_confirmation"]["confirmations_30m"], 0)

    def test_bearish_btc_exception_uses_1h_reversal_not_30m(self):
        signal = self.score(df_30m=None, btc_regime={"combined": "BEARISH"})
        self.assertIsNotNone(signal)
        evidence = signal["btc_bearish_reversal_confirmation"]
        self.assertTrue(evidence["passed"])
        self.assertEqual(evidence["reversal_confirmation_timeframe"], "1h")
        self.assertEqual(evidence["confirmations_30m"], 0)
        self.assertTrue(main._valid_bottom_hunter_btc_bearish_confirmation(signal, "BEARISH"))

    def test_professional_bottom_hunter_thresholds_are_unchanged(self):
        self.assertEqual(main.PRO_BOTTOM_MIN_SCORE, 90)
        self.assertEqual(main.PRO_BOTTOM_MIN_ADX, 18.0)
        self.assertEqual(main.PRO_BOTTOM_MIN_VOLUME_RATIO, 1.00)


if __name__ == "__main__":
    unittest.main()

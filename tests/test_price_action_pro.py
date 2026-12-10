import unittest

from price_action_pro.engine import analyze, confirmed_swings, validate_bars


def bars_from(values):
    out = []
    for close in values:
        out.append({
            "open": close * 0.999,
            "high": close * 1.002,
            "low": close * 0.998,
            "close": close,
            "volume": 100.0,
        })
    return out


class PriceActionProTests(unittest.TestCase):
    def test_valid_bars_normalize(self):
        self.assertEqual(len(validate_bars(bars_from([100, 101, 102]))), 3)

    def test_invalid_ohlc_rejected(self):
        data = bars_from([100, 101, 102])
        data[1]["high"] = 1
        self.assertEqual(validate_bars(data), [])

    def test_non_finite_rejected(self):
        data = bars_from([100, 101, 102])
        data[1]["close"] = float("nan")
        self.assertEqual(validate_bars(data), [])

    def test_confirmed_pivot_waits_for_both_right_bars(self):
        data = bars_from([10, 11, 12, 15, 12, 11, 10, 11, 12])
        before_confirmation = confirmed_swings(data[:5], left=2, right=2)
        after_confirmation = confirmed_swings(data[:6], left=2, right=2)
        self.assertNotIn((3, data[3]["high"]), before_confirmation["highs"])
        self.assertIn((3, data[3]["high"]), after_confirmation["highs"])

    def test_flat_series_has_no_trade(self):
        data = bars_from([100.0] * 100)
        self.assertIsNone(analyze("ETHUSDT", data, data, data))

    def test_insufficient_history_has_no_trade(self):
        self.assertIsNone(analyze("ETHUSDT", bars_from([100, 101, 102])))


if __name__ == "__main__":
    unittest.main()

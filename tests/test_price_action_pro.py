import unittest
from unittest.mock import patch
import sys
from pathlib import Path

import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import price_action_pro_backtest as replay

from price_action_pro.engine import analyze, confirmed_swings, validate_bars, _swings_confirmed_before, _pullback_zone_reclaim, _order_block_zone, _opposing_swing_before
from price_action_pro.config import CONFIG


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

    def test_engine_sweep_pivots_match_prefix_reference(self):
        data = bars_from([100 + ((i * 17) % 23) - 11 for i in range(180)])
        swings = confirmed_swings(data)
        for sweep_i in range(30, len(data)):
            actual = _swings_confirmed_before(swings, sweep_i)
            expected = confirmed_swings(data[:sweep_i + 1])
            self.assertEqual(actual, (expected["highs"], expected["lows"]))

    def test_choch_uses_latest_opposing_swing_inside_structure_lookback(self):
        swings = {
            "highs": [(5, 120.0), (35, 115.0), (48, 110.0)],
            "lows": [(8, 90.0), (38, 95.0), (49, 97.0)],
        }
        with patch.dict(CONFIG, {"structure_lookback": 20}):
            self.assertEqual(_opposing_swing_before(swings, 50, True), (48, 110.0))
            self.assertIsNone(_opposing_swing_before(swings, 34, True))
            self.assertEqual(_opposing_swing_before(swings, 50, False), (49, 97.0))

    def test_separated_fvg_and_ob_do_not_create_a_false_zone_between_them(self):
        gap_bar = {"open": 94.0, "high": 96.0, "low": 93.5, "close": 95.5, "volume": 100.0}
        touched, reclaimed, zones = _pullback_zone_reclaim(
            gap_bar, True, 100.0, 102.0, 80.0, 90.0, True, True
        )
        self.assertFalse(touched)
        self.assertFalse(reclaimed)
        self.assertEqual(zones, ())

    def test_valid_fvg_and_ob_are_checked_independently(self):
        fvg_bar = {"open": 100.5, "high": 101.8, "low": 100.2, "close": 101.6, "volume": 100.0}
        touched, reclaimed, zones = _pullback_zone_reclaim(
            fvg_bar, True, 100.0, 102.0, 80.0, 90.0, True, True
        )
        self.assertTrue(touched)
        self.assertTrue(reclaimed)
        self.assertEqual(zones, ("FVG",))

        ob_bar = {"open": 85.0, "high": 89.0, "low": 84.0, "close": 88.0, "volume": 100.0}
        touched, reclaimed, zones = _pullback_zone_reclaim(
            ob_bar, True, 100.0, 102.0, 80.0, 90.0, True, True
        )
        self.assertTrue(touched)
        self.assertTrue(reclaimed)
        self.assertEqual(zones, ("OB",))

    def test_bearish_zones_are_checked_independently(self):
        gap_bar = {"open": 105.0, "high": 106.0, "low": 104.0, "close": 104.5, "volume": 100.0}
        touched, reclaimed, zones = _pullback_zone_reclaim(
            gap_bar, False, 100.0, 102.0, 110.0, 120.0, True, True
        )
        self.assertFalse(touched)
        self.assertFalse(reclaimed)
        self.assertEqual(zones, ())

    def test_order_block_requires_displacement_close_beyond_nearest_opposing_candle(self):
        data = [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 99.5, "volume": 100.0},
            {"open": 99.5, "high": 100.0, "low": 98.0, "close": 98.5, "volume": 100.0},
            {"open": 98.5, "high": 102.0, "low": 98.0, "close": 99.8, "volume": 100.0},
        ]
        valid, low, high = _order_block_zone(data, 0, 2, True)
        self.assertFalse(valid)
        self.assertEqual((low, high), (0.0, 0.0))

        data[2]["close"] = 100.5
        valid, low, high = _order_block_zone(data, 0, 2, True)
        self.assertTrue(valid)
        self.assertEqual((low, high), (98.0, 100.0))

    def test_intrabar_stop_precedes_sell_signal_at_next_open(self):
        frame = pd.DataFrame({
            "open": [100.0, 100.0, 101.0],
            "high": [101.0, 110.0, 102.0],
            "low": [99.0, 94.0, 100.0],
            "close": [100.0, 105.0, 101.0],
        })
        _, _, reason, tp1, exit_index = replay.simulate_trade(
            "ETHUSDT", 100.0, 95.0, 1, frame, {1}, 1.0
        )
        self.assertEqual(reason, "STOP")
        self.assertFalse(tp1)
        self.assertEqual(exit_index, 1)

    def test_partial_take_profit_precedes_next_open_sell_exit(self):
        frame = pd.DataFrame({
            "open": [100.0, 100.0, 105.0],
            "high": [101.0, 110.0, 106.0],
            "low": [99.0, 99.0, 104.0],
            "close": [100.0, 108.0, 105.0],
        })
        _, _, reason, tp1, exit_index = replay.simulate_trade(
            "ETHUSDT", 100.0, 95.0, 1, frame, {1}, 1.0
        )
        self.assertEqual(reason, "PRICE_ACTION_SELL")
        self.assertTrue(tp1)
        self.assertEqual(exit_index, 2)

    def test_replay_setup_delegates_to_canonical_engine(self):
        candidate = {
            "side": "BUY", "stop_loss": 95.0, "score": 9,
            "sweep_index": 90, "choch_index": 94, "volume_ratio": 1.5,
            "htf_bias": {"4h": "BULL", "1d": "NEUTRAL"},
            "evidence": {"fair_value_gap": True, "order_block": False},
            "signal_close": 100.0,
        }
        with patch.object(replay, "analyze", return_value=candidate) as mocked:
            result = replay.setup_at("ETHUSDT", bars_from([100.0] * 100), [], [], 99)
        mocked.assert_called_once()
        self.assertEqual(result["side"], "BUY")
        self.assertEqual(result["stop"], 95.0)
        self.assertEqual(result["bias4"], "BULL")
        self.assertEqual(result["signal_close"], 100.0)

    def test_higher_timeframe_context_excludes_unclosed_bar(self):
        frame = pd.DataFrame({
            "open_time": pd.to_datetime([
                "2026-12-01T00:00:00Z",
                "2026-12-01T04:00:00Z",
                "2026-12-01T08:00:00Z",
            ], utc=True)
        })
        self.assertEqual(
            replay.completed_context_index(frame, pd.Timestamp("2026-12-01T03:00:00Z"), "4h"),
            -1,
        )
        self.assertEqual(
            replay.completed_context_index(frame, pd.Timestamp("2026-12-01T04:00:00Z"), "4h"),
            0,
        )

    def test_replay_uses_shared_engine_thresholds(self):
        self.assertEqual(replay.SWEEP_WINDOW, CONFIG["sweep_lookback"])
        self.assertEqual(replay.PULLBACK_WINDOW, CONFIG["pullback_window"])
        self.assertEqual(replay.MIN_VOL_RATIO, CONFIG["minimum_volume_ratio"])
        self.assertEqual(replay.MIN_SCORE, CONFIG["minimum_score"])
        self.assertEqual(replay.TP1_R, CONFIG["tp1_r"])
        self.assertEqual(replay.TP2_R, CONFIG["tp2_r"])

    def test_htf_alignment_is_configured_as_bonus(self):
        self.assertTrue(CONFIG["htf_alignment_is_bonus"])

    def test_equal_liquidity_pool_uses_atr_tolerance(self):
        self.assertTrue(replay.equal_liquidity_pool([(1, 100.0), (2, 100.1)], 1.0))
        self.assertFalse(replay.equal_liquidity_pool([(1, 100.0), (2, 101.0)], 1.0))

    def test_candle_evidence_requires_directional_rejection_or_strength(self):
        bullish = pd.Series({"open": 100.0, "high": 104.0, "low": 99.0, "close": 103.5})
        bearish = pd.Series({"open": 103.0, "high": 104.0, "low": 99.0, "close": 99.5})
        self.assertTrue(replay.candle_pattern_evidence(bullish, True))
        self.assertTrue(replay.candle_pattern_evidence(bearish, False))
        self.assertFalse(replay.candle_pattern_evidence(bullish, False))

    def test_flat_series_has_no_trade(self):
        data = bars_from([100.0] * 100)
        self.assertIsNone(analyze("ETHUSDT", data, data, data))

    def test_insufficient_history_has_no_trade(self):
        self.assertIsNone(analyze("ETHUSDT", bars_from([100, 101, 102])))


    def test_optimized_pivots_match_reference_and_respect_confirmation(self):
        closes = [100 + ((i * 17) % 23) - 11 for i in range(260)]
        frame = pd.DataFrame({
            "open": closes,
            "high": [x + (i % 5) + 0.5 for i, x in enumerate(closes)],
            "low": [x - (i % 7) - 0.5 for i, x in enumerate(closes)],
            "close": closes,
            "volume": [1000 + i for i in range(len(closes))],
        })
        for i in range(80, len(frame)):
            expected_highs, expected_lows = [], []
            end = i - replay.PIVOT_R
            start = max(replay.PIVOT_L, end - 60)
            for p in range(start, end):
                w = frame.iloc[p-replay.PIVOT_L:p+replay.PIVOT_R+1]
                h, lo = float(frame.high.iloc[p]), float(frame.low.iloc[p])
                if h == float(w.high.max()) and int((w.high == h).sum()) == 1:
                    expected_highs.append((p, h))
                if lo == float(w.low.min()) and int((w.low == lo).sum()) == 1:
                    expected_lows.append((p, lo))
            self.assertEqual(replay.pivots_before(frame, i), (expected_highs, expected_lows))
        self.assertTrue(all(p < 100 for p, _ in replay.pivots_before(frame, 102)[0]))
        self.assertTrue(all(p < 100 for p, _ in replay.pivots_before(frame, 102)[1]))

    def test_vectorized_atr_matches_reference(self):
        closes = [100 + ((i * 13) % 19) for i in range(180)]
        frame = pd.DataFrame({
            "open": closes,
            "high": [x + 2 + (i % 3) for i, x in enumerate(closes)],
            "low": [x - 2 - (i % 4) for i, x in enumerate(closes)],
            "close": closes,
            "volume": [500 + i for i in range(len(closes))],
        })
        for i in range(replay.ATR_N, len(frame)):
            tr = []
            for k in range(i-replay.ATR_N+1, i+1):
                prev = float(frame.close.iloc[k-1])
                high, low = float(frame.high.iloc[k]), float(frame.low.iloc[k])
                tr.append(max(high-low, abs(high-prev), abs(low-prev)))
            self.assertAlmostEqual(replay.atr_at(frame, i), sum(tr)/replay.ATR_N, places=10)


    def test_end_to_end_synthetic_buy_requires_sweep_choch_displacement_and_reclaim(self):
        data = bars_from([100.0] * 100)
        # Sweep below a previously confirmed low, then a bullish displacement
        # that breaks the pre-sweep opposing swing, followed by an FVG reclaim.
        data[90] = {"open": 100.2, "high": 100.8, "low": 99.9, "close": 100.5, "volume": 100.0}
        data[91] = {"open": 102.0, "high": 103.0, "low": 101.0, "close": 102.5, "volume": 100.0}
        data[93] = {"open": 104.0, "high": 107.0, "low": 104.0, "close": 106.5, "volume": 100.0}
        data[99] = {"open": 103.2, "high": 104.5, "low": 103.1, "close": 104.2, "volume": 150.0}
        swings = {
            "highs": [(70, 102.0), (88, 103.0)],
            "lows": [(80, 100.0), (85, 100.1)],
        }
        with (
            patch("price_action_pro.engine.confirmed_swings", return_value=swings),
            patch("price_action_pro.engine._atr", return_value=1.0),
            patch("price_action_pro.engine._bias", return_value="BULL"),
            patch("price_action_pro.engine._volume_ratio", return_value=1.5),
            patch("price_action_pro.engine._equal_liquidity_pool", return_value=True),
            patch("price_action_pro.engine._candle_evidence", return_value=(True, False)),
        ):
            candidate = analyze("ETHUSDT", data, data, data)

        self.assertIsNotNone(candidate)
        self.assertEqual(candidate["side"], "BUY")
        self.assertEqual(candidate["setup"], "SWEEP_THEN_CHOCH_DISPLACEMENT_THEN_PULLBACK")
        self.assertEqual(candidate["sweep_index"], 90)
        self.assertEqual(candidate["choch_index"], 93)
        self.assertTrue(candidate["evidence"]["liquidity_sweep"])
        self.assertTrue(candidate["evidence"]["structure_break_after_sweep"])
        self.assertTrue(candidate["evidence"]["directional_displacement"])
        self.assertTrue(candidate["evidence"]["pullback_reclaim"])
        self.assertIn("FVG", candidate["evidence"]["pullback_zones_touched"])
        self.assertGreater(candidate["take_profit_2"], candidate["take_profit_1"])


    def _synthetic_buy_fixture(self):
        data = bars_from([100.0] * 100)
        data[90] = {"open": 100.2, "high": 100.8, "low": 99.9, "close": 100.5, "volume": 100.0}
        data[91] = {"open": 102.0, "high": 103.0, "low": 101.0, "close": 102.5, "volume": 100.0}
        data[93] = {"open": 104.0, "high": 107.0, "low": 104.0, "close": 106.5, "volume": 100.0}
        data[99] = {"open": 103.2, "high": 104.5, "low": 103.1, "close": 104.2, "volume": 150.0}
        swings = {
            "highs": [(70, 102.0), (88, 103.0)],
            "lows": [(80, 100.0), (85, 100.1)],
        }
        return data, swings

    def _analyze_synthetic_fixture(self, data, swings):
        with (
            patch("price_action_pro.engine.confirmed_swings", return_value=swings),
            patch("price_action_pro.engine._atr", return_value=1.0),
            patch("price_action_pro.engine._bias", return_value="BULL"),
            patch("price_action_pro.engine._volume_ratio", return_value=1.5),
            patch("price_action_pro.engine._equal_liquidity_pool", return_value=True),
            patch("price_action_pro.engine._candle_evidence", return_value=(True, False)),
        ):
            return analyze("ETHUSDT", data, data, data)

    def test_no_buy_without_liquidity_sweep(self):
        data, swings = self._synthetic_buy_fixture()
        data[90] = {"open": 100.2, "high": 100.8, "low": 100.01, "close": 100.5, "volume": 100.0}
        self.assertIsNone(self._analyze_synthetic_fixture(data, swings))

    def test_no_buy_without_pullback_zone_reclaim(self):
        data, swings = self._synthetic_buy_fixture()
        data[99] = {"open": 102.1, "high": 102.5, "low": 102.0, "close": 102.3, "volume": 150.0}
        self.assertIsNone(self._analyze_synthetic_fixture(data, swings))


    def test_end_to_end_synthetic_sell_requires_high_sweep_choch_displacement_and_reclaim(self):
        data, bullish_swings = self._synthetic_buy_fixture()
        # Mirror the BUY fixture around price=200 to create a bearish sequence.
        mirrored = [{
            "open": 200.0 - b["open"],
            "high": 200.0 - b["low"],
            "low": 200.0 - b["high"],
            "close": 200.0 - b["close"],
            "volume": b["volume"],
        } for b in data]
        swings = {
            "highs": [(i, 200.0 - p) for i, p in bullish_swings["lows"]],
            "lows": [(i, 200.0 - p) for i, p in bullish_swings["highs"]],
        }
        with (
            patch("price_action_pro.engine.confirmed_swings", return_value=swings),
            patch("price_action_pro.engine._atr", return_value=1.0),
            patch("price_action_pro.engine._bias", return_value="BEAR"),
            patch("price_action_pro.engine._volume_ratio", return_value=1.5),
            patch("price_action_pro.engine._equal_liquidity_pool", return_value=True),
            patch("price_action_pro.engine._candle_evidence", return_value=(False, True)),
        ):
            candidate = analyze("ETHUSDT", mirrored, mirrored, mirrored)

        self.assertIsNotNone(candidate)
        self.assertEqual(candidate["side"], "SELL")
        self.assertEqual(candidate["sweep_index"], 90)
        self.assertEqual(candidate["choch_index"], 93)
        self.assertTrue(candidate["evidence"]["liquidity_sweep"])
        self.assertTrue(candidate["evidence"]["structure_break_after_sweep"])
        self.assertTrue(candidate["evidence"]["directional_displacement"])
        self.assertTrue(candidate["evidence"]["pullback_reclaim"])
        self.assertLess(candidate["take_profit_2"], candidate["take_profit_1"])

    def test_bearish_signal_exits_existing_spot_inventory_only(self):
        frame = pd.DataFrame({
            "open": [100.0, 100.0, 99.0, 98.0],
            "high": [101.0, 101.0, 100.0, 99.0],
            "low": [99.0, 98.0, 97.0, 96.0],
            "close": [100.0, 99.0, 98.0, 97.0],
        })
        _, _, reason, _, exit_index = replay.simulate_trade(
            "ETHUSDT", 100.0, 90.0, 1, frame, {1}, 1.0
        )
        self.assertEqual(reason, "PRICE_ACTION_SELL")
        self.assertEqual(exit_index, 2)

    def test_sell_signal_exits_at_open_immediately_after_signal_candle(self):
        frame = pd.DataFrame({
            "open": [100.0, 99.0, 98.0],
            "high": [101.0, 100.0, 99.0],
            "low": [99.0, 98.0, 97.0],
            "close": [100.0, 99.0, 98.0],
        })
        _, _, reason, _, exit_index = replay.simulate_trade(
            "ETHUSDT", 100.0, 90.0, 1, frame, {0}, 1.0
        )
        self.assertEqual(reason, "PRICE_ACTION_SELL")
        self.assertEqual(exit_index, 1)

    def test_bearish_signal_cannot_create_a_short_without_spot_inventory(self):
        frame = pd.DataFrame({
            "open": [100.0, 99.0, 98.0],
            "high": [101.0, 100.0, 99.0],
            "low": [99.0, 98.0, 97.0],
            "close": [100.0, 99.0, 98.0],
        })
        pnl, fees, reason, tp1, exit_index = replay.simulate_trade(
            "ETHUSDT", 100.0, 90.0, 1, frame, {1}, 0.0
        )
        self.assertEqual((pnl, fees), (0.0, 0.0))
        self.assertEqual(reason, "END")
        self.assertFalse(tp1)
        self.assertEqual(exit_index, 2)



    def test_pullback_touch_then_later_candle_reclaims_without_retouch(self):
        from price_action_pro.engine import _pullback_zone_reclaim_sequence
        pullback = [
            # First candle tests the FVG but does not reclaim it.
            {"open": 103.0, "high": 103.5, "low": 100.5, "close": 101.0, "volume": 100.0},
            # Next candle reclaims above the zone without intersecting it again.
            {"open": 103.0, "high": 104.5, "low": 102.5, "close": 104.0, "volume": 120.0},
        ]
        touched, reclaimed, zones = _pullback_zone_reclaim_sequence(
            pullback, True, 100.0, 102.0, 0.0, 0.0, True, False
        )
        self.assertTrue(touched)
        self.assertTrue(reclaimed)
        self.assertEqual(zones, ("FVG",))

    def test_pullback_reclaim_still_requires_a_prior_zone_touch(self):
        from price_action_pro.engine import _pullback_zone_reclaim_sequence
        pullback = [
            {"open": 103.0, "high": 104.5, "low": 102.5, "close": 104.0, "volume": 120.0},
        ]
        touched, reclaimed, zones = _pullback_zone_reclaim_sequence(
            pullback, True, 100.0, 102.0, 0.0, 0.0, True, False
        )
        self.assertFalse(touched)
        self.assertFalse(reclaimed)
        self.assertEqual(zones, ())

    def test_pullback_touch_without_directional_reclaim_is_not_a_signal(self):
        from price_action_pro.engine import _pullback_zone_reclaim_sequence
        pullback = [
            {"open": 103.0, "high": 103.5, "low": 100.5, "close": 101.0, "volume": 100.0},
            {"open": 101.0, "high": 101.5, "low": 100.8, "close": 100.8, "volume": 100.0},
        ]
        touched, reclaimed, zones = _pullback_zone_reclaim_sequence(
            pullback, True, 100.0, 102.0, 0.0, 0.0, True, False
        )
        self.assertTrue(touched)
        self.assertFalse(reclaimed)
        self.assertEqual(zones, ("FVG",))


    def test_point_in_time_universe_selects_top_eligible_symbols_and_excludes_btc(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"universe.csv"
            path.write_text(
                "snapshot_time_utc,symbol,quote_volume_24h_usdt,spot_trading_allowed\\n"
                "2026-12-01T00:00:00Z,ETHUSDT,9000000,true\\n"
                "2026-12-01T00:00:00Z,SOLUSDT,8000000,true\\n"
                "2026-12-01T00:00:00Z,BTCUSDT,50000000,true\\n"
                "2026-12-01T00:00:00Z,LOWUSDT,1000000,true\\n"
                "2026-12-01T00:00:00Z,NOUSDT,9000000,false\\n",
                encoding="utf-8"
            )
            snapshots=replay.load_point_in_time_universe(path,5_000_000,1)
            self.assertEqual(snapshots[0][1],("ETHUSDT",))
            self.assertEqual(replay.all_manifest_symbols(snapshots),["ETHUSDT"])

    def test_point_in_time_universe_rejects_stale_or_gapped_snapshots(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"universe.csv"
            path.write_text(
                "snapshot_time_utc,symbol,quote_volume_24h_usdt,spot_trading_allowed\\n"
                "2026-12-01T00:00:00Z,ETHUSDT,9000000,true\\n"
                "2026-12-03T00:00:00Z,ETHUSDT,9000000,true\\n",
                encoding="utf-8"
            )
            snapshots=replay.load_point_in_time_universe(path,5_000_000,10)
            with self.assertRaises(ValueError):
                replay.validate_snapshot_coverage(snapshots,pd.Timestamp("2026-12-01T00:00:00Z"),pd.Timestamp("2026-12-03T01:00:00Z"))

    def test_point_in_time_universe_uses_latest_snapshot_without_lookahead(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"universe.csv"
            path.write_text(
                "snapshot_time_utc,symbol,quote_volume_24h_usdt,spot_trading_allowed\\n"
                "2026-12-01T00:00:00Z,ETHUSDT,9000000,true\\n"
                "2026-12-02T00:00:00Z,SOLUSDT,9000000,true\\n",
                encoding="utf-8"
            )
            snapshots=replay.load_point_in_time_universe(path,5_000_000,10)
            self.assertEqual(replay.active_symbols_at(snapshots,pd.Timestamp("2026-12-01T23:00:00Z")),("ETHUSDT",))
            self.assertEqual(replay.active_symbols_at(snapshots,pd.Timestamp("2026-12-02T01:00:00Z")),("SOLUSDT",))

    def test_point_in_time_universe_rejects_naive_timestamps(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"universe.csv"
            path.write_text(
                "snapshot_time_utc,symbol,quote_volume_24h_usdt,spot_trading_allowed\\n"
                "2026-12-01 00:00:00,ETHUSDT,9000000,true\\n",
                encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                replay.load_point_in_time_universe(path,5_000_000,10)

if __name__ == "__main__":
    unittest.main()

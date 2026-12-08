import copy
import unittest
from unittest.mock import patch

import pandas as pd

import main
from spot_position_manager import build_open_spot_position


class SpotSignalIntegrationTests(unittest.TestCase):
    def make_buy(self):
        return {
            "symbol": "ETHUSDT", "signal": "BUY", "score": 96,
            "strength": "STRONG", "signal_mode": "TREND", "signal_timeframe": "1h",
            "candle_time": "2026-01-01T00:00:00+00:00",
            "price": 100.0, "entry": 100.0, "stop_loss": 95.0,
            "tp1": 109.0, "tp2": 112.0, "position_quantity": 2.0,
            "reasons": ["closed 1H setup"],
        }

    def test_buy_delivery_opens_one_tracked_spot_position(self):
        state = main.get_empty_state()
        history = []
        with patch("main.prepare_signal_message", return_value="BUY TEST"), \
             patch("main.save_bot_state", return_value=True), \
             patch("main.send_telegram_message", return_value=True), \
             patch("main.save_signal_history", return_value=True):
            result = main.process_signal(make_buy_signal(), state, history)
        self.assertTrue(result["sent"])
        self.assertIn("ETHUSDT", state["spot_positions"])
        self.assertEqual(state["spot_positions"]["ETHUSDT"]["remaining_quantity"], 2.0)
        self.assertEqual(len(history), 1)

    def test_buy_does_not_pyramid_same_symbol(self):
        state = main.get_empty_state()
        state["spot_positions"]["ETHUSDT"] = build_open_spot_position(
            self.make_buy(), "2026-01-01T01:00:00+00:00"
        )
        with patch("main.prepare_signal_message") as prepare:
            result = main.process_signal(self.make_buy(), state, [])
        self.assertEqual(result["reason"], "POSITION_ALREADY_OPEN")
        prepare.assert_not_called()

    def test_sell_without_open_buy_never_sends_short_alert(self):
        state = main.get_empty_state()
        sell = {**self.make_buy(), "signal": "SELL", "candle_time": "2026-01-01T02:00:00+00:00"}
        with patch("main.send_telegram_message") as send:
            result = main.process_signal(sell, state, [])
        self.assertEqual(result["reason"], "SPOT_SHORT_DISABLED_NO_OPEN_POSITION")
        send.assert_not_called()

    def test_aggregate_open_notional_cap_blocks_additional_buy(self):
        state = main.get_empty_state()
        history = []
        first = self.make_buy()
        with patch("main.prepare_signal_message", return_value="BUY TEST"), \
             patch("main.save_bot_state", return_value=True), \
             patch("main.send_telegram_message", return_value=True), \
             patch("main.save_signal_history", return_value=True):
            first_result = main.process_signal(first, state, history)
        self.assertTrue(first_result["sent"])

        second = {**self.make_buy(), "symbol": "SOLUSDT", "position_quantity": 9.0,
                  "candle_time": "2026-01-01T01:00:00+00:00"}
        with patch("main.prepare_signal_message") as prepare:
            result = main.process_signal(second, state, history)
        self.assertEqual(result["reason"], "SPOT_AGGREGATE_EXPOSURE_CAP")
        self.assertAlmostEqual(result["open_notional_usdt"], 200.0)
        self.assertAlmostEqual(result["requested_notional_usdt"], 900.0)
        prepare.assert_not_called()

    def test_sell_closes_only_an_existing_spot_buy(self):
        state = main.get_empty_state()
        state["spot_positions"]["ETHUSDT"] = build_open_spot_position(
            self.make_buy(), "2026-01-01T01:00:00+00:00"
        )
        sell = {**self.make_buy(), "signal": "SELL", "price": 108.0,
                "candle_time": "2026-01-01T02:00:00+00:00"}
        with patch("main.send_telegram_message", return_value=True), \
             patch("main.save_bot_state", return_value=True):
            result = main.process_signal(sell, state, [])
        self.assertTrue(result["sent"])
        self.assertIn("ETHUSDT", state["spot_positions"])
        self.assertEqual(state["spot_positions"]["ETHUSDT"]["status"], "OPEN")
        self.assertFalse(state["spot_positions"]["ETHUSDT"]["exit_alert_pending"]["execution_confirmed"])
        self.assertEqual(state["spot_position_events"][-1]["event"], "SELL_SIGNAL_ALERT_ONLY")
        self.assertFalse(state["spot_position_events"][-1]["execution_confirmed"])


def make_buy_signal():
    return {
        "symbol": "ETHUSDT", "signal": "BUY", "score": 96,
        "strength": "STRONG", "signal_mode": "TREND", "signal_timeframe": "1h",
        "candle_time": "2026-01-01T00:00:00+00:00",
        "price": 100.0, "entry": 100.0, "stop_loss": 95.0,
        "tp1": 109.0, "tp2": 112.0, "position_quantity": 2.0,
        "reasons": ["closed 1H setup"],
    }


class SpotExitMonitorIntegrationTests(unittest.TestCase):
    def test_stop_alert_closes_position_only_after_telegram_success(self):
        buy = {
            "symbol": "ETHUSDT", "signal": "BUY", "entry": 100.0,
            "stop_loss": 95.0, "tp1": 109.0, "tp2": 112.0,
            "position_quantity": 2.0, "candle_time": "2026-01-01T00:00:00+00:00",
        }
        position = build_open_spot_position(buy, "2026-01-01T01:00:00+00:00")
        frame = pd.DataFrame([{
            "open_time": pd.Timestamp("2026-01-01T01:00:00Z"),
            "close_time": pd.Timestamp("2026-01-01T01:59:59.999Z"),
            "high": 101.0, "low": 94.0, "close": 96.0,
            "ema21": 99.0, "macd_hist": -0.1,
        }])
        state = {"spot_positions": {"ETHUSDT": position}, "spot_position_events": []}
        with patch("main.get_klines", return_value=frame), \
             patch("main.add_indicators", return_value=frame), \
             patch("main.send_telegram_message", return_value=True), \
             patch("main.save_bot_state", return_value=True):
            stats = main.manage_open_spot_positions(state)
        self.assertEqual(stats["events"], 1)
        self.assertIn("ETHUSDT", state["spot_positions"])
        tracked = state["spot_positions"]["ETHUSDT"]
        self.assertEqual(tracked["status"], "OPEN")
        self.assertEqual(tracked["remaining_quantity"], 2.0)
        self.assertEqual(tracked["exit_alert_pending"]["event"], "STOP_LOSS")
        self.assertFalse(tracked["exit_alert_pending"]["execution_confirmed"])
        self.assertEqual(state["spot_position_events"][-1]["event"], "EXIT_ALERT_ONLY")
        self.assertFalse(state["spot_position_events"][-1]["execution_confirmed"])

    def test_ambiguous_telegram_exit_is_journaled_and_not_retried(self):
        buy = {
            "symbol": "ETHUSDT", "signal": "BUY", "entry": 100.0,
            "stop_loss": 95.0, "tp1": 109.0, "tp2": 112.0,
            "position_quantity": 2.0, "candle_time": "2026-01-01T00:00:00+00:00",
        }
        position = build_open_spot_position(buy, "2026-01-01T01:00:00+00:00")
        frame = pd.DataFrame([{
            "open_time": pd.Timestamp("2026-01-01T01:00:00Z"),
            "close_time": pd.Timestamp("2026-01-01T01:59:59.999Z"),
            "high": 101.0, "low": 94.0, "close": 96.0,
            "ema21": 99.0, "macd_hist": -0.1,
        }])
        state = {"spot_positions": {"ETHUSDT": position}, "spot_position_events": [], "notification_outbox": {}}
        with patch("main.get_klines", return_value=frame), \
             patch("main.add_indicators", return_value=frame), \
             patch("main.send_telegram_message", return_value=False), \
             patch("main.save_bot_state", return_value=True):
            stats = main.manage_open_spot_positions(state)
        self.assertEqual(stats["errors"], 1)
        tracked = state["spot_positions"]["ETHUSDT"]
        self.assertEqual(tracked["status"], "OPEN")
        self.assertEqual(tracked["exit_alert_pending"]["event"], "STOP_LOSS")
        self.assertEqual(state["spot_position_events"][-1]["event"], "EXIT_ALERT_ONLY")
        self.assertEqual(len(state["notification_outbox"]), 1)
        record = next(iter(state["notification_outbox"].values()))
        self.assertEqual(record["status"], "delivery_unknown")
        with patch("main.get_klines") as get_klines, patch("main.send_telegram_message") as send:
            again = main.manage_open_spot_positions(state)
        self.assertEqual(again["events"], 0)
        get_klines.assert_not_called()
        send.assert_not_called()

    def test_buy_is_not_sent_when_pre_send_state_save_fails(self):
        state = main.get_empty_state()
        history = []
        with patch("main.prepare_signal_message", return_value="BUY TEST"), \
             patch("main.save_bot_state", return_value=False) as save, \
             patch("main.send_telegram_message") as send:
            result = main.process_signal(make_buy_signal(), state, history)
        self.assertEqual(result["reason"], "STATE_SAVE_FAILED_BEFORE_ALERT")
        save.assert_called_once()
        send.assert_not_called()
        self.assertNotIn("ETHUSDT", state["spot_positions"])

    def test_ambiguous_buy_delivery_reserves_exposure_and_blocks_repeat(self):
        state = main.get_empty_state()
        history = []
        with patch("main.prepare_signal_message", return_value="BUY TEST"), \
             patch("main.save_bot_state", return_value=True), \
             patch("main.send_telegram_message", return_value=False) as send:
            result = main.process_signal(make_buy_signal(), state, history)
            repeat = main.process_signal(make_buy_signal(), state, history)
        self.assertEqual(result["reason"], "ALERT_DELIVERY_UNKNOWN")
        self.assertEqual(repeat["reason"], "DUPLICATE")
        send.assert_called_once()
        self.assertEqual(state["spot_positions"]["ETHUSDT"]["status"], "PENDING_ENTRY_ALERT")
        self.assertAlmostEqual(main.get_open_spot_notional_usdt(state), 200.0)
        record = next(iter(state["notification_outbox"].values()))
        self.assertEqual(record["status"], "delivery_unknown")

    def test_restart_converts_unacknowledged_sending_to_unknown_without_retry(self):
        saved = {
            "state_schema_version": main.STATE_SCHEMA_VERSION,
            "last_signals": {}, "spot_positions": {}, "spot_position_events": [],
            "notification_outbox": {"evt": {"status": "sending", "message": "test"}},
        }
        with patch("main.load_json_file", return_value=saved), \
             patch("main.save_bot_state", return_value=True):
            loaded = main.load_bot_state()
        self.assertEqual(loaded["notification_outbox"]["evt"]["status"], "delivery_unknown")

    def test_post_send_state_save_failure_is_recovered_as_unknown(self):
        state = main.get_empty_state()
        history = []
        durable_snapshots = []

        def save_state(snapshot):
            durable_snapshots.append(copy.deepcopy(snapshot))
            return len(durable_snapshots) == 1

        with patch("main.prepare_signal_message", return_value="BUY TEST"), \
             patch("main.save_bot_state", side_effect=save_state), \
             patch("main.send_telegram_message", return_value=True) as send:
            result = main.process_signal(make_buy_signal(), state, history)

        self.assertEqual(result["reason"], "STATE_SAVE_FAILED_AFTER_ALERT")
        send.assert_called_once()
        self.assertEqual(durable_snapshots[0]["notification_outbox"][next(iter(durable_snapshots[0]["notification_outbox"]))]["status"], "sending")
        disk_state = durable_snapshots[0]
        with patch("main.load_json_file", return_value=disk_state), \
             patch("main.save_bot_state", return_value=True):
            recovered = main.load_bot_state()
        record = next(iter(recovered["notification_outbox"].values()))
        self.assertEqual(record["status"], "delivery_unknown")
        self.assertEqual(recovered["spot_positions"]["ETHUSDT"]["status"], "PENDING_ENTRY_ALERT")


if __name__ == "__main__":
    unittest.main()



class SpotClosedCandleBoundaryTests(unittest.TestCase):
    def test_forming_and_boundary_candles_are_excluded(self):
        now = pd.Timestamp("2026-11-12T10:30:00Z")
        frame = pd.DataFrame([
            {
                "open_time": pd.Timestamp("2026-11-12T08:00:00Z"),
                "close_time": pd.Timestamp("2026-11-12T08:59:59.999Z"),
                "high": 101.0, "low": 99.0, "close": 100.0,
            },
            {
                "open_time": pd.Timestamp("2026-11-12T09:00:00Z"),
                "close_time": pd.Timestamp("2026-11-12T09:59:59.999Z"),
                "high": 150.0, "low": 50.0, "close": 100.0,
            },
            {
                "open_time": pd.Timestamp("2026-11-12T10:00:00Z"),
                "close_time": pd.Timestamp("2026-11-12T10:59:59.999Z"),
                "high": 999.0, "low": 1.0, "close": 100.0,
            },
        ])
        closed = main._latest_closed_spot_candles(frame, now)
        self.assertEqual(len(closed), 2)
        self.assertEqual(
            closed.iloc[-1]["open_time"],
            pd.Timestamp("2026-11-12T09:00:00Z"),
        )
        self.assertTrue((pd.to_datetime(closed["close_time"], utc=True) < now).all())

    def test_candle_closing_exactly_at_now_is_not_yet_accepted(self):
        now = pd.Timestamp("2026-11-12T10:00:00Z")
        frame = pd.DataFrame([{
            "open_time": pd.Timestamp("2026-11-12T09:00:00Z"),
            "close_time": now,
            "high": 150.0, "low": 50.0, "close": 100.0,
        }])
        self.assertTrue(main._latest_closed_spot_candles(frame, now).empty)


class NotificationOutboxRetentionTests(unittest.TestCase):
    def test_oldest_terminal_records_are_pruned_to_hard_limit(self):
        outbox = {
            f"done-{i}": {"status": "delivered", "message": "x"}
            for i in range(500)
        }
        outbox["in-flight"] = {"status": "sending", "message": "keep"}
        self.assertTrue(main._trim_notification_outbox(outbox, max_entries=500))
        self.assertEqual(len(outbox), 500)
        self.assertIn("in-flight", outbox)
        self.assertNotIn("done-0", outbox)
        self.assertIn("done-499", outbox)

    def test_capacity_is_not_freed_by_evicting_in_flight_records(self):
        outbox = {
            f"sending-{i}": {"status": "sending", "message": "keep"}
            for i in range(501)
        }
        self.assertFalse(main._trim_notification_outbox(outbox, max_entries=500))
        self.assertEqual(len(outbox), 501)
        self.assertIn("sending-0", outbox)
        self.assertIn("sending-500", outbox)

    def test_notification_intent_blocks_when_no_terminal_record_can_be_pruned(self):
        state = main.get_empty_state()
        state["notification_outbox"] = {
            f"sending-{i}": {"status": "sending", "message": "keep"}
            for i in range(500)
        }
        with patch("main.save_bot_state") as save:
            result = main._record_notification_intent(
                state, "new-event", "message", {"symbol": "ETHUSDT"}
            )
        self.assertFalse(result)
        self.assertNotIn("new-event", state["notification_outbox"])
        self.assertEqual(len(state["notification_outbox"]), 500)
        save.assert_not_called()


    def test_load_trims_legacy_oversized_outbox_and_persists_recovery(self):
        saved = {
            "state_schema_version": main.STATE_SCHEMA_VERSION,
            "last_signals": {}, "spot_positions": {}, "spot_position_events": [],
            "notification_outbox": {
                f"old-{i}": {"status": "delivered", "message": "x"}
                for i in range(505)
            },
        }
        with patch("main.load_json_file", return_value=saved), \
             patch("main.save_bot_state", return_value=True) as save:
            loaded = main.load_bot_state()
        self.assertEqual(len(loaded["notification_outbox"]), 500)
        self.assertNotIn("old-0", loaded["notification_outbox"])
        self.assertIn("old-504", loaded["notification_outbox"])
        save.assert_called_once()

#!/usr/bin/env python3
"""Closed-candle historical replay of the repository signal engine. No orders or Telegram."""
import json, os, time, cProfile, pstats, io, resource, math
from pathlib import Path
import pandas as pd
import requests
import main
from portfolio_ledger import portfolio_ledger, portfolio_ledger_self_test
from historical_universe import build_point_in_time_universe
from spot_backtest_replay import simulate_spot_buy
from spot_event_ledger import spot_event_ledger, spot_event_ledger_self_test

BASE = os.getenv("BINANCE_BASE_URL", "https://data-api.binance.vision")
SYMBOL_OVERRIDE = [s.strip().upper().replace("/", "").replace("-", "") for s in os.getenv("BACKTEST_SYMBOLS", "").split(",") if s.strip()]
DAYS = max(30, min(365, int((os.getenv("BACKTEST_DAYS") or "180"))))
FEE_BPS = float((os.getenv("BACKTEST_FEE_BPS") or "10"))
SLIPPAGE_BPS = float((os.getenv("BACKTEST_SLIPPAGE_BPS") or "5"))
OUT = Path("backtest-results"); OUT.mkdir(exist_ok=True)
MS = {"1h":3600000,"30m":1800000,"4h":14400000,"1d":86400000}
# Daily/4H EMA200 context requires substantially more than 30 days of warm-up.
WARMUP_DAYS = 250
WARMUP_BARS = 200
SPOT_LONG_ONLY = True
EXIT_EXPERIMENT_MODE = os.getenv("EXIT_EXPERIMENT_MODE", "BASELINE").strip().upper()
EXIT_EXPERIMENTS = {
    "BASELINE": {"trend_invalidation_delay_bars": 0, "min_hold_hours_for_invalidation": 0.0, "tp1_fraction": 0.5},
    "INV_DELAY_1": {"trend_invalidation_delay_bars": 1, "min_hold_hours_for_invalidation": 0.0, "tp1_fraction": 0.5},
    "INV_DELAY_2": {"trend_invalidation_delay_bars": 2, "min_hold_hours_for_invalidation": 0.0, "tp1_fraction": 0.5},
    "INV_MIN_HOLD_2H": {"trend_invalidation_delay_bars": 0, "min_hold_hours_for_invalidation": 2.0, "tp1_fraction": 0.5},
    "INV_MIN_HOLD_4H": {"trend_invalidation_delay_bars": 0, "min_hold_hours_for_invalidation": 4.0, "tp1_fraction": 0.5},
    "TP1_30": {"trend_invalidation_delay_bars": 0, "min_hold_hours_for_invalidation": 0.0, "tp1_fraction": 0.3},
    "TP1_70": {"trend_invalidation_delay_bars": 0, "min_hold_hours_for_invalidation": 0.0, "tp1_fraction": 0.7},
}
if EXIT_EXPERIMENT_MODE not in EXIT_EXPERIMENTS:
    raise ValueError(f"Unknown EXIT_EXPERIMENT_MODE: {EXIT_EXPERIMENT_MODE}")
EXIT_EXPERIMENT_CONFIG = EXIT_EXPERIMENTS[EXIT_EXPERIMENT_MODE]
TIMEFRAME_LIMITS = {"1h": main.KLINE_LIMIT_MAIN, "30m": main.KLINE_LIMIT_CONFIRM,
                    "4h": main.KLINE_LIMIT_4H, "1d": main.KLINE_LIMIT_DAILY}
SESSION = requests.Session()

def filter_closed_before_end(d, end_ms, include_boundary_open=False):
    """Keep only closed candles before end; optionally retain the exact boundary-open 1H execution bar."""
    if d is None or d.empty:
        return d
    boundary=pd.to_datetime(end_ms,unit="ms",utc=True)
    if include_boundary_open:
        # The candle opening exactly at the exclusive end is execution-only:
        # it supplies the next-bar open for a signal on the final in-window candle.
        # The replay loop must never evaluate it as a signal candle.
        return d[(d["close_time"] < boundary) | (d["open_time"] == boundary)]
    return d[d["close_time"] < boundary]

def validate_finite_ohlcv(frame, context="OHLCV"):
    """Fail closed if any OHLCV row contains missing, malformed, or non-finite numeric data."""
    if frame is None or frame.empty:
        return True
    columns = ("open", "high", "low", "close", "volume")
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise RuntimeError(f"{context} is missing columns: {', '.join(missing)}")
    for column in columns:
        values = pd.to_numeric(frame[column], errors="coerce")
        if values.isna().any():
            raise RuntimeError(f"{context} contains missing or invalid {column} values")
        if not all(math.isfinite(float(value)) for value in values):
            raise RuntimeError(f"{context} contains non-finite {column} values")
    return True


def validate_boundary_execution_candle(frame, end_time):
    """Require the exact next-hour candle used only to execute the final in-window signal."""
    boundary = pd.Timestamp(end_time)
    if boundary.tzinfo is None:
        raise ValueError("end_time must be timezone-aware")
    boundary = boundary.tz_convert("UTC")
    if frame is None or frame.empty:
        raise RuntimeError("Missing boundary-open execution candle")
    if "open_time" not in frame or "close_time" not in frame:
        raise RuntimeError("Boundary execution candle is missing timestamp columns")
    matches = frame[frame["open_time"] == boundary]
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one boundary-open execution candle")
    candle = matches.iloc[0]
    if pd.isna(candle["close_time"]) or candle["close_time"] <= boundary:
        raise RuntimeError("Boundary execution candle has an invalid close_time")
    for column in ("open", "high", "low", "close", "volume"):
        try:
            value = float(candle[column])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError(f"Boundary execution candle has invalid {column}")
        if not math.isfinite(value):
            raise RuntimeError(f"Boundary execution candle has non-finite {column}")
    if any(float(candle[column]) <= 0 for column in ("open", "high", "low", "close")) or float(candle["volume"]) < 0:
        raise RuntimeError("Boundary execution candle has non-positive price or negative volume")
    return True


def resolve_symbol_execution_boundary(frame, global_end):
    """Use the global cutoff when available; otherwise the last available open candle for this symbol."""
    boundary=pd.Timestamp(global_end)
    if boundary.tzinfo is None:
        raise ValueError("global_end must be timezone-aware")
    boundary=boundary.tz_convert("UTC")
    if frame is None or frame.empty or "open_time" not in frame:
        raise RuntimeError("No 1H candle is available to establish this symbol's execution boundary")
    eligible=frame.loc[frame["open_time"]<=boundary,"open_time"]
    if eligible.empty:
        raise RuntimeError("No 1H execution candle exists on or before the global backtest end")
    return pd.Timestamp(eligible.max()).tz_convert("UTC")


def symbol_execution_boundary_self_test():
    end=pd.Timestamp("2026-11-14T06:00:00Z")
    frame=pd.DataFrame({
        "open_time":pd.to_datetime(["2026-11-14T04:00:00Z","2026-11-14T05:00:00Z"],utc=True),
        "close_time":pd.to_datetime(["2026-11-14T04:59:59.999Z","2026-11-14T05:59:59.999Z"],utc=True),
        "open":[100.0,101.0],"high":[102.0,103.0],"low":[99.0,100.0],
        "close":[101.0,102.0],"volume":[10.0,12.0],
    })
    boundary=resolve_symbol_execution_boundary(frame,end)
    assert boundary==pd.Timestamp("2026-11-14T05:00:00Z")
    assert list(replay_signal_indices(frame,0,boundary))==[0]
    frame.loc[len(frame)]={
        "open_time":end,"close_time":end+pd.Timedelta(hours=1)-pd.Timedelta(milliseconds=1),
        "open":102.0,"high":104.0,"low":101.0,"close":103.0,"volume":11.0
    }
    assert resolve_symbol_execution_boundary(frame,end)==end
    assert list(replay_signal_indices(frame,0,end))==[0,1]
    gap=frame.iloc[[0,2]].copy().reset_index(drop=True)
    try:
        replay_signal_indices(gap,0,end)
    except RuntimeError:
        pass
    else:
        raise AssertionError("A gap immediately before execution boundary must be rejected")
    try:
        resolve_symbol_execution_boundary(frame.iloc[0:0],end)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Missing symbol history must fail closed")
    print("SYMBOL_SPECIFIC_EXECUTION_BOUNDARY_SELF_TEST: PASS")
    return True


def replay_signal_indices(frame, start_index, end_time):
    """Validate replay boundary and return signal indices; boundary row is execution-only."""
    validate_boundary_execution_candle(frame, end_time)
    boundary = pd.Timestamp(end_time).tz_convert("UTC")
    boundary_index = int(frame["open_time"].searchsorted(boundary))
    if boundary_index >= len(frame) or frame.iloc[boundary_index]["open_time"] != boundary:
        raise RuntimeError("Boundary execution candle is missing or misplaced")
    if boundary_index < 1:
        raise RuntimeError("No valid closed signal candle immediately before execution boundary")
    previous_close=pd.Timestamp(frame.iloc[boundary_index-1]["close_time"])
    expected_previous_close=boundary-pd.Timedelta(milliseconds=1)
    if previous_close!=expected_previous_close:
        raise RuntimeError(
            "Signal candle is not contiguous with the execution boundary; refusing a gap-crossing entry"
        )
    return range(max(0, int(start_index)), boundary_index)


def fetch(symbol, tf, start_ms, end_ms, include_boundary_open=False, now=None, signal_boundary_ms=None):
    rows=[]; cursor=start_ms
    while cursor < end_ms:
        r=SESSION.get(f"{BASE}/api/v3/klines",params={"symbol":symbol,"interval":tf,"startTime":cursor,"endTime":end_ms,"limit":1000},timeout=30)
        r.raise_for_status(); batch=r.json()
        if not isinstance(batch,list): raise RuntimeError(f"Bad Binance response: {symbol} {tf}")
        if not batch: break
        rows.extend(batch); nxt=int(batch[-1][0])+MS[tf]
        if nxt<=cursor: raise RuntimeError("Pagination stalled")
        cursor=nxt
        if len(batch)<1000: break
        time.sleep(.08)
    if not rows: return pd.DataFrame()
    d=pd.DataFrame(rows,columns=["open_time","open","high","low","close","volume","close_time","qv","trades","tb","tq","ignore"])
    d["open_time"]=pd.to_datetime(d.open_time,unit="ms",utc=True); d["close_time"]=pd.to_datetime(d.close_time,unit="ms",utc=True)
    for c in ("open","high","low","close","volume"): d[c]=pd.to_numeric(d[c],errors="coerce")
    # Treat end_ms as an exclusive closed-candle boundary. Binance endTime can
    # include a candle whose open_time equals the boundary but whose close is later.
    # The boundary-open bar is execution-only and may still be forming at "now";
    # preserve its open price when explicitly requested, without admitting other open bars.
    clock = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    boundary = pd.to_datetime(signal_boundary_ms if signal_boundary_ms is not None else end_ms, unit="ms", utc=True)
    closed_or_execution = d.close_time < clock
    if include_boundary_open:
        closed_or_execution = closed_or_execution | (d.open_time == boundary)
    d=d[closed_or_execution]
    if signal_boundary_ms is None:
        d=filter_closed_before_end(d,end_ms,include_boundary_open=include_boundary_open)
    else:
        # Separate the signal cutoff from the wider data window used for exits.
        data_cutoff = pd.to_datetime(end_ms, unit="ms", utc=True)
        d=d[(d.close_time < data_cutoff) | (d.open_time == boundary)]
    validate_finite_ohlcv(d, f"{symbol} {tf}")
    d=d.dropna(subset=["open","high","low","close","volume"])
    return d.sort_values("open_time").drop_duplicates("open_time").reset_index(drop=True)[["open_time","close_time","open","high","low","close","volume"]]


def closed_end_cutoff_self_test():
    """A fixed end boundary must exclude candles that close at/after that boundary."""
    end=pd.Timestamp("2026-10-13T12:00:00Z")
    sample=pd.DataFrame({
        "open_time":pd.to_datetime(["2026-10-13T10:00:00Z","2026-10-13T11:00:00Z"],utc=True),
        "close_time":pd.to_datetime(["2026-10-13T10:59:59.999Z","2026-10-13T11:59:59.999Z"],utc=True),
    })
    sample=pd.concat([sample,pd.DataFrame({
        "open_time":pd.to_datetime(["2026-10-13T12:00:00Z"],utc=True),
        "close_time":pd.to_datetime(["2026-10-13T12:59:59.999Z"],utc=True),
    })],ignore_index=True)
    end_ms=int(end.timestamp()*1000)
    kept=filter_closed_before_end(sample,end_ms)
    assert len(kept)==2 and kept.close_time.max() < end, "post-boundary candle leaked into signal window"
    with_execution_bar=filter_closed_before_end(sample,end_ms,include_boundary_open=True)
    assert len(with_execution_bar)==3 and with_execution_bar.iloc[-1].open_time==end, "boundary-open execution candle was not retained"
    assert with_execution_bar.iloc[-1].close_time > end, "test execution candle must close after the signal window"
    print("CLOSED_END_CUTOFF_SELF_TEST: PASS")
    return True

def fetch_clock_boundary_self_test():
    """A fixed end boundary retains its execution-open even while that candle is forming."""
    end = pd.Timestamp("2026-10-13T12:00:00Z")
    end_ms = int(end.timestamp() * 1000)
    rows = []
    for open_time, close_time, price in (
        (end - pd.Timedelta(hours=1), end - pd.Timedelta(milliseconds=1), 100.0),
        (end, end + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1), 101.0),
        (end + pd.Timedelta(hours=1), end + pd.Timedelta(hours=2) - pd.Timedelta(milliseconds=1), 102.0),
    ):
        rows.append([
            int(open_time.timestamp() * 1000), str(price), str(price + 1), str(price - 1),
            str(price), "10", int(close_time.timestamp() * 1000), "1000", 10, "5", "500", "0",
        ])

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return rows

    class FakeSession:
        def get(self, *args, **kwargs):
            return FakeResponse()

    original_session = SESSION
    try:
        globals()["SESSION"] = FakeSession()
        # The execution candle is not closed at this clock time, but its open is known.
        now = end + pd.Timedelta(minutes=30)
        with_execution = fetch(
            "ETHUSDT", "1h", end_ms - 2 * MS["1h"], end_ms,
            include_boundary_open=True, now=now,
        )
        assert len(with_execution) == 2, "forming boundary execution candle was dropped or a future candle leaked"
        assert with_execution.iloc[-1]["open_time"] == end
        assert float(with_execution.iloc[-1]["open"]) == 101.0
        without_execution = fetch(
            "ETHUSDT", "1h", end_ms - 2 * MS["1h"], end_ms,
            include_boundary_open=False, now=now,
        )
        assert len(without_execution) == 1 and without_execution.iloc[-1]["open_time"] == end - pd.Timedelta(hours=1)
    finally:
        globals()["SESSION"] = original_session
    print("FETCH_CLOCK_BOUNDARY_SELF_TEST: PASS")
    return True


def boundary_execution_candle_self_test():
    """Cover present, missing, duplicated, and malformed boundary execution bars."""
    end = pd.Timestamp("2026-10-13T12:00:00Z")
    frame = pd.DataFrame({
        "open_time": pd.to_datetime(["2026-10-13T11:00:00Z", "2026-10-13T12:00:00Z"], utc=True),
        "close_time": pd.to_datetime(["2026-10-13T11:59:59.999Z", "2026-10-13T12:59:59.999Z"], utc=True),
        "open": [100.0, 101.0], "high": [102.0, 103.0],
        "low": [99.0, 100.0], "close": [101.0, 102.0], "volume": [10.0, 12.0],
    })
    assert validate_boundary_execution_candle(frame, end) is True
    # The execution candle must be distinct from the final in-window signal candle.
    assert frame.iloc[-1]["open_time"] == end
    assert frame.iloc[-2]["close_time"] < end
    for invalid, message in (
        (frame.iloc[:-1].copy(), "missing boundary bar"),
        (pd.concat([frame, frame.iloc[-1:]], ignore_index=True), "duplicate boundary bar"),
    ):
        try:
            validate_boundary_execution_candle(invalid, end)
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"{message} was not rejected")
    malformed = frame.copy()
    malformed.loc[1, "close_time"] = end
    try:
        validate_boundary_execution_candle(malformed, end)
    except RuntimeError:
        pass
    else:
        raise AssertionError("invalid boundary close_time was not rejected")
    malformed = frame.copy()
    malformed.loc[1, "open"] = float("nan")
    try:
        validate_boundary_execution_candle(malformed, end)
    except RuntimeError:
        pass
    else:
        raise AssertionError("invalid boundary price was not rejected")
    # Infinity must be rejected for every OHLCV field, not merely NaN.
    for column in ("open", "high", "low", "close", "volume"):
        for bad in (float("inf"), float("-inf")):
            malformed = frame.copy()
            malformed.loc[1, column] = bad
            try:
                validate_boundary_execution_candle(malformed, end)
            except RuntimeError:
                pass
            else:
                raise AssertionError(f"non-finite {column} value {bad} was not rejected")
    # Integration-style filter -> replay regression: without the opt-in, the
    # boundary row is excluded; with it, that row is retained for execution only.
    end_ms = int(end.timestamp() * 1000)
    signal_only = filter_closed_before_end(frame, end_ms)
    assert len(signal_only) == 1 and signal_only.iloc[-1]["close_time"] < end, (
        "default filter leaked the boundary execution candle into the signal window"
    )
    filtered = filter_closed_before_end(frame, end_ms, include_boundary_open=True)
    assert len(filtered) == 2 and filtered.iloc[-1]["open_time"] == end, (
        "filter did not retain the boundary-open execution candle"
    )
    # Post-boundary candles are outcome-only and must not enter signal generation.
    outcome_rows = pd.DataFrame({
        "open_time": pd.to_datetime(["2026-10-13T13:00:00Z", "2026-10-13T14:00:00Z"], utc=True),
        "close_time": pd.to_datetime(["2026-10-13T13:59:59.999Z", "2026-10-13T14:59:59.999Z"], utc=True),
        "open": [102.0, 104.0], "high": [106.0, 107.0],
        "low": [101.0, 103.0], "close": [105.0, 106.0], "volume": [10.0, 10.0],
    })
    replay_frame = pd.concat([filtered, outcome_rows], ignore_index=True)
    signal_indices = list(replay_signal_indices(replay_frame, 0, end))
    boundary_index = int(replay_frame["open_time"].searchsorted(end))
    assert signal_indices == [0], f"future outcome candles leaked into signal indices: {signal_indices}"
    assert boundary_index not in signal_indices, "boundary execution candle was evaluated as a signal"
    assert boundary_index < len(replay_frame) - 1, "test requires post-boundary outcome candles"
    # Exercise the actual execution function using the replay's next-bar index.
    # This proves the boundary-open candle's OPEN is consumed as the entry price,
    # rather than merely checking that the dataframe contains the expected value.
    signal_index = signal_indices[0]
    trade, _ = simulate(
        "TESTUSDT", "BUY", filtered.iloc[signal_index]["close_time"],
        signal_index + 1, replay_frame, 1.0, 95, "STRONG",
        {"entry": 100.0, "stop_loss": 98.0},
    )
    assert trade is not None, "simulate did not produce a trade from the boundary execution candle"
    expected_boundary_fill=101.0*(1.0+max(0.0,SLIPPAGE_BPS)/10000.0)
    assert abs(trade["raw_entry"]-101.0) < 1e-9, "simulate did not consume boundary candle OPEN"
    assert abs(trade["entry"]-expected_boundary_fill) < 1e-9, (
        f"boundary entry did not apply adverse slippage; actual entry={trade['entry']}"
    )
    assert trade["exit_reason"] == "TP1", f"post-boundary closed candle did not drive exit: {trade['exit_reason']}"
    assert pd.Timestamp(trade["exit_time"]) == pd.Timestamp("2026-10-13T13:59:59.999Z"), (
        "exit did not use the first completed post-boundary candle"
    )
    assert pd.Timestamp(trade["entry_time"]) == end, (
        "simulate entry timestamp did not match the boundary-open execution candle"
    )
    assert signal_index + 1 == boundary_index, (
        "replay's next-bar execution index did not point at the boundary candle"
    )
    for invalid in (filtered.iloc[:-1].copy(), filtered.assign(open_time=[filtered.iloc[0]["open_time"], end + pd.Timedelta(hours=1)])):
        try:
            replay_signal_indices(invalid, 0, end)
        except RuntimeError:
            pass
        else:
            raise AssertionError("replay accepted missing/misplaced boundary candle")
    # At a current/future boundary, the open is usable for entry, but its
    # still-forming OHLC must not produce a trade outcome or a time exit.
    live_end = pd.Timestamp.now(tz="UTC").floor("h")
    incomplete = pd.DataFrame({
        "open_time": [live_end - pd.Timedelta(hours=1), live_end],
        "close_time": [live_end - pd.Timedelta(milliseconds=1), live_end + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1)],
        "open": [100.0, 101.0], "high": [102.0, 120.0],
        "low": [99.0, 80.0], "close": [101.0, 90.0], "volume": [10.0, 10.0],
    })
    incomplete_trade, _ = simulate(
        "TESTUSDT", "BUY", live_end - pd.Timedelta(milliseconds=1), 1,
        incomplete, 1.0, 95, "STRONG", {"entry": 100.0, "stop_loss": 98.0},
        evaluation_time=live_end + pd.Timedelta(minutes=30),
    )
    assert incomplete_trade is None, "incomplete boundary OHLC incorrectly determined a trade outcome"
    print("BOUNDARY_EXECUTION_CANDLE_SELF_TEST: PASS")
    return True


def finite_ohlcv_self_test():
    """Reject NaN and both infinities in every OHLCV field on any row."""
    frame = pd.DataFrame({
        "open": [100.0, 101.0], "high": [102.0, 103.0],
        "low": [99.0, 100.0], "close": [101.0, 102.0],
        "volume": [10.0, 12.0],
    })
    assert validate_finite_ohlcv(frame, "self-test") is True
    for row_index in range(len(frame)):
        for column in ("open", "high", "low", "close", "volume"):
            for bad in (float("nan"), float("inf"), float("-inf")):
                malformed = frame.copy()
                malformed.loc[row_index, column] = bad
                try:
                    validate_finite_ohlcv(malformed, "self-test")
                except RuntimeError:
                    pass
                else:
                    raise AssertionError(
                        f"non-finite {column} at row {row_index} ({bad}) was not rejected"
                    )
    print("FINITE_OHLCV_SELF_TEST: PASS")
    return True


def prepare(d):
    if d.empty: return d
    x=main.add_indicators(d.copy())
    return x.sort_values("open_time").reset_index(drop=True) if x is not None and not x.empty else pd.DataFrame()


def validate_warmup(frames, start_time, symbol="", required_timeframes=None):
    """Fail closed unless each requested timeframe has enough closed pre-test candles."""
    required_timeframes = tuple(required_timeframes or ("1h", "30m", "4h", "1d"))
    failures = []
    for tf in required_timeframes:
        frame = frames.get(tf)
        if frame is None or frame.empty or "close_time" not in frame:
            failures.append(f"{tf}: missing history")
            continue
        before_start = frame[frame["close_time"] <= start_time]
        if len(before_start) < WARMUP_BARS:
            failures.append(f"{tf}: {len(before_start)} closed pre-test bars < {WARMUP_BARS}")
    if failures:
        raise RuntimeError(f"Insufficient indicator warm-up for {symbol or 'market'}: " + "; ".join(failures))
    return True


def is_warmup_exclusion(exc):
    """Missing pre-test indicator history excludes a symbol; it is not a runtime/data-processing failure."""
    return str(exc).startswith("Insufficient indicator warm-up for ")


def warmup_exclusion_self_test():
    sample = RuntimeError("Insufficient indicator warm-up for TEST: 1d: 116 closed pre-test bars < 200")
    assert is_warmup_exclusion(sample) is True
    assert is_warmup_exclusion(RuntimeError("Binance API timeout")) is False
    assert is_warmup_exclusion(ValueError("malformed OHLCV")) is False
    print("WARMUP_EXCLUSION_CLASSIFICATION_SELF_TEST: PASS")
    return True


def spot_entry_candidates(candidates):
    """Only BUY signals may open positions in a cash-only Binance Spot replay."""
    buys = [candidate for candidate in candidates
            if str(candidate.get("signal", "")).upper() == "BUY"]
    ignored_sells = sum(
        str(candidate.get("signal", "")).upper() == "SELL"
        for candidate in candidates
    )
    return buys, ignored_sells


def spot_candidates_from_scan(scan):
    """Normalize production-engine output while preserving SELL as a close-only instruction."""
    selected = scan.get("signal") if isinstance(scan, dict) else None
    higher = scan.get("higher_signals", []) if isinstance(scan, dict) else []
    return [
        item for item in [selected] + (higher if isinstance(higher, list) else [])
        if isinstance(item, dict)
        and str(item.get("signal", "")).upper() in ("BUY", "SELL")
    ]


def assert_spot_long_only_trades(trades, context="portfolio"):
    """Fail closed unless each SELL is explicitly a close of an existing Spot position."""
    invalid = [
        trade for trade in trades
        if str(trade.get("side", "")).upper() not in ("BUY", "SELL")
        or (str(trade.get("side", "")).upper() == "SELL"
            and trade.get("portfolio_instruction") != "CLOSE_EXISTING_SPOT_POSITION")
    ]
    if invalid:
        sides = sorted({str(trade.get("side", "MISSING")) for trade in invalid})
        raise AssertionError(f"{context} received an invalid Spot instruction: {sides}")
    return True


def make_spot_sell_close(symbol, signal_time, entry_bar, signal, fee_bps, slippage_bps):
    """Create a SELL instruction that can only close an already-open long Spot position."""
    raw_fill = float(entry_bar["open"])
    if not math.isfinite(raw_fill) or raw_fill <= 0:
        return None
    fill = raw_fill * (1.0 - max(0.0, float(slippage_bps)) / 10000.0)
    return {
        "symbol": str(symbol).upper(), "side": "SELL",
        "signal_time": pd.Timestamp(signal_time).isoformat(),
        "entry_time": pd.Timestamp(entry_bar["open_time"]).isoformat(),
        "raw_entry": raw_fill, "entry": fill,
        "score": signal.get("score", 0), "strength": signal.get("strength", ""),
        "engine": str(signal.get("engine", signal.get("signal_mode", "UNKNOWN"))).upper(),
        "signal_mode": signal.get("signal_mode", "UNKNOWN"),
        "fee_bps_per_side": max(0.0, float(fee_bps)),
        "portfolio_instruction": "CLOSE_EXISTING_SPOT_POSITION",
    }


def simulate_spot_signal(symbol, signal_time, entry_index, candles, signal,
                         fee_bps, slippage_bps, evaluation_time):
    """Simulate BUY lifecycle or emit a SELL instruction that only closes an open Spot position."""
    side=str(signal.get("signal","")).upper()
    if side=="BUY":
        return simulate_spot_buy(
            symbol,signal_time,entry_index,candles,signal,
            fee_bps=fee_bps,slippage_bps=slippage_bps,
            evaluation_time=evaluation_time,
            trend_invalidated_fn=lambda candle,_idx: (
                float(candle.get("close",0) or 0)>0
                and float(candle.get("ema21",0) or 0)>0
                and float(candle.get("close",0))<float(candle.get("ema21",0))
                and float(candle.get("macd_hist",0) or 0)<0
            ),
            **EXIT_EXPERIMENT_CONFIG
        )[0]
    if side=="SELL":
        if entry_index<0 or entry_index>=len(candles):
            return None
        return make_spot_sell_close(
            symbol,signal_time,candles.iloc[entry_index],signal,
            fee_bps,slippage_bps
        )
    return None


def spot_long_only_self_test():
    sample = {
        "signal": {"symbol": "ETHUSDT", "signal": "BUY"},
        "higher_signals": [
            {"symbol": "SOLUSDT", "signal": "SELL"},
            {"symbol": "BNBUSDT", "signal": "buy"},
            {"symbol": "XRPUSDT", "signal": "HOLD"},
            None,
        ],
    }
    candidates = spot_candidates_from_scan(sample)
    entries, ignored_sells = spot_entry_candidates(candidates)
    assert [item["symbol"] for item in entries] == ["ETHUSDT", "BNBUSDT"]
    assert ignored_sells == 1
    close_instruction = {"side": "SELL", "portfolio_instruction": "CLOSE_EXISTING_SPOT_POSITION"}
    assert assert_spot_long_only_trades(
        [{"side": item["signal"]} for item in entries] + [close_instruction], "self-test"
    ) is True
    try:
        assert_spot_long_only_trades([{"side": "SELL"}], "self-test")
    except AssertionError:
        pass
    else:
        raise AssertionError("A SELL without an existing-position close instruction must be rejected")
    print("SPOT_LONG_ONLY_ENTRY_SELF_TEST: PASS")
    return True


def has_required_warmup(data, required_bars=WARMUP_BARS):
    """Check all configured timeframes using only the closed-candle prefix at this decision."""
    return all(
        data.get(tf) is not None and len(data[tf]) >= int(required_bars)
        for tf in TIMEFRAME_LIMITS
    )


def dynamic_warmup_self_test():
    sample={tf:pd.DataFrame({"close":range(200)}) for tf in TIMEFRAME_LIMITS}
    assert has_required_warmup(sample) is True
    sample["1d"]=sample["1d"].iloc[:-1]
    assert has_required_warmup(sample) is False
    sample["1d"]=None
    assert has_required_warmup(sample) is False
    print("DYNAMIC_POINT_IN_TIME_WARMUP_SELF_TEST: PASS")
    return True


def validate_warmup_self_test():
    """Regression test: adequate warm-up passes; one missing required bar fails closed."""
    start = pd.Timestamp("2026-10-01T00:00:00Z")
    base = pd.date_range(end=start, periods=WARMUP_BARS, freq="1h", tz="UTC")
    frame = pd.DataFrame({"close_time": base})
    assert validate_warmup({"1h": frame}, start, "TEST", ("1h",)) is True
    try:
        validate_warmup({"1h": frame.iloc[1:]}, start, "TEST", ("1h",))
    except RuntimeError:
        pass
    else:
        raise AssertionError("warm-up guard accepted fewer than required historical candles")
    print("HISTORICAL_WARMUP_SELF_TEST: PASS")
    return True


def signal_diagnostics(df, side):
    """Capture signal-time location/momentum fields to diagnose late entries."""
    if df is None or len(df) < 22:
        return {}
    row=df.iloc[-1]
    close=float(row.get("close",0) or 0); atr=float(row.get("atr",0) or 0)
    if close <= 0 or atr <= 0:
        return {}
    prior=df.iloc[-21:-1]
    highs=pd.to_numeric(prior["high"],errors="coerce")
    lows=pd.to_numeric(prior["low"],errors="coerce")
    resistance=highs[highs>close].min() if (highs>close).any() else float("nan")
    support=lows[lows<close].max() if (lows<close).any() else float("nan")
    room=(float(resistance)-close)/atr if side=="BUY" and pd.notna(resistance) else ((close-float(support))/atr if side=="SELL" and pd.notna(support) else float("nan"))
    out={"signal_close":close,"signal_atr":atr,"atr_pct":float(row.get("atr_percent",0) or 0),
         "rsi":float(row.get("rsi",0) or 0),"adx":float(row.get("adx",0) or 0),
         "volume_ratio":float(row.get("volume_ratio",0) or 0),
         "ema21_extension_atr":((close-float(row.get("ema21",close) or close))/atr)*(1 if side=="BUY" else -1),
         "room_to_obstacle_atr":room}
    for n in (6,12,24):
        past=float(df.iloc[-1-n]["close"]) if len(df)>n else 0
        out[f"directional_move_{n}h_pct"]=((close/past-1)*100*(1 if side=="BUY" else -1)) if past>0 else float("nan")
    hi=float(highs.max()) if highs.notna().any() else close
    lo=float(lows.min()) if lows.notna().any() else close
    out["range_position_20"]=((close-lo)/(hi-lo)) if hi>lo else 0.5
    # Backtest-only guard uses confirmed 2-left/2-right swing pivots, not every
    # candle high/low. All five candles in a pivot are already closed at signal time.
    prior = df.iloc[-21:-1]
    prior_highs = pd.to_numeric(prior["high"], errors="coerce").reset_index(drop=True)
    prior_lows = pd.to_numeric(prior["low"], errors="coerce").reset_index(drop=True)
    swing_highs, swing_lows = [], []
    for i in range(2, len(prior) - 2):
        h = prior_highs.iloc[i]
        l = prior_lows.iloc[i]
        h_left = prior_highs.iloc[i-2:i]
        h_right = prior_highs.iloc[i+1:i+3]
        l_left = prior_lows.iloc[i-2:i]
        l_right = prior_lows.iloc[i+1:i+3]
        if pd.notna(h) and h > h_left.max() and h >= h_right.max():
            swing_highs.append(float(h))
        if pd.notna(l) and l < l_left.min() and l <= l_right.min():
            swing_lows.append(float(l))
    if side == "BUY":
        levels = [level for level in swing_highs if level > close]
        if not levels:
            room_atr = float("nan")
            allowed, reason = True, "ENTRY_LOCATION_NO_CONFIRMED_RESISTANCE"
        else:
            room_atr = (min(levels) - close) / atr
            allowed = room_atr >= 0.80
            reason = f"ENTRY_LOCATION_SWING_ROOM_{room_atr:.2f}_ATR"
    else:
        levels = [level for level in swing_lows if level < close]
        if not levels:
            room_atr = float("nan")
            allowed, reason = True, "ENTRY_LOCATION_NO_CONFIRMED_SUPPORT"
        else:
            room_atr = (close - max(levels)) / atr
            allowed = room_atr >= 0.80
            reason = f"ENTRY_LOCATION_SWING_ROOM_{room_atr:.2f}_ATR"
    # Keep the reported diagnostic metric identical to the actual confirmed-swing
    # guard. The raw 20-candle high/low estimate above is intentionally replaced.
    out["room_to_obstacle_atr"] = room_atr
    out["entry_guard_allowed"] = bool(allowed)
    out["entry_guard_reason"] = reason
    return out


def entry_location_guard_self_test():
    """Reject only when a confirmed directional swing obstacle is too close."""
    def frame_with_levels(side, obstacle):
        rows = []
        for i in range(22):
            close = 100.0
            high, low = 99.0, 101.0
            if 1 <= i <= 20:
                high, low = (99.0, 101.0)
            rows.append({"open":close,"high":high,"low":low,"close":close,
                         "atr":2.0,"atr_percent":2.0,"rsi":55.0,"adx":25.0,
                         "volume_ratio":1.5,"ema21":100.0})
        # Prior-window index 8 is a clear swing; adjacent highs/lows remain non-pivots.
        if side == "BUY":
            rows[1+8]["high"] = obstacle
        else:
            rows[1+8]["low"] = obstacle
        return pd.DataFrame(rows)

    # A close non-pivot high is ignored when a farther confirmed swing is the true obstacle.
    rows = frame_with_levels("BUY", 104.0)
    rows.loc[1+7, "high"] = 100.5
    d = signal_diagnostics(rows, "BUY")
    assert d["entry_guard_allowed"] is True and "2.00_ATR" in d["entry_guard_reason"], d
    assert abs(d["room_to_obstacle_atr"] - 2.0) < 1e-9, d
    # Confirmed swing only 0.5 ATR away is rejected and diagnostic distance agrees.
    d = signal_diagnostics(frame_with_levels("BUY", 101.0), "BUY")
    assert d["entry_guard_allowed"] is False and "0.50_ATR" in d["entry_guard_reason"], d
    assert abs(d["room_to_obstacle_atr"] - 0.5) < 1e-9, d
    # Same directional rule applies to confirmed support for SELL.
    d = signal_diagnostics(frame_with_levels("SELL", 96.0), "SELL")
    assert d["entry_guard_allowed"] is True and "2.00_ATR" in d["entry_guard_reason"], d
    assert abs(d["room_to_obstacle_atr"] - 2.0) < 1e-9, d
    d = signal_diagnostics(frame_with_levels("SELL", 99.0), "SELL")
    assert d["entry_guard_allowed"] is False and "0.50_ATR" in d["entry_guard_reason"], d
    assert abs(d["room_to_obstacle_atr"] - 0.5) < 1e-9, d
    print("ENTRY_LOCATION_SWING_GUARD_SELF_TEST: PASS")
    return True


def last_closed_index(h1, clock):
    """Return the last candle index closed strictly before clock in O(log n).

    Compare integer epoch milliseconds so pandas datetime64[ms] columns (as
    returned by pandas 3 for Binance timestamps) safely accept nanosecond
    Timestamp evaluation times without a lossy datetime-unit conversion.
    """
    if h1 is None or h1.empty:
        return -1
    clock = pd.Timestamp(clock)
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    # Normalize the series to nanoseconds too: concatenation and test frames
    # may preserve datetime64[ns] even when Binance's fetched frame uses [ms].
    close_ns = pd.to_datetime(h1["close_time"], utc=True).astype("datetime64[ns, UTC]").astype("int64")
    return int(close_ns.searchsorted(clock.value, side="left")) - 1


def simulate(symbol,side,signal_time,entry_i,h1,atr,score,strength,signal_obj=None,evaluation_time=None):
    row=h1.iloc[entry_i]
    raw_entry=float(row.open)
    if raw_entry<=0 or atr<=0:return None,entry_i
    side=str(side).upper()
    if side not in ("BUY","SELL"): return None,entry_i
    slip_fraction=max(0.0,SLIPPAGE_BPS)/10000.0
    # Adverse slippage is applied to actual fills: BUY enters above open; SELL below.
    entry=raw_entry*(1.0+slip_fraction if side=="BUY" else 1.0-slip_fraction)
    # Preserve structural stop distance and RR, re-anchored to the actual fill.
    engine_entry=float((signal_obj or {}).get("entry",0) or (signal_obj or {}).get("price",0) or 0)
    engine_stop=float((signal_obj or {}).get("stop_loss",0) or 0)
    risk=abs(engine_entry-engine_stop) if engine_entry>0 and engine_stop>0 else 0.0
    if risk<=0:
        risk=atr*float(getattr(main,"SL_ATR_MULTIPLIER",1.5))
    rr1=float(getattr(main,"TP1_RR",1.8)); rr2=float(getattr(main,"TP2_RR",2.4))
    if side=="BUY": sl,tp1,tp2=entry-risk,entry+risk*rr1,entry+risk*rr2
    else: sl,tp1,tp2=entry+risk,entry-risk*rr1,entry-risk*rr2
    clock = pd.Timestamp.now(tz="UTC") if evaluation_time is None else pd.Timestamp(evaluation_time)
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    last_closed_i = last_closed_index(h1, clock)
    end_i=min(last_closed_i,entry_i+72)
    if end_i < entry_i:
        return None, entry_i
    raw_exit=float(h1.iloc[end_i].close); reason="TIME_EXIT_72H"; xi=end_i
    # Conservative OHLC ambiguity policy: SL wins; TP1 wins when targets overlap.
    for j in range(entry_i,end_i+1):
        c=h1.iloc[j]; hi,lo=float(c.high),float(c.low)
        slhit=(lo<=sl if side=="BUY" else hi>=sl)
        t2=(hi>=tp2 if side=="BUY" else lo<=tp2)
        t1=(hi>=tp1 if side=="BUY" else lo<=tp1)
        if slhit: raw_exit,reason,xi=sl,"SL",j; break
        if t1: raw_exit,reason,xi=tp1,"TP1",j; break
        if t2: raw_exit,reason,xi=tp2,"TP2",j; break
    if reason == "TIME_EXIT_72H" and end_i < entry_i + 72:
        return None, end_i
    # Closing BUY sells below trigger; closing SELL buys above trigger.
    exit_fill=raw_exit*(1.0-slip_fraction if side=="BUY" else 1.0+slip_fraction)
    raw_gross=((raw_exit-raw_entry)/raw_entry*100) if side=="BUY" else ((raw_entry-raw_exit)/raw_entry*100)
    gross=((exit_fill-entry)/entry*100) if side=="BUY" else ((entry-exit_fill)/entry*100)
    fee_cost_pct=2.0*max(0.0,FEE_BPS)/100.0
    slippage_cost_pct=max(0.0,raw_gross-gross)
    risk_cost_pct=fee_cost_pct+2.0*max(0.0,SLIPPAGE_BPS)/100.0
    path=[]
    for k in range(entry_i, xi+1):
        candle=h1.iloc[k]
        path.append({"time":str(candle.close_time),"price":float(exit_fill if k==xi else candle.close)})
    return {"symbol":symbol,"side":side,"signal_time":str(signal_time),"entry_time":str(row.open_time),
            "raw_entry":raw_entry,"entry":entry,"stop_loss":sl,"tp1":tp1,"tp2":tp2,
            "exit_time":str(h1.iloc[xi].close_time),"raw_exit":raw_exit,"exit":exit_fill,
            "exit_reason":reason,"raw_gross_pct":round(raw_gross,4),"gross_pct":round(gross,4),
            "fee_cost_pct":round(fee_cost_pct,4),"slippage_cost_pct":round(slippage_cost_pct,4),
            "slippage_bps_per_side":SLIPPAGE_BPS,"cost_pct":round(fee_cost_pct,4),
            "risk_cost_pct":round(risk_cost_pct,4),"net_pct":round(gross-fee_cost_pct,4),
            "bars_held":xi-entry_i,"score":score,"strength":strength,"_path":path},xi

def closed_prefix(df, decision_time, limit=None):
    """Select the same closed-candle prefix via a sorted timestamp index (O(log n))."""
    if df is None or df.empty:
        return df
    stop = int(df["close_time"].searchsorted(decision_time, side="right"))
    begin = max(0, stop - int(limit)) if limit is not None else 0
    return df.iloc[begin:stop]


def closed_prefix_self_test():
    """Binary-search prefix must match the old closed-candle mask/tail exactly."""
    times = pd.date_range("2026-01-01T00:00:00Z", periods=12, freq="1h")
    frame = pd.DataFrame({"close_time": times, "value": range(len(times))})
    cutoffs = [
        times[0] - pd.Timedelta(seconds=1),
        times[0],
        times[4] + pd.Timedelta(minutes=30),
        times[7],
        times[-1],
        times[-1] + pd.Timedelta(hours=1),
    ]
    for cutoff in cutoffs:
        for limit in (1, 3, 20):
            expected = frame[frame["close_time"] <= cutoff].tail(limit)
            actual = closed_prefix(frame, cutoff, limit)
            assert actual.reset_index(drop=True).equals(expected.reset_index(drop=True)), (
                f"closed-prefix mismatch at cutoff={cutoff}, limit={limit}"
            )
    assert closed_prefix(frame, times[0] - pd.Timedelta(seconds=1), 3).empty
    assert closed_prefix(pd.DataFrame(), times[-1], 3).empty
    print("CLOSED_PREFIX_SELF_TEST: PASS")
    return True


def historical_btc_regime(frames, decision_time):
    """Rebuild the engine BTC regime using only closed candles, without rescanning history."""
    latest = {}
    for tf in ("1h", "1d"):
        df = frames.get(tf)
        if df is None or df.empty:
            return None
        stop = int(df["close_time"].searchsorted(decision_time, side="right"))
        if stop <= 0:
            return None
        latest[tf] = main._btc_regime_from_row(df.iloc[stop - 1])
    h, d = latest["1h"], latest["1d"]
    if h["bullish"] and d["bullish"]:
        combined = "BULLISH"
    elif h["bearish"] and d["bearish"]:
        combined = "BEARISH"
    elif h["bearish"] and d["bullish"]:
        combined = "MIXED_BEARISH_1H"
    elif h["bullish"] and d["bearish"]:
        combined = "MIXED_BULLISH_1H"
    else:
        combined = "NEUTRAL"
    return {"combined": combined, "combined_score": h["score"] + d["score"], "1h": h, "daily": d}

def simulate_self_test():
    """Regression tests for same-candle stop/target ambiguity and closed-index lookup."""
    lookup_times = pd.to_datetime([
        "2026-10-01T00:59:59Z", "2026-10-01T01:59:59Z",
        "2026-10-01T02:59:59Z",
    ], utc=True)
    lookup_frame = pd.DataFrame({"close_time": lookup_times})
    for clock in (
        pd.Timestamp("2026-09-30T23:00:00Z"),
        lookup_times[0],
        pd.Timestamp("2026-10-01T01:00:00Z"),
        lookup_times[-1] + pd.Timedelta(seconds=1),
    ):
        expected = max((j for j, value in enumerate(lookup_times) if value < clock), default=-1)
        assert last_closed_index(lookup_frame, clock) == expected, (
            f"last-closed index mismatch for clock={clock}"
        )
    assert last_closed_index(pd.DataFrame(), lookup_times[0]) == -1
    # Binance timestamps may be datetime64[ms] under pandas 3; evaluation
    # Timestamp objects commonly carry ns precision. This must not raise.
    ms_frame = pd.DataFrame({
        "close_time": pd.to_datetime([
            "2026-10-01T00:59:59.999Z", "2026-10-01T01:59:59.999Z",
        ], utc=True).astype("datetime64[ms, UTC]")
    })
    assert last_closed_index(ms_frame, pd.Timestamp("2026-10-01T01:00:00Z")) == 0
    assert last_closed_index(ms_frame, pd.Timestamp("2026-10-01T00:00:00Z")) == -1
    ns_frame = pd.DataFrame({
        "close_time": pd.to_datetime([
            "2026-10-01T00:59:59.999Z", "2026-10-01T01:59:59.999Z",
        ], utc=True)
    })
    assert last_closed_index(ns_frame, pd.Timestamp("2026-10-01T01:00:00Z")) == 0
    assert last_closed_index(ns_frame, pd.Timestamp("2026-10-01T02:00:00Z")) == 1
    signal_time = pd.Timestamp("2026-10-01T00:00:00Z")
    entry_time = pd.Timestamp("2026-10-01T01:00:00Z")
    close_time = pd.Timestamp("2026-10-01T01:59:59.999000Z")
    candle = pd.DataFrame([{
        "open_time": entry_time, "close_time": close_time,
        "open": 100.0, "high": 105.0, "low": 99.0, "close": 104.0,
    }])
    trade, _ = simulate("TESTUSDT", "BUY", signal_time, 0, candle, 1.0, 95, "TEST",
                        {"entry": 100.0, "stop_loss": 98.0})
    assert trade is not None and trade["exit_reason"] == "TP1"
    expected_entry=100.0*(1.0+max(0.0,SLIPPAGE_BPS)/10000.0)
    expected_tp1=expected_entry+2.0*float(getattr(main,"TP1_RR",1.8))
    expected_exit=expected_tp1*(1.0-max(0.0,SLIPPAGE_BPS)/10000.0)
    assert abs(trade["entry"]-expected_entry) < 1e-9, "BUY entry must include adverse slippage"
    assert abs(trade["exit"]-expected_exit) < 1e-9, "TP1 fill must include adverse exit slippage"
    # SELL pays adverse slippage in the opposite direction at both entry and exit.
    sell_candle = candle.copy()
    sell_candle.loc[0, ["high","low","close"]] = [101.0, 95.0, 97.0]
    sell_trade, _ = simulate("TESTUSDT", "SELL", signal_time, 0, sell_candle, 1.0, 95, "TEST",
                             {"entry": 100.0, "stop_loss": 102.0})
    expected_sell_entry=100.0*(1.0-max(0.0,SLIPPAGE_BPS)/10000.0)
    expected_sell_tp1=expected_sell_entry-2.0*float(getattr(main,"TP1_RR",1.8))
    expected_sell_exit=expected_sell_tp1*(1.0+max(0.0,SLIPPAGE_BPS)/10000.0)
    assert sell_trade is not None and sell_trade["exit_reason"] == "TP1"
    assert abs(sell_trade["entry"]-expected_sell_entry) < 1e-9, "SELL entry must include adverse slippage"
    assert abs(sell_trade["exit"]-expected_sell_exit) < 1e-9, "SELL exit fill must include adverse slippage"
    assert sell_trade["net_pct"] < sell_trade["raw_gross_pct"], "SELL slippage must worsen realized return"
    stop_conflict = candle.copy()
    stop_conflict.loc[0, "low"] = 97.0
    trade, _ = simulate("TESTUSDT", "BUY", signal_time, 0, stop_conflict, 1.0, 95, "TEST",
                        {"entry": 100.0, "stop_loss": 98.0})
    assert trade is not None and trade["exit_reason"] == "SL", "SL must win same-candle SL/TP conflict"
    print("HISTORICAL_EXIT_AMBIGUITY_SELF_TEST: PASS")
    return True


def run():
    # Fixed UTC end lets baseline and experiment use identical closed-candle windows.
    end_raw = os.getenv("BACKTEST_END_TIME", "").strip()
    if end_raw:
        end = pd.Timestamp(end_raw)
        if end.tzinfo is None:
            raise ValueError("BACKTEST_END_TIME must include Z or an explicit UTC offset")
        end = end.tz_convert("UTC").floor("h")
        if end > pd.Timestamp.now(tz="UTC").floor("h"):
            raise ValueError("BACKTEST_END_TIME cannot be in the future")
    else:
        end = pd.Timestamp.now(tz="UTC").floor("h")
    start=end-pd.Timedelta(days=DAYS)
    fetch_start=start-pd.Timedelta(days=WARMUP_DAYS)
    target_max=min(100, max(1, int(getattr(main, "TARGET_MAX_COINS", 100))))
    minimum_quote_volume=float(getattr(main, "MIN_24H_USDT_VOLUME", 5_000_000))
    if SYMBOL_OVERRIDE:
        symbols=list(dict.fromkeys(
            main.to_binance_usdt_symbol(value) for value in SYMBOL_OVERRIDE
            if value and main.to_binance_usdt_symbol(value)
        ))
        symbols=[value for value in symbols if value != "BTCUSDT"]
        symbols=symbols[:target_max]
        snapshot_times=pd.date_range(
            start=start.floor("h")+pd.Timedelta(hours=1),
            end=end.floor("h"),freq="h",tz="UTC"
        )
        hourly_snapshots={
            stamp.strftime("%Y-%m-%dT%H:%M:%SZ"):list(symbols)
            for stamp in snapshot_times
        }
        universe_source="explicit fixed BACKTEST_SYMBOLS override"
        universe_snapshot={
            "source":universe_source,"historical_point_in_time":False,
            "selection_bias":"EXPLICIT_FIXED_SYMBOL_OVERRIDE",
            "symbols":symbols,"symbol_count":len(symbols),
            "max_symbols_per_snapshot":target_max,
            "minimum_24h_quote_volume_usdt":minimum_quote_volume,
            "hourly_snapshot_count":len(hourly_snapshots),
            "known_limitations":["Explicit fixed symbol list is not a historical listing or liquidity reconstruction."]
        }
        hourly_counts=[]
    else:
        prebuilt_dir=Path(os.getenv("BACKTEST_UNIVERSE_DIR","").strip()) if os.getenv("BACKTEST_UNIVERSE_DIR","").strip() else None
        membership_path=(prebuilt_dir/"universe_hourly_membership.json") if prebuilt_dir else None
        summary_path=(prebuilt_dir/"universe_summary.json") if prebuilt_dir else None
        counts_path=(prebuilt_dir/"universe_hourly_snapshots.json") if prebuilt_dir else None
        prebuilt_loaded=False
        if membership_path and summary_path and membership_path.is_file() and summary_path.is_file():
            prebuilt_membership=json.loads(membership_path.read_text(encoding="utf-8"))
            prebuilt_summary=json.loads(summary_path.read_text(encoding="utf-8"))
            expected_snapshots=int(
                (end.floor("h")-(start.floor("h")+pd.Timedelta(hours=1)))
                /pd.Timedelta(hours=1)
            )+1
            prebuilt_start=pd.Timestamp(prebuilt_summary.get("period_start"))
            prebuilt_end=pd.Timestamp(prebuilt_summary.get("period_end"))
            if prebuilt_start.tzinfo is None or prebuilt_end.tzinfo is None:
                raise RuntimeError("Prebuilt historical universe must declare timezone-aware period boundaries")
            prebuilt_start=prebuilt_start.tz_convert("UTC")
            prebuilt_end=prebuilt_end.tz_convert("UTC")
            if prebuilt_start>start or prebuilt_end<end:
                raise RuntimeError(
                    "Prebuilt historical universe does not fully cover this backtest window: "
                    f"artifact={prebuilt_start.isoformat()}..{prebuilt_end.isoformat()}, "
                    f"requested={start.isoformat()}..{end.isoformat()}"
                )
            if not prebuilt_summary.get("historical_point_in_time") or not prebuilt_summary.get("lookahead_free"):
                raise RuntimeError("Prebuilt historical universe is not certified point-in-time and lookahead-free")
            if len(prebuilt_membership)!=int(prebuilt_summary.get("snapshot_count",len(prebuilt_membership))):
                raise RuntimeError("Prebuilt universe full-artifact snapshot count does not match its summary")
            if any(len(values)>target_max for values in prebuilt_membership.values()):
                raise RuntimeError("Prebuilt universe exceeds the configured per-hour symbol cap")
            full_symbols=sorted({symbol for values in prebuilt_membership.values() for symbol in values})
            if "BTCUSDT" in full_symbols or full_symbols!=sorted(prebuilt_summary.get("symbols",[])):
                raise RuntimeError("Prebuilt universe full-artifact symbol union failed validation or includes BTC directional entries")
            first_required=start.floor("h")+pd.Timedelta(hours=1)
            prebuilt_membership={
                key:values for key,values in prebuilt_membership.items()
                if first_required<=pd.Timestamp(key).tz_convert("UTC")<=end.floor("h")
            }
            if len(prebuilt_membership)!=expected_snapshots:
                raise RuntimeError(
                    f"Prebuilt universe requested-window coverage mismatch: {len(prebuilt_membership)} != {expected_snapshots}"
                )
            hourly_snapshots=prebuilt_membership
            symbols=sorted({symbol for values in hourly_snapshots.values() for symbol in values})
            hourly_counts=json.loads(counts_path.read_text(encoding="utf-8")) if counts_path and counts_path.is_file() else []
            if hourly_counts:
                hourly_counts=[
                    row for row in hourly_counts
                    if first_required<=pd.Timestamp(row.get("snapshot_time_utc")).tz_convert("UTC")<=end.floor("h")
                ]
                if len(hourly_counts)!=expected_snapshots:
                    raise RuntimeError(
                        f"Prebuilt universe volume-record coverage mismatch: {len(hourly_counts)} != {expected_snapshots}"
                    )
            # Preserve the certified point-in-time membership; only crop the artifact to the requested replay window.
            prebuilt_summary=dict(prebuilt_summary)
            prebuilt_summary["period_start"]=start.isoformat()
            prebuilt_summary["period_end"]=end.isoformat()
            prebuilt_summary["days"]=DAYS
            prebuilt_summary["symbols"]=symbols
            prebuilt_summary["selected_union_count"]=len(symbols)
            prebuilt_summary["snapshot_count"]=len(hourly_snapshots)
            prebuilt_summary["coverage_hours"]=len(hourly_snapshots)
            prebuilt_summary["first_snapshot_utc"]=min(hourly_snapshots)
            prebuilt_summary["last_snapshot_utc"]=max(hourly_snapshots)
            universe_source=prebuilt_summary["source"]
            universe_snapshot={
                key:prebuilt_summary.get(key) for key in (
                    "source","historical_point_in_time","lookahead_free","selection_method",
                    "snapshot_cadence","min_quote_volume_usdt","max_symbols_per_snapshot",
                    "candidate_symbol_count","symbols_with_usable_24h_windows","selected_union_count",
                    "archive_failures","snapshot_count","first_snapshot_utc","last_snapshot_utc",
                    "coverage_hours","historical_tradability_proxy","known_limitations"
                )
            }
            universe_snapshot["selection_bias"]="ARCHIVE_RECONSTRUCTED_POINT_IN_TIME_WITH_COVERAGE_LIMITS"
            universe_snapshot["minimum_24h_quote_volume_usdt"]=prebuilt_summary.get("min_quote_volume_usdt")
            universe_snapshot["max_symbols_per_snapshot"]=prebuilt_summary.get("max_symbols_per_snapshot")
            universe_snapshot["prebuilt_artifact_used"]=True
            perf_universe_seconds=0.0
            prebuilt_loaded=True
        if not prebuilt_loaded:
            t_universe=time.perf_counter()
            historical=build_point_in_time_universe(
                start=start,end=end,min_quote_volume_usdt=minimum_quote_volume,
                max_symbols=target_max,
                cache_dir=os.getenv("BINANCE_VISION_CACHE",".cache/binance-vision-hourly"),
                is_directional_base=main.is_directional_spot_asset,
                excluded_base_assets=("BTC",),max_workers=max(1,int(os.getenv("UNIVERSE_MAX_WORKERS","12")))
            )
            perf_universe_seconds=time.perf_counter()-t_universe
            symbols=historical["symbols"]
            hourly_snapshots=historical["hourly_snapshots"]
            hourly_counts=historical["hourly_counts"]
            universe_source=historical["source"]
            universe_snapshot={
                "source":universe_source,
                "historical_point_in_time":historical["historical_point_in_time"],
                "lookahead_free":historical["lookahead_free"],
                "selection_bias":"ARCHIVE_RECONSTRUCTED_POINT_IN_TIME_WITH_COVERAGE_LIMITS",
                "selection_method":historical["selection_method"],
                "snapshot_cadence":historical["snapshot_cadence"],
                "minimum_24h_quote_volume_usdt":historical["min_quote_volume_usdt"],
                "max_symbols_per_snapshot":historical["max_symbols_per_snapshot"],
                "candidate_symbol_count":historical["candidate_symbol_count"],
                "symbols_with_usable_24h_windows":historical["symbols_with_usable_24h_windows"],
                "selected_union_count":historical["selected_union_count"],
                "archive_failures":historical["archive_failures"],
                "snapshot_count":historical["snapshot_count"],
                "first_snapshot_utc":historical["first_snapshot_utc"],
                "last_snapshot_utc":historical["last_snapshot_utc"],
                "coverage_hours":historical["coverage_hours"],
                "historical_tradability_proxy":historical["historical_tradability_proxy"],
                "known_limitations":historical["known_limitations"],
                "prebuilt_artifact_used":False,
            }
        (OUT/"universe_hourly_snapshots.json").write_text(
            json.dumps(hourly_counts,indent=2),encoding="utf-8"
        )
    if not symbols:
        raise RuntimeError("No eligible historical non-BTC Binance Spot USDT symbols.")
    expected_snapshot_count=int(
        (end.floor("h")-(start.floor("h")+pd.Timedelta(hours=1)))
        /pd.Timedelta(hours=1)
    )+1
    if len(hourly_snapshots)!=expected_snapshot_count:
        raise RuntimeError(
            f"Historical universe snapshot coverage mismatch: {len(hourly_snapshots)} != {expected_snapshot_count}"
        )
    empty_snapshot_keys=[key for key,values in hourly_snapshots.items() if not values]
    if empty_snapshot_keys:
        raise RuntimeError(
            f"Historical universe contains {len(empty_snapshot_keys)} empty hourly snapshots; "
            f"sample={empty_snapshot_keys[:8]}. Refusing an incomplete replay."
        )
    if any(len(values)>target_max for values in hourly_snapshots.values()):
        raise RuntimeError("Historical universe exceeds the configured per-hour symbol cap")
    if any("BTCUSDT" in values for values in hourly_snapshots.values()):
        raise RuntimeError("BTCUSDT must remain context-only and cannot enter the directional Spot universe")
    hourly_snapshot_sets={key:set(value) for key,value in hourly_snapshots.items()}
    selected_counts=[len(value) for value in hourly_snapshots.values()]
    universe_snapshot.update({
        "start_utc":start.isoformat(),"end_utc":end.isoformat(),
        "symbol_union_count":len(symbols),
        "hourly_snapshot_count":len(hourly_snapshots),
        "empty_snapshot_count":len(empty_snapshot_keys),
        "selected_symbols_per_hour_min":min(selected_counts) if selected_counts else 0,
        "selected_symbols_per_hour_median":float(pd.Series(selected_counts).median()) if selected_counts else 0,
        "selected_symbols_per_hour_max":max(selected_counts) if selected_counts else 0,
        "resolved_at_utc":pd.Timestamp.now(tz="UTC").isoformat(),
    })
    (OUT/"universe_snapshot.json").write_text(
        json.dumps(universe_snapshot,indent=2),encoding="utf-8"
    )
    trades=[]; engine_candidate_trades={}; errors=[]; warmup_exclusions=[]; warmup_at_start=[]; tested_symbols=[]; diagnostics={"evaluated":0,"no_signal":0,"signals_before_execution":0,"signals_rejected_anti_chase":0,"sell_close_signals_detected":0,"sell_only_signal_candles":0,"universe_membership_skips":0,"dynamic_warmup_skipped_candles":0,"first_no_signal_reasons":[]}
    perf={"stage_seconds":{"historical_universe_reconstruction":round(locals().get("perf_universe_seconds",0.0),4)},"counters":{"candle_steps":0,"timeframe_index_lookups":0,"rows_materialized":0,"btc_regime_lookups":0,"engine_calls":0}}
    # ENGINE_INTERNAL_PROFILE: profile exactly one real production-engine invocation.
    # This is offline-only instrumentation; no signal, score, or trade decision is changed.
    profile_enabled=os.getenv("BACKTEST_PROFILE_ENGINE","1").strip().lower() not in ("0","false","no","off")
    profile_every=max(1,int(os.getenv("BACKTEST_PROFILE_EVERY","100")))
    profiler=cProfile.Profile()
    engine_profile={"enabled":profile_enabled,"sample_every_calls":profile_every,"profiled_calls":0,"profiled_symbol":None,"profiled_time":None,"top_cumulative":[],"top_self_time":[]}
    def stage_done(name, started):
        perf["stage_seconds"][name]=perf["stage_seconds"].get(name,0.0)+(time.perf_counter()-started)
    print(f"PERIOD {start} -> {end}; symbols={symbols}; universe={universe_source}; fee/side={FEE_BPS}bps; slippage/side={SLIPPAGE_BPS}bps",flush=True)
    # Fetch BTC context once and rebuild it at each historical decision instant.
    try:
        btc_raw={tf:fetch("BTCUSDT",tf,int(fetch_start.timestamp()*1000),int(end.timestamp()*1000),include_boundary_open=(tf=="1h")) for tf in ("1h","1d")}
        t_prepare=time.perf_counter()
        btc_frames={tf:prepare(df) for tf,df in btc_raw.items()}
        stage_done("prepare_btc_history", t_prepare)
        if btc_frames["1h"].empty or btc_frames["1d"].empty:
            raise RuntimeError("BTC historical context unavailable")
        validate_warmup(btc_frames, start, "BTCUSDT", ("1h", "1d"))
        print(f"BTC historical context loaded; warm-up={WARMUP_DAYS}d",flush=True)
    except Exception as exc:
        errors.append({"symbol":"BTCUSDT","error":f"BTC context: {exc}"})
        btc_frames={"1h":pd.DataFrame(),"1d":pd.DataFrame()}
    for sym in symbols:
        try:
            print("FETCH",sym,flush=True)
            raw={}
            for tf in ("1h","30m","4h","1d"):
                if tf == "1h":
                    # Signal generation ends at end; fetch later closed candles for outcomes.
                    outcome_end_ms=int((end+pd.Timedelta(hours=73)).timestamp()*1000)
                    raw[tf]=fetch(sym,tf,int(fetch_start.timestamp()*1000),outcome_end_ms,
                                  include_boundary_open=True,signal_boundary_ms=int(end.timestamp()*1000))
                else:
                    raw[tf]=fetch(sym,tf,int(fetch_start.timestamp()*1000),int(end.timestamp()*1000))
            t_prepare=time.perf_counter()
            frames={tf:prepare(d) for tf,d in raw.items()}
            stage_done("prepare_symbol_history", t_prepare)
            warmup_issue=None
            try:
                validate_warmup(frames, start, sym)
            except RuntimeError as exc:
                if is_warmup_exclusion(exc):
                    warmup_issue=str(exc)
                    warmup_at_start.append({"symbol":sym,"reason":warmup_issue})
                    print("WARMUP_PENDING_UNTIL_HISTORY_MATURES",sym,warmup_issue,flush=True)
                else:
                    raise
            h1=frames["1h"]
            symbol_boundary=resolve_symbol_execution_boundary(h1,end)
            validate_boundary_execution_candle(h1, symbol_boundary)
            if symbol_boundary<end:
                diagnostics.setdefault("symbols_with_truncated_history",0)
                diagnostics["symbols_with_truncated_history"]+=1
                diagnostics.setdefault("truncated_symbol_boundaries",[]).append({
                    "symbol":sym,"last_execution_boundary_utc":symbol_boundary.isoformat()
                })
            else:
                diagnostics.setdefault("symbols_with_global_boundary",0)
                diagnostics["symbols_with_global_boundary"]+=1
            symbol_warmup_ready=False
            symbol_warmup_skipped=0
            idx=max(220,int(h1.open_time.searchsorted(start)))
            for i in replay_signal_indices(h1, idx, symbol_boundary):
                t_step=time.perf_counter()
                c=h1.iloc[i]; close_time=c.close_time
                if close_time<start: continue
                snapshot_time=(pd.Timestamp(close_time)+pd.Timedelta(milliseconds=1)).floor("h")
                snapshot_key=snapshot_time.strftime("%Y-%m-%dT%H:%M:%SZ")
                if sym not in hourly_snapshot_sets.get(snapshot_key,set()):
                    diagnostics["universe_membership_skips"] += 1
                    continue
                perf["counters"]["candle_steps"] += 1
                data={}
                for tf,df in frames.items():
                    if not df.empty:
                        stop=int(df["close_time"].searchsorted(close_time, side="right"))
                        begin=max(0,stop-TIMEFRAME_LIMITS[tf])
                        data[tf]=df.iloc[begin:stop].copy()
                        perf["counters"]["timeframe_index_lookups"] += 1
                        perf["counters"]["rows_materialized"] += len(data[tf])
                    else:
                        data[tf]=None
                stage_done("closed_candle_selection", t_step)
                if not has_required_warmup(data):
                    symbol_warmup_skipped += 1
                    diagnostics["dynamic_warmup_skipped_candles"] += 1
                    continue
                if not symbol_warmup_ready:
                    symbol_warmup_ready=True
                    tested_symbols.append(sym)
                t_btc=time.perf_counter()
                btc_regime=historical_btc_regime(btc_frames,close_time)
                perf["counters"]["btc_regime_lookups"] += 1
                stage_done("btc_regime", t_btc)
                if btc_regime is None:
                    errors.append({"symbol":sym,"time":str(close_time),"error":"BTC historical regime unavailable"})
                    continue
                diagnostics["evaluated"] += 1
                # Evaluate every closed candle. The baseline and each engine counterfactual
                # maintain separate exit clocks so one engine's open trade cannot suppress
                # another engine's candidate stream.
                original_prepare=main.prepare_symbol_data
                original_live_price=main.get_live_price
                try:
                    main.prepare_symbol_data=lambda _symbol, _data=data: _data
                    current_price=float(data["1h"].iloc[-1]["close"])
                    current_close_time=str(data["1h"].iloc[-1]["close_time"])
                    main.get_live_price=lambda _symbol, _price=current_price, _time=current_close_time: {
                        "price":_price,"fetched_at":_time,"request_latency_seconds":0.0,"source":"historical closed candle"
                    }
                    t_engine=time.perf_counter()
                    if profile_enabled and (perf["counters"]["engine_calls"] + 1) % profile_every == 0:
                        profiler.enable()
                        scan=main.analyze_one_symbol(sym,btc_regime)
                        profiler.disable()
                        engine_profile["profiled_calls"] += 1
                        engine_profile["profiled_symbol"]=sym
                        engine_profile["profiled_time"]=str(close_time)
                        stats=pstats.Stats(profiler)
                        def profile_rows(sort_key, limit=40):
                            stats.sort_stats(sort_key)
                            rows=[]
                            for (filename,line_no,func_name),(primitive,total,ttotal,ctotal,callers) in list(stats.stats.items()):
                                rows.append({"function":func_name,"file":filename,"line":line_no,
                                             "calls":int(total),"primitive_calls":int(primitive),
                                             "self_seconds":round(float(ttotal),6),
                                             "cumulative_seconds":round(float(ctotal),6)})
                            rows.sort(key=lambda row: row["cumulative_seconds" if sort_key=="cumulative" else "self_seconds"],reverse=True)
                            return rows[:limit]
                        engine_profile["top_cumulative"]=profile_rows("cumulative")
                        engine_profile["top_self_time"]=profile_rows("tottime")
                        (OUT/"engine-profile.txt").write_text(
                            "PROFILED FIRST ENGINE CALL\\n"+stats.sort_stats("cumulative").stream.getvalue()
                            if False else "", encoding="utf-8")
                        buf=io.StringIO()
                        stats.stream=buf
                        stats.sort_stats("cumulative").print_stats(60)
                        (OUT/"engine-profile.txt").write_text(buf.getvalue(),encoding="utf-8")
                        (OUT/"engine-profile.json").write_text(json.dumps(engine_profile,indent=2),encoding="utf-8")
                    else:
                        scan=main.analyze_one_symbol(sym,btc_regime)
                    stage_done("signal_engine", t_engine)
                    perf["counters"]["engine_calls"] += 1
                except Exception as exc:
                    errors.append({"symbol":sym,"time":str(close_time),"error":f"production pipeline: {exc}"})
                    continue
                finally:
                    main.prepare_symbol_data=original_prepare
                    main.get_live_price=original_live_price
                candidates = spot_candidates_from_scan(scan)
                diagnostics["sell_close_signals_detected"] += sum(
                    str(item.get("signal","")).upper()=="SELL" for item in candidates
                )
                if candidates and all(str(item.get("signal","")).upper()=="SELL" for item in candidates):
                    diagnostics["sell_only_signal_candles"] += 1
                if not candidates:
                    diagnostics["no_signal"] += 1
                    trace=(scan.get("symbol_trace",{}) if isinstance(scan,dict) else {}) or {}
                    if len(diagnostics["first_no_signal_reasons"]) < 12:
                        diagnostics["first_no_signal_reasons"].append({"symbol":sym,"time":str(close_time),"first_rejection":trace.get("first_rejection"),"final_rejection":trace.get("final_rejection"),"error":scan.get("error") if isinstance(scan,dict) else "invalid scan result"})
                    continue

                # Select the strongest signal within each engine for independent cash-ledger comparisons.
                by_engine={}
                for candidate in candidates:
                    engine_name=str(candidate.get("engine",candidate.get("signal_mode","UNKNOWN"))).upper()
                    previous=by_engine.get(engine_name)
                    rank=(float(candidate.get("professional_quality_score",0) or 0),
                          float(candidate.get("score",0) or 0),
                          1 if candidate.get("strength")=="STRONG" else 0)
                    if previous is None or rank>previous[0]:
                        by_engine[engine_name]=(rank,candidate)
                for engine_name,(_,engine_candidate) in by_engine.items():
                    engine_trade=simulate_spot_signal(
                        sym,c.close_time,i+1,h1,engine_candidate,
                        FEE_BPS,SLIPPAGE_BPS,end+pd.Timedelta(hours=73)
                    )
                    if engine_trade:
                        engine_trade["engine"]=engine_name
                        engine_trade["signal_mode"]=engine_candidate.get("signal_mode","UNKNOWN")
                        engine_trade["btc_regime"]=btc_regime.get("combined","UNKNOWN")
                        engine_trade.update(signal_diagnostics(data["1h"],str(engine_candidate.get("signal","")).upper()))
                        engine_candidate_trades.setdefault(engine_name,[]).append(engine_trade)

                # Primary baseline uses the strongest signal. BUY opens; SELL only closes an existing long Spot position.
                result=max(candidates,key=lambda x:(float(x.get("professional_quality_score",0) or 0),float(x.get("score",0) or 0),1 if x.get("strength")=="STRONG" else 0))
                side=str(result.get("signal","NO_SIGNAL")).upper()
                diagnostics["signals_before_execution"] += 1
                location_diag=signal_diagnostics(data["1h"],side)
                trade=simulate_spot_signal(
                    sym,c.close_time,i+1,h1,result,FEE_BPS,SLIPPAGE_BPS,
                    end+pd.Timedelta(hours=73)
                )
                if trade:
                    trade.update(location_diag)
                    trade["engine"]=str(result.get("engine",result.get("signal_mode","UNKNOWN"))).upper()
                    trade["signal_mode"]=result.get("signal_mode","UNKNOWN")
                    trade["btc_regime"]=btc_regime.get("combined","UNKNOWN")
                    trades.append(trade)
                    print(f"SPOT {sym} {side} {trade['signal_time']} engine={trade['engine']} {trade.get('exit_reason',trade.get('portfolio_instruction',''))}",flush=True)
            if not symbol_warmup_ready:
                reason=warmup_issue or f"Never reached {WARMUP_BARS} closed candles on every configured timeframe during the replay window"
                warmup_exclusions.append({
                    "symbol":sym,"reason":reason,
                    "skipped_decision_candles":symbol_warmup_skipped,
                    "became_ready_during_window":False,
                })
        except Exception as exc:
            errors.append({"symbol":sym,"error":str(exc)}); print("ERROR",sym,exc,flush=True)
    pd.DataFrame([{k:v for k,v in t.items() if not k.startswith("_")} for t in trades]).to_csv(OUT/"trades.csv",index=False)
    assert_spot_long_only_trades(trades, "primary portfolio")
    for engine_name, engine_trades in engine_candidate_trades.items():
        assert_spot_long_only_trades(engine_trades, f"{engine_name} engine portfolio")
    vals=[float(t["net_pct"]) for t in trades
          if str(t.get("side","")).upper()=="BUY" and t.get("net_pct") is not None]
    portfolio_ledger_self_test(OUT)
    spot_event_ledger_self_test(OUT)
    initial_capital=float(os.getenv("BACKTEST_INITIAL_CAPITAL_USDT","1000"))
    risk_pct=float(os.getenv("BACKTEST_RISK_PCT","1.0"))
    max_position_pct=float(os.getenv("BACKTEST_MAX_POSITION_PCT","100"))
    portfolio=spot_event_ledger(trades,OUT,initial_cash=initial_capital,risk_pct=risk_pct,max_position_pct=max_position_pct)
    # Engine-level streams use the same event-driven cash Spot accounting.
    engine_portfolios={}
    for engine_name in sorted(engine_candidate_trades):
        engine_out=OUT/"engine-comparison"/engine_name.lower()
        engine_portfolios[engine_name]=spot_event_ledger(
            engine_candidate_trades[engine_name],engine_out,
            initial_cash=initial_capital,risk_pct=risk_pct,max_position_pct=max_position_pct
        )
    trend_side_portfolios={
        name:result for name,result in engine_portfolios.items()
        if "TREND" in str(name).upper()
    }
    # Experimental entry-location guard remains a separate comparison only.
    guarded_trades=[t for t in trades if bool(t.get("entry_guard_allowed",True))]
    guard_portfolio=spot_event_ledger(
        guarded_trades,OUT/"entry-location-guard",
        initial_cash=initial_capital,risk_pct=risk_pct,max_position_pct=max_position_pct
    )
    guard_comparison={"rule":"nearest obstacle in previous 20 closed 1H candles must be at least 0.80 ATR away","baseline_candidate_trades":len(trades),"guard_candidate_trades":len(guarded_trades),"filtered_candidate_trades":len(trades)-len(guarded_trades),"status":"EXPERIMENTAL_COMPARISON_ONLY; not enabled in live engine"}
    perf["stage_seconds"]={k:round(v,4) for k,v in perf["stage_seconds"].items()}
    (OUT/"engine-profile.json").write_text(json.dumps(engine_profile,indent=2),encoding="utf-8")
    perf["total_instrumented_seconds"]=round(sum(perf["stage_seconds"].values()),4)
    # Linux GitHub-hosted runners report ru_maxrss in KiB; diagnostics only.
    perf["peak_rss_kib"]=int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    universe_bias_warning = "; ".join(universe_snapshot.get("known_limitations", []))
    buy_trades=[t for t in trades if str(t.get("side","")).upper()=="BUY"]
    sell_close_trades=[t for t in trades if str(t.get("side","")).upper()=="SELL"]
    summary={
        "performance":perf,
        "status":"COMPLETED_WITH_ERRORS" if errors else "COMPLETED_WITH_WARNINGS",
        "period_start":str(start),"period_end":str(end),"days":DAYS,
        "symbols":tested_symbols,"requested_symbols":symbols,
        "tested_symbol_count":len(tested_symbols),
        "warmup_at_start_warnings":warmup_at_start,
        "warmup_at_start_warning_count":len(warmup_at_start),
        "warmup_exclusions":warmup_exclusions,"excluded_symbol_count":len(warmup_exclusions),
        "universe_source":universe_source,"universe_snapshot":universe_snapshot,
        "historical_point_in_time":bool(universe_snapshot.get("historical_point_in_time",False)),
        "universe_bias_warning":universe_bias_warning,
        "universe_membership_skips":diagnostics["universe_membership_skips"],
        "spot_long_only":SPOT_LONG_ONLY,
        "exit_experiment_mode":EXIT_EXPERIMENT_MODE,
        "exit_experiment_config":EXIT_EXPERIMENT_CONFIG,
        "candidate_trade_count":len(trades),
        "buy_candidate_count":len(buy_trades),
        "sell_close_signal_count":len(sell_close_trades),
        "candidate_win_rate_pct":round(sum(v>0 for v in vals)/len(vals)*100,2) if vals else None,
        "naive_gross_return_sum_pct_not_portfolio":round(sum(float(t.get("gross_pct",0) or 0) for t in buy_trades),4),
        "naive_net_return_sum_pct_not_portfolio":round(sum(vals),4),
        "average_net_candidate_trade_pct":round(sum(vals)/len(vals),4) if vals else None,
        "candidate_profit_factor":round(sum(v for v in vals if v>0)/abs(sum(v for v in vals if v<0)),3) if any(v<0 for v in vals) else None,
        "exit_reasons_candidates":{k:sum(t.get("exit_reason")==k for t in buy_trades) for k in sorted({t.get("exit_reason") for t in buy_trades if t.get("exit_reason")})},
        "portfolio":portfolio,
        "spot_cashflow_reconciliation":portfolio.get("reconciliation"),
        "engine_only_portfolio_comparison":engine_portfolios,
        "trend_buy_portfolio_comparison":trend_side_portfolios,
        "portfolio_entry_location_guard":guard_portfolio,
        "entry_location_guard_comparison":guard_comparison,
        "assumptions":{
            "entry":"next 1H candle open after signal candle closes",
            "spot_execution":"BUY opens a long cash Spot position; SELL can only close an existing long position and never opens a short",
            "exit_lifecycle":"production Spot position manager: TP1 sells 50%, remaining stop moves to breakeven, TP2/stop/trend invalidation/72h time exit close remaining quantity",
            "same_candle_conflict":"protective stop takes precedence over target; TP2 is evaluated after TP1 on a later closed candle",
            "costs":"adverse slippage on entry and exit fills; entry and partial-exit fees accounted by quantity sold",
            "capital":"event-driven shared cash Spot ledger; no leverage; 1% equity risk per BUY; maximum position capped at 100% of equity and available cash",
            "overlap":"one open long Spot position per symbol; SELL signals close only existing inventory; BUY signals compete for free cash",
            "drawdown":"equity marked to market from hourly close path; cashflows independently reconciled",
            "btc_regime":"Historical BTC 1H and Daily regime rebuilt from closed candles at each decision time",
            "universe":"hourly point-in-time top-100 USDT Spot universe ranked by previous 24 fully closed 1H quote-volume bars; BTC excluded from directional entries",
            "indicator_warmup":f"{WARMUP_DAYS} calendar days fetched before test start; >= {WARMUP_BARS} closed pre-test candles required per timeframe",
            "experimental_filter":"entry-location guard is a separate comparison only; not enabled in the baseline or live engine",
            "naive_returns_warning":"sum of individual trade percentages is not portfolio return and is shown only for comparison"
        },
        "engine_breakdown":{
            k:{
                "candidate_trades":len(v),
                "buy_candidates":sum(str(t.get("side","")).upper()=="BUY" for t in v),
                "sell_close_signals":sum(str(t.get("side","")).upper()=="SELL" for t in v),
                "naive_net_return_sum_pct_not_portfolio":round(sum(float(t.get("net_pct",0) or 0) for t in v if str(t.get("side","")).upper()=="BUY"),4)
            } for k,v in sorted(engine_candidate_trades.items())
        },
        "diagnostics":diagnostics,"errors":errors
    }
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8"); print(json.dumps(summary,indent=2),flush=True)
    if not trades: raise SystemExit("No trades produced; do not infer profitability.")
if __name__=="__main__": run()

# Validation-only marker: run the 180-day replay against the current main baseline.

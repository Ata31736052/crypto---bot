"""Deterministic OHLCV price-action evaluator.

All bars passed to this module must already be CLOSED and ordered oldest-first.
This module is deliberately side-effect free: it cannot fetch data, trade, or
send Telegram messages. It returns research candidates only.
"""
from __future__ import annotations

from math import isfinite
from statistics import median
from typing import Any, Iterable

from .config import CONFIG


def _num(value: Any) -> bool:
    try:
        return isfinite(float(value))
    except (TypeError, ValueError):
        return False


def validate_bars(bars: Iterable[dict[str, Any]]) -> list[dict[str, float]]:
    """Validate and normalize OHLCV bars; reject the whole series on bad data."""
    result = []
    for bar in bars:
        try:
            row = {key: float(bar[key]) for key in ("open", "high", "low", "close", "volume")}
        except (KeyError, TypeError, ValueError):
            return []
        o, h, low, close, volume = (row[k] for k in ("open", "high", "low", "close", "volume"))
        if not all(_num(v) for v in row.values()):
            return []
        if min(o, h, low, close) <= 0 or volume < 0:
            return []
        if h < max(o, low, close) or low > min(o, h, close):
            return []
        result.append(row)
    return result


def confirmed_swings(bars: Iterable[dict[str, Any]], left: int = 2, right: int = 2) -> dict[str, list[tuple[int, float]]]:
    """Return pivots only after right later bars have closed (no look-ahead)."""
    data = validate_bars(bars)
    if left < 1 or right < 1 or len(data) < left + right + 1:
        return {"highs": [], "lows": []}
    highs, lows = [], []
    for i in range(left, len(data) - right):
        high = data[i]["high"]
        low = data[i]["low"]
        window = data[i-left:i+right+1]
        if high == max(x["high"] for x in window) and sum(x["high"] == high for x in window) == 1:
            highs.append((i, high))
        if low == min(x["low"] for x in window) and sum(x["low"] == low for x in window) == 1:
            lows.append((i, low))
    return {"highs": highs, "lows": lows}


def _atr(bars: list[dict[str, float]], period: int) -> float:
    if len(bars) < period + 1:
        return 0.0
    tr = []
    for i in range(len(bars) - period, len(bars)):
        cur, prev = bars[i], bars[i-1]["close"]
        tr.append(max(cur["high"]-cur["low"], abs(cur["high"]-prev), abs(cur["low"]-prev)))
    return sum(tr) / period


def _bias(bars: list[dict[str, float]]) -> str:
    swings = confirmed_swings(bars, CONFIG["pivot_left"], CONFIG["pivot_right"])
    highs, lows = swings["highs"], swings["lows"]
    if len(highs) < 2 or len(lows) < 2:
        return "NEUTRAL"
    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        return "BULL"
    if lh and ll:
        return "BEAR"
    return "RANGE"


def _candle_evidence(bar: dict[str, float]) -> tuple[bool, bool]:
    o, h, low, close = bar["open"], bar["high"], bar["low"], bar["close"]
    span = h - low
    if span <= 0:
        return False, False
    body = abs(close - o)
    body_fraction = body / span
    close_location = (close - low) / span
    bullish = close > o and body_fraction >= CONFIG["minimum_body_fraction"] and close_location >= CONFIG["minimum_close_location"]
    bearish = close < o and body_fraction >= CONFIG["minimum_body_fraction"] and close_location <= 1 - CONFIG["minimum_close_location"]
    lower_wick = min(o, close) - low
    upper_wick = h - max(o, close)
    bullish_pin = lower_wick >= max(body * 2.0, span * 0.35) and close_location >= 0.60
    bearish_pin = upper_wick >= max(body * 2.0, span * 0.35) and close_location <= 0.40
    return bullish or bullish_pin, bearish or bearish_pin


def _fvg(data: list[dict[str, float]], atr: float) -> tuple[bool, bool]:
    if len(data) < 3 or atr <= 0:
        return False, False
    a, c = data[-3], data[-1]
    minimum = atr * CONFIG["fvg_min_atr_fraction"]
    return c["low"] - a["high"] >= minimum, a["low"] - c["high"] >= minimum


def _volume_ratio(data: list[dict[str, float]]) -> float:
    lookback = CONFIG["volume_lookback"]
    if len(data) < lookback + 1:
        return 0.0
    baseline = median(x["volume"] for x in data[-lookback-1:-1])
    return data[-1]["volume"] / baseline if baseline > 0 else 0.0



def _equal_liquidity_pool(swings: dict[str, list[tuple[int, float]]], bullish: bool, atr: float) -> bool:
    pivots = swings["lows"] if bullish else swings["highs"]
    values = [price for _, price in pivots[-6:]]
    tolerance = atr * CONFIG["equal_level_tolerance_atr"]
    return any(abs(values[i] - values[j]) <= tolerance
               for i in range(len(values)) for j in range(i + 1, len(values)))


def _order_block_reclaim(data: list[dict[str, float]], bullish: bool) -> bool:
    """A simple last-opposing-candle zone reclaimed by the displacement close."""
    lookback = CONFIG["order_block_lookback"]
    for candle in reversed(data[-lookback-1:-1]):
        if bullish and candle["close"] < candle["open"] and data[-1]["close"] > candle["high"]:
            return True
        if not bullish and candle["close"] > candle["open"] and data[-1]["close"] < candle["low"]:
            return True
    return False


def _premium_discount_reclaim(bar: dict[str, float], swings: dict[str, list[tuple[int, float]]],
                              bullish: bool) -> bool:
    highs, lows = swings["highs"], swings["lows"]
    if not highs or not lows:
        return False
    range_high = max(price for _, price in highs[-3:])
    range_low = min(price for _, price in lows[-3:])
    midpoint = (range_high + range_low) / 2.0
    # The sweep probes the correct half of the dealing range, then closes back through EQ.
    return (bar["low"] < midpoint < bar["close"]) if bullish else (bar["high"] > midpoint > bar["close"])

def _evaluate_side(data: list[dict[str, float]], side: str, swings: dict[str, list[tuple[int, float]]],
                   atr: float, context: tuple[str, str]) -> dict[str, Any] | None:
    if atr <= 0:
        return None
    bar = data[-1]
    highs, lows = swings["highs"], swings["lows"]
    if not highs or not lows:
        return None

    bullish = side == "BUY"
    # Sweep must take a previously confirmed liquidity level and close back inside.
    sweep_level = min(x[1] for x in lows[-3:]) if bullish else max(x[1] for x in highs[-3:])
    sweep = (bar["low"] < sweep_level and bar["close"] > sweep_level) if bullish else (bar["high"] > sweep_level and bar["close"] < sweep_level)
    last_high, last_low = highs[-1][1], lows[-1][1]
    structure_break = bar["close"] > last_high if bullish else bar["close"] < last_low

    span = bar["high"] - bar["low"]
    body = abs(bar["close"] - bar["open"])
    close_location = (bar["close"] - bar["low"]) / span if span > 0 else 0.5
    displacement = body >= atr * CONFIG["displacement_atr_multiple"] and (
        close_location >= 0.70 if bullish else close_location <= 0.30
    )
    bull_fvg, bear_fvg = _fvg(data, atr)
    fvg = bull_fvg if bullish else bear_fvg
    bull_candle, bear_candle = _candle_evidence(bar)
    candle = bull_candle if bullish else bear_candle
    volume_ratio = _volume_ratio(data)
    volume_ok = volume_ratio >= CONFIG["minimum_volume_ratio"]
    aligned = sum(1 for bias in context if bias == ("BULL" if bullish else "BEAR"))

    equal_pool = _equal_liquidity_pool(swings, bullish, atr)
    order_block = _order_block_reclaim(data, bullish)
    premium_discount = _premium_discount_reclaim(bar, swings, bullish)
    evidence = {
        "liquidity_sweep": sweep,
        "equal_high_low_liquidity_pool": equal_pool,
        "structure_break": structure_break,
        "displacement": displacement,
        "fair_value_gap": fvg,
        "order_block_reclaim": order_block,
        "premium_discount_reclaim": premium_discount,
        "reversal_candle": candle,
        "volume_expansion": volume_ok,
        "higher_timeframe_alignment": aligned,
    }
    if CONFIG["require_liquidity_sweep"] and not sweep:
        return None
    if CONFIG["require_structure_break"] and not structure_break:
        return None
    if CONFIG["require_displacement"] and not displacement:
        return None

    score = 2 * int(sweep) + 2 * int(structure_break) + int(displacement)
    score += int(fvg and CONFIG["allow_fvg_bonus"])
    score += int(candle and CONFIG["allow_candle_pattern_bonus"])
    score += int(volume_ok and CONFIG["allow_volume_bonus"])
    score += int(equal_pool) + int(order_block) + int(premium_discount)
    score += min(aligned, 2) if CONFIG["htf_alignment_is_bonus"] else 0
    if score < CONFIG["minimum_score"]:
        return None

    stop = bar["low"] - atr * CONFIG["stop_atr_buffer"] if bullish else bar["high"] + atr * CONFIG["stop_atr_buffer"]
    entry = bar["close"]
    risk = entry - stop if bullish else stop - entry
    if risk <= 0:
        return None
    stop_pct = risk / entry * 100.0
    if not CONFIG["minimum_stop_pct"] <= stop_pct <= CONFIG["maximum_stop_pct"]:
        return None

    obstacles = [p for _, p in (highs if bullish else lows)]
    opposing = min((p for p in obstacles if p > entry), default=None) if bullish else max((p for p in obstacles if p < entry), default=None)
    if opposing is not None:
        room_r = (opposing - entry) / risk if bullish else (entry - opposing) / risk
        if room_r < CONFIG["minimum_room_to_obstacle_r"]:
            return None

    sign = 1.0 if bullish else -1.0
    return {
        "symbol": "",
        "side": side,
        "timeframe": CONFIG["decision_timeframe"],
        "signal_close": entry,
        "stop_loss": stop,
        "take_profit_1": entry + sign * risk * CONFIG["tp1_r"],
        "take_profit_2": entry + sign * risk * CONFIG["tp2_r"],
        "risk_pct": stop_pct,
        "score": score,
        "evidence": evidence,
        "volume_ratio": round(volume_ratio, 3),
        "htf_bias": {"4h": context[0], "1d": context[1]},
        "setup": "LIQUIDITY_SWEEP_CHOCH_DISPLACEMENT",
        "warning": "Research candidate only; not a guaranteed reversal or profitable trade.",
    }


def analyze(symbol: str, candles_1h: Iterable[dict[str, Any]],
            candles_4h: Iterable[dict[str, Any]] = (),
            candles_1d: Iterable[dict[str, Any]] = ()) -> dict[str, Any] | None:
    """Return the highest-scoring closed-candle BUY/SELL candidate, else None.

    SELL means a Spot inventory exit/distribution alert; this engine never shorts.
    """
    data = validate_bars(candles_1h)
    if len(data) < CONFIG["minimum_bars"]:
        return None
    htf4 = validate_bars(candles_4h)
    htf1d = validate_bars(candles_1d)
    context = (
        _bias(htf4) if len(htf4) >= CONFIG["minimum_bars"] else "NEUTRAL",
        _bias(htf1d) if len(htf1d) >= CONFIG["minimum_bars"] else "NEUTRAL",
    )
    atr = _atr(data, CONFIG["atr_period"])
    swings = confirmed_swings(data, CONFIG["pivot_left"], CONFIG["pivot_right"])
    candidates = []
    for side in ("BUY", "SELL"):
        candidate = _evaluate_side(data, side, swings, atr, context)
        if candidate:
            candidate["symbol"] = symbol.upper()
            candidates.append(candidate)
    if not candidates:
        return None
    return max(candidates, key=lambda x: (x["score"], x["side"] == "BUY"))

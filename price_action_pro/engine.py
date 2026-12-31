"""Deterministic OHLCV price-action evaluator.

All bars passed to this module must already be CLOSED and ordered oldest-first.
This module is deliberately side-effect free: it cannot fetch data, trade, or
send Telegram messages. It returns research candidates only.
"""
from __future__ import annotations

from math import isfinite
from bisect import bisect_right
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


def _pullback_zone_reclaim(bar: dict[str, float], bullish: bool,
                           fvg_low: float, fvg_high: float,
                           ob_low: float, ob_high: float,
                           has_fvg: bool, has_order_block: bool) -> tuple[bool, bool, tuple[str, ...]]:
    """Test FVG and OB as separate price zones; never fill the gap between them."""
    zones = []
    if has_fvg and fvg_high > fvg_low:
        zones.append(("FVG", fvg_low, fvg_high))
    if has_order_block and ob_high > ob_low:
        zones.append(("OB", ob_low, ob_high))
    touched = []
    for name, low, high in zones:
        intersects = bar["low"] <= high and bar["high"] >= low
        directional_close = (bar["close"] > bar["open"] and bar["close"] > (low + high) / 2) if bullish else (
            bar["close"] < bar["open"] and bar["close"] < (low + high) / 2
        )
        if intersects:
            touched.append((name, directional_close))
    return bool(touched), any(reclaimed for _, reclaimed in touched), tuple(name for name, _ in touched)


def _pullback_zone_reclaim_sequence(bars: list[dict[str, float]], bullish: bool,
                                     fvg_low: float, fvg_high: float,
                                     ob_low: float, ob_high: float,
                                     has_fvg: bool, has_order_block: bool) -> tuple[bool, bool, tuple[str, ...]]:
    """Require a post-displacement zone touch, then a directional reclaim.

    The touch and reclaim may occur on the same candle or on consecutive
    candles. A later reclaim candle need not re-enter the zone after an earlier
    candle has already tested it. FVG and OB remain independent zones.
    """
    if not bars:
        return False, False, ()
    zones = []
    if has_fvg and fvg_high > fvg_low:
        zones.append(("FVG", fvg_low, fvg_high))
    if has_order_block and ob_high > ob_low:
        zones.append(("OB", ob_low, ob_high))

    touched = set()
    for candle in bars:
        for name, low, high in zones:
            if candle["low"] <= high and candle["high"] >= low:
                touched.add(name)

    current = bars[-1]
    reclaimed = []
    for name, low, high in zones:
        if name not in touched:
            continue
        midpoint = (low + high) / 2
        directional_close = (
            current["close"] > current["open"] and current["close"] > midpoint
        ) if bullish else (
            current["close"] < current["open"] and current["close"] < midpoint
        )
        if directional_close:
            reclaimed.append(name)
    ordered_touched = tuple(name for name, _, _ in zones if name in touched)
    return bool(touched), bool(reclaimed), ordered_touched


def _order_block_zone(data: list[dict[str, float]], sweep_i: int,
                      confirm_i: int, bullish: bool) -> tuple[bool, float, float]:
    """Accept only the nearest opposing candle actually broken by displacement."""
    start = max(sweep_i + 1, confirm_i - CONFIG["order_block_lookback"])
    opposing = [
        candle for candle in data[start:confirm_i]
        if (candle["close"] < candle["open"] if bullish else candle["close"] > candle["open"])
    ]
    if not opposing:
        return False, 0.0, 0.0
    candle = opposing[-1]
    displacement_close = data[confirm_i]["close"]
    broken = displacement_close > candle["high"] if bullish else displacement_close < candle["low"]
    if not broken:
        return False, 0.0, 0.0
    return True, candle["low"], candle["high"]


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

def _swings_confirmed_before(swings: dict[str, list[tuple[int, float]]], sweep_i: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Return only pivots whose right-side confirmation bars closed by sweep_i."""
    limit = sweep_i - CONFIG["pivot_right"]
    highs, lows = swings["highs"], swings["lows"]
    h_end = bisect_right([x[0] for x in highs], limit)
    l_end = bisect_right([x[0] for x in lows], limit)
    return highs[:h_end], lows[:l_end]


def _opposing_swing_before(swings: dict[str, list[tuple[int, float]]], sweep_i: int,
                            bullish: bool) -> tuple[int, float] | None:
    """Return the latest opposing structure pivot within the configured lookback."""
    pivots = swings["highs"] if bullish else swings["lows"]
    earliest = sweep_i - CONFIG["structure_lookback"]
    eligible = [pivot for pivot in pivots if earliest <= pivot[0] < sweep_i]
    return eligible[-1] if eligible else None


def _evaluate_side(data: list[dict[str, float]], side: str, swings: dict[str, list[tuple[int, float]]],
                   atr: float, context: tuple[str, str], diagnostics: dict[str, int] | None = None) -> dict[str, Any] | None:
    """Evaluate sweep -> CHoCH/displacement -> pullback.

    Diagnostic counters are per evaluated candle/side; final rejection buckets
    are mutually exclusive so one failed setup is not double-counted.
    """
    if atr <= 0 or len(data) < CONFIG["minimum_bars"]:
        if diagnostics is not None: diagnostics["insufficient_bars_or_atr"] = diagnostics.get("insufficient_bars_or_atr", 0) + 1
        return None
    bullish = side == "BUY"
    current_i = len(data) - 1
    bar = data[current_i]
    highs, lows = swings["highs"], swings["lows"]
    if len(highs) < 2 or len(lows) < 2:
        if diagnostics is not None: diagnostics["insufficient_confirmed_swings"] = diagnostics.get("insufficient_confirmed_swings", 0) + 1
        return None

    selected = None
    saw_sweep = False
    saw_opposing = False
    saw_displacement = False
    saw_zone_touch = False
    saw_zone_reclaim = False
    saw_downstream_rejection = False
    first_sweep = max(20, current_i - CONFIG["sweep_lookback"] - 1)
    # Search most recent sweep first, but only use pivots confirmed before that sweep.
    for sweep_i in range(current_i - 2, first_sweep - 1, -1):
        # Reuse pivots confirmed at the current bar, then exclude every pivot
        # whose right-side confirmation candles had not closed by the sweep.
        sh, sl = _swings_confirmed_before(swings, sweep_i)
        pool = sl[-3:] if bullish else sh[-3:]
        if not pool:
            continue
        sweep_bar = data[sweep_i]
        # Test each of the three most recent confirmed liquidity pivots
        # independently. The deepest pivot is not the only meaningful pool.
        swept_levels = [
            price for _, price in reversed(pool)
            if ((sweep_bar["low"] < price and sweep_bar["close"] > price) if bullish else
                (sweep_bar["high"] > price and sweep_bar["close"] < price))
        ]
        if not swept_levels:
            continue
        level = swept_levels[0]
        saw_sweep = True

        opposing = _opposing_swing_before(
            {"highs": sh, "lows": sl}, sweep_i, bullish
        )
        if opposing is None:
            continue
        saw_opposing = True
        choch_level = opposing[1]
        choch_i = None
        confirm_i = None
        max_displacement_delay = CONFIG["choch_to_displacement_window"]
        for k in range(sweep_i + 1, current_i):
            candle = data[k]
            structure = candle["close"] > choch_level if bullish else candle["close"] < choch_level
            if choch_i is None and structure:
                choch_i = k
            if choch_i is None:
                continue
            if k - choch_i > max_displacement_delay:
                break
            atr_k = _atr(data[:k + 1], CONFIG["atr_period"])
            span_k = candle["high"] - candle["low"]
            body_k = abs(candle["close"] - candle["open"])
            close_loc = (candle["close"] - candle["low"]) / span_k if span_k > 0 else 0.5
            directional = candle["close"] > candle["open"] if bullish else candle["close"] < candle["open"]
            # A later displacement must still close beyond the CHoCH level;
            # otherwise a failed structure break could be revived by a separate
            # impulse candle on the wrong side of the broken swing.
            displacement = structure and directional and body_k >= atr_k * CONFIG["displacement_atr_multiple"] and (
                close_loc >= 0.70 if bullish else close_loc <= 0.30
            )
            if displacement:
                confirm_i = k
                break
        if confirm_i is None:
            continue
        saw_displacement = True
        if current_i - confirm_i > CONFIG["pullback_window"]:
            continue

        confirm = data[confirm_i]
        two_back = data[confirm_i - 2] if confirm_i >= 2 else None
        fvg_low = fvg_high = 0.0
        fvg = False
        if two_back:
            if bullish:
                fvg_low, fvg_high = two_back["high"], confirm["low"]
            else:
                fvg_low, fvg_high = confirm["high"], two_back["low"]
            fvg = fvg_high > fvg_low and (fvg_high - fvg_low) >= atr * CONFIG["fvg_min_atr_fraction"]

        order_block, ob_low, ob_high = _order_block_zone(data, sweep_i, confirm_i, bullish)
        pullback_bars = data[confirm_i + 1:current_i + 1]
        if bullish:
            touched, reclaimed, touched_zones = _pullback_zone_reclaim_sequence(
                pullback_bars, True, fvg_low, fvg_high, ob_low, ob_high, fvg, order_block
            )
            stop = sweep_bar["low"] - _atr(data[:sweep_i + 1], CONFIG["atr_period"]) * CONFIG["stop_atr_buffer"]
            midpoint = (max(x[1] for x in highs[-3:]) + min(x[1] for x in lows[-3:])) / 2
            location_ok = bar["close"] <= midpoint
            htf_direction = "BULL"
        else:
            touched, reclaimed, touched_zones = _pullback_zone_reclaim_sequence(
                pullback_bars, False, fvg_low, fvg_high, ob_low, ob_high, fvg, order_block
            )
            stop = sweep_bar["high"] + _atr(data[:sweep_i + 1], CONFIG["atr_period"]) * CONFIG["stop_atr_buffer"]
            midpoint = (max(x[1] for x in highs[-3:]) + min(x[1] for x in lows[-3:])) / 2
            location_ok = bar["close"] >= midpoint
            htf_direction = "BEAR"

        volume_ratio = _volume_ratio(data)
        volume_ok = volume_ratio >= CONFIG["minimum_volume_ratio"]
        aligned = sum(1 for bias in context if bias == htf_direction)
        equal_pool = _equal_liquidity_pool(swings, bullish, atr)
        bull_candle, bear_candle = _candle_evidence(bar)
        candle = bull_candle if bullish else bear_candle
        evidence = {
            "liquidity_sweep": True,
            "equal_high_low_liquidity_pool": equal_pool,
            "structure_break_after_sweep": True,
            "directional_displacement": True,
            "fair_value_gap": fvg,
            "order_block": order_block,
            "pullback_reclaim": bool(touched and reclaimed),
            "pullback_zones_touched": list(touched_zones),
            "premium_discount_location": location_ok,
            "reversal_candle": candle,
            "volume_expansion": volume_ok,
            "higher_timeframe_alignment": aligned,
        }
        # Pullback/reclaim is a setup requirement. Premium/discount, volume and HTF
        # context are scored as corroboration, not hard gates that suppress reversals.
        if touched:
            saw_zone_touch = True
        if not touched or not reclaimed:
            continue
        saw_zone_reclaim = True

        score = 2 + 2 + 1 + int(fvg) + int(order_block) + int(equal_pool)
        score += int(location_ok)
        score += int(candle and CONFIG["allow_candle_pattern_bonus"])
        score += int(volume_ok and CONFIG["allow_volume_bonus"])
        score += min(aligned, 2) if CONFIG["htf_alignment_is_bonus"] else 0
        if score < CONFIG["minimum_score"]:
            if diagnostics is not None: diagnostics["score_below_minimum"] = diagnostics.get("score_below_minimum", 0) + 1
            saw_downstream_rejection = True
            continue

        entry = bar["close"]
        risk = entry - stop if bullish else stop - entry
        if risk <= 0:
            if diagnostics is not None: diagnostics["invalid_risk"] = diagnostics.get("invalid_risk", 0) + 1
            saw_downstream_rejection = True
            continue
        stop_pct = risk / entry * 100.0
        if not CONFIG["minimum_stop_pct"] <= stop_pct <= CONFIG["maximum_stop_pct"]:
            if diagnostics is not None: diagnostics["stop_distance_out_of_range"] = diagnostics.get("stop_distance_out_of_range", 0) + 1
            saw_downstream_rejection = True
            continue
        obstacles = [p for _, p in (highs if bullish else lows)]
        opposing_obstacle = min((p for p in obstacles if p > entry), default=None) if bullish else max(
            (p for p in obstacles if p < entry), default=None
        )
        if opposing_obstacle is not None:
            room_r = (opposing_obstacle - entry) / risk if bullish else (entry - opposing_obstacle) / risk
            if room_r < CONFIG["minimum_room_to_obstacle_r"]:
                if diagnostics is not None: diagnostics["insufficient_room_to_obstacle"] = diagnostics.get("insufficient_room_to_obstacle", 0) + 1
                saw_downstream_rejection = True
                continue
        selected = {
            "symbol": "", "side": side, "timeframe": CONFIG["decision_timeframe"],
            "signal_close": entry, "stop_loss": stop,
            "take_profit_1": entry + (1.0 if bullish else -1.0) * risk * CONFIG["tp1_r"],
            "take_profit_2": entry + (1.0 if bullish else -1.0) * risk * CONFIG["tp2_r"],
            "risk_pct": stop_pct, "score": score, "evidence": evidence,
            "volume_ratio": round(volume_ratio, 3),
            "htf_bias": {"4h": context[0], "1d": context[1]},
            "setup": "SWEEP_THEN_CHOCH_DISPLACEMENT_THEN_PULLBACK",
            "sweep_index": sweep_i, "choch_index": choch_i, "displacement_index": confirm_i,
            "warning": "Research candidate only; not a guaranteed reversal or profitable trade.",
        }
        break
    if diagnostics is not None and selected is None:
        key = (
            "no_liquidity_sweep" if not saw_sweep else
            "no_opposing_swing" if not saw_opposing else
            "no_displacement_after_sweep" if not saw_displacement else
            "no_pullback_touch" if not saw_zone_touch else
            "no_reclaim_after_touch" if not saw_zone_reclaim else
            "candidate_rejected_after_reclaim" if not saw_downstream_rejection else None
        )
        if key is not None:
            diagnostics[key] = diagnostics.get(key, 0) + 1
    if diagnostics is not None and selected is not None:
        diagnostics["candidate_accepted"] = diagnostics.get("candidate_accepted", 0) + 1
    return selected

def analyze(symbol: str, candles_1h: Iterable[dict[str, Any]],
            candles_4h: Iterable[dict[str, Any]] = (),
            candles_1d: Iterable[dict[str, Any]] = (), diagnostics: dict[str, int] | None = None) -> dict[str, Any] | None:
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
        candidate = _evaluate_side(data, side, swings, atr, context, diagnostics)
        if candidate:
            candidate["symbol"] = symbol.upper()
            candidates.append(candidate)
    if not candidates:
        return None
    return max(candidates, key=lambda x: (x["score"], x["side"] == "BUY"))

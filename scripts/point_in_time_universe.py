"""Point-in-time Spot universe snapshots for historical replay."""
from __future__ import annotations
import csv
import math
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import pandas as pd

REQUIRED_COLUMNS = {"snapshot_time_utc", "symbol", "quote_volume_24h_usdt", "observed_spot_trading"}

def _parse_bool(value):
    value = str(value).strip().lower()
    if value in {"1", "true", "yes", "y"}: return True
    if value in {"0", "false", "no", "n"}: return False
    raise ValueError(f"Invalid observed_spot_trading value: {value!r}")

def load_point_in_time_universe(path, min_quote_volume, max_symbols):
    """Load snapshots and select the top eligible USDT Spot pairs per snapshot."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Point-in-time universe manifest not found: {source}. Supply archived snapshots; current exchangeInfo/ticker data is not a substitute.")
    grouped = defaultdict(dict)
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not REQUIRED_COLUMNS.issubset(set(reader.fieldnames)):
            missing = sorted(REQUIRED_COLUMNS - set(reader.fieldnames or []))
            raise ValueError(f"Universe manifest missing columns: {missing}")
        for line, row in enumerate(reader, start=2):
            try:
                stamp = pd.Timestamp(row["snapshot_time_utc"])
                if stamp.tzinfo is None: raise ValueError("timestamp must include Z or UTC offset")
                stamp = stamp.tz_convert("UTC")
                symbol = str(row["symbol"]).strip().upper()
                if not symbol.endswith("USDT"):
                    raise ValueError(f"not a USDT pair: {symbol!r}")
                volume = float(row["quote_volume_24h_usdt"])
                if not math.isfinite(volume) or volume < 0: raise ValueError("quote volume must be finite and non-negative")
                allowed = _parse_bool(row["observed_spot_trading"])
                if symbol in grouped[stamp]: raise ValueError(f"duplicate symbol {symbol} in snapshot {stamp}")
                grouped[stamp][symbol] = (volume, allowed)
            except Exception as exc:
                raise ValueError(f"Invalid universe manifest row {line}: {exc}") from exc
    if not grouped: raise ValueError("Universe manifest contains no snapshot rows")
    snapshots = []
    for stamp in sorted(grouped):
        eligible = [(symbol, volume) for symbol, (volume, allowed) in grouped[stamp].items()
                    if allowed and symbol != "BTCUSDT" and volume >= float(min_quote_volume)]
        eligible.sort(key=lambda item: (-item[1], item[0]))
        snapshots.append((stamp, tuple(symbol for symbol, _ in eligible[:int(max_symbols)])))
    return snapshots

def validate_snapshot_coverage(snapshots, start, end, max_gap_hours=26):
    """Require snapshots throughout the requested signal period."""
    if not snapshots: raise ValueError("No point-in-time universe snapshots")
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if start.tzinfo is None or end.tzinfo is None: raise ValueError("Coverage boundaries must be timezone-aware")
    start, end = start.tz_convert("UTC"), end.tz_convert("UTC")
    stamps = [item[0] for item in snapshots]
    max_gap = pd.Timedelta(hours=max_gap_hours)
    if stamps[0] > start: raise ValueError(f"Universe manifest starts after replay window: {stamps[0]} > {start}")
    completed = [stamp for stamp in stamps if stamp <= end]
    if not completed: raise ValueError("Universe manifest has no snapshot at or before replay end")
    if end - completed[-1] > max_gap: raise ValueError(f"Universe manifest is stale at replay end: last usable snapshot {completed[-1]}")
    relevant = [stamp for stamp in stamps if stamp <= end]
    for left, right in zip(relevant, relevant[1:]):
        if right - left > max_gap: raise ValueError(f"Universe manifest gap exceeds {max_gap_hours}h: {left} -> {right}")
    return True

def active_symbols_at(snapshots, timestamp, max_age_hours=26):
    """Use the latest snapshot at or before a decision time; never look ahead."""
    if not snapshots: raise ValueError("No point-in-time universe snapshots")
    stamps = [item[0] for item in snapshots]
    timestamp = pd.Timestamp(timestamp)
    if timestamp.tzinfo is None: raise ValueError("Decision timestamp must be timezone-aware")
    timestamp = timestamp.tz_convert("UTC")
    index = bisect_right(stamps, timestamp) - 1
    if index < 0: raise ValueError(f"No universe snapshot available at {timestamp}")
    stamp, symbols = snapshots[index]
    if timestamp - stamp > pd.Timedelta(hours=max_age_hours): raise ValueError(f"Universe snapshot stale at {timestamp}; latest is {stamp}")
    return symbols

def all_manifest_symbols(snapshots):
    return sorted({symbol for _, symbols in snapshots for symbol in symbols})

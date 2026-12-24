"""Build a research-only point-in-time Spot universe from Binance Vision Parquet.

Source: Hugging Face mirror of Binance Vision spot_klines_1m.
The source is CC BY-NC-SA 4.0: non-commercial research only.
At each UTC midnight, the prior UTC day's minute quote_volume is used as
the trailing 24h volume proxy; pairs with observed trades are eligible.
This is observed-market eligibility, NOT a historical exchangeInfo permission
snapshot. Results must be described with that limitation.
"""
from __future__ import annotations
import argparse
import csv
from datetime import datetime, timezone, timedelta
from pathlib import Path
import duckdb
import pandas as pd

DATASET = "hf://datasets/ismatsamadov/binance-usdt-archive/spot_klines_1m/*.parquet"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--max-symbols", type=int, default=30)
    parser.add_argument("--min-quote-volume", type=float, default=5_000_000)
    parser.add_argument("--end-utc", required=True, help="Exclusive UTC end, e.g. 2026-10-01T00:00:00Z")
    parser.add_argument("--warmup-days", type=int, default=260)
    parser.add_argument("--out", default="data")
    args = parser.parse_args()
    end = pd.Timestamp(args.end_utc)
    if end.tzinfo is None:
        raise ValueError("--end-utc must include Z or an explicit UTC offset")
    end = end.tz_convert("UTC").floor("h")
    start = end - pd.Timedelta(days=args.days)
    warmup = start - pd.Timedelta(days=args.warmup_days)
    out = Path(args.out)
    candle_dir = out / "spot_1h"
    candle_dir.mkdir(parents=True, exist_ok=True)
    manifest = out / "point_in_time_universe.csv"

    con = duckdb.connect()
    con.execute("INSTALL hf FROM community")
    con.execute("LOAD hf")
    source = DATASET.replace("'", "''")
    # The archive is partitioned one Parquet file per Spot symbol. The first
    # scan only needs the replay window plus one preceding UTC day.
    q_start = (start - pd.Timedelta(days=1)).isoformat()
    q_end = end.isoformat()
    con.execute(f"""
      CREATE TEMP TABLE universe_daily AS
      SELECT symbol,
             date_trunc('day', open_time) + INTERVAL '1 day' AS snapshot_time_utc,
             sum(quote_volume) AS quote_volume_24h_usdt,
             sum(trades) AS observed_trades
      FROM read_parquet('{source}')
      WHERE open_time >= TIMESTAMP '{q_start.replace('T',' ').replace('+00:00','')}'
        AND open_time < TIMESTAMP '{q_end.replace('T',' ').replace('+00:00','')}'
      GROUP BY symbol, snapshot_time_utc
    """)
    con.execute("""
      CREATE TEMP TABLE selected AS
      SELECT snapshot_time_utc, symbol, quote_volume_24h_usdt,
             observed_trades > 0 AS observed_spot_trading
      FROM universe_daily
      WHERE quote_volume_24h_usdt >= ?
        AND observed_trades > 0
        AND symbol LIKE '%USDT'
        AND symbol <> 'BTCUSDT'
      QUALIFY row_number() OVER (
        PARTITION BY snapshot_time_utc
        ORDER BY quote_volume_24h_usdt DESC, symbol ASC
      ) <= ?
    """, [args.min_quote_volume, args.max_symbols])
    rows = con.execute("""
      SELECT snapshot_time_utc, symbol, quote_volume_24h_usdt, observed_spot_trading
      FROM selected
      WHERE snapshot_time_utc >= ? AND snapshot_time_utc <= ?
      ORDER BY snapshot_time_utc, symbol
    """, [start.to_pydatetime(), end.to_pydatetime()]).fetchall()
    if not rows:
        raise RuntimeError("No eligible historical Spot universe rows; refusing to continue.")
    with manifest.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["snapshot_time_utc","symbol","quote_volume_24h_usdt","observed_spot_trading"])
        for stamp, symbol, volume, observed in rows:
            writer.writerow([pd.Timestamp(stamp).isoformat(),symbol,volume,str(bool(observed)).lower()])
    symbols = sorted({r[1] for r in rows})
    # Fetch enough 1m data to build 1h bars and warm up indicators without
    # relying on Binance's current symbol list or its current REST endpoints.
    warm = warmup.isoformat().replace("T"," ").replace("+00:00","")
    end_sql = q_end.replace("T"," ").replace("+00:00","")
    symbol_sql = ",".join("'" + s.replace("'","''") + "'" for s in symbols)
    con.execute(f"""
      CREATE TEMP TABLE hourly AS
      SELECT symbol, date_trunc('hour', open_time) AS open_time,
             arg_min(open, open_time) AS open,
             max(high) AS high, min(low) AS low,
             arg_max(close, open_time) AS close,
             sum(volume) AS volume,
             date_trunc('hour', open_time) + INTERVAL '1 hour' - INTERVAL '1 second' AS close_time
      FROM read_parquet('{source}')
      WHERE symbol IN ({symbol_sql})
        AND open_time >= TIMESTAMP '{warm}'
        AND open_time < TIMESTAMP '{end_sql}'
      GROUP BY symbol, date_trunc('hour', open_time)
      ORDER BY symbol, open_time
    """)
    con.execute("COPY (SELECT * FROM hourly) TO ? (HEADER, DELIMITER ',')", [str(out / "all_spot_1h.csv")])
    # Split compact output by symbol for the existing independent replay.
    frame = pd.read_csv(out / "all_spot_1h.csv", parse_dates=["open_time","close_time"])
    for symbol, group in frame.groupby("symbol", sort=True):
        group.drop(columns=["symbol"]).to_csv(candle_dir / f"{symbol}.csv", index=False)
    metadata = {
      "source":"Binance Vision via Hugging Face dataset ismatsamadov/binance-usdt-archive",
      "license":"CC BY-NC-SA 4.0; non-commercial research only; not for live execution",
      "replay_start_utc":start.isoformat(),"replay_end_exclusive_utc":end.isoformat(),
      "warmup_start_utc":warmup.isoformat(),"snapshot_count":len({r[0] for r in rows}),
      "symbols_union_count":len(symbols),"symbols_union":symbols,
      "eligibility_definition":"observed Spot trades in prior UTC day; not historical exchangeInfo permission",
      "volume_definition":"sum of minute quote_volume over prior UTC calendar day, sampled at UTC midnight",
      "minimum_quote_volume_usdt":args.min_quote_volume,"max_symbols_per_snapshot":args.max_symbols
    }
    (out / "point_in_time_source_metadata.json").write_text(__import__("json").dumps(metadata,indent=2))
    print(__import__("json").dumps(metadata,indent=2))

if __name__ == "__main__":
    main()

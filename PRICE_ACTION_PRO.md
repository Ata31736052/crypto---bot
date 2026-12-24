# Price Action Pro v1 — isolated research strategy

## Scope and safety
This is a research-only price-action engine in `price_action_pro/`. It does not import or alter production `main.py`, the scanner, Telegram/Outbox, scheduler settings, exchange credentials, or order execution. It has no live exchange or notification side effects. Inputs must be already-closed OHLCV candles. A bearish SELL is only an inventory-exit alert; short selling is not implemented.

## Price-action framework
The rule translation draws on concepts discussed in Al Brooks' *Reading Price Charts Bar by Bar*, Lance Beggs' *YTC Price Action Trader*, Bob Volman's *Understanding Price Action*, and Anna Coulling's *A Complete Guide to Volume Price Analysis*. These are original implementation rules, not copied book text or thresholds endorsed by the authors.

1. **Structure:** confirmed swing highs/lows use a 2-left/2-right pivot. A pivot is unavailable until both right-side candles close. HH/HL and LH/LL describe 4H and Daily context.
2. **Liquidity sweep:** BUY requires a trade below a previously confirmed swing low and a close back above it. SELL mirrors this above a confirmed swing high.
3. **BOS / CHoCH:** a later candle must close beyond the opposing swing that existed before the sweep.
4. **Displacement:** the structure-break candle must have a directional body of at least 1.20 ATR and close near its directional extreme.
5. **Pullback:** within 8 closed 1H candles after displacement, price must revisit the valid FVG and/or last opposing-candle zone and close back in the setup direction.
6. **FVG / order block:** each zone is validated and tested independently. The gap between separated FVG and OB zones is never treated as a valid zone. An OB is accepted only when the nearest opposing candle before displacement is actually broken by the displacement close; neither zone is a standalone entry.
7. **Equal highs/lows:** confirmed swing levels within 0.15 ATR form a liquidity pool and add a score point.
8. **Premium/discount:** location in the appropriate half of the recent dealing range adds a score point; it is not a mandatory trend-direction gate.
9. **Candle behavior:** a strong close or rejection wick adds evidence; candle names alone never trigger a trade.
10. **Volume:** latest volume is compared with the median of the previous 20 closed bars. A ratio of at least 1.20 adds a score point; lower volume is not an automatic rejection.
11. **4H / Daily context:** each aligned timeframe adds a score point, up to two. Misalignment does not automatically block a reversal. No 30M confirmation is required.
12. **Risk and quality:** hard setup requirements are sweep + later structure break + displacement + valid pullback/reclaim. Minimum score is 7. Stop is beyond the sweep extreme plus 0.15 ATR; stop distance must be 0.20–6.00%, with at least 1.80R room to the nearest opposing swing. TP1=1.8R and TP2=2.4R.

The signal engine returns research candidates from closed candles. The historical replay enters at the next 1H candle open, uses 1% equity risk and caps notional at 100% of equity. TP1 closes half; the remaining stop moves to breakeven; TP2 closes the rest. If stop and target are both touched in one candle, stop is assumed first.

## Configuration reserved for possible integration
1H decisions; 4H + 1D context; up to 100 eligible Binance Spot USDT pairs; minimum $5M 24h quote volume; BTC context-only; $1,000 initial research capital. These are research settings only and are not active production settings.

## Validation and replay
- Isolated unit tests and compile checks run on branch pushes and PR changes.
- The test suite checks closed-pivot confirmation/no-lookahead, OHLCV validation, ATR/pivot parity, separate FVG/OB zone touches, rejection of false zones between separated zones, displacement validation for OBs, equal-liquidity evidence, candle evidence, and shared thresholds between engine and replay.
- The historical replay is a separate, **manual-only** workflow. It does not run automatically on branch pushes.
- Safe workflow defaults are a 30-day window and 30 symbols. Longer windows (including 180 days) require a deliberate manual selection; no 180-day replay is triggered by code updates.
- Replay costs default to 10 bps fee and 5 bps slippage per side, with one shared $1,000 Spot ledger and one concurrent position.
- Outputs: `summary.json`, `trades.csv`, `errors.json`, and `universe_snapshot.json`.

## Research limitations and release gates
The replay builds its manifest and hourly candles from the Binance Vision 1-minute Spot archive mirrored at Hugging Face (`ismatsamadov/binance-usdt-archive`). It selects the top-N USDT pairs by the prior UTC day's summed minute `quote_volume` at each UTC midnight, applies the $5m liquidity floor, and excludes BTCUSDT. The eligibility field is explicitly `observed_spot_trading`: observed trades in the prior day are a proxy for historical Spot activity, not an official historical `exchangeInfo` permission snapshot. Binance's public-data maintainers have confirmed that no historical `exchangeInfo` snapshots or consolidated symbol manifests are published. The third-party archive covers complete months through 2026-09-30, so the default 30-day replay ends at 2026-10-01 00:00 UTC, not the present day. Dataset license is CC BY-NC-SA 4.0: non-commercial research only, not for live trading execution; attribute Binance Vision and share derivatives under the same license. This is a much stronger point-in-time membership proxy than a fixed current universe, but must not be described as exact historical permission status. A 30-day screening result is not proof of edge. Before any integration, review trade count, net P&L, profit factor, max drawdown, fees/slippage, MAE/MFE, holding time, sell-exit frequency, and regime performance. Then run walk-forward/out-of-sample validation and a point-in-time universe audit. Compare with current main and the prior Bottom Hunter prototype on identical data. Do not merge based on unit tests or candidate counts alone.

This remains an isolated hypothesis. Nothing in this branch is merged or deployed to the live scanner.

# Price Action Pro v1 — isolated research strategy

## Scope and safety
This is a research-only price-action engine in price_action_pro/. It does not import or alter main.py, the production scanner, Telegram delivery, scheduler settings, exchange credentials, or order execution. It uses no exchange API itself. Its caller must pass already-closed OHLCV candles. Spot SELL is interpreted only as an inventory-exit/distribution alert; short selling is not implemented.

## Framework translated into explicit rules
The design draws on established price-action concepts discussed in Al Brooks' *Reading Price Charts Bar by Bar*, Lance Beggs' *YTC Price Action Trader*, Bob Volman's *Understanding Price Action*, and Anna Coulling's *A Complete Guide to Volume Price Analysis*. This is an original rule translation, not copied book text and not a claim that the books endorse these exact thresholds.

1. **Market structure:** confirmed swing highs/lows use a 2-left/2-right pivot. A pivot is unavailable until both right-side candles have closed. HH/HL and LH/LL classify 4H and Daily context.
2. **Liquidity sweep:** BUY requires price to trade below a previously confirmed swing low and close back above it. SELL mirrors this above a confirmed swing high.
3. **BOS / CHoCH proxy:** the signal candle must close beyond the latest confirmed opposing swing. This avoids treating a wick-only break as structure change.
4. **Displacement:** real body must be at least 1.20 ATR and close near the directional extreme.
5. **Fair Value Gap:** three-candle imbalance is measured and used as a quality bonus, not a standalone entry.
6. **Order block:** the last opposing candle in the recent lookback is treated as a candidate zone; reclaim by the displacement close adds evidence, not an automatic entry.\n7. **Equal highs/lows:** nearby confirmed swing levels within 0.15 ATR identify clustered liquidity; a sweep of that pool adds evidence.\n8. **Premium/discount:** the sweep must probe the appropriate half of the recent confirmed dealing range and reclaim its midpoint to earn a location bonus.\n9. **Candle behavior:** strong close or rejection wick can add evidence; candle names alone never trigger a trade.
10. **Volume/effort:** latest volume is compared with the median of the previous 20 closed bars. Volume is corroboration, not a direction predictor.
11. **Location / invalidation:** stop is beyond the sweep extreme plus 0.15 ATR. Entries with stop distance outside 0.20–6.00% or less than 1.80R room to the nearest confirmed opposing swing are rejected.
12. **Multi-timeframe context:** 4H and Daily structure contribute up to two points. They are context bonuses, not mandatory trend gates for a reversal. No 30M confirmation is imposed.
13. **Quality:** hard requirements are sweep + structure break + displacement; minimum composite score is 7. TP1=1.8R and TP2=2.4R.

## Scanner constraints reserved for integration
1H decisions; 4H + 1D context; max 100 Binance Spot USDT pairs; $5M minimum 24h quote volume; BTC context-only; 1% equity risk; max notional 100% of equity; initial research capital 1,000 USDT. These are configuration targets only until a separate backtest and integration review.

## Validation required before any use
- Unit tests and static/compile checks.
- No-lookahead test proving pivots and context only use closed candles.
- Historical replay with identical candle manifests, 10 bps fee and 5 bps slippage per side, shared 1,000 USDT ledger, 1% risk and 100% max notional.
- Report portfolio net P&L, max drawdown, profit factor, accepted trades, fees/slippage, TP1 partials, stop-after-TP1, gaps, MAE/MFE, holding time, and per-regime performance.
- Walk-forward/out-of-sample validation and universe survivorship-bias disclosure.
- Compare against current main and prior Bottom Hunter prototype on the same data. Do not merge based on unit tests or candidate counts alone.

The initial prototype's earlier 180-day result was materially negative; this v1 is a new hypothesis, not a fix proven to improve it.


## Sequential historical replay (separate workflow)
`scripts/price_action_pro_backtest.py` is an independent replay and does not import production `main.py`. It selects the current top 100 eligible Binance Spot USDT pairs above $5m 24h quote volume, excludes BTC from trading, and records the exact universe snapshot. It downloads 260 warm-up days plus the requested replay period, uses only closed 1H candles, and derives 4H/1D context from completed resampled candles.

### Entry sequence
- Find a confirmed external swing liquidity sweep and close back inside.
- Require a later close through the opposing swing that existed before the sweep (CHoCH/BOS).
- Require ATR displacement on that later structure-break candle.
- Wait for a subsequent pullback into the displacement FVG / last opposing-candle zone.
- Require a directional reclaim candle and relative volume >= 1.20x.
- Enter at the next 1H candle OPEN, not at the signal close.
- Use the sweep extreme plus 0.15 ATR for structural invalidation; risk 1% equity, max notional 100%, TP1 1.8R on half, move remaining stop to breakeven, TP2 2.4R. A confirmed bearish setup exits Spot inventory at the next candle open; it never opens a short.
- If stop and target are both touched within one candle, stop is assumed first.

The replay uses a single concurrent Spot position and shared 1,000 USDT equity, chronologically sorted signals. It applies 10 bps fee and 5 bps slippage per side by default. Results include summary.json, trades.csv, errors.json and universe_snapshot.json.

### Important research limitations
This is a current-universe historical replay, so survivorship bias remains and is disclosed. It is not a historical point-in-time universe. The first run is a screening benchmark, not proof of edge. Review trade count, profit factor, net P&L, drawdown, costs, sell-exit frequency, and per-regime performance before any integration. A separate walk-forward test and point-in-time universe audit are required before merge/live use.

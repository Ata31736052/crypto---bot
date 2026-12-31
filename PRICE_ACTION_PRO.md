# Price Action Pro — isolated research strategy

## Scope and safety

This package is a research-only price-action engine in `price_action_pro/`. It is separate from the production scanner and does not enable auto-trading, Telegram delivery, scheduler changes, exchange credentials, or order execution. Inputs must be closed OHLCV candles. A bearish SELL is an inventory-exit candidate only; it must never open a short position.

Nothing in this document authorizes deployment or merging research logic into the live scanner.

## Price-action framework

1. **Structure:** confirmed swing highs/lows use a 2-left/2-right pivot. A pivot is unavailable until both right-side candles have closed.
2. **Liquidity sweep:** BUY requires a trade below a previously confirmed swing low and a close back above it. SELL mirrors this above a confirmed swing high.
3. **BOS / CHoCH:** a later candle must close beyond the opposing swing that existed before the sweep.
4. **Displacement:** the structure-break candle must have a directional body of at least the configured ATR multiple and close near its directional extreme. A later candle cannot rescue a failed structure break.
5. **Pullback:** within the configured closed-candle window after displacement, price must revisit a valid FVG and/or last opposing-candle zone and close back in the setup direction.
6. **FVG / order block:** each zone is validated and tested independently. The gap between separated zones is not a valid pullback zone. An order block is accepted only when the nearest opposing candle before displacement is actually broken by the displacement close.
7. **Equal highs/lows, premium/discount, candle behavior, relative volume, and 4H/Daily context** are supporting evidence. They must not silently become mandatory gates unless an explicit experiment changes that rule.
8. **No lookahead:** decisions use closed 1H candles and only 4H/Daily candles that were fully closed before the decision candle. Entry simulation is at the next 1H candle open.

## Risk and Spot replay

- Research replay uses a shared $1,000 Spot ledger, 1% equity risk, and a maximum notional of 100% of equity.
- TP1 is 1.8R on half the position; the remaining stop moves to breakeven; TP2 is 2.4R.
- Stops are evaluated before targets when both are touched in the same candle.
- A bearish SELL can only exit existing Spot inventory. It cannot create a short.
- Universe screening uses up to 100 eligible Binance Spot USDT pairs, excludes BTC as a traded symbol, and applies a $5m minimum 24h quote-volume threshold. A current-universe snapshot has survivorship and selection bias; it is not a point-in-time historical universe.

## Production signal thresholds are separate

The research engine's internal score and candidate rules are not the production scanner's signal score. This research document does not lower or replace the production minimum score (90; strong 95), does not change production timeframe or filters, and does not authorize changing Telegram behavior.

## Validation and replay

- The canonical engine is `price_action_pro.engine.analyze()`; replay should call that same function at each historical decision candle.
- Unit tests should cover closed-pivot confirmation/no-lookahead, OHLCV validation, ATR/pivot parity, separate FVG/OB zone touches, rejection of false zones between separated zones, displacement/structure validity, SELL inventory exits, and next-open execution indexing.
- The existing manual-only replay workflow is `.github/workflows/price-action-pro-backtest.yml`. Its safe defaults are 30 days and 30 symbols; fees and slippage are charged per side. It is not an automatic scheduled or push-triggered replay.
- Replay artifacts include `summary.json`, `trades.csv`, `errors.json`, and `universe_snapshot.json` when produced by the script.
- A previous 30-day screening run with zero trades is not evidence of profitability. Do not claim an edge without a fresh, reproducible replay on the exact engine commit.

## Release gates

Before considering integration, review trade count, net P&L after fees/slippage, profit factor, max drawdown, win rate, MAE/MFE, holding time, SELL-exit frequency, and regime performance. Then run walk-forward/out-of-sample validation and a point-in-time universe audit. Compare with current main and the prior Bottom Hunter prototype on identical data.

Unit tests establish software behavior, not profitability. No research result alone authorizes merging or deployment.

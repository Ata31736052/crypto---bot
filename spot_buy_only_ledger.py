"""Offline, inventory-backed BUY-only portfolio ledger for Binance Spot replay.

The module deliberately ignores standalone SELL signals. A SELL fill can occur only
as the exit of a previously acquired base-asset position. Entry/exit prices supplied
by historical_backtest are assumed to already include adverse slippage.
"""
from pathlib import Path
import math
import tempfile

import pandas as pd


def _timestamp(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        return stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def spot_buy_only_ledger(candidates, out_dir, initial_cash=1000.0, risk_pct=1.0,
                         max_position_pct=100.0, fee_bps=10.0,
                         slippage_bps=5.0):
    """Replay BUY candidates on a cash + base-inventory Spot account.

    Candidate entry/exit prices are execution prices (the caller has already
    applied adverse entry/exit slippage). Fees are charged separately on each
    leg. Open inventory is marked at an estimated immediately-liquidatable
    value: last close less one exit-slippage allowance and one sell fee.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    initial_cash = float(initial_cash)
    if initial_cash <= 0:
        raise ValueError("initial_cash must be positive")
    fee_rate = max(0.0, float(fee_bps)) / 10000.0
    slip_rate = max(0.0, float(slippage_bps)) / 10000.0
    cash = initial_cash
    positions = {}
    active_symbols = set()
    parsed = []
    records = []
    accepted = []
    rejected = []
    ignored_sell_count = 0
    realized_pnl = 0.0
    peak_equity = initial_cash
    max_drawdown = 0.0
    equity_rows = []

    for idx, source in enumerate(candidates):
        trade = dict(source)
        trade["_id"] = idx
        side = str(trade.get("side", "")).upper()
        if side != "BUY":
            trade["portfolio_status"] = "IGNORED_NON_BUY"
            trade["portfolio_reject_reason"] = "SPOT_LONG_ONLY_DOES_NOT_OPEN_SHORTS"
            records.append(trade)
            ignored_sell_count += 1
            continue
        try:
            trade["_entry_dt"] = _timestamp(trade["entry_time"])
            trade["_exit_dt"] = _timestamp(trade["exit_time"])
            trade["_entry"] = float(trade["entry"])
            trade["_exit"] = float(trade["exit"])
            trade["_stop"] = float(trade["stop_loss"])
            trade["_path_map"] = {
                _timestamp(point["time"]): float(point["price"])
                for point in trade.get("_path", [])
            }
            if trade["_exit_dt"] <= trade["_entry_dt"]:
                raise ValueError("EXIT_NOT_AFTER_ENTRY")
            if min(trade["_entry"], trade["_exit"], trade["_stop"]) <= 0:
                raise ValueError("NON_POSITIVE_EXECUTION_PRICE")
            if not trade["_path_map"]:
                raise ValueError("MISSING_PRICE_PATH")
            trade["_path_map"][trade["_exit_dt"]] = trade["_exit"]
            parsed.append(trade)
        except Exception as exc:
            trade["portfolio_status"] = "REJECTED"
            trade["portfolio_reject_reason"] = f"INVALID_CANDIDATE:{exc}"
            records.append(trade)
            rejected.append(trade)

    entries = {}
    timeline = set()
    for trade in parsed:
        entries.setdefault(trade["_entry_dt"], []).append(trade)
        timeline.add(trade["_entry_dt"])
        timeline.add(trade["_exit_dt"])
        timeline.update(trade["_path_map"].keys())

    if timeline:
        first_time = min(timeline)
        equity_rows.append({
            "time": first_time.isoformat(), "event": "INITIAL",
            "cash_usdt": round(cash, 8), "open_positions": 0,
            "inventory_value_usdt": 0.0, "equity_usdt": round(cash, 8),
            "drawdown_pct": 0.0,
        })

    for now in sorted(timeline):
        # Refresh marks before processing exits or entries at this timestamp.
        for position in positions.values():
            mark = position["path_map"].get(now)
            if mark is not None and mark > 0:
                position["mark"] = mark

        # A simulated SELL is permitted only to liquidate inventory bought earlier.
        for pid, position in list(positions.items()):
            if position["exit_dt"] <= now:
                gross_proceeds = position["quantity"] * position["exit_price"]
                sell_fee = gross_proceeds * fee_rate
                net_proceeds = gross_proceeds - sell_fee
                cash += net_proceeds
                pnl = net_proceeds - position["cost_basis_usdt"]
                realized_pnl += pnl
                row = position["trade"]
                row["portfolio_status"] = "ACCEPTED"
                row["portfolio_reject_reason"] = ""
                row["position_notional_usdt"] = round(position["notional"], 8)
                row["base_quantity_bought"] = round(position["quantity"], 12)
                row["buy_fee_usdt"] = round(position["buy_fee"], 8)
                row["sell_fee_usdt"] = round(sell_fee, 8)
                row["portfolio_pnl_usdt"] = round(pnl, 8)
                row["net_return_on_cost_pct"] = round(
                    pnl / position["cost_basis_usdt"] * 100.0, 8
                )
                row["holding_hours"] = round(
                    (position["exit_dt"] - position["entry_dt"]).total_seconds() / 3600.0, 4
                )
                accepted.append(row)
                active_symbols.discard(position["symbol"])
                del positions[pid]

        # Deterministic same-time priority: score descending, then symbol.
        for trade in sorted(
            entries.get(now, []),
            key=lambda item: (-float(item.get("score", 0) or 0),
                              str(item.get("symbol", ""))),
        ):
            symbol = str(trade.get("symbol", "")).upper()
            if symbol in active_symbols:
                trade["portfolio_status"] = "REJECTED"
                trade["portfolio_reject_reason"] = "SYMBOL_ALREADY_OPEN"
                rejected.append(trade)
                records.append(trade)
                continue

            inventory_value = sum(
                p["quantity"] * p["mark"] * (1.0 - slip_rate) * (1.0 - fee_rate)
                for p in positions.values()
            )
            equity_before = cash + inventory_value
            entry = trade["_entry"]
            stop = trade["_stop"]
            risk_fraction = (entry - stop) / entry
            if risk_fraction <= 0:
                trade["portfolio_status"] = "REJECTED"
                trade["portfolio_reject_reason"] = "BUY_STOP_NOT_BELOW_ENTRY"
                rejected.append(trade)
                records.append(trade)
                continue

            # Execution prices already contain slippage. Reserve both fees and a
            # conservative round-trip cost allowance for risk-based sizing.
            supplied_cost = max(0.0, float(trade.get("risk_cost_pct", 0) or 0))
            minimum_cost = 2.0 * (max(0.0, float(fee_bps)) +
                                  max(0.0, float(slippage_bps))) / 100.0
            sizing_cost_pct = max(supplied_cost, minimum_cost)
            risk_budget = equity_before * max(0.0, float(risk_pct)) / 100.0
            all_in_risk_fraction = risk_fraction + sizing_cost_pct / 100.0
            if all_in_risk_fraction <= 0:
                trade["portfolio_status"] = "REJECTED"
                trade["portfolio_reject_reason"] = "INVALID_RISK_DISTANCE"
                rejected.append(trade)
                records.append(trade)
                continue

            risk_sized = risk_budget / all_in_risk_fraction
            position_cap = equity_before * max(0.0, float(max_position_pct)) / 100.0
            cash_limited = cash / (1.0 + fee_rate)
            notional = min(risk_sized, position_cap, cash_limited)
            if not math.isfinite(notional) or notional < 1.0:
                trade["portfolio_status"] = "REJECTED"
                trade["portfolio_reject_reason"] = "INSUFFICIENT_FREE_CASH"
                rejected.append(trade)
                records.append(trade)
                continue

            quantity = notional / entry
            buy_fee = notional * fee_rate
            cash -= notional + buy_fee
            if cash < -1e-7:
                raise AssertionError(f"Spot cash became negative at {now}: {cash}")
            positions[trade["_id"]] = {
                "symbol": symbol,
                "quantity": quantity,
                "notional": notional,
                "buy_fee": buy_fee,
                "cost_basis_usdt": notional + buy_fee,
                "entry_dt": trade["_entry_dt"],
                "exit_dt": trade["_exit_dt"],
                "exit_price": trade["_exit"],
                "mark": entry,
                "path_map": trade["_path_map"],
                "trade": trade,
            }
            active_symbols.add(symbol)

        inventory_value = sum(
            p["quantity"] * p["mark"] * (1.0 - slip_rate) * (1.0 - fee_rate)
            for p in positions.values()
        )
        equity = cash + inventory_value
        peak_equity = max(peak_equity, equity)
        drawdown = (peak_equity - equity) / peak_equity * 100.0 if peak_equity > 0 else 0.0
        max_drawdown = max(max_drawdown, drawdown)
        if cash < -1e-7:
            raise AssertionError(f"Spot cash became negative at {now}: {cash}")
        if any(p["quantity"] < 0 for p in positions.values()):
            raise AssertionError("Spot base-asset inventory became negative")
        equity_rows.append({
            "time": now.isoformat(), "event": "MARK",
            "cash_usdt": round(cash, 8),
            "open_positions": len(positions),
            "inventory_value_usdt": round(inventory_value, 8),
            "equity_usdt": round(equity, 8),
            "drawdown_pct": round(drawdown, 8),
        })

    # All replay candidates must have a finite exit timestamp. This guard catches
    # malformed paths rather than silently valuing an unclosed position as cash.
    if positions:
        raise AssertionError("Replay ended with unclosed Spot positions")

    all_buy = [r for r in records if r.get("side", "").upper() == "BUY"]
    all_buy.extend(t for t in accepted if t not in all_buy)
    wins = [float(t["portfolio_pnl_usdt"]) for t in accepted
            if float(t.get("portfolio_pnl_usdt", 0) or 0) > 0]
    losses = [float(t["portfolio_pnl_usdt"]) for t in accepted
              if float(t.get("portfolio_pnl_usdt", 0) or 0) < 0]
    total_pnl = cash - initial_cash
    final_equity = cash
    summary = {
        "account_type": "BINANCE_SPOT_LONG_ONLY_INVENTORY_BACKED",
        "sell_signal_policy": "Standalone SELL signals ignored; exits only liquidate acquired base inventory.",
        "initial_capital_usdt": round(initial_cash, 8),
        "final_equity_usdt": round(final_equity, 8),
        "net_pnl_usdt": round(total_pnl, 8),
        "net_return_pct": round((final_equity / initial_cash - 1.0) * 100.0, 8),
        "max_drawdown_pct": round(max_drawdown, 8),
        "candidate_buy_trades": len(all_buy),
        "accepted_trades": len(accepted),
        "rejected_buy_trades": sum(1 for t in rejected if str(t.get("side", "")).upper() == "BUY"),
        "ignored_non_buy_candidates": ignored_sell_count,
        "win_rate_pct": round(len(wins) / len(accepted) * 100.0, 8) if accepted else None,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 8) if losses else (
            None if not wins else "INF"
        ),
        "fees_usdt": round(sum(float(t.get("buy_fee_usdt", 0) or 0) +
                               float(t.get("sell_fee_usdt", 0) or 0)
                               for t in accepted), 8),
        "average_holding_hours": round(
            sum(float(t.get("holding_hours", 0) or 0) for t in accepted) / len(accepted), 8
        ) if accepted else None,
        "maximum_open_positions": max(
            (int(row["open_positions"]) for row in equity_rows), default=0
        ),
        "fee_bps_per_side": float(fee_bps),
        "slippage_bps_per_side": float(slippage_bps),
        "sizing": {
            "risk_pct": float(risk_pct),
            "max_position_pct": float(max_position_pct),
            "entry_fee_reserved": True,
            "risk_cost_reserve_includes_round_trip_fee_and_slippage": True,
        },
        "status": "COMPLETED",
    }

    output_rows = []
    for trade in accepted + rejected:
        output_rows.append({
            key: value for key, value in trade.items()
            if not key.startswith("_") and key != "path"
        })
    pd.DataFrame(output_rows).to_csv(out_dir / "spot-buy-only-trades.csv", index=False)
    ignored_rows = [r for r in records if r.get("portfolio_status") == "IGNORED_NON_BUY"]
    pd.DataFrame([{key: value for key, value in trade.items() if not key.startswith("_")}
                  for trade in ignored_rows]).to_csv(
        out_dir / "spot-buy-only-ignored-signals.csv", index=False
    )
    pd.DataFrame(equity_rows).to_csv(out_dir / "spot-buy-only-equity.csv", index=False)
    (out_dir / "spot-buy-only-summary.json").write_text(
        __import__("json").dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


def spot_buy_only_self_test():
    """Small deterministic tests; does not fetch data or run a historical replay."""
    from datetime import timedelta

    start = pd.Timestamp("2026-01-01T00:00:00Z")
    end = start + timedelta(hours=2)
    candidates = [
        {
            "symbol": "AAAUSDT", "side": "BUY",
            "entry_time": start.isoformat(), "exit_time": end.isoformat(),
            "entry": 100.05, "stop_loss": 95.0, "exit": 109.945,
            "score": 95, "risk_cost_pct": 0.3,
            "_path": [
                {"time": (start + timedelta(hours=1)).isoformat(), "price": 105.0},
                {"time": end.isoformat(), "price": 109.945},
            ],
        },
        {
            "symbol": "BBBUSDT", "side": "SELL",
            "entry_time": start.isoformat(), "exit_time": end.isoformat(),
            "entry": 100.0, "stop_loss": 102.0, "exit": 95.0,
            "_path": [{"time": end.isoformat(), "price": 95.0}],
        },
    ]
    with tempfile.TemporaryDirectory() as temp_dir:
        result = spot_buy_only_ledger(candidates, temp_dir, initial_cash=1000.0,
                                      risk_pct=1.0, max_position_pct=100.0,
                                      fee_bps=10.0, slippage_bps=5.0)
        assert result["accepted_trades"] == 1, result
        assert result["ignored_non_buy_candidates"] == 1, result
        assert result["net_pnl_usdt"] > 0, result
        assert result["fees_usdt"] > 0, result
        trades = pd.read_csv(Path(temp_dir) / "spot-buy-only-trades.csv")
        assert "IGNORED_NON_BUY" not in set(trades["portfolio_status"].dropna())
        ignored = pd.read_csv(Path(temp_dir) / "spot-buy-only-ignored-signals.csv")
        assert len(ignored) == 1 and str(ignored.iloc[0]["side"]).upper() == "SELL"
        equity = pd.read_csv(Path(temp_dir) / "spot-buy-only-equity.csv")
        assert (equity["cash_usdt"] >= -1e-7).all()
        assert (equity["inventory_value_usdt"] >= -1e-7).all()

    # Simultaneous duplicate BUYs for one symbol: one can own the inventory.
    duplicate = [dict(candidates[0], score=90), dict(candidates[0], score=80)]
    with tempfile.TemporaryDirectory() as temp_dir:
        result = spot_buy_only_ledger(duplicate, temp_dir)
        assert result["accepted_trades"] == 1, result
        assert result["rejected_buy_trades"] == 1, result
    print("SPOT_BUY_ONLY_LEDGER_SELF_TEST: PASS")
    return True

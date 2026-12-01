import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from portfolio_ledger import portfolio_ledger


TRADE_COLUMNS = [
    "symbol", "side", "signal_time", "entry_time", "entry", "stop_loss",
    "tp1", "tp2", "exit_time", "exit", "exit_reason", "gross_pct",
    "cost_pct", "net_pct", "bars_held", "score", "strength",
]


def make_trade(symbol, side, net_pct, score):
    entry_time = "2026-01-01T00:00:00+00:00"
    exit_time = "2026-01-01T01:00:00+00:00"
    return {
        "symbol": symbol,
        "side": side,
        "signal_time": entry_time,
        "entry_time": entry_time,
        "entry": 100.0,
        "stop_loss": 95.0,
        "tp1": 109.0,
        "tp2": 112.0,
        "exit_time": exit_time,
        "exit": 100.0 * (1.0 + net_pct / 100.0),
        "exit_reason": "TEST",
        "gross_pct": net_pct,
        "cost_pct": 0.1,
        "net_pct": net_pct,
        "bars_held": 1,
        "score": score,
        "strength": "STRONG",
        "_path": [{"time": exit_time, "price": 100.0 * (1.0 + net_pct / 100.0)}],
    }


def write_test_backtest_artifacts(candidates, output_dir):
    """Exercise the same CSV -> Spot ledger -> summary serialization contract."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(candidates, columns=TRADE_COLUMNS).to_csv(
        output_dir / "trades.csv", index=False
    )
    portfolio = portfolio_ledger(
        candidates, output_dir, initial_cash=1000.0,
        risk_pct=100.0, max_position_pct=100.0,
    )
    summary = {
        "candidate_trade_count": len(candidates),
        "portfolio": portfolio,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


class SpotPortfolioArtifactIntegrationTests(unittest.TestCase):
    def test_buy_and_sell_artifacts_keep_candidates_but_exclude_sell_from_spot(self):
        buy = make_trade("BUYUSDT", "BUY", 2.0, 90)
        sell = make_trade("SELLUSDT", "SELL", 8.0, 99)

        with tempfile.TemporaryDirectory() as mixed_dir, \
             tempfile.TemporaryDirectory() as buy_only_dir, \
             tempfile.TemporaryDirectory() as sell_only_dir:
            mixed_summary = write_test_backtest_artifacts([buy, sell], mixed_dir)
            buy_summary = write_test_backtest_artifacts([buy], buy_only_dir)
            sell_summary = write_test_backtest_artifacts([sell], sell_only_dir)

            # Candidate report preserves both directions for signal diagnostics.
            candidates = pd.read_csv(Path(mixed_dir) / "trades.csv")
            self.assertEqual(candidates["side"].tolist(), ["BUY", "SELL"])
            self.assertEqual(mixed_summary["candidate_trade_count"], 2)

            # Portfolio report records the BUY and explicitly excludes the SELL.
            portfolio_trades = pd.read_csv(Path(mixed_dir) / "portfolio_trades.csv")
            sell_row = portfolio_trades.loc[portfolio_trades["side"] == "SELL"].iloc[0]
            buy_row = portfolio_trades.loc[portfolio_trades["side"] == "BUY"].iloc[0]
            self.assertEqual(buy_row["portfolio_status"], "ACCEPTED")
            self.assertEqual(sell_row["portfolio_status"], "EXCLUDED")
            self.assertEqual(
                sell_row["portfolio_reject_reason"],
                "SPOT_SELL_SIGNAL_NOT_EXECUTABLE_AS_ENTRY",
            )
            self.assertTrue(pd.isna(sell_row.get("portfolio_pnl_usdt")))

            # summary.json exposes candidate and portfolio counts separately.
            with (Path(mixed_dir) / "summary.json").open(encoding="utf-8") as handle:
                summary = json.load(handle)
            self.assertEqual(summary["candidate_trade_count"], 2)
            self.assertEqual(summary["portfolio"]["candidate_trades"], 2)
            self.assertEqual(summary["portfolio"]["accepted_trades"], 1)
            self.assertEqual(summary["portfolio"]["excluded_trades"], 1)
            self.assertEqual(summary["portfolio"]["portfolio_eligible_trades"], 1)

            # The SELL does not consume capital or change the BUY-only portfolio result.
            self.assertAlmostEqual(
                summary["portfolio"]["final_equity_usdt"],
                buy_summary["portfolio"]["final_equity_usdt"],
                places=6,
            )
            self.assertEqual(sell_summary["portfolio"]["accepted_trades"], 0)
            self.assertEqual(sell_summary["portfolio"]["excluded_trades"], 1)
            self.assertAlmostEqual(
                sell_summary["portfolio"]["final_equity_usdt"], 1000.0, places=6
            )


if __name__ == "__main__":
    unittest.main()

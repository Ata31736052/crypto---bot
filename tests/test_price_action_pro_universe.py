import unittest

from scripts.price_action_pro_backtest import is_directional_spot_base
import main as production_main


class DirectionalSpotUniverseTests(unittest.TestCase):
    def test_stable_and_fiat_bases_are_excluded(self):
        for base in ("USD1", "RLUSD", "U", "RWUSD", "USDC", "EUR", "XAUT", "PAXG", "FRAX"):
            with self.subTest(base=base):
                self.assertFalse(is_directional_spot_base(base))
                self.assertFalse(production_main.is_directional_spot_asset(base))

    def test_tokenized_equities_are_excluded(self):
        for base in ("NVDA", "NVDAB", "SOXL", "SOXLB", "MSTR", "MSTRB",
                     "SPCX", "SPCXB", "CRCL", "CRCLB", "SOXSB", "SNDKB"):
            with self.subTest(base=base):
                self.assertFalse(is_directional_spot_base(base))

    def test_btc_and_leveraged_tokens_are_excluded(self):
        for base in ("BTC", "ETHUP", "ETHDOWN", "BNB3L", "BNB3S"):
            with self.subTest(base=base):
                self.assertFalse(is_directional_spot_base(base))

    def test_directional_crypto_assets_remain_eligible(self):
        for base in ("ETH", "SOL", "ZEC", "XRP", "BNB", "DOGE"):
            with self.subTest(base=base):
                self.assertTrue(is_directional_spot_base(base))
                self.assertTrue(production_main.is_directional_spot_asset(base))

    def test_btc_context_pair_is_excluded_after_base_asset_normalization(self):
        self.assertFalse(production_main.is_scan_coin_eligible("BTC"))
        self.assertFalse(production_main.is_scan_coin_eligible("BTCUSDT"))
        self.assertTrue(production_main.is_scan_coin_eligible("ETH"))
        self.assertTrue(production_main.is_scan_coin_eligible("ETHUSDT"))

    def test_pending_exit_requires_reconciliation_without_mutating_position(self):
        import copy
        state = {
            "spot_positions": {
                "PAXGUSDT": {
                    "status": "OPEN",
                    "exit_alert_pending": {
                        "event": "TREND_INVALIDATION_EXIT",
                        "execution_confirmed": False,
                    },
                },
                "ETHUSDT": {"status": "OPEN"},
                "XRPUSDT": {"status": "CLOSED", "exit_alert_pending": {"event": "STOP_LOSS"}},
            }
        }
        before = copy.deepcopy(state)
        self.assertEqual(
            production_main.pending_spot_exit_reconciliation_symbols(state),
            ["PAXGUSDT"],
        )
        self.assertEqual(state, before)


if __name__ == "__main__":
    unittest.main()

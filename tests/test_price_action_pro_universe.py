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


if __name__ == "__main__":
    unittest.main()

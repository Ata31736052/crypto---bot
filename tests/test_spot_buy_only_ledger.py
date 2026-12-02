"""Offline regression tests for the inventory-backed BUY-only Spot ledger."""
import unittest

from spot_buy_only_ledger import spot_buy_only_self_test


class SpotBuyOnlyLedgerTests(unittest.TestCase):
    def test_inventory_backed_buy_only_ledger(self):
        self.assertTrue(spot_buy_only_self_test())


if __name__ == "__main__":
    unittest.main()

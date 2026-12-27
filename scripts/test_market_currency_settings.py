"""Regression tests for market-priced and stock-aware pickup rules."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from market_currency_settings import pickup_policy


EXALT = "Exalted Orb"
PRICE = Decimal("0.07685352")
NOW = datetime(2026, 12, 21, 6, tzinfo=timezone.utc)


class CurrencyPickupTests(unittest.TestCase):
    def setUp(self):
        self.item = {
            "guild": 13, "guild_checked": NOW.isoformat(),
            "personal": 2, "personal_checked": NOW.isoformat(),
            "finish_lot": True,
        }
        self.profile = {"source": "guild", "floor": "1", "bank_reserve": 20,
                        "sale_ceiling": 10, "items": {EXALT: self.item}}

    def thresholds(self, now=NOW):
        return pickup_policy(self.profile, EXALT, PRICE, now)[1:]

    def test_selected_storage_and_market_only(self):
        self.assertEqual(self.thresholds(), (14, 1, 13))
        self.profile["source"] = "personal"
        self.assertEqual(self.thresholds(), (14, 12, 2))
        self.profile["source"] = "combined"
        self.assertEqual(self.thresholds(), (14, 13, 15))
        self.profile["source"] = "market"
        self.assertEqual(self.thresholds(), (14, 14, None))

    def test_reserve_exact_lot_and_minimum(self):
        self.item["reserve"] = 2
        self.assertEqual(self.thresholds(), (14, 3, 13))
        self.item["min_stack"] = 7
        self.assertEqual(self.thresholds(), (14, 7, 13))
        self.item["guild"] = 16
        self.assertEqual(self.thresholds(), (14, 14, 16))

    def test_stock_expires_and_partial_combined_stock_is_unknown(self):
        self.assertEqual(self.thresholds(NOW + timedelta(hours=24, seconds=1)),
                         (14, 14, None))
        self.profile["source"] = "combined"
        del self.item["personal"]
        self.assertEqual(self.thresholds(), (14, 14, None))

    def test_price_override_is_exact(self):
        self.item["units_per_chaos"] = "9"
        self.assertEqual(self.thresholds(), (9, 5, 13))
        self.item["units_per_chaos"] = "13"
        self.assertEqual(self.thresholds(), (13, 13, 13))

    def test_core_currency_reserve_overrides_sale_ceiling_until_full(self):
        def thresholds(now=NOW):
            return pickup_policy(self.profile, EXALT, PRICE, now, core_currency=True)[1:]

        self.assertEqual(thresholds(), (None, 1, 13))
        self.item["guild"] = 20
        self.assertEqual(thresholds(), (None, None, 20))
        self.item["guild"] = 19
        self.assertEqual(thresholds(NOW + timedelta(days=2)), (None, None, None))
        self.item["units_per_chaos"] = "10"
        self.item["guild"] = 20
        self.assertEqual(thresholds(), (10, 10, 20))
        self.item["units_per_chaos"] = "10.01"
        self.assertEqual(thresholds(), (None, None, 20))

if __name__ == "__main__":
    unittest.main()

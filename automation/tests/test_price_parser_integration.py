"""Unit tests for scrapinghub/price-parser (BSD-3-Clause) integration in price_fetcher.py."""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import price_fetcher  # noqa: E402


class TestPriceParserIntegration(unittest.TestCase):
    def test_parses_turkish_try_formats_to_exact_decimal(self) -> None:
        r1 = price_fetcher.parse_price_structured("12.499,90 TL")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["amount"], Decimal("12499.90"))
        self.assertEqual(r1["currency"], "TRY")

        r2 = price_fetcher.parse_price_structured("Sepette 15.999 ₺")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["amount"], Decimal("15999"))
        self.assertEqual(r2["currency"], "TRY")

    def test_parses_foreign_currencies_for_abroad_analysis(self) -> None:
        eu = price_fetcher.parse_price_structured("399,00 €")
        self.assertTrue(eu["ok"])
        self.assertEqual(eu["amount"], Decimal("399.00"))
        self.assertEqual(eu["currency"], "EUR")

        us = price_fetcher.parse_price_structured("$249.99")
        self.assertTrue(us["ok"])
        self.assertEqual(us["amount"], Decimal("249.99"))
        self.assertEqual(us["currency"], "USD")

    def test_parse_turkish_price_still_rejects_foreign_currency(self) -> None:
        self.assertIsNone(price_fetcher.parse_turkish_price("399,00 €"))
        self.assertEqual(price_fetcher.parse_turkish_price("12.499,90 TL"), 12499.90)

    def test_rejects_negative_price_strings(self) -> None:
        neg = price_fetcher.parse_price_structured("-100 TL")
        self.assertFalse(neg["ok"])
        self.assertIsNone(neg["amount"])


if __name__ == "__main__":
    unittest.main()

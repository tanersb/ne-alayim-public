"""Unit tests for automation/scripts/sku_matcher.py (RapidFuzz + strict SKU conflict gate)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sku_matcher  # noqa: E402


class TestSkuMatcher(unittest.TestCase):
    def test_matches_reordered_turkish_store_titles(self) -> None:
        res = sku_matcher.match_product_titles(
            "Philips EP3347/90 3300 Serisi LatteGo Tam Otomatik Kahve Makinesi",
            "Philips 3300 Serisi EP3347 LatteGo Siyah Krom",
        )
        self.assertTrue(res["matched"])
        self.assertFalse(res["sku_conflict"])
        self.assertGreaterEqual(res["score"], 85.0)

    def test_rejects_conflicting_submodel_despite_high_fuzzy_similarity(self) -> None:
        res = sku_matcher.match_product_titles(
            "Philips EP3347/90 3300 LatteGo Kahve Makinesi",
            "Philips EP3343/90 3300 LatteGo Kahve Makinesi",
        )
        self.assertFalse(res["matched"])
        self.assertTrue(res["sku_conflict"])

    def test_rejects_different_delonghi_series(self) -> None:
        res = sku_matcher.match_product_titles(
            "DeLonghi Magnifica Evo ECAM290.81.TB",
            "DeLonghi Magnifica Start ECAM220.60.B",
        )
        self.assertFalse(res["matched"])
        self.assertTrue(res["sku_conflict"])

    def test_find_best_match_picks_correct_sku(self) -> None:
        candidates = [
            {"id": "ep2331", "marka": "Philips", "model": "2300 Serisi LatteGo EP2331/10"},
            {"id": "ep3347", "marka": "Philips", "model": "3300 Serisi LatteGo EP3347/90"},
            {"id": "ep5447", "marka": "Philips", "model": "5400 Serisi LatteGo EP5447/90"},
        ]
        found = sku_matcher.find_best_match("Philips 3300 LatteGo EP3347 Siyah", candidates)
        self.assertIsNotNone(found)
        self.assertEqual(found["candidate"]["id"], "ep3347")

    def test_ssd_samsung_990_pro_positive_and_negative_gates(self) -> None:
        pos = sku_matcher.match_product_titles(
            "Samsung 990 PRO 2TB NVMe M.2 SSD MZ-V9P2T0BW",
            "Samsung 990 PRO 2 TB PCIe 4.0 M.2 SSD",
        )
        self.assertTrue(pos["matched"], msg=f"Pozitif eşleşme reddedildi: {pos}")
        self.assertFalse(pos["sku_conflict"])

        neg_cap = sku_matcher.match_product_titles(
            "Samsung 990 PRO 2TB MZ-V9P2T0BW",
            "Samsung 990 PRO 1TB MZ-V9P1T0BW",
        )
        self.assertFalse(neg_cap["matched"])
        self.assertTrue(neg_cap["sku_conflict"])

        neg_hs = sku_matcher.match_product_titles(
            "Samsung 990 PRO 2TB MZ-V9P2T0BW",
            "Samsung 990 PRO Heatsink 2TB MZ-V9P2T0CW",
        )
        self.assertFalse(neg_hs["matched"])
        self.assertTrue(neg_hs["sku_conflict"])

        neg_tier = sku_matcher.match_product_titles(
            "Samsung 990 PRO 2TB MZ-V9P2T0BW",
            "Samsung 990 EVO 2TB",
        )
        self.assertFalse(neg_tier["matched"])
        self.assertTrue(neg_tier["sku_conflict"])

    def test_rejects_slash_subvariant_digit_prefix_and_generic_stub(self) -> None:
        slash_diff = sku_matcher.match_product_titles(
            "Philips EP3347/90 3300 LatteGo",
            "Philips EP3347/40 3300 LatteGo",
        )
        self.assertFalse(slash_diff["matched"])
        self.assertTrue(slash_diff["sku_conflict"])

        sony_diff = sku_matcher.match_product_titles(
            "Sony WH-1000XM5 Kablosuz Kulaklık",
            "Sony WH-1000XM4 Kablosuz Kulaklık",
        )
        self.assertFalse(sony_diff["matched"])
        self.assertTrue(sony_diff["sku_conflict"])

        q_diff = sku_matcher.match_product_titles(
            "Roborock Q10 Robot Süpürge",
            "Roborock Q100 Robot Süpürge",
        )
        self.assertFalse(q_diff["matched"])
        self.assertTrue(q_diff["sku_conflict"])

        stub = sku_matcher.match_product_titles(
            "Philips",
            "Philips EP3347/90 3300 LatteGo Kahve Makinesi",
        )
        self.assertFalse(stub["matched"])


if __name__ == "__main__":
    unittest.main()

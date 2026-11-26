"""Faz 1 core upgrade unit tests (price_fetcher, web_search, alert_evaluator)."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

AUTOMATION_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = AUTOMATION_DIR / "scripts"
if str(AUTOMATION_DIR) not in sys.path:
    sys.path.insert(0, str(AUTOMATION_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import alert_evaluator  # noqa: E402
import price_fetcher  # noqa: E402
import web_search  # noqa: E402


class TestPriceFetcherFaz1(unittest.TestCase):
    def test_dotenv_loaded_safely_on_import(self) -> None:
        fake_dotenv = types.ModuleType("dotenv")
        called_paths: list[object] = []
        fake_dotenv.load_dotenv = lambda path=None, **kwargs: called_paths.append(path) or True  # type: ignore[attr-defined]

        with mock.patch.dict(sys.modules, {"dotenv": fake_dotenv}):
            importlib.reload(price_fetcher)

        self.assertEqual(called_paths, [price_fetcher.BASE_DIR / ".env"])

        with mock.patch.dict(sys.modules, {"dotenv": None}):
            importlib.reload(price_fetcher)

        importlib.reload(price_fetcher)

    def test_mediamarkt_site_key_and_selectors(self) -> None:
        self.assertEqual(
            price_fetcher._detect_site_key("https://www.mediamarkt.com.tr/tr/product/_test-123.html"),
            "mediamarkt",
        )
        self.assertIn("mediamarkt", price_fetcher.SITE_SELECTORS)
        mm_price_selectors = price_fetcher.SITE_SELECTORS["mediamarkt"]["price"]
        self.assertIn("[data-test='branded-price-whole-value']", mm_price_selectors)
        self.assertIn("[data-test='mms-product-price']", mm_price_selectors)
        self.assertIn("[itemprop='price']", mm_price_selectors)

    def test_mediamarkt_html_parse_css_selectors(self) -> None:
        if price_fetcher.BeautifulSoup is None:
            self.skipTest("beautifulsoup4 kurulu değil")

        html_whole = """
        <html>
          <head><title>Dyson V15 Detect</title></head>
          <body>
            <h1 data-test="product-title">Dyson V15 Detect Kablosuz Süpürge</h1>
            <span data-test="branded-price-whole-value">24.999,</span>
          </body>
        </html>
        """
        res1 = price_fetcher.parse_product_html(
            html_whole, "https://www.mediamarkt.com.tr/tr/product/_dyson-v15-123.html"
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["price_try"], 24999.0)
        self.assertEqual(res1["title"], "Dyson V15 Detect Kablosuz Süpürge")

        html_mms = """
        <html>
          <body>
            <h1>Philips Hue Başlangıç Paketi</h1>
            <div data-test="mms-product-price">5.499,00 TL</div>
          </body>
        </html>
        """
        res2 = price_fetcher.parse_product_html(
            html_mms, "https://www.mediamarkt.com.tr/tr/product/_philips-hue-456.html"
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["price_try"], 5499.0)

        html_itemprop_meta = """
        <html>
          <head>
            <meta itemprop="price" content="12499.90" />
          </head>
          <body>
            <h1>Samsung Monitör</h1>
          </body>
        </html>
        """
        res3 = price_fetcher.parse_product_html(
            html_itemprop_meta, "https://www.mediamarkt.com.tr/tr/product/_samsung-789.html"
        )
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["price_try"], 12499.9)

    def test_mediamarkt_next_data_json_fallback(self) -> None:
        if price_fetcher.BeautifulSoup is None:
            self.skipTest("beautifulsoup4 kurulu değil")

        next_payload = {
            "props": {
                "pageProps": {
                    "product": {
                        "productName": "Roborock Q8 Max Robot Süpürge",
                        "strikePrice": 21999.0,
                        "price": {"amount": 18499.0, "currency": "TRY"},
                    }
                }
            }
        }
        html_next = f"""
        <html>
          <head>
            <script id="__NEXT_DATA__" type="application/json">{json.dumps(next_payload)}</script>
          </head>
          <body><h1>Roborock Q8 Max</h1></body>
        </html>
        """
        res = price_fetcher.parse_product_html(
            html_next, "https://www.mediamarkt.com.tr/tr/product/_roborock-q8-max.html"
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["price_try"], 18499.0)
        self.assertEqual(res["list_price_try"], 21999.0)

        foreign_payload = {
            "props": {
                "pageProps": {
                    "product": {
                        "price": {"amount": 499.0, "currency": "EUR"},
                    }
                }
            }
        }
        html_eur = f"""
        <html>
          <head>
            <script id="__NEXT_DATA__" type="application/json">{json.dumps(foreign_payload)}</script>
          </head>
          <body><h1>Euro Ürün</h1></body>
        </html>
        """
        res_eur = price_fetcher.parse_product_html(
            html_eur, "https://www.mediamarkt.com.tr/tr/product/_eur-test.html"
        )
        self.assertFalse(res_eur["ok"])

    def test_turkish_amazon_captcha_and_akamai_signatures(self) -> None:
        expected_sigs = (
            "captcha",
            "aşağıda gördüğünüz karakterleri girin",
            "validatecaptcha",
            "access denied",
            "you don't have permission",
        )
        for sig in expected_sigs:
            self.assertIn(sig, price_fetcher.BOT_BLOCK_SIGNATURES)

        tr_amazon_html = """
        <html>
          <head><title>Amazon.com.tr</title></head>
          <body>
            <form action="/errors/validateCaptcha">
              <h4>Lütfen robot olmadığınızı doğrulamak için aşağıda gördüğünüz karakterleri girin</h4>
            </form>
          </body>
        </html>
        """
        self.assertIsNotNone(price_fetcher._detect_bot_block(200, tr_amazon_html, "Amazon.com.tr"))

        akamai_html = """
        <html>
          <head><title>Access Denied</title></head>
          <body>You don't have permission to access this resource on this server.</body>
        </html>
        """
        self.assertIsNotNone(price_fetcher._detect_bot_block(200, akamai_html, "Access Denied"))


class TestWebSearchFaz1(unittest.TestCase):
    def test_complaint_sites_includes_donanimhaber_and_techolay(self) -> None:
        for domain in (
            "sikayetvar.com",
            "eksisozluk.com",
            "technopat.net",
            "donanimhaber.com",
            "techolay.net",
        ):
            self.assertIn(f"site:{domain}", web_search._COMPLAINT_SITES)

        captured_queries: list[str] = []

        def fake_serper(query: str, api_key: str, num: int = 8, timeout: int = 15):
            captured_queries.append(query)
            return {"ok": True, "items": [], "invalid_key": False, "error": None}

        with (
            mock.patch.object(web_search, "_search_serper_sync", side_effect=fake_serper),
            mock.patch.object(web_search, "_fetch_serper_credits_sync", return_value=100),
        ):
            res = asyncio.run(
                web_search.search_product_and_complaints(
                    "Asus ROG Strix",
                    provider="serper",
                    api_key="test-key",
                )
            )
        self.assertTrue(res["ok"])
        complaint_q = next(q for q in captured_queries if "şikayet" in q)
        self.assertIn("site:donanimhaber.com", complaint_q)
        self.assertIn("site:techolay.net", complaint_q)


class TestAlertEvaluatorFaz1(unittest.TestCase):
    def test_restock_alert_and_out_of_stock_fallback(self) -> None:
        item_oos = {
            "id": "u-restock",
            "product": "Ekran Kartı",
            "target_price_try": 10000.0,
            "last_checked_price_try": 15000.0,
            "last_in_stock": False,
        }
        res_restock = alert_evaluator.evaluate_item(
            item=item_oos,
            fetched={"ok": True, "price_try": 15000.0, "in_stock": True},
        )
        self.assertTrue(res_restock["should_alert"])
        self.assertEqual(res_restock["trigger_type"], "restock")

        # out_of_stock=False fallback check when in_stock is omitted
        res_fallback_ok = alert_evaluator.evaluate_item(
            item=item_oos,
            fetched={"ok": True, "price_try": 15000.0, "out_of_stock": False},
        )
        self.assertTrue(res_fallback_ok["should_alert"])
        self.assertEqual(res_fallback_ok["trigger_type"], "restock")

        # out_of_stock=True must override in_stock=True
        res_still_oos = alert_evaluator.evaluate_item(
            item=item_oos,
            fetched={"ok": True, "price_try": 15000.0, "in_stock": True, "out_of_stock": True},
        )
        self.assertFalse(res_still_oos["should_alert"])

        # Already in stock previously -> should not trigger restock
        item_in_stock = dict(item_oos, last_in_stock=True)
        res_no_restock = alert_evaluator.evaluate_item(
            item=item_in_stock,
            fetched={"ok": True, "price_try": 15000.0, "in_stock": True},
        )
        self.assertFalse(res_no_restock["should_alert"])

    def test_price_anomaly_shield_suppresses_65pct_drop_without_list_price(self) -> None:
        item = {
            "id": "u-anomaly",
            "product": "Robot Süpürge",
            "target_price_try": 15000.0,
            "last_checked_price_try": 20000.0,
        }
        # 65% drop (20000 -> 7000) without list_price_try confirmation -> suppressed
        suppressed = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 7000.0, "list_price_try": None},
        )
        self.assertFalse(suppressed["should_alert"])
        self.assertEqual(suppressed["reason"], "anomaly_suspected")
        self.assertEqual(suppressed["drop_pct"], 65.0)

        # Confirmed by list_price_try -> allowed
        confirmed = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 7000.0, "list_price_try": 20000.0},
        )
        self.assertTrue(confirmed["should_alert"])
        self.assertEqual(confirmed["trigger_type"], "target_price")

        # 64% drop (20000 -> 7200) without list_price_try -> normal alert
        below_threshold = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 7200.0, "list_price_try": None},
        )
        self.assertTrue(below_threshold["should_alert"])

    def test_evaluate_health_alert_only_at_3_consecutive_failures(self) -> None:
        item = {
            "id": "u-health",
            "product": "Kahve Makinesi",
            "url": "https://www.amazon.com.tr/dp/B0001",
        }
        self.assertIsNone(alert_evaluator.evaluate_health_alert(item, 0))
        self.assertIsNone(alert_evaluator.evaluate_health_alert(item, 1))
        self.assertIsNone(alert_evaluator.evaluate_health_alert(item, 2))
        self.assertIsNone(alert_evaluator.evaluate_health_alert(item, 4))
        self.assertIsNone(alert_evaluator.evaluate_health_alert(item, 6))

        warn = alert_evaluator.evaluate_health_alert(item, 3)
        self.assertIsNotNone(warn)
        assert warn is not None
        self.assertTrue(warn["should_alert"])
        self.assertEqual(warn["consecutive_failures"], 3)
        self.assertEqual(warn["item_id"], "u-health")
        self.assertEqual(warn["product"], "Kahve Makinesi")


if __name__ == "__main__":
    unittest.main()

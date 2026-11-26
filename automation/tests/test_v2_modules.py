"""SatınAlırken Bot v2 modülleri için izole birim testleri (Faz 1+)."""

from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

AUTOMATION_DIR = Path(__file__).resolve().parents[1]
if str(AUTOMATION_DIR) not in sys.path:
    sys.path.insert(0, str(AUTOMATION_DIR))


def _ensure_telegram_stubs() -> None:
    if "dotenv" not in sys.modules:
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda *a, **k: False  # type: ignore[attr-defined]
        sys.modules["dotenv"] = dotenv_mod
    if "telegram" not in sys.modules:
        tg = types.ModuleType("telegram")
        tg_err = types.ModuleType("telegram.error")
        tg_ext = types.ModuleType("telegram.ext")

        class _Btn:
            def __init__(self, text: str, callback_data: str = "", url: str = "") -> None:
                self.text = text
                self.callback_data = callback_data
                self.url = url

        class _Markup:
            def __init__(self, keyboard: object) -> None:
                self.inline_keyboard = keyboard

        tg.BotCommand = object  # type: ignore[attr-defined]
        tg.InlineKeyboardButton = _Btn  # type: ignore[attr-defined]
        tg.InlineKeyboardMarkup = _Markup  # type: ignore[attr-defined]
        tg.ReplyKeyboardMarkup = _Markup  # type: ignore[attr-defined]
        tg.Update = object  # type: ignore[attr-defined]
        tg_err.BadRequest = Exception  # type: ignore[attr-defined]
        tg_err.NetworkError = Exception  # type: ignore[attr-defined]
        tg_err.RetryAfter = Exception  # type: ignore[attr-defined]
        tg_err.TimedOut = Exception  # type: ignore[attr-defined]
        for name in (
            "Application",
            "CallbackQueryHandler",
            "CommandHandler",
            "ContextTypes",
            "ConversationHandler",
            "MessageHandler",
            "filters",
        ):
            setattr(tg_ext, name, SimpleNamespace(DEFAULT_TYPE=object, END=-1))
        sys.modules["telegram"] = tg
        sys.modules["telegram.error"] = tg_err
        sys.modules["telegram.ext"] = tg_ext


_ensure_telegram_stubs()
import bot as bot_mod  # noqa: E402
from scripts import (  # noqa: E402
    akakce_search,
    bundle_manager,
    intent_router,
    quick_compare,
    shopping_finder,
    storage,
    vision_reader,
)


class TestVisionReader(unittest.TestCase):
    def test_missing_api_key_returns_invalid_key(self) -> None:
        res = asyncio.run(
            vision_reader.analyze_product_image(
                image_bytes=b"\xff\xd8\xff\xe0test",
                api_key="",
            )
        )
        self.assertFalse(res["ok"])
        self.assertTrue(res["invalid_key"])

    def test_empty_image_returns_error(self) -> None:
        res = asyncio.run(
            vision_reader.analyze_product_image(
                image_bytes=b"",
                api_key="AIzaSyFakeKey12345678901234567890",
            )
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["invalid_key"])

    def test_parses_valid_gemini_vision_response(self) -> None:
        fake_payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "brand": "MSI",
                                        "model": "MAG A650BN 650W",
                                        "product_name": "MSI MAG A650BN 650W 80+ Bronze PSU",
                                        "search_query": "MSI MAG A650BN 650W",
                                        "detected_price_try": "3.499,00 TL",
                                        "category": "güç kaynağı",
                                        "confidence": "yüksek",
                                        "notes": "Etiket fiyatı göründü",
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }

        with patch.object(
            vision_reader,
            "_post_generate_content",
            return_value=(True, 200, json.dumps(fake_payload)),
        ):
            res = asyncio.run(
                vision_reader.analyze_product_image(
                    image_bytes=b"\xff\xd8\xff\xe0fakejpeg",
                    api_key="AIzaSyFakeKey12345678901234567890",
                    caption="bu ne kadar?",
                )
            )

        self.assertTrue(res["ok"])
        self.assertEqual(res["brand"], "MSI")
        self.assertEqual(res["search_query"], "MSI MAG A650BN 650W")
        self.assertEqual(res["detected_price_try"], 3499.0)
        self.assertEqual(res["confidence"], "yüksek")


class TestShoppingFinder(unittest.TestCase):
    def test_trusted_seller_detection(self) -> None:
        self.assertTrue(shopping_finder.is_trusted_seller("Amazon.com.tr", "https://www.amazon.com.tr/dp/B09"))
        self.assertTrue(shopping_finder.is_trusted_seller("İtopya", "https://www.itopya.com/urun"))
        self.assertFalse(shopping_finder.is_trusted_seller("Bilinmeyen Dükkan", "https://ornekshop.com/x"))

    def test_find_cheapest_offers_sorts_and_computes_savings(self) -> None:
        fake_serper = {
            "shopping": [
                {
                    "title": "MSI MAG A650BN 650W PSU",
                    "price": "2.899,00 TL",
                    "source": "Hepsiburada",
                    "link": "https://www.hepsiburada.com/msi-mag-a650bn",
                    "delivery": "Ücretsiz kargo",
                },
                {
                    "title": "MSI MAG A650BN 650W",
                    "price": "2.699 TL",
                    "source": "Küçük Satıcı",
                    "link": "https://kucuksatici.com/msi-mag-a650bn",
                },
            ]
        }

        with patch.object(
            shopping_finder,
            "_post_serper_sync",
            return_value={"ok": True, "data": fake_serper, "invalid_key": False, "error": None},
        ):
            res = asyncio.run(
                shopping_finder.find_cheapest_offers(
                    query="MSI MAG A650BN 650W",
                    serper_api_key="serper-secret-key-12345",
                    reference_price_try=3499.0,
                )
            )

        self.assertTrue(res["ok"])
        self.assertEqual(len(res["offers"]), 2)
        self.assertEqual(res["cheapest_offer"]["price_try"], 2699.0)
        self.assertEqual(res["trusted_offer"]["seller"], "Hepsiburada")
        self.assertEqual(res["savings_try"], 800.0)

        card_html = shopping_finder.format_shopping_result_html(
            res,
            product_info={"product_name": "MSI MAG A650BN 650W", "detected_price_try": 3499.0},
        )
        self.assertIn("MSI MAG A650BN 650W", card_html)
        self.assertIn("Hepsiburada", card_html)
        self.assertIn("2.699", card_html)


class TestPhotoHandlerIntegration(unittest.TestCase):
    def test_handle_product_photo_end_to_end(self) -> None:
        status_msg = SimpleNamespace(edit_text=AsyncMock())
        fake_file = SimpleNamespace(download_as_bytearray=AsyncMock(return_value=bytearray(b"\xff\xd8\xff\xe0img")))
        fake_photo = SimpleNamespace(get_file=AsyncMock(return_value=fake_file))
        msg = SimpleNamespace(
            photo=[fake_photo],
            caption="",
            reply_text=AsyncMock(return_value=status_msg),
        )
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=12345),
            effective_user=SimpleNamespace(id=12345),
            effective_message=msg,
        )
        context = SimpleNamespace(bot_data={"allowed_chat_id": "12345"})

        vision_out = {
            "ok": True,
            "brand": "AMD",
            "model": "Ryzen 5 7500F",
            "product_name": "AMD Ryzen 5 7500F İşlemci",
            "search_query": "AMD Ryzen 5 7500F",
            "detected_price_try": None,
            "category": "işlemci",
            "confidence": "yüksek",
            "notes": "",
            "error": None,
            "invalid_key": False,
        }
        shopping_out = {
            "ok": True,
            "query": "AMD Ryzen 5 7500F",
            "offers": [
                {
                    "title": "AMD Ryzen 5 7500F",
                    "price_try": 5699.0,
                    "seller": "İncehesap",
                    "url": "https://www.incehesap.com/ryzen-5-7500f",
                    "is_trusted": True,
                    "delivery_note": "",
                    "rating": None,
                }
            ],
            "cheapest_offer": {
                "title": "AMD Ryzen 5 7500F",
                "price_try": 5699.0,
                "seller": "İncehesap",
                "url": "https://www.incehesap.com/ryzen-5-7500f",
                "is_trusted": True,
                "delivery_note": "",
                "rating": None,
            },
            "trusted_offer": None,
            "reference_price_try": None,
            "savings_try": None,
            "savings_pct": None,
            "fallback_links": [],
            "provider": "serper_shopping",
            "error": None,
        }

        with (
            patch.object(bot_mod, "_resolve_gemini_key", return_value="AIzaSyFakeKey12345678901234567890"),
            patch.object(
                bot_mod,
                "_resolve_search_config",
                return_value=({"provider": "serper", "api_key": "fake-serper", "cx": ""}, "global"),
            ),
            patch.object(vision_reader, "analyze_product_image", AsyncMock(return_value=vision_out)),
            patch.object(shopping_finder, "find_cheapest_offers", AsyncMock(return_value=shopping_out)),
        ):
            asyncio.run(bot_mod.handle_product_photo(update, context))

        # Son edit_text çağrısında sonuç kartı ve inline buton olmalı
        last_call = status_msg.edit_text.call_args
        self.assertIn("AMD Ryzen 5 7500F", last_call.args[0])
        self.assertIsNotNone(last_call.kwargs.get("reply_markup"))
        self.assertEqual(len(context.bot_data.get("quick_offers", {})), 1)


class TestIntentRouterAndAkakceFree(unittest.TestCase):
    def test_intent_router_turkish_phrases(self) -> None:
        self.assertEqual(intent_router.classify_message("listem")["intent"], "list")
        self.assertEqual(intent_router.classify_message("fiyatlara bak")["intent"], "scan")
        self.assertEqual(intent_router.classify_message("sepet toplam ne kadar")["intent"], "total")
        chart_res = intent_router.classify_message("grafik 2")
        self.assertEqual(chart_res["intent"], "chart")
        self.assertEqual(chart_res["target"], "2")
        del_res = intent_router.classify_message("sil 1")
        self.assertEqual(del_res["intent"], "delete")
        self.assertEqual(del_res["target"], "1")
        search_res = intent_router.classify_message("Ryzen 5 7500F en ucuz ne kadar?")
        self.assertEqual(search_res["intent"], "search")
        self.assertIn("Ryzen 5 7500F", search_res["query"])
        links_res = intent_router.classify_message(
            "https://www.akakce.com/a-fiyati,1.html,\nhttps://www.akakce.com/b-fiyati,2.html"
        )
        self.assertEqual(links_res["intent"], "links")
        self.assertEqual(
            links_res["urls"],
            [
                "https://www.akakce.com/a-fiyati,1.html",
                "https://www.akakce.com/b-fiyati,2.html",
            ],
        )

    def test_akakce_free_html_parser(self) -> None:
        sample_html = """
        <html><body>
        <ul>
          <li>
            <a href="/power-supply/en-ucuz-msi-psu-mag-a650bn-650w-fiyati,1503628831.html" title="MSI MAG A650BN 650W">
              <h3>MSI MAG A650BN 650W</h3>
              <span>2.699,00 TL</span>
            </a>
          </li>
          <li>
            <a href="/arama/?q=msi">Arama Linki</a>
          </li>
        </ul>
        </body></html>
        """
        offers = akakce_search._parse_akakce_search_html(sample_html, max_results=5)
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]["price_try"], 2699.0)
        self.assertIn("1503628831.html", offers[0]["url"])

    def test_find_offers_smart_falls_back_to_akakce_free_without_serper(self) -> None:
        fake_free = {
            "ok": True,
            "query": "MSI MAG A650BN",
            "offers": [
                {
                    "title": "MSI MAG A650BN 650W",
                    "price_try": 2699.0,
                    "seller": "Akakçe",
                    "url": "https://www.akakce.com/power-supply/en-ucuz-msi-psu-mag-a650bn-650w-fiyati,1503628831.html",
                    "is_trusted": True,
                    "delivery_note": "",
                    "rating": None,
                }
            ],
            "cheapest_offer": {
                "title": "MSI MAG A650BN 650W",
                "price_try": 2699.0,
                "seller": "Akakçe",
                "url": "https://www.akakce.com/power-supply/en-ucuz-msi-psu-mag-a650bn-650w-fiyati,1503628831.html",
                "is_trusted": True,
                "delivery_note": "",
                "rating": None,
            },
            "trusted_offer": None,
            "reference_price_try": None,
            "savings_try": None,
            "savings_pct": None,
            "fallback_links": [],
            "provider": "akakce_free",
            "error": None,
        }
        with patch.object(akakce_search, "search_akakce_free", AsyncMock(return_value=fake_free)):
            res = asyncio.run(
                bot_mod._find_offers_smart(
                    query="MSI MAG A650BN",
                    serper_api_key="",
                    reference_price_try=3199.0,
                )
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "akakce_free")
        self.assertEqual(res["savings_try"], 500.0)


class TestBundleManagerAndQuickCompare(unittest.TestCase):
    def test_bundle_crud_and_drop_alert(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / "bundles.json"
            with patch.object(bundle_manager, "BUNDLES_PATH", tmp_path):
                bundle_manager.add_items_to_bundle("PC Sepeti", ["cpu-1", "gpu-1"])
                watchlist = [
                    {"id": "cpu-1", "product": "Ryzen 5 7500F", "last_checked_price_try": 6000.0, "trusted_url": "https://a.com"},
                    {"id": "gpu-1", "product": "RTX 5060", "last_checked_price_try": 16000.0, "trusted_url": "https://b.com"},
                ]
                # İlk değerlendirme baz fiyatı kaydeder, alarm üretmez
                alerts_first = bundle_manager.evaluate_bundle_drop_alerts(watchlist)
                self.assertEqual(alerts_first, [])

                # Fiyat 1.000 TL düşünce alarm üretmeli
                watchlist[1]["last_checked_price_try"] = 15000.0
                alerts_second = bundle_manager.evaluate_bundle_drop_alerts(watchlist)
                self.assertEqual(len(alerts_second), 1)
                self.assertEqual(alerts_second[0]["total_try"], 21000.0)
                html_card = bundle_manager.format_bundle_summary_html(alerts_second[0])
                self.assertIn("PC Sepeti", html_card)
                self.assertIn("21.000", html_card)

    def test_quick_compare_parser_and_zero_api_flow(self) -> None:
        self.assertEqual(
            quick_compare.parse_comparison_query("RTX 5060 mı RX 9060 XT mi?"),
            ("RTX 5060", "RX 9060 XT"),
        )
        self.assertEqual(
            quick_compare.parse_comparison_query("MSI A650BN vs Corsair CX650"),
            ("MSI A650BN", "Corsair CX650"),
        )
        self.assertIsNone(quick_compare.parse_comparison_query("Xiaomi Mi 14 fiyat"))

        async def _fake_free(query: str, max_results: int = 5, timeout: int = 12) -> dict:
            price = 2699.0 if "MSI" in query else 3199.0
            return {
                "ok": True,
                "query": query,
                "offers": [
                    {
                        "title": query,
                        "price_try": price,
                        "seller": "Akakçe",
                        "url": f"https://www.akakce.com/{query.lower().replace(' ', '-')}-fiyati,1.html",
                        "is_trusted": True,
                        "delivery_note": "",
                        "rating": None,
                    }
                ],
                "cheapest_offer": {
                    "title": query,
                    "price_try": price,
                    "seller": "Akakçe",
                    "url": f"https://www.akakce.com/{query.lower().replace(' ', '-')}-fiyati,1.html",
                    "is_trusted": True,
                    "delivery_note": "",
                    "rating": None,
                },
                "trusted_offer": None,
                "fallback_links": [],
                "provider": "akakce_free",
                "error": None,
            }

        with patch.object(akakce_search, "search_akakce_free", side_effect=_fake_free):
            res = asyncio.run(
                quick_compare.run_quick_compare(
                    item_a="MSI A650BN",
                    item_b="Corsair CX650",
                    serper_api_key="",
                    gemini_api_key="",
                )
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["price_diff_try"], 500.0)
        html_out = quick_compare.format_compare_result_html(res)
        self.assertIn("MSI A650BN", html_out)
        self.assertIn("Corsair CX650", html_out)


if __name__ == "__main__":
    unittest.main()

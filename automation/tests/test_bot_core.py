"""Core unit tests for automation/scripts modules without touching real data/."""

from __future__ import annotations

import asyncio
import csv
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import importlib
import io
import json
import logging
import math
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest import mock
import urllib.error
import urllib.request

AUTOMATION_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = AUTOMATION_DIR / "scripts"
if str(AUTOMATION_DIR) not in sys.path:
    sys.path.insert(0, str(AUTOMATION_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from scripts import chart_generator  # noqa: E402
import ai_analyst  # noqa: E402
import alert_evaluator  # noqa: E402
import html_exporter  # noqa: E402
import live_verifier  # noqa: E402
import price_fetcher  # noqa: E402
import profile_loader  # noqa: E402
import storage  # noqa: E402
import telegram_notifier  # noqa: E402
import web_search  # noqa: E402


class _FakeScriptTag:
    def __init__(self, attrs: dict[str, str], text: str) -> None:
        self.attrs = attrs
        self.string = text

    def get_text(self) -> str:
        return self.string


class _FakeLdJsonParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_script = False
        self._current_attrs: dict[str, str] = {}
        self._chunks: list[str] = []
        self.scripts: list[_FakeScriptTag] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "script":
            self._in_script = True
            self._current_attrs = {k.lower(): (v or "") for k, v in attrs}
            self._chunks = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self.scripts.append(
                _FakeScriptTag(self._current_attrs, "".join(self._chunks))
            )
            self._in_script = False
            self._current_attrs = {}
            self._chunks = []


class _FakeSoup:
    def __init__(self, html_text: str) -> None:
        parser = _FakeLdJsonParser()
        parser.feed(html_text)
        self._scripts = parser.scripts

    def find_all(self, tag: str, attrs: dict[str, object] | None = None) -> list[_FakeScriptTag]:
        if tag.lower() != "script":
            return []
        if not attrs:
            return list(self._scripts)
        type_pattern = attrs.get("type")
        matched: list[_FakeScriptTag] = []
        for script in self._scripts:
            script_type = script.attrs.get("type", "")
            if isinstance(type_pattern, re.Pattern):
                if type_pattern.search(script_type):
                    matched.append(script)
            elif type_pattern is None or script_type == str(type_pattern):
                matched.append(script)
        return matched


def _make_soup(html_text: str):
    if price_fetcher.BeautifulSoup is not None:
        return price_fetcher.BeautifulSoup(html_text, "html.parser")
    return _FakeSoup(html_text)


class TestStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.watchlist_path = self.data_dir / "watchlist.json"
        self.history_path = self.data_dir / "history.csv"
        self.external_history_path = self.data_dir / "external_history.csv"
        self.pending_path = self.data_dir / "pending_alerts.json"

        self.patcher = mock.patch.multiple(
            storage,
            DATA_DIR=self.data_dir,
            WATCHLIST_PATH=self.watchlist_path,
            HISTORY_CSV_PATH=self.history_path,
            EXTERNAL_HISTORY_CSV_PATH=self.external_history_path,
            PENDING_ALERTS_PATH=self.pending_path,
        )
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp_dir.cleanup()

    def test_add_watch_item_and_validation(self) -> None:
        item1 = storage.add_watch_item(
            url="https://example.com/urun-a",
            target_price=1500.5,
            product_name="Örnek Ürün",
        )
        self.assertEqual(item1["id"], "ornek-urun")
        self.assertEqual(item1["target_price_try"], 1500.5)
        self.assertTrue(item1["active"])
        self.assertEqual(item1["status"], "izleniyor")

        item2 = storage.add_watch_item(
            url="https://example.com/urun-b",
            target_price=2000,
            product_name="Örnek Ürün",
        )
        self.assertEqual(item2["id"], "ornek-urun-2")

        with self.assertRaises(ValueError):
            storage.add_watch_item(url="   ", target_price=100)
        with self.assertRaises(ValueError):
            storage.add_watch_item(url="https://example.com/x", target_price=0)

    def test_toggle_watch_item_active(self) -> None:
        created = storage.add_watch_item(
            url="https://example.com/p1",
            target_price=500,
            product_name="Kulaklık",
        )
        item_id = created["id"]

        paused = storage.toggle_watch_item_active(item_id)
        self.assertIsNotNone(paused)
        self.assertFalse(paused["active"])
        self.assertEqual(paused["status"], "duraklatıldı")

        resumed = storage.toggle_watch_item_active(item_id)
        self.assertIsNotNone(resumed)
        self.assertTrue(resumed["active"])
        self.assertEqual(resumed["status"], "izleniyor")

        self.assertIsNone(storage.toggle_watch_item_active("olmayan-id"))

    def test_snooze_watch_item_utc_iso(self) -> None:
        created = storage.add_watch_item(
            url="https://example.com/p2",
            target_price=1000,
            product_name="Monitör",
        )
        before = datetime.now(timezone.utc) - timedelta(seconds=2)
        snoozed = storage.snooze_watch_item(created["id"])
        after = datetime.now(timezone.utc) + timedelta(seconds=2)

        self.assertIsNotNone(snoozed)
        raw_ts = snoozed["last_alert_at"]
        parsed_ts = datetime.fromisoformat(raw_ts)
        self.assertIsNotNone(parsed_ts.tzinfo)
        self.assertEqual(parsed_ts.utcoffset(), timedelta(0))
        self.assertTrue(before <= parsed_ts <= after)
        self.assertIsNone(storage.snooze_watch_item("yok"))

    def test_update_check_interval(self) -> None:
        created = storage.add_watch_item(
            url="https://example.com/p3",
            target_price=300,
            product_name="Klavye",
        )
        item_id = created["id"]

        updated = storage.update_check_interval(item_id, 60)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["check_interval_minutes"], 60)

        reset_default = storage.update_check_interval(item_id, 360)
        self.assertIsNotNone(reset_default)
        self.assertNotIn("check_interval_minutes", reset_default)

        storage.update_check_interval(item_id, 30)
        reset_none = storage.update_check_interval(item_id, None)
        self.assertIsNotNone(reset_none)
        self.assertNotIn("check_interval_minutes", reset_none)
        self.assertIsNone(storage.update_check_interval("olmayan", 30))

    def test_append_history_row_dedup_and_nan_rejection(self) -> None:
        storage.append_history_row(
            product="Kahve Makinesi",
            store="Amazon TR",
            price_try=4500.0,
            list_price_try=5000.0,
            store_url="https://amazon.com.tr/dp/1",
        )
        # Same day, same product + store (case-insensitive) with higher price -> should deduplicate
        storage.append_history_row(
            product="kahve makinesi",
            store="amazon tr",
            price_try=4550.0,
            list_price_try=5000.0,
            store_url="https://amazon.com.tr/dp/1",
        )
        # NaN and Inf -> should be rejected
        storage.append_history_row(
            product="Kahve Makinesi",
            store="Hepsiburada",
            price_try=float("nan"),
            list_price_try=None,
            store_url="https://hepsiburada.com/1",
        )
        storage.append_history_row(
            product="Kahve Makinesi",
            store="Hepsiburada",
            price_try=float("inf"),
            list_price_try=None,
            store_url="https://hepsiburada.com/1",
        )
        # Different store on same day -> should append
        storage.append_history_row(
            product="Kahve Makinesi",
            store="Trendyol",
            price_try=4600.0,
            list_price_try=None,
            store_url="https://trendyol.com/1",
        )

        with self.history_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["store"], "Amazon TR")
        self.assertEqual(float(rows[0]["price_try"]), 4500.0)
        self.assertEqual(rows[1]["store"], "Trendyol")

    def test_get_12m_percentile_days_of_data(self) -> None:
        today = date.today()
        with self.history_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=storage.HISTORY_COLUMNS)
            writer.writeheader()
            # 5 days -> insufficient (< 7)
            for offset in range(1, 6):
                writer.writerow(
                    {
                        "date": (today - timedelta(days=offset)).isoformat(),
                        "product": "Robot Süpürge",
                        "store": "Amazon TR",
                        "price_try": 10000 + offset * 100,
                        "list_price_try": "",
                        "store_url": "https://example.com",
                        "source_type": "daily_bot",
                    }
                )

        res_short = storage.get_12m_percentile("Robot Süpürge", 9500.0)
        self.assertEqual(res_short["days_of_data"], 5)
        self.assertFalse(res_short["sufficient_data"])
        self.assertIsNone(res_short["percentile"])

        # Add 3 more distinct days -> total 8 days (>= 7)
        with self.history_path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=storage.HISTORY_COLUMNS)
            for offset in range(6, 9):
                writer.writerow(
                    {
                        "date": (today - timedelta(days=offset)).isoformat(),
                        "product": "Robot Süpürge",
                        "store": "Amazon TR",
                        "price_try": 10000 + offset * 100,
                        "list_price_try": "",
                        "store_url": "https://example.com",
                        "source_type": "daily_bot",
                    }
                )

        res_full = storage.get_12m_percentile("Robot Süpürge", 10150.0)
        self.assertEqual(res_full["days_of_data"], 8)
        self.assertTrue(res_full["sufficient_data"])
        self.assertEqual(res_full["min_price"], 10100.0)
        self.assertEqual(res_full["max_price"], 10800.0)
        # 1 out of 8 prices (10100) <= 10150 -> 12.5%
        self.assertEqual(res_full["percentile"], 12.5)

        res_nan = storage.get_12m_percentile("Robot Süpürge", float("nan"))
        self.assertEqual(res_nan["days_of_data"], 0)
        self.assertFalse(res_nan["sufficient_data"])

    def test_get_12m_percentile_dedup_daily_min(self) -> None:
        today = date.today()
        same_day = (today - timedelta(days=1)).isoformat()
        with self.history_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=storage.HISTORY_COLUMNS)
            writer.writeheader()
            for store_name, price in (
                ("Mağaza A", 1500),
                ("Mağaza B", 2000),
                ("Mağaza C", 1000),
            ):
                writer.writerow(
                    {
                        "date": same_day,
                        "product": "Kahve Öğütücü",
                        "store": store_name,
                        "price_try": price,
                        "list_price_try": "",
                        "store_url": "https://example.com",
                        "source_type": "daily_bot",
                    }
                )

        res_one_day = storage.get_12m_percentile("Kahve Öğütücü", 1100.0)
        self.assertEqual(res_one_day["days_of_data"], 1)
        self.assertFalse(res_one_day["sufficient_data"])

        # 6 farklı gün daha ekleyerek MIN_HISTORY_DAYS=7 eşiğinde günlük min (1000) alındığını doğrula
        with self.history_path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=storage.HISTORY_COLUMNS)
            for offset in range(2, 8):
                writer.writerow(
                    {
                        "date": (today - timedelta(days=offset)).isoformat(),
                        "product": "Kahve Öğütücü",
                        "store": "Mağaza A",
                        "price_try": 1100 + offset * 100,
                        "list_price_try": "",
                        "store_url": "https://example.com",
                        "source_type": "daily_bot",
                    }
                )

        res_full = storage.get_12m_percentile("Kahve Öğütücü", 1050.0)
        self.assertEqual(res_full["days_of_data"], 7)
        self.assertTrue(res_full["sufficient_data"])
        self.assertEqual(res_full["min_price"], 1000.0)
        self.assertEqual(res_full["max_price"], 1800.0)

    def test_snooze_clears_last_alert_price_and_rejects_non_positive_interval(self) -> None:
        created = storage.add_watch_item(
            url="https://example.com/p4",
            target_price=1000,
            product_name="Espresso Makinesi",
        )
        item_id = created["id"]
        storage.update_watch_items_status({item_id: {"last_alert_price": 950.0}})

        snoozed = storage.snooze_watch_item(item_id)
        self.assertIsNotNone(snoozed)
        self.assertNotIn("last_alert_price", snoozed)
        self.assertIsNone(snoozed.get("last_alert_price"))

        with self.assertRaises(ValueError):
            storage.update_check_interval(item_id, 0)

    def test_save_and_load_external_history(self) -> None:
        written = storage.save_external_history(
            product="Dyson V15",
            source="akakce",
            points=[
                {"date": "2026-02-03", "price_try": 24500.0},
                {"date": "2026-02-01", "price_try": 25000.0},
                {"date": "2026-02-01", "price_try": 24800.0},
                {"date": "2026-02-02", "price_try": -100},
                {"date": "2026-02-04", "price_try": 0},
            ],
        )
        self.assertEqual(written, 2)

        # Updating with one duplicate day and one new day for same (product, source)
        added = storage.save_external_history(
            product="Dyson V15",
            source="akakce",
            points=[
                {"date": "2026-02-01", "price_try": 24000.0},
                {"date": "2026-02-05", "price_try": 24100.556},
            ],
        )
        self.assertEqual(added, 1)

        loaded = storage.load_external_history("  dyson v15 ")
        self.assertEqual(
            [(row["date"], row["price_try"]) for row in loaded],
            [
                ("2026-02-01", 24800.0),
                ("2026-02-03", 24500.0),
                ("2026-02-05", 24100.56),
            ],
        )

    def test_append_history_row_intraday_low_price_update(self) -> None:
        first = storage.append_history_row(
            product="Espresso Makinesi",
            store="Amazon TR",
            price_try=1000.0,
            list_price_try=1200.0,
            store_url="https://amazon.com.tr/dp/espresso",
        )
        self.assertTrue(first)

        higher = storage.append_history_row(
            product="Espresso Makinesi",
            store="Amazon TR",
            price_try=1100.0,
            list_price_try=1200.0,
            store_url="https://amazon.com.tr/dp/espresso",
        )
        self.assertFalse(higher)

        with self.history_path.open("r", encoding="utf-8", newline="") as handle:
            rows_after_higher = list(csv.DictReader(handle))
        self.assertEqual(len(rows_after_higher), 1)
        self.assertEqual(float(rows_after_higher[0]["price_try"]), 1000.0)

        lower = storage.append_history_row(
            product="Espresso Makinesi",
            store="Amazon TR",
            price_try=900.0,
            list_price_try=1200.0,
            store_url="https://amazon.com.tr/dp/espresso",
        )
        self.assertTrue(lower)

        with self.history_path.open("r", encoding="utf-8", newline="") as handle:
            rows_after_lower = list(csv.DictReader(handle))
        self.assertEqual(len(rows_after_lower), 1)
        self.assertEqual(float(rows_after_lower[0]["price_try"]), 900.0)

    def test_sanitize_csv_cell_formula_injection_and_normal_text(self) -> None:
        self.assertEqual(storage._sanitize_csv_cell("=CMD()"), "'=CMD()")
        self.assertEqual(storage._sanitize_csv_cell("Amazon"), "Amazon")

    def test_csv_sanitized_product_name_roundtrip_storage(self) -> None:
        product_name = "-Urun Test"
        storage.append_history_row(
            product=product_name,
            store="Amazon TR",
            price_try=1234.5,
            list_price_try=None,
            store_url="https://example.com/urun-test",
        )
        res = storage.get_12m_percentile(product_name, 1200.0)
        self.assertEqual(res["days_of_data"], 1)

        written = storage.save_external_history(
            product=product_name,
            source="akakce",
            points=[{"date": "2026-02-01", "price_try": 1200.0}],
        )
        self.assertEqual(written, 1)
        loaded = storage.load_external_history(product_name)
        self.assertEqual(len(loaded), 1)

    def test_remove_watch_item_cleans_up_chart_files(self) -> None:
        created = storage.add_watch_item(
            url="https://example.com/silinecek",
            target_price=1500.0,
            product_name="Silinecek Ürün",
        )
        item_id = created["id"]
        charts_dir = self.data_dir / "charts"
        charts_dir.mkdir(parents=True, exist_ok=True)
        price_chart = charts_dir / f"price_chart_{item_id}.png"
        ext_chart = charts_dir / f"ext_chart_{item_id}.png"
        price_chart.write_bytes(b"\x89PNG\r\n\x1a\n")
        ext_chart.write_bytes(b"\x89PNG\r\n\x1a\n")

        self.assertTrue(storage.remove_watch_item(item_id))
        self.assertFalse(price_chart.exists())
        self.assertFalse(ext_chart.exists())

    def test_append_history_row_migrates_7col_csv_header_for_shipping_try(self) -> None:
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        old_header = [
            "date",
            "product",
            "store",
            "price_try",
            "list_price_try",
            "in_stock",
            "seller_score",
        ]
        with self.history_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(old_header)
            writer.writerow([yesterday, "Test Urun", "Amazon TR", "1100.0", "1200.0", "1", "9.8"])

        ok = storage.append_history_row(
            product="Test Urun",
            store="Amazon TR",
            price_try=1000.0,
            list_price_try=None,
            store_url="https://example.com/test-urun",
            shipping_try=50.0,
        )
        self.assertTrue(ok)

        with self.history_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))

        self.assertGreaterEqual(len(rows), 3)
        header = rows[0]
        self.assertIn("shipping_try", header)
        self.assertGreaterEqual(len(header), 8)
        dates = [r[0] for r in rows[1:]]
        self.assertIn(yesterday, dates)
        self.assertIn(date.today().isoformat(), dates)

        import numpy as np
        import pandas as pd

        with mock.patch.object(chart_generator.storage, "HISTORY_CSV_PATH", self.history_path):
            price_series, _ = chart_generator._load_our_history("Test Urun", pd, np)
        self.assertIsNotNone(price_series)
        self.assertEqual(len(price_series), 2)
        self.assertEqual(len(price_series.dropna()), 2)


class TestAlertEvaluator(unittest.TestCase):
    def test_target_price_trigger(self) -> None:
        item = {"target_price_try": 1000.0, "last_checked_price_try": 1020.0}
        res = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 990.0},
        )
        self.assertTrue(res["should_alert"])
        self.assertEqual(res["trigger_type"], "target_price")

    def test_price_drop_5pct_trigger(self) -> None:
        item = {"target_price_try": 800.0, "last_checked_price_try": 1000.0}
        res = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 950.0},
        )
        self.assertTrue(res["should_alert"])
        self.assertEqual(res["trigger_type"], "price_drop_5pct")
        self.assertEqual(res["drop_pct"], 5.0)

    def test_low_percentile_12m_with_days_of_data(self) -> None:
        item = {"target_price_try": 500.0, "last_checked_price_try": 900.0}
        res = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 890.0},
            stats_12m={"days_of_data": 10, "percentile": 15.0},
        )
        self.assertTrue(res["should_alert"])
        self.assertEqual(res["trigger_type"], "low_percentile_12m")

        res_insufficient = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 890.0},
            stats_12m={"days_of_data": 6, "percentile": 10.0},
        )
        self.assertFalse(res_insufficient["should_alert"])
        self.assertIsNone(res_insufficient["trigger_type"])

    def test_is_fake_discount(self) -> None:
        self.assertTrue(
            alert_evaluator._is_fake_discount(
                price_try=1000.0,
                list_price_try=1500.0,
                last_checked_price_try=1000.0,
                last_list_price_try=1200.0,
            )
        )
        self.assertFalse(
            alert_evaluator._is_fake_discount(
                price_try=950.0,
                list_price_try=1500.0,
                last_checked_price_try=1000.0,
                last_list_price_try=1200.0,
            )
        )

        item = {
            "target_price_try": 1000.0,
            "last_checked_price_try": 1000.0,
            "last_list_price_try": 1200.0,
        }
        res = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 1000.0, "list_price_try": 1500.0},
        )
        self.assertFalse(res["should_alert"])
        self.assertTrue(res["is_fake_discount"])

    def test_is_cooldown_active(self) -> None:
        now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)
        recent = (now - timedelta(hours=3)).isoformat()
        expired = (now - timedelta(hours=25)).isoformat()

        item_recent = {"last_alert_at": recent, "last_alert_price": 1000.0}
        self.assertTrue(
            alert_evaluator._is_cooldown_active(item_recent, 1000.0, 24, now=now)
        )
        # Lower price breaks cooldown
        self.assertFalse(
            alert_evaluator._is_cooldown_active(item_recent, 950.0, 24, now=now)
        )
        # Expired cooldown
        item_expired = {"last_alert_at": expired, "last_alert_price": 1000.0}
        self.assertFalse(
            alert_evaluator._is_cooldown_active(item_expired, 1000.0, 24, now=now)
        )

    def test_rejects_non_positive_and_nan_prices(self) -> None:
        item = {"target_price_try": 1000.0}
        for bad_price in (0, -10.5, float("nan"), float("inf")):
            res = alert_evaluator.evaluate_item(
                item=item,
                fetched={"ok": True, "price_try": bad_price},
            )
            self.assertFalse(res["should_alert"])
            self.assertIsNone(res["price_try"])
            self.assertTrue(math.isnan(bad_price) or bad_price <= 0 or math.isinf(bad_price))

    def test_min_drop_pct_blocks_smaller_drop(self) -> None:
        item = {"target_price_try": 500.0, "last_checked_price_try": 1000.0}
        res = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 930.0},
            min_drop_pct=10.0,
        )
        self.assertFalse(res["should_alert"])
        self.assertIsNone(res["trigger_type"])
        self.assertEqual(res["drop_pct"], 7.0)

    def test_cooldown_requires_2pct_extra_drop_not_one_kurus(self) -> None:
        recent = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        item = {
            "target_price_try": 1000.0,
            "last_checked_price_try": 1000.0,
            "last_alert_at": recent,
            "last_alert_price": 1000.0,
        }

        tiny_drop = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 999.99},
        )
        self.assertFalse(tiny_drop["should_alert"])
        self.assertTrue(tiny_drop["cooldown_blocked"])

        real_drop = alert_evaluator.evaluate_item(
            item=item,
            fetched={"ok": True, "price_try": 970.0},
        )
        self.assertTrue(real_drop["should_alert"])
        self.assertFalse(real_drop["cooldown_blocked"])
        self.assertEqual(real_drop["trigger_type"], "target_price")


class TestPriceFetcher(unittest.TestCase):
    def test_parse_turkish_price(self) -> None:
        self.assertEqual(price_fetcher.parse_turkish_price("2.526,90 TL"), 2526.9)
        self.assertEqual(price_fetcher.parse_turkish_price("₺1.299,00"), 1299.0)
        self.assertEqual(price_fetcher.parse_turkish_price("2.526"), 2526.0)
        self.assertEqual(
            price_fetcher.parse_turkish_price("2526.90", from_structured=True),
            2526.9,
        )
        self.assertIsNone(price_fetcher.parse_turkish_price("0 TL"))
        self.assertIsNone(price_fetcher.parse_turkish_price(None))
        self.assertIsNone(price_fetcher.parse_turkish_price(True))
        self.assertIsNone(price_fetcher.parse_turkish_price("stokta yok"))
        self.assertIsNone(price_fetcher.parse_turkish_price(float("inf")))
        self.assertEqual(
            price_fetcher.parse_turkish_price("100.000", from_structured=True),
            100.0,
        )

    def test_parse_seller_score_and_shipping_cost(self) -> None:
        self.assertEqual(price_fetcher.parse_seller_score("%98"), 9.8)
        self.assertEqual(price_fetcher.parse_seller_score("4,8/5"), 9.6)
        self.assertEqual(price_fetcher.parse_shipping_cost("Ücretsiz Kargo"), 0.0)
        self.assertEqual(price_fetcher.parse_shipping_cost("49,90 TL kargo"), 49.9)

    def test_extract_json_ld_and_skip_out_of_stock(self) -> None:
        html_doc = """
        <html>
          <head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org",
              "@type": "Product",
              "name": "Test Kahve Öğütücü",
              "offers": [
                {
                  "@type": "Offer",
                  "price": "1999.00",
                  "priceCurrency": "TRY",
                  "availability": "https://schema.org/OutOfStock",
                  "seller": {"@type": "Organization", "name": "Stoksuz Satıcı"}
                },
                {
                  "@type": "Offer",
                  "price": "2499.90",
                  "priceCurrency": "TRY",
                  "availability": "https://schema.org/InStock",
                  "seller": {"@type": "Organization", "name": "Yetkili Satıcı"}
                }
              ]
            }
            </script>
          </head>
          <body></body>
        </html>
        """
        soup = _make_soup(html_doc)
        parsed = price_fetcher.extract_json_ld(soup)
        self.assertEqual(parsed["title"], "Test Kahve Öğütücü")
        self.assertEqual(parsed["price_try"], 2499.9)
        self.assertEqual(parsed["store"], "Yetkili Satıcı")
        self.assertIn("InStock", parsed["availability"])

    def test_cart_discount_filters_coupon_installment_shipping(self) -> None:
        class _MockNode:
            def __init__(self, text: str) -> None:
                self._text = text

            def get_text(self, sep: str = " ", strip: bool = False) -> str:
                return self._text.strip() if strip else self._text

        class _MockCartSoup:
            def __init__(self, mapping: dict[str, list[str]]) -> None:
                self._mapping = mapping

            def select(self, selector: str) -> list[_MockNode]:
                return [_MockNode(txt) for txt in self._mapping.get(selector, [])]

        selectors = price_fetcher.SITE_SELECTORS["hepsiburada"]
        soup = _MockCartSoup(
            {
                "[data-test-id='checkout-price']": [
                    "Sepette 250 TL kupon",
                    "6 x 499 TL taksit",
                    "500 TL üzeri kargo bedava",
                    "Sepette 20.699 TL",
                ]
            }
        )
        cart_price = price_fetcher._extract_cart_discount_price(
            soup, "hepsiburada", selectors, base_price=21500.0
        )
        self.assertEqual(cart_price, 20699.0)

        only_noise_soup = _MockCartSoup(
            {
                "[data-test-id='checkout-price']": [
                    "Sepette 250 TL kupon",
                    "6 x 499 TL taksit",
                    "500 TL üzeri kargo bedava",
                ]
            }
        )
        self.assertIsNone(
            price_fetcher._extract_cart_discount_price(
                only_noise_soup, "hepsiburada", selectors, base_price=21500.0
            )
        )

    def test_bare_del_ignored_for_marketplace_list_price(self) -> None:
        class _MockNode:
            def __init__(self, text: str) -> None:
                self._text = text

            def get_text(self, sep: str = " ", strip: bool = False) -> str:
                return self._text.strip() if strip else self._text

        class _MockListPriceSoup:
            def __init__(self, matched: dict[str, str]) -> None:
                self._matched = matched

            def select_one(self, selector: str) -> _MockNode | None:
                if selector in self._matched:
                    return _MockNode(self._matched[selector])
                return None

        for site_key in ("hepsiburada", "trendyol", "n11"):
            list_selectors = price_fetcher.SITE_SELECTORS[site_key]["list_price"]
            self.assertNotIn("del", list_selectors)
            # Çıplak <del>999 TL</del> sadece "del" seçicisiyle eşleşir; container-scoped seçicilerle yakalanmamalı
            bare_only_soup = _MockListPriceSoup({"del": "999 TL"})
            self.assertIsNone(price_fetcher._first_text(bare_only_soup, list_selectors))

    def test_aggregate_offer_all_out_of_stock_returns_none(self) -> None:
        html_doc = """
        <html>
          <head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org",
              "@type": "Product",
              "name": "Stoksuz Aggregate Ürün",
              "offers": {
                "@type": "AggregateOffer",
                "lowPrice": "1200.00",
                "highPrice": "1500.00",
                "priceCurrency": "TRY",
                "offers": [
                  {
                    "@type": "Offer",
                    "price": "1200.00",
                    "priceCurrency": "TRY",
                    "availability": "https://schema.org/OutOfStock"
                  },
                  {
                    "@type": "Offer",
                    "price": "1500.00",
                    "priceCurrency": "TRY",
                    "availability": "https://schema.org/OutOfStock"
                  }
                ]
              }
            }
            </script>
          </head>
          <body></body>
        </html>
        """
        soup = _make_soup(html_doc)
        parsed = price_fetcher.extract_json_ld(soup)
        self.assertIsNone(parsed.get("price_try"))

    def test_parse_api_anything_payload_currency_and_root_list(self) -> None:
        accepted = price_fetcher._parse_api_anything_payload(
            '[{"price": 1500, "currency": "TRY"}]',
            "https://example.com/urun",
        )
        self.assertIsNotNone(accepted)
        self.assertEqual(accepted["price_try"], 1500.0)

        rejected = price_fetcher._parse_api_anything_payload(
            '[{"price": 1500, "currency": "USD"}]',
            "https://example.com/urun",
        )
        self.assertIsNone(rejected)

    def test_extract_external_history_patterns_and_filtering(self) -> None:
        ts_2025_03_01_sec = int(datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc).timestamp())
        ts_2025_03_02_ms = int(datetime(2025, 3, 2, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
        ts_2019_sec = int(datetime(2019, 12, 31, 12, 0, tzinfo=timezone.utc).timestamp())
        ts_2036_ms = int(datetime(2036, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)

        html_doc = f"""
        <html><body>
          <script>
            var chartPts = [
              [{ts_2025_03_02_ms}, 1250.5],
              [{ts_2025_03_01_sec}, "1.300,00"],
              [{ts_2019_sec}, 999],
              [{ts_2036_ms}, 888],
              [{ts_2025_03_01_sec}, 0],
              [{ts_2025_03_02_ms}, -50]
            ];
            var objPts = [
              {{"date": "2025-03-03", "price": 1350}},
              {{"date": "2025-03-03", "price": 1360}},
              {{"price": 1400, "date": "2025-03-04"}},
              {{"date": "2019-05-01", "price": 500}},
              {{"date": "2036-06-01", "price": 500}},
              {{"date": "2025-03-05", "price": 0}}
            ];
          </script>
        </body></html>
        """

        extracted = price_fetcher.extract_external_history(html_doc)
        self.assertEqual(
            extracted,
            [
                {"date": "2025-03-01", "price_try": 1300.0},
                {"date": "2025-03-02", "price_try": 1250.5},
                {"date": "2025-03-03", "price_try": 1360.0},
                {"date": "2025-03-04", "price_try": 1400.0},
            ],
        )

    def test_out_of_stock_and_foreign_currency_rejection(self) -> None:
        self.assertIsNone(price_fetcher.parse_turkish_price("$199.99"))
        self.assertIsNone(price_fetcher.parse_turkish_price("199 EUR"))

        offer_res = price_fetcher._extract_offer_fields(
            {"availability": "https://schema.org/OutOfStock", "price": 1000}
        )
        self.assertTrue(offer_res.get("out_of_stock"))
        self.assertIsNone(offer_res.get("price_try"))

        api_res = price_fetcher._parse_api_anything_payload(
            json.dumps({"price": 1000, "in_stock": False}),
            "https://example.com/p",
        )
        self.assertIsNotNone(api_res)
        self.assertFalse(api_res["in_stock"])
        self.assertIsNone(api_res["price_try"])

    def test_build_api_anything_command_keeps_url_as_single_arg(self) -> None:
        test_url = "https://example.com/a b"
        with (
            mock.patch.object(price_fetcher.shutil, "which", return_value="/usr/bin/npx"),
            mock.patch.dict(
                "os.environ",
                {"API_ANYTHING_COMMAND": "npx -y api-anything call site op {url}"},
                clear=False,
            ),
        ):
            cmd = price_fetcher._build_api_anything_command(test_url)

        self.assertIsNotNone(cmd)
        self.assertEqual(
            cmd,
            ["/usr/bin/npx", "-y", "api-anything", "call", "site", "op", test_url],
        )
        self.assertIn(test_url, cmd)

    def test_is_public_http_url_ssrf_and_redirect_vectors(self) -> None:
        for blocked_url in (
            "http://100.64.0.1/",
            "http://[::ffff:127.0.0.1]/",
            "http://127.0.0.1\\@google.com/",
            "file:///etc/passwd",
        ):
            ok, reason = price_fetcher.is_public_http_url(blocked_url)
            self.assertFalse(ok, msg=f"Beklenen False ama True döndü: {blocked_url} ({reason})")

        ok_public, reason_public = price_fetcher.is_public_http_url("https://93.184.216.34/p")
        self.assertTrue(ok_public, msg=f"Beklenen True ama False döndü: {reason_public}")

    def test_abort_heavy_resources_blocks_images_before_dns_and_caches_host(self) -> None:
        cache: dict[tuple[str, int], tuple[bool, str]] = {}

        def _make_route(url: str, resource_type: str, is_nav: bool = False):
            req = types.SimpleNamespace(
                url=url,
                resource_type=resource_type,
                is_navigation_request=lambda: is_nav,
            )
            return types.SimpleNamespace(
                request=req,
                abort=mock.AsyncMock(),
                continue_=mock.AsyncMock(),
            )

        with mock.patch.object(
            price_fetcher, "is_public_http_url", return_value=(True, "ok")
        ) as pub_mock:
            img_route = _make_route("https://img.example.com/pic.jpg", "image", is_nav=False)
            asyncio.run(price_fetcher._abort_heavy_resources(img_route, host_ssrf_cache=cache))
            img_route.abort.assert_awaited_once()
            img_route.continue_.assert_not_awaited()
            pub_mock.assert_not_called()

            script_a = _make_route("https://cdn.example.com/a.js", "script", is_nav=False)
            asyncio.run(price_fetcher._abort_heavy_resources(script_a, host_ssrf_cache=cache))
            script_a.continue_.assert_awaited_once()
            script_a.abort.assert_not_awaited()

            script_b = _make_route("https://cdn.example.com/b.js", "script", is_nav=False)
            asyncio.run(price_fetcher._abort_heavy_resources(script_b, host_ssrf_cache=cache))
            script_b.continue_.assert_awaited_once()
            script_b.abort.assert_not_awaited()

            pub_mock.assert_called_once_with("https://cdn.example.com/a.js")
            self.assertIn(("cdn.example.com", 443), cache)

    def test_fetch_via_api_anything_blocks_ssrf_before_subprocess(self) -> None:
        with mock.patch.object(
            price_fetcher.asyncio,
            "create_subprocess_exec",
            new=mock.AsyncMock(),
        ) as subproc_mock:
            res = asyncio.run(price_fetcher.fetch_via_api_anything("http://127.0.0.1/secret"))

        self.assertIsNone(res)
        subproc_mock.assert_not_called()


class TestTelegramNotifier(unittest.TestCase):
    def test_format_price_alert_message_escape_json_and_callback_limit(self) -> None:
        long_id = "çok-uzun-ürün-kimliği-ğüşiöç-" * 4
        item = {
            "id": long_id,
            "product": 'Ürün <script>alert("xss")</script> & Pro',
            "last_checked_price_try": 1200.0,
            "target_price_try": 1000.0,
            "trusted_url": "https://example.com/p",
        }
        fetched = {
            "url": "https://example.com/p",
            "price_try": 950.0,
            "store": "Satıcı <A&B>",
            "seller_score": 8.4,
            "shipping_note": "Kargo <Ücretsiz>",
        }
        eval_result = {
            "trigger_type": "target_price",
            "price_try": 950.0,
            "drop_pct": 20.83,
        }

        text, buttons = telegram_notifier.format_price_alert_message(
            item=item,
            fetched=fetched,
            eval_result=eval_result,
        )

        # HTML escaping
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt; &amp; Pro", text)
        self.assertIn("Satıcı &lt;A&amp;B&gt;", text)
        self.assertIn("⚠️ Satıcı Puanı Düşük (8.4/10)", text)
        self.assertIn("Kargo &lt;Ücretsiz&gt;", text)

        # JSON serializable buttons & UTF-8 <= 64 byte callback_data
        serialized = json.dumps(buttons, ensure_ascii=False)
        self.assertTrue(serialized)
        callback_buttons = [
            btn for row in buttons for btn in row if "callback_data" in btn
        ]
        self.assertEqual(len(callback_buttons), 3)
        for btn in callback_buttons:
            cb_bytes = btn["callback_data"].encode("utf-8")
            self.assertLessEqual(len(cb_bytes), 64)

    def test_format_status_summary(self) -> None:
        empty_msg = telegram_notifier.format_status_summary([])
        self.assertIn("boş", empty_msg)

        watchlist = [
            {
                "id": "urun-1",
                "product": "A & B <Test>",
                "last_checked_price_try": 900.0,
                "target_price_try": 1000.0,
                "status": "izleniyor",
                "active": True,
            },
            {
                "id": "urun-2",
                "product": "Duraklatılmış Ürün",
                "last_checked_price_try": None,
                "target_price_try": 500.0,
                "status": "duraklatıldı",
                "active": False,
            },
        ]
        summary = telegram_notifier.format_status_summary(watchlist)
        self.assertIn("Takip Listesi (2 ürün)", summary)
        self.assertIn("🟢 <b>1. A &amp; B &lt;Test&gt;</b>", summary)
        self.assertIn("✅ Hedefin", summary)
        self.assertIn("⏸️ <b>2. Duraklatılmış Ürün</b>", summary)
        self.assertIn("Henüz taranmadı", summary)

    def test_mask_bot_token_redacts_secret(self) -> None:
        masked = telegram_notifier._mask_bot_token(
            "Error at https://api.telegram.org/bot123456:ABC-xyz_99/sendMessage"
        )
        self.assertIn("bot***", masked)
        self.assertNotIn("123456:ABC-xyz_99", masked)
        self.assertEqual(
            masked,
            "Error at https://api.telegram.org/bot***/sendMessage",
        )

    def test_format_price_alert_message_shipping_try_and_free_shipping(self) -> None:
        item = {
            "id": "u-ship",
            "product": "Kargo Test Ürünü",
            "last_checked_price_try": 1200.0,
            "target_price_try": 1100.0,
            "trusted_url": "https://example.com/ship",
        }
        fetched = {
            "url": "https://example.com/ship",
            "price_try": 1000.0,
            "store": "Örnek Mağaza",
            "seller_score": 9.5,
        }

        text_paid, _ = telegram_notifier.format_price_alert_message(
            item=item,
            fetched=fetched,
            eval_result={"trigger_type": "target_price", "price_try": 1050.0, "shipping_try": 50.0},
        )
        self.assertIn("fiyata dahil", text_paid)
        self.assertIn("50,00 TL", text_paid)

        text_free, _ = telegram_notifier.format_price_alert_message(
            item=item,
            fetched=fetched,
            eval_result={"trigger_type": "target_price", "price_try": 1000.0, "shipping_try": 0.0},
        )
        self.assertIn("Ücretsiz Kargo", text_free)


class TestChartGenerator(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.history_path = self.data_dir / "history.csv"
        self.external_history_path = self.data_dir / "external_history.csv"

        self.patcher = mock.patch.multiple(
            chart_generator.storage,
            DATA_DIR=self.data_dir,
            HISTORY_CSV_PATH=self.history_path,
            EXTERNAL_HISTORY_CSV_PATH=self.external_history_path,
        )
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp_dir.cleanup()

    def _require_chart_libs(self) -> None:
        try:
            import matplotlib  # noqa: F401
            import pandas  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"matplotlib/pandas kurulu değil: {exc}")

    def test_generate_product_chart_dual_layer_and_ext_diff_pct(self) -> None:
        self._require_chart_libs()
        product = "Çift Katman Kulaklık"
        with self.history_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["date", "product", "price_try", "list_price_try"],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "date": "2026-01-10",
                    "product": product,
                    "price_try": "1100",
                    "list_price_try": "1500",
                }
            )
            writer.writerow(
                {
                    "date": "2026-01-11",
                    "product": product,
                    "price_try": "1100",
                    "list_price_try": "1500",
                }
            )

        chart_generator.storage.save_external_history(
            product=product,
            source="akakce",
            points=[
                {"date": "2026-01-10", "price_try": 1000.0},
                {"date": "2026-01-11", "price_try": 1000.0},
            ],
        )

        res = chart_generator.generate_product_chart(product, "cift-katman")
        self.assertTrue(res["ok"])
        self.assertIsNotNone(res["path"])
        self.assertTrue(res["path"].exists())
        self.assertTrue(res["has_external_history"])
        self.assertEqual(res["days"], 2)
        self.assertEqual(res["ext_diff_pct"], 10.0)
        self.assertEqual(res["ext_days"], 2)
        self.assertTrue(res["has_list_price"])
        self.assertEqual(res["list_price_try"], 1500.0)

    def test_generate_product_chart_ext_days_and_list_price_try_1200(self) -> None:
        self._require_chart_libs()
        product = "Liste Fiyatlı Kulaklık"
        with self.history_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["date", "product", "price_try", "list_price_try"],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "date": "2026-01-10",
                    "product": product,
                    "price_try": "1000",
                    "list_price_try": "1200",
                }
            )
            writer.writerow(
                {
                    "date": "2026-01-11",
                    "product": product,
                    "price_try": "950",
                    "list_price_try": "1200",
                }
            )

        chart_generator.storage.save_external_history(
            product=product,
            source="akakce",
            points=[
                {"date": "2026-01-10", "price_try": 1000.0},
                {"date": "2026-01-11", "price_try": 980.0},
            ],
        )

        res = chart_generator.generate_product_chart(product, "liste-fiyatli")
        self.assertTrue(res["ok"])
        self.assertEqual(res["ext_days"], 2)
        self.assertTrue(res["has_list_price"])
        self.assertEqual(res["list_price_try"], 1200.0)

    def test_safe_chart_id_matches_price_fetcher_regex(self) -> None:
        samples = ["urun.1", "ürün..1", "--test--", "", None]
        for sample in samples:
            with self.subTest(sample=sample):
                expected = storage.safe_chart_id(sample)
                self.assertEqual(chart_generator._safe_chart_id(sample), expected)
                self.assertEqual(price_fetcher.safe_chart_id(sample), expected)
        self.assertEqual(storage.safe_chart_id("urun.1"), "urun_1")
        self.assertEqual(storage.safe_chart_id("--test--"), "--test--")
        self.assertEqual(storage.safe_chart_id(""), "chart")
        self.assertEqual(storage.safe_chart_id(None), "chart")

    def test_generate_product_chart_external_only(self) -> None:
        self._require_chart_libs()
        product = "Sadece Dış Geçmiş"
        chart_generator.storage.save_external_history(
            product=product,
            source="akakce",
            points=[
                {"date": "2026-02-01", "price_try": 2000.0},
                {"date": "2026-02-02", "price_try": 2100.0},
            ],
        )

        res = chart_generator.generate_product_chart(product, "sadece-dis")
        self.assertTrue(res["ok"])
        self.assertIsNotNone(res["path"])
        self.assertTrue(res["path"].exists())
        self.assertTrue(res["has_external_history"])
        self.assertTrue(res.get("external_only"))
        self.assertIsNone(res["ext_diff_pct"])
        self.assertEqual(res["days"], 2)

    def test_generate_product_chart_ext_snapshot_only(self) -> None:
        self._require_chart_libs()
        charts_dir = self.data_dir / "charts"
        charts_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = charts_dir / "ext_chart_snapshot-only.png"
        snapshot_path.write_bytes(b"\x89PNG\r\n\x1a\n")

        res = chart_generator.generate_product_chart("Snapshot Ürün", "snapshot-only")
        self.assertTrue(res["ok"])
        self.assertIsNone(res["path"])
        self.assertEqual(res["ext_snapshot_path"], snapshot_path)
        self.assertEqual(res["days"], 0)
        self.assertFalse(res["has_external_history"])

    def test_chart_lock_exists(self) -> None:
        self.assertTrue(hasattr(chart_generator, "_chart_lock"))

    def test_load_our_history_reads_csv_sanitized_product_name(self) -> None:
        self._require_chart_libs()
        import numpy as np
        import pandas as pd

        product_name = "-Urun Test"
        chart_generator.storage.append_history_row(
            product=product_name,
            store="Amazon TR",
            price_try=1234.5,
            list_price_try=None,
            store_url="https://example.com/urun-test",
        )
        daily_min, _ = chart_generator._load_our_history(product_name, pd, np)
        self.assertIsNotNone(daily_min)
        self.assertFalse(daily_min.empty)


def _import_bot_module():
    """Import automation/bot.py, stubbing dotenv/telegram if not installed."""
    if "bot" in sys.modules:
        return sys.modules["bot"]

    stubs: dict[str, types.ModuleType] = {}
    try:
        import dotenv  # noqa: F401
    except ImportError:
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda *args, **kwargs: None  # type: ignore[attr-defined]
        stubs["dotenv"] = dotenv_mod

    try:
        import telegram  # noqa: F401
    except ImportError:
        tg_mod = types.ModuleType("telegram")

        class _DummyTgObj:
            def __init__(self, *args, **kwargs) -> None:
                self.args = args
                self.kwargs = kwargs

        for name in (
            "BotCommand",
            "InlineKeyboardButton",
            "InlineKeyboardMarkup",
            "ReplyKeyboardMarkup",
            "Update",
        ):
            setattr(tg_mod, name, _DummyTgObj)

        tg_err = types.ModuleType("telegram.error")
        for name in ("BadRequest", "NetworkError", "TimedOut"):
            setattr(tg_err, name, type(name, (Exception,), {}))

        class _RetryAfter(Exception):
            def __init__(self, retry_after: float = 1) -> None:
                super().__init__(f"RetryAfter({retry_after})")
                self.retry_after = retry_after

        tg_err.RetryAfter = _RetryAfter  # type: ignore[attr-defined]

        class _DummyFilter:
            def __and__(self, other):
                return _DummyFilter()

            def __or__(self, other):
                return _DummyFilter()

            def __invert__(self):
                return _DummyFilter()

        tg_ext = types.ModuleType("telegram.ext")
        for name in (
            "Application",
            "CallbackQueryHandler",
            "CommandHandler",
            "ContextTypes",
            "MessageHandler",
        ):
            setattr(tg_ext, name, object)
        tg_ext.ConversationHandler = types.SimpleNamespace(END=-1)  # type: ignore[attr-defined]
        tg_ext.filters = types.SimpleNamespace(  # type: ignore[attr-defined]
            TEXT=_DummyFilter(),
            COMMAND=_DummyFilter(),
            Regex=lambda *args, **kwargs: _DummyFilter(),
        )

        stubs["telegram"] = tg_mod
        stubs["telegram.error"] = tg_err
        stubs["telegram.ext"] = tg_ext

    if stubs:
        with mock.patch.dict(sys.modules, stubs):
            return importlib.import_module("bot")
    return importlib.import_module("bot")


class TestBotCore(unittest.TestCase):
    def test_send_chart_for_item_snapshot_only_with_none_metrics(self) -> None:
        bot_mod = _import_bot_module()
        with tempfile.TemporaryDirectory() as tmp:
            snapshot_path = Path(tmp) / "ext_chart_snapshot.png"
            snapshot_path.write_bytes(b"\x89PNG\r\n\x1a\n")
            mock_bot = mock.AsyncMock()
            item = {"id": "snap-1", "product": "Snapshot Ürün"}

            with mock.patch.object(
                bot_mod.chart_generator,
                "generate_product_chart",
                return_value={
                    "ok": True,
                    "path": None,
                    "ext_snapshot_path": str(snapshot_path),
                    "current": None,
                    "min": None,
                    "max": None,
                    "median": None,
                },
            ):
                result = asyncio.run(bot_mod._send_chart_for_item(12345, item, mock_bot))

            self.assertIsNone(result)
            self.assertEqual(mock_bot.send_photo.await_count, 1)
            self.assertEqual(mock_bot.send_photo.await_args.kwargs["chat_id"], 12345)

    def test_is_authorized_fail_closed_multi_id_and_group(self) -> None:
        bot_mod = _import_bot_module()

        def make_update(chat_id: int, chat_type: str = "private", user_id: int | None = None):
            return types.SimpleNamespace(
                effective_chat=types.SimpleNamespace(id=chat_id, type=chat_type),
                effective_user=(
                    types.SimpleNamespace(id=user_id) if user_id is not None else None
                ),
            )

        self.assertFalse(bot_mod._is_authorized(make_update(222), ""))
        self.assertTrue(bot_mod._is_authorized(make_update(222), "111, 222"))
        self.assertFalse(bot_mod._is_authorized(make_update(333), "111, 222"))

        group_allowed = "-100999"
        self.assertTrue(
            bot_mod._is_authorized(
                make_update(-100999, chat_type="group", user_id=999),
                group_allowed,
                allowed_user_ids="999",
            )
        )
        self.assertFalse(
            bot_mod._is_authorized(
                make_update(-100999, chat_type="group", user_id=888),
                group_allowed,
                allowed_user_ids="999",
            )
        )
        self.assertFalse(
            bot_mod._is_authorized(
                make_update(-100999, chat_type="group", user_id=None),
                group_allowed,
                allowed_user_ids="999",
            )
        )

    def test_corrupt_json_backups_for_watchlist_and_pending_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            watchlist_path = data_dir / "watchlist.json"
            pending_path = data_dir / "pending_alerts.json"
            watchlist_path.write_text("{corrupt-json", encoding="utf-8")
            pending_path.write_text("[corrupt-json", encoding="utf-8")

            with mock.patch.multiple(
                storage,
                DATA_DIR=data_dir,
                WATCHLIST_PATH=watchlist_path,
                PENDING_ALERTS_PATH=pending_path,
            ):
                with self.assertRaises(RuntimeError):
                    storage.load_watchlist()
                self.assertTrue(list(data_dir.glob("watchlist.json.corrupt.*")))

                pending = storage.load_pending_alerts()
                self.assertEqual(pending, [])
                self.assertTrue(list(data_dir.glob("pending_alerts.json.corrupt.*")))

    def test_dockerignore_excludes_secrets_and_data(self) -> None:
        dockerignore_path = AUTOMATION_DIR / ".dockerignore"
        self.assertTrue(dockerignore_path.exists())
        lines = {
            line.strip()
            for line in dockerignore_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        for required in (".env", ".env.*", "!.env.example", "data/"):
            self.assertIn(required, lines)

    def test_run_scan_cycle_skips_when_scan_lock_held(self) -> None:
        bot_mod = _import_bot_module()

        async def _run_while_locked():
            async with bot_mod._scan_lock:
                return await bot_mod.run_scan_cycle(mock.AsyncMock(), "12345")

        res = asyncio.run(_run_while_locked())
        self.assertTrue(res.get("skipped"))

    def test_validate_public_http_url_ssrf_protection(self) -> None:
        bot_mod = _import_bot_module()
        for blocked_url in (
            "http://127.0.0.1/admin",
            "http://localhost:8080",
            "http://169.254.169.254/latest",
            "ftp://example.com",
            "https://example.com:99999",
            "http://127.0.0.1\\@google.com/",
            "http://user:pass@93.184.216.34/",
        ):
            ok, _ = bot_mod.validate_public_http_url(blocked_url)
            self.assertFalse(ok, msg=f"Beklenen False ama True döndü: {blocked_url}")

        ok_public, err_public = bot_mod.validate_public_http_url("https://93.184.216.34/product")
        self.assertTrue(ok_public, msg=f"Beklenen True ama False döndü: {err_public}")

    def test_callback_router_single_part_wiz_does_not_raise_index_error(self) -> None:
        bot_mod = _import_bot_module()
        query = types.SimpleNamespace(data="wiz", answer=mock.AsyncMock())
        update = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
            callback_query=query,
        )
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            user_data={},
        )

        res = asyncio.run(bot_mod.callback_router(update, context))
        self.assertIsNone(res)
        self.assertEqual(query.answer.await_count, 1)

    def test_dockerfile_and_compose_security_and_playwright_env(self) -> None:
        dockerfile_text = (AUTOMATION_DIR / "Dockerfile").read_text(encoding="utf-8")
        compose_text = (AUTOMATION_DIR / "docker-compose.yml").read_text(encoding="utf-8")

        self.assertIn("USER botuser", dockerfile_text)
        self.assertIn("PLAYWRIGHT_BROWSERS_PATH=/ms-playwright", dockerfile_text)
        self.assertIn("PLAYWRIGHT_BROWSERS_PATH=/ms-playwright", compose_text)
        self.assertIn("satinalirken_data:/app/data", compose_text)

    def test_run_scan_cycle_handles_out_of_stock_without_type_error(self) -> None:
        bot_mod = _import_bot_module()
        watchlist_data = {
            "watchlist": [
                {
                    "id": "u1",
                    "product": "Örnek Ürün",
                    "url": "https://example.com/u1",
                    "active": True,
                    "target_price_try": 1000.0,
                }
            ]
        }
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "u1",
                    "ok": True,
                    "in_stock": False,
                    "out_of_stock": True,
                    "price_try": None,
                }
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value=watchlist_data),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(bot_mod.storage, "update_watch_items_status") as update_mock,
        ):
            res = asyncio.run(bot_mod.run_scan_cycle(mock.AsyncMock(), "12345"))

        self.assertEqual(res["scanned"], 1)
        self.assertEqual(res["errors"], 0)
        self.assertEqual(update_mock.call_count, 1)
        updates_arg = update_mock.call_args.args[0]
        self.assertIn("u1", updates_arg)
        self.assertEqual(updates_arg["u1"]["status"], "stok dışı")

    def test_corrupt_watchlist_runtime_error_handled_in_command_and_callback(self) -> None:
        bot_mod = _import_bot_module()
        msg = types.SimpleNamespace(reply_text=mock.AsyncMock())
        cmd_update = types.SimpleNamespace(
            effective_message=msg,
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
        )
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            user_data={},
            bot=mock.AsyncMock(),
        )

        query_msg = types.SimpleNamespace(reply_text=mock.AsyncMock())
        query = types.SimpleNamespace(
            data="act:list",
            answer=mock.AsyncMock(),
            edit_message_text=mock.AsyncMock(),
            message=query_msg,
        )
        cb_update = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
            callback_query=query,
        )

        with (
            mock.patch.object(
                bot_mod.storage,
                "load_watchlist",
                side_effect=RuntimeError("watchlist.json bozuk"),
            ),
            mock.patch.object(bot_mod, "_is_authorized", return_value=True),
        ):
            asyncio.run(bot_mod.cmd_durum(cmd_update, context))
            asyncio.run(bot_mod.callback_router(cb_update, context))

        self.assertEqual(msg.reply_text.await_count, 1)
        self.assertEqual(msg.reply_text.await_args.args[0], bot_mod.CORRUPT_WATCHLIST_MSG)

        sent_cb_texts = [
            call.args[0] for call in query_msg.reply_text.await_args_list if call.args
        ] + [
            call.args[0] for call in query.edit_message_text.await_args_list if call.args
        ]
        self.assertIn(bot_mod.CORRUPT_WATCHLIST_MSG, sent_cb_texts)

    def test_scheduled_scan_callback_handles_corrupt_watchlist_runtime_error(self) -> None:
        bot_mod = _import_bot_module()
        mock_bot = mock.AsyncMock()
        context = types.SimpleNamespace(
            bot=mock_bot,
            bot_data={"allowed_chat_id": "12345"},
        )
        with mock.patch.object(
            bot_mod,
            "run_scan_cycle",
            side_effect=RuntimeError("watchlist.json bozuk"),
        ):
            asyncio.run(bot_mod.scheduled_scan_callback(context))

        self.assertEqual(mock_bot.send_message.await_count, 1)
        self.assertEqual(mock_bot.send_message.await_args.kwargs["chat_id"], "12345")
        self.assertEqual(
            mock_bot.send_message.await_args.kwargs["text"],
            bot_mod.CORRUPT_WATCHLIST_MSG,
        )

    def test_validate_public_http_url_cgnat_and_ipv4_mapped(self) -> None:
        bot_mod = _import_bot_module()
        for blocked_url in (
            "http://100.64.0.1/test",
            "http://[::ffff:127.0.0.1]/",
        ):
            ok, reason = bot_mod.validate_public_http_url(blocked_url)
            self.assertFalse(ok, msg=f"Beklenen False ama True döndü: {blocked_url} ({reason})")

    def test_run_scan_cycle_shipping_try_data_flow(self) -> None:
        bot_mod = _import_bot_module()
        item = {
            "id": "u1",
            "product": "Kargo Akışı Ürünü",
            "url": "https://example.com/u1",
            "active": True,
            "target_price_try": 500.0,
        }
        watchlist_data = {"watchlist": [item]}
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "u1",
                    "ok": True,
                    "in_stock": True,
                    "price_try": 1000.0,
                    "shipping_try": 50.0,
                    "store": "Test Mağaza",
                }
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value=watchlist_data),
            mock.patch.object(bot_mod.storage, "get_watch_item", return_value=item),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(bot_mod.storage, "append_history_row") as history_mock,
            mock.patch.object(
                bot_mod.storage,
                "get_12m_percentile",
                return_value={"days_of_data": 0, "percentile": None},
            ),
            mock.patch.object(bot_mod.storage, "update_watch_items_status") as update_mock,
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            res = asyncio.run(bot_mod.run_scan_cycle(mock.AsyncMock(), "12345"))

        self.assertEqual(res["scanned"], 1)
        self.assertEqual(res["errors"], 0)
        history_mock.assert_called_once()
        self.assertEqual(history_mock.call_args.kwargs["price_try"], 1050.0)
        self.assertEqual(history_mock.call_args.kwargs["shipping_try"], 50.0)

        update_mock.assert_called_once()
        updates_arg = update_mock.call_args.args[0]
        self.assertIn("u1", updates_arg)
        self.assertEqual(updates_arg["u1"]["last_checked_price_try"], 1050.0)
        self.assertEqual(updates_arg["u1"]["last_shipping_try"], 50.0)

    def test_run_scan_cycle_normal_hours_sends_alert(self) -> None:
        bot_mod = _import_bot_module()
        item = {
            "id": "u1",
            "product": "Alarm Ürünü",
            "url": "https://example.com/u1",
            "active": True,
            "target_price_try": 1000.0,
        }
        mock_bot = mock.AsyncMock()
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "u1",
                    "ok": True,
                    "in_stock": True,
                    "price_try": 900.0,
                    "shipping_try": 0.0,
                    "store": "Test Mağaza",
                }
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value={"watchlist": [item]}),
            mock.patch.object(bot_mod.storage, "get_watch_item", return_value=item),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(bot_mod.storage, "append_history_row"),
            mock.patch.object(
                bot_mod.storage,
                "get_12m_percentile",
                return_value={"days_of_data": 0, "percentile": None},
            ),
            mock.patch.object(
                bot_mod.alert_evaluator,
                "evaluate_item",
                return_value={
                    "should_alert": True,
                    "trigger_type": "target_price",
                    "price_try": 900.0,
                    "shipping_try": 0.0,
                    "drop_pct": 10.0,
                },
            ),
            mock.patch.object(bot_mod.storage, "update_watch_items_status"),
            mock.patch.object(bot_mod, "_is_quiet_hours", return_value=False),
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            res = asyncio.run(
                bot_mod.run_scan_cycle(
                    mock_bot,
                    "12345",
                    quiet_hours="23:00-08:00",
                    respect_quiet_hours=True,
                )
            )

        self.assertEqual(res["alerts_sent"], 1)
        self.assertEqual(res["alerts_queued"], 0)
        self.assertEqual(mock_bot.send_message.await_count, 1)
        self.assertEqual(mock_bot.send_message.await_args.kwargs["chat_id"], "12345")

    def test_run_scan_cycle_quiet_hours_queues_alert(self) -> None:
        bot_mod = _import_bot_module()
        item = {
            "id": "u1",
            "product": "Sessiz Saat Ürünü",
            "url": "https://example.com/u1",
            "active": True,
            "target_price_try": 1000.0,
        }
        mock_bot = mock.AsyncMock()
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "u1",
                    "ok": True,
                    "in_stock": True,
                    "price_try": 900.0,
                    "shipping_try": 0.0,
                    "store": "Test Mağaza",
                }
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value={"watchlist": [item]}),
            mock.patch.object(bot_mod.storage, "get_watch_item", return_value=item),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(bot_mod.storage, "save_pending_alerts") as save_pending_mock,
            mock.patch.object(bot_mod.storage, "append_history_row"),
            mock.patch.object(
                bot_mod.storage,
                "get_12m_percentile",
                return_value={"days_of_data": 0, "percentile": None},
            ),
            mock.patch.object(
                bot_mod.alert_evaluator,
                "evaluate_item",
                return_value={
                    "should_alert": True,
                    "trigger_type": "target_price",
                    "price_try": 900.0,
                    "shipping_try": 0.0,
                    "drop_pct": 10.0,
                },
            ),
            mock.patch.object(bot_mod.storage, "update_watch_items_status"),
            mock.patch.object(bot_mod, "_is_quiet_hours", return_value=True),
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            res = asyncio.run(
                bot_mod.run_scan_cycle(
                    mock_bot,
                    "12345",
                    quiet_hours="23:00-08:00",
                    respect_quiet_hours=True,
                )
            )

        self.assertEqual(res["alerts_sent"], 0)
        self.assertEqual(res["alerts_queued"], 1)
        self.assertEqual(mock_bot.send_message.await_count, 0)
        save_pending_mock.assert_called_once()
        queued = save_pending_mock.call_args.args[0]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["item_id"], "u1")

    def test_flush_pending_alerts_partial_network_error(self) -> None:
        bot_mod = _import_bot_module()
        pending = [
            {"item_id": "u1", "text": "Alarm 1", "url": "https://example.com/1"},
            {"item_id": "u2", "text": "Alarm 2", "url": "https://example.com/2"},
        ]
        mock_bot = mock.AsyncMock()
        mock_bot.send_message.side_effect = [None, bot_mod.NetworkError("bağlantı koptu")]

        with (
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=pending),
            mock.patch.object(bot_mod.storage, "save_pending_alerts") as save_pending_mock,
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            sent = asyncio.run(bot_mod.flush_pending_alerts(mock_bot, "12345"))

        self.assertEqual(sent, 1)
        save_pending_mock.assert_called_once_with([pending[1]])

    def test_commands_ekle_sil_hedef_happy_path(self) -> None:
        bot_mod = _import_bot_module()
        msg = types.SimpleNamespace(reply_text=mock.AsyncMock())
        update = types.SimpleNamespace(
            effective_message=msg,
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
        )

        # /ekle
        ctx_ekle = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            args=["https://93.184.216.34/p", "2350", "Örnek", "Ürün"],
        )
        with mock.patch.object(
            bot_mod.storage,
            "add_watch_item",
            return_value={"id": "ornek-urun", "product": "Örnek Ürün", "target_price_try": 2350.0},
        ) as add_mock:
            asyncio.run(bot_mod.cmd_ekle(update, ctx_ekle))
        add_mock.assert_called_once_with(
            url="https://93.184.216.34/p",
            target_price=2350.0,
            product_name="Örnek Ürün",
        )
        self.assertIn("Ürün takip listesine eklendi", msg.reply_text.await_args.args[0])

        # /hedef
        ctx_hedef = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            args=["ornek-urun", "2100"],
        )
        with mock.patch.object(
            bot_mod.storage,
            "update_target_price",
            return_value={"id": "ornek-urun", "product": "Örnek Ürün", "target_price_try": 2100.0},
        ) as target_mock:
            asyncio.run(bot_mod.cmd_hedef(update, ctx_hedef))
        target_mock.assert_called_once_with("ornek-urun", 2100.0)
        self.assertIn("Hedef fiyat güncellendi", msg.reply_text.await_args.args[0])

        # /sil
        ctx_sil = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            args=["ornek-urun"],
        )
        with mock.patch.object(bot_mod.storage, "remove_watch_item", return_value=True) as rm_mock:
            asyncio.run(bot_mod.cmd_sil(update, ctx_sil))
        rm_mock.assert_called_once_with("ornek-urun")
        self.assertIn("takip listesinden silindi", msg.reply_text.await_args.args[0])

    def test_callback_router_toggle_bought_snooze_tp90(self) -> None:
        bot_mod = _import_bot_module()
        base_item = {
            "id": "u1",
            "product": "Test Ürün",
            "url": "https://example.com/u1",
            "active": True,
            "last_checked_price_try": 1000.0,
            "target_price_try": 950.0,
            "status": "izleniyor",
        }
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345", "cooldown_hours": 24},
            user_data={},
            bot=mock.AsyncMock(),
        )

        def _make_cb(data: str):
            query_msg = types.SimpleNamespace(reply_text=mock.AsyncMock(), chat_id=12345)
            query = types.SimpleNamespace(
                data=data,
                answer=mock.AsyncMock(),
                edit_message_text=mock.AsyncMock(),
                message=query_msg,
            )
            upd = types.SimpleNamespace(
                effective_chat=types.SimpleNamespace(id=12345, type="private"),
                effective_user=types.SimpleNamespace(id=12345),
                callback_query=query,
            )
            return upd, query, query_msg

        with mock.patch.object(bot_mod.storage, "get_watch_item", return_value=base_item):
            # act:toggle
            upd, query, _ = _make_cb("act:toggle:u1")
            toggled_item = {**base_item, "active": False, "status": "duraklatıldı"}
            with mock.patch.object(
                bot_mod.storage, "toggle_watch_item_active", return_value=toggled_item
            ) as toggle_mock:
                asyncio.run(bot_mod.callback_router(upd, context))
            toggle_mock.assert_called_once_with("u1")
            self.assertEqual(query.edit_message_text.await_count, 1)

            # act:bought
            upd, _, qmsg = _make_cb("act:bought:u1")
            with mock.patch.object(
                bot_mod.storage, "toggle_watch_item_active", return_value=toggled_item
            ) as bought_mock:
                asyncio.run(bot_mod.callback_router(upd, context))
            bought_mock.assert_called_once_with("u1", active=False)
            self.assertIn("alındı olarak işaretlendi", qmsg.reply_text.await_args.args[0])

            # act:snooze
            upd, _, qmsg = _make_cb("act:snooze:u1")
            with mock.patch.object(
                bot_mod.storage, "snooze_watch_item", return_value=base_item
            ) as snooze_mock:
                asyncio.run(bot_mod.callback_router(upd, context))
            snooze_mock.assert_called_once_with("u1")
            self.assertIn("24 saatliğine susturuldu", qmsg.reply_text.await_args.args[0])

            # act:tp90
            upd, query, _ = _make_cb("act:tp90:u1")
            tp90_item = {**base_item, "target_price_try": 900.0}
            with mock.patch.object(
                bot_mod.storage, "update_target_price", return_value=tp90_item
            ) as tp_mock:
                asyncio.run(bot_mod.callback_router(upd, context))
            tp_mock.assert_called_once_with("u1", 900)
            self.assertIn("Hedef güncellendi!", query.edit_message_text.await_args.args[0])

    def test_run_scan_cycle_clears_list_price_below_effective_price_with_shipping(self) -> None:
        bot_mod = _import_bot_module()
        item = {
            "id": "u-ship",
            "product": "Kargo Liste Fiyatı Ürünü",
            "url": "https://example.com/u-ship",
            "active": True,
            "target_price_try": 500.0,
        }
        watchlist_data = {"watchlist": [item]}
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "u-ship",
                    "ok": True,
                    "in_stock": True,
                    "price_try": 980.0,
                    "shipping_try": 49.90,
                    "list_price_try": 1000.0,
                    "store": "Test Mağaza",
                }
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value=watchlist_data),
            mock.patch.object(bot_mod.storage, "get_watch_item", return_value=item),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(bot_mod.storage, "append_history_row") as history_mock,
            mock.patch.object(
                bot_mod.storage,
                "get_12m_percentile",
                return_value={"days_of_data": 0, "percentile": None},
            ),
            mock.patch.object(bot_mod.storage, "update_watch_items_status"),
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            res = asyncio.run(bot_mod.run_scan_cycle(mock.AsyncMock(), "12345"))

        self.assertEqual(res["scanned"], 1)
        self.assertEqual(res["errors"], 0)
        history_mock.assert_called_once()
        self.assertEqual(history_mock.call_args.kwargs["price_try"], 1029.9)
        self.assertIsNone(history_mock.call_args.kwargs["list_price_try"])

    def test_wizard_add_receive_url_includes_shipping_and_handles_edit_error(self) -> None:
        bot_mod = _import_bot_module()
        wait_msg = types.SimpleNamespace(
            edit_text=mock.AsyncMock(
                side_effect=bot_mod.BadRequest("Message to edit not found")
            )
        )
        msg = types.SimpleNamespace(
            text="https://example.com/urun",
            reply_text=mock.AsyncMock(side_effect=[wait_msg, None]),
        )
        update = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
            effective_message=msg,
        )
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            user_data={},
        )
        fetch_mock = mock.AsyncMock(
            return_value={
                "ok": True,
                "title": "Test",
                "price_try": 950.0,
                "shipping_try": 50.0,
            }
        )

        with (
            mock.patch.object(bot_mod, "validate_public_http_url", return_value=(True, "ok")),
            mock.patch.object(bot_mod.price_fetcher, "fetch_product_price", fetch_mock),
        ):
            state = asyncio.run(bot_mod.wizard_add_receive_url(update, context))

        self.assertEqual(state, bot_mod.ADD_WAIT_TARGET)
        wait_msg.edit_text.assert_awaited_once()
        self.assertEqual(msg.reply_text.await_count, 2)
        fallback_text = msg.reply_text.await_args_list[1].args[0]
        self.assertIn("kargo", fallback_text)
        self.assertIn("1,000.00 TL", fallback_text)

    def test_secret_masking_filter_redacts_token_and_proxy(self) -> None:
        bot_mod = _import_bot_module()
        filt = bot_mod._SecretMaskingFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg="token=%s proxy=%s",
            args=("bot123456:ABC-xyz_99", "http://user:pass@proxy:8080"),
            exc_info=None,
        )

        self.assertTrue(filt.filter(record))
        rendered = record.getMessage()
        self.assertNotIn("bot123456:ABC-xyz_99", rendered)
        self.assertNotIn("ABC-xyz_99", rendered)
        self.assertNotIn("user:pass", rendered)
        self.assertIn("bot***", rendered)
        self.assertIn("://***@", rendered)

    def test_wizard_add_receive_url_none_shipping_not_labeled_free(self) -> None:
        bot_mod = _import_bot_module()
        wait_msg = types.SimpleNamespace(edit_text=mock.AsyncMock())
        msg = types.SimpleNamespace(
            text="https://example.com/urun",
            reply_text=mock.AsyncMock(return_value=wait_msg),
        )
        update = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
            effective_message=msg,
        )
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345"},
            user_data={},
        )
        fetch_mock = mock.AsyncMock(
            return_value={
                "ok": True,
                "title": "Test",
                "price_try": 500.0,
                "shipping_try": None,
            }
        )

        with (
            mock.patch.object(bot_mod, "validate_public_http_url", return_value=(True, "ok")),
            mock.patch.object(bot_mod.price_fetcher, "fetch_product_price", fetch_mock),
        ):
            state = asyncio.run(bot_mod.wizard_add_receive_url(update, context))

        self.assertEqual(state, bot_mod.ADD_WAIT_TARGET)
        wait_msg.edit_text.assert_awaited_once()
        edited_text = wait_msg.edit_text.await_args.args[0]
        self.assertNotIn("Ücretsiz Kargo", edited_text)
        self.assertIn("500.00 TL", edited_text)

    def test_run_scan_cycle_isolates_single_item_io_error(self) -> None:
        bot_mod = _import_bot_module()
        item1 = {
            "id": "urun-1",
            "product": "Ürün 1",
            "url": "https://example.com/1",
            "target_price_try": 800.0,
            "active": True,
        }
        item2 = {
            "id": "urun-2",
            "product": "Ürün 2",
            "url": "https://example.com/2",
            "target_price_try": 1500.0,
            "active": True,
        }
        watchlist_data = {"watchlist": [item1, item2]}
        fetch_mock = mock.AsyncMock(
            return_value=[
                {
                    "id": "urun-1",
                    "ok": True,
                    "price_try": 1000.0,
                    "store": "Test Mağaza 1",
                },
                {
                    "id": "urun-2",
                    "ok": True,
                    "price_try": 2000.0,
                    "store": "Test Mağaza 2",
                },
            ]
        )

        with (
            mock.patch.object(bot_mod.storage, "load_watchlist", return_value=watchlist_data),
            mock.patch.object(
                bot_mod.storage,
                "get_watch_item",
                side_effect=lambda iid: {"urun-1": item1, "urun-2": item2}.get(iid),
            ),
            mock.patch.object(bot_mod.price_fetcher, "fetch_all_active", fetch_mock),
            mock.patch.object(bot_mod.storage, "load_pending_alerts", return_value=[]),
            mock.patch.object(
                bot_mod.storage,
                "append_history_row",
                side_effect=[None, OSError("disk dolu")],
            ) as history_mock,
            mock.patch.object(
                bot_mod.storage,
                "get_12m_percentile",
                return_value={"days_of_data": 0, "percentile": None},
            ),
            mock.patch.object(bot_mod.storage, "update_watch_items_status") as status_mock,
            mock.patch.object(bot_mod.asyncio, "sleep", new=mock.AsyncMock()),
        ):
            summary = asyncio.run(bot_mod.run_scan_cycle(mock.AsyncMock(), "12345"))

        self.assertEqual(summary["scanned"], 2)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(history_mock.call_count, 2)
        status_mock.assert_called_once()
        updates = status_mock.call_args.args[0]
        self.assertIn("urun-1", updates)
        self.assertNotIn("urun-2", updates)


class TestByokUserKeysStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.patcher = mock.patch.object(storage, "DATA_DIR", self.data_dir)
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp_dir.cleanup()

    def test_user_gemini_key_crud_lifecycle(self) -> None:
        # Kayıtlı olmayan kullanıcı için None ve False
        self.assertIsNone(storage.get_user_gemini_key("999001"))
        self.assertFalse(storage.delete_user_gemini_key("999001"))

        # Boş anahtar reddedilmeli
        with self.assertRaises(ValueError):
            storage.set_user_gemini_key("12345", "   ")

        # Kaydetme + boşluk temizleme + okuma
        sample_key = "AIzaSyDTestKey1234567890abcdefghij"
        storage.set_user_gemini_key(12345, f"  {sample_key}  ")
        self.assertEqual(storage.get_user_gemini_key("12345"), sample_key)
        self.assertEqual(storage.get_user_gemini_key(12345), sample_key)
        self.assertTrue((self.data_dir / "user_keys.json").exists())

        # Başka kullanıcıyı etkilememeli
        self.assertIsNone(storage.get_user_gemini_key("67890"))

        # Silme işlemi True dönmeli, tekrar silme False dönmeli
        self.assertTrue(storage.delete_user_gemini_key("12345"))
        self.assertIsNone(storage.get_user_gemini_key("12345"))
        self.assertFalse(storage.delete_user_gemini_key("12345"))


class TestAiAnalyst(unittest.TestCase):
    def test_extract_json_object_plain_and_fenced(self) -> None:
        plain = '{"title": "Robot Süpürge", "top3": [{"name": "Model A"}]}'
        parsed_plain = ai_analyst._extract_json_object(plain)
        self.assertEqual(parsed_plain["title"], "Robot Süpürge")

        fenced = (
            "İşte analiz sonucu:\n"
            "```json\n"
            '{"title": "Kulaklık", "models": [{"name": "M1"}], "criteria_labels": ["Ses"]}\n'
            "```\n"
            "Bilgilerinize."
        )
        parsed_fenced = ai_analyst._extract_json_object(fenced)
        self.assertEqual(parsed_fenced["title"], "Kulaklık")
        self.assertEqual(parsed_fenced["criteria_labels"], ["Ses"])

        with self.assertRaises(ValueError):
            ai_analyst._extract_json_object("   ")
        with self.assertRaises(ValueError):
            ai_analyst._extract_json_object("JSON yok burada")

    def test_analyze_product_with_gemini_success(self) -> None:
        payload = {
            "title": "Kahve Makinesi",
            "summary_text": "F/P odaklı öneri.",
            "top3": [{"name": "Model X", "score": 91.5, "price": "4.500 TL"}],
            "models": [{"name": "Model X", "total": 91.5, "price": "4.500 TL"}],
            "criteria_labels": ["Demleme", "Malzeme", "Servis"],
        }
        gemini_resp = {
            "candidates": [
                {"content": {"parts": [{"text": f"```json\n{json.dumps(payload)}\n```"}]}}
            ]
        }
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = json.dumps(gemini_resp).encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with mock.patch.object(urllib.request, "urlopen", return_value=fake_resp) as open_mock:
            res = asyncio.run(
                ai_analyst.analyze_product_with_gemini(
                    "4500 TL kahve makinesi",
                    "AIzaSyValidMockKey1234567890abcdef",
                )
            )

        open_mock.assert_called_once()
        self.assertTrue(res["ok"])
        self.assertIn("top3", res["data"])
        self.assertIn("models", res["data"])
        self.assertIn("criteria_labels", res["data"])
        self.assertEqual(res["data"]["top3"][0]["name"], "Model X")

    def test_analyze_product_with_gemini_http_401_403_and_key_masking(self) -> None:
        secret_key = "AIzaSySecretLeakKey9876543210zyxwvu"
        for status_code in (401, 403):
            err = urllib.error.HTTPError(
                url="https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
                code=status_code,
                msg=f"Unauthorized for key {secret_key}",
                hdrs=None,
                fp=io.BytesIO(f'{{"error": "bad key {secret_key}"}}'.encode("utf-8")),
            )
            with mock.patch.object(urllib.request, "urlopen", side_effect=err):
                res = asyncio.run(ai_analyst.analyze_product_with_gemini("test", secret_key))
            self.assertFalse(res["ok"])
            self.assertTrue(res["invalid_key"])
            self.assertNotIn(secret_key, res["error"])

        # 500 hatasında gövdedeki AIza... anahtarı AIza*** olarak maskelenmeli
        err_500 = urllib.error.HTTPError(
            url="https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
            code=500,
            msg="Internal Error",
            hdrs=None,
            fp=io.BytesIO(f"upstream failed with {secret_key}".encode("utf-8")),
        )
        with mock.patch.object(urllib.request, "urlopen", side_effect=err_500):
            res_500 = asyncio.run(ai_analyst.analyze_product_with_gemini("test", secret_key))
        self.assertFalse(res_500["ok"])
        self.assertFalse(res_500["invalid_key"])
        self.assertNotIn(secret_key, res_500["error"])
        self.assertIn("AIza***", res_500["error"])


class TestHtmlExporter(unittest.TestCase):
    def test_build_analysis_html_report_xss_sanitization_and_copy_fallback(self) -> None:
        xss_script = "<script>alert(1)</script>"
        js_url = "javascript:alert(1)"
        data = {
            "query": f"Test Ürün {xss_script}",
            "category": "Elektronik",
            "summary": f"Özet {xss_script}",
            "top3": [
                {
                    "name": f"Model A {xss_script}",
                    "score": 92.0,
                    "price_try": 12500,
                    "url": js_url,
                    "reason": f"Neden {xss_script}",
                }
            ],
            "models": [
                {
                    "name": f"Model A {xss_script}",
                    "score": 92.0,
                    "price_try": 12500,
                    "url": js_url,
                },
                {
                    "name": "Model B Güvenli",
                    "score": 85.0,
                    "price_try": 9900,
                    "url": "https://example.com/urun-b",
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            out_path = html_exporter.build_analysis_html_report(data, reports_dir=Path(tmp))
            self.assertTrue(out_path.exists())
            self.assertEqual(out_path.suffix, ".html")
            content = out_path.read_text(encoding="utf-8")

        self.assertNotIn(xss_script, content)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", content)
        self.assertNotIn('href="javascript:alert(1)"', content)
        self.assertNotIn("javascript:alert(1)", content)
        self.assertIn('href="https://example.com/urun-b"', content)

        # 3 katmanlı kopyalama fallback kontrolü
        self.assertIn("navigator.clipboard", content)
        self.assertIn("execCommand", content)
        self.assertIn("window.prompt", content)

    def test_build_analysis_html_report_new_fields_and_xss_safety(self) -> None:
        xss = "<script>alert('xss')</script>"
        data = {
            "query": "4K 144Hz monitör 15000 TL altı kesin",
            "category": "monitör",
            "summary": "Canlı doğrulamalı özet",
            "top3": [
                {
                    "name": "Model A",
                    "score": 88.5,
                    "price_try": 14200.0,
                    "url": "https://example.com/model-a",
                    "live_verified": True,
                    "verification_badge": f"✅ Canlı Doğrulandı {xss}",
                    "seller_name": "UcuzSatıcı",
                    "seller_score": 8.4,
                    "seller_warning": f"⚠️ Satıcı Puanı Düşük (8.4/10) {xss}",
                }
            ],
            "models": [
                {
                    "name": "Model A",
                    "total": 88.5,
                    "price_try": 14200.0,
                    "url": "https://example.com/model-a",
                    "live_verified": True,
                    "verification_badge": f"✅ Canlı Doğrulandı {xss}",
                    "seller_name": "UcuzSatıcı",
                    "seller_score": 8.4,
                    "seller_warning": f"⚠️ Satıcı Puanı Düşük (8.4/10) {xss}",
                },
                {
                    "name": "Model Stretch",
                    "total": 94.0,
                    "price_try": 16800.0,
                    "url": "https://example.com/model-stretch",
                    "live_verified": True,
                    "verification_badge": "✅ Canlı Doğrulandı",
                },
            ],
            "stretch_recommendation": {
                "name": f"Model Stretch {xss}",
                "score": 94.0,
                "price_try": 16800.0,
                "over_budget_try": 1800.0,
                "over_budget_pct": 12.0,
                "url": "https://example.com/model-stretch",
                "verification_badge": "✅ Canlı Doğrulandı",
                "note": f"Seviye atlatan üst model {xss}",
            },
            "conflicts": [
                {
                    "type": "price_mismatch",
                    "model": f"Model A {xss}",
                    "message": f"Fiyat farkı tespit edildi {xss}",
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            out_path = html_exporter.build_analysis_html_report(data, reports_dir=Path(tmp))
            content = out_path.read_text(encoding="utf-8")

        self.assertNotIn(xss, content)
        self.assertIn("&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;", content)
        self.assertIn("Ekstra Öneri", content)
        self.assertIn("Model Stretch", content)
        self.assertIn("Canlı Doğrulandı", content)
        self.assertIn("Satıcı Puanı Düşük", content)
        self.assertIn("Fiyat farkı tespit edildi", content)


class TestBotAnalizAndMasking(unittest.TestCase):
    def _make_update(
        self,
        user_id: int = 12345,
        chat_id: int | None = None,
        text: str = "/analiz",
    ) -> tuple[types.SimpleNamespace, types.SimpleNamespace]:
        cid = user_id if chat_id is None else chat_id
        msg = types.SimpleNamespace(
            text=text,
            reply_text=mock.AsyncMock(),
            reply_document=mock.AsyncMock(),
        )
        upd = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=cid, type="private"),
            effective_user=types.SimpleNamespace(id=user_id),
            effective_message=msg,
        )
        return upd, msg

    def test_secret_masking_filter_and_text_redacts_gemini_key(self) -> None:
        bot_mod = _import_bot_module()
        gemini_key = "AIzaSyB1234567890ABCDEFGHIJKLMN"
        masked = bot_mod._mask_sensitive_text(f"x-goog-api-key={gemini_key}")
        self.assertNotIn(gemini_key, masked)
        self.assertIn("AIza***", masked)

        filt = bot_mod._SecretMaskingFilter()
        record = logging.LogRecord(
            name="test.gemini",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Gemini key=%s",
            args=(gemini_key,),
            exc_info=None,
        )
        self.assertTrue(filt.filter(record))
        rendered = record.getMessage()
        self.assertNotIn(gemini_key, rendered)
        self.assertIn("AIza***", rendered)

    def test_cmd_analiz_requests_key_when_missing(self) -> None:
        bot_mod = _import_bot_module()
        upd, msg = self._make_update(user_id=12345, text="/analiz robot süpürge")
        context = types.SimpleNamespace(
            args=["robot", "süpürge"],
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={},
        )

        with mock.patch.object(bot_mod.storage, "get_user_gemini_key", return_value=None):
            state = asyncio.run(bot_mod.cmd_analiz(upd, context))

        self.assertEqual(state, bot_mod.ANALIZ_WAIT_KEY)
        self.assertEqual(context.user_data.get("pending_analiz_query"), "robot süpürge")
        msg.reply_text.assert_awaited_once()
        self.assertIn("Gemini API Anahtarınız Gerekli", msg.reply_text.await_args.args[0])

    def test_cmd_analiz_sends_html_document_when_key_exists(self) -> None:
        bot_mod = _import_bot_module()
        upd, msg = self._make_update(user_id=12345, text="/analiz kahve makinesi")
        context = types.SimpleNamespace(
            args=["kahve", "makinesi"],
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={},
        )

        with tempfile.TemporaryDirectory() as tmp:
            html_file = Path(tmp) / "analiz_raporu.html"
            html_file.write_text("<html><body>OK</body></html>", encoding="utf-8")

            analyze_mock = mock.AsyncMock(
                return_value={
                    "ok": True,
                    "data": {
                        "title": "Kahve Makinesi",
                        "top3": [
                            {
                                "name": "Model K1",
                                "score": 88.0,
                                "price_try": 4500.0,
                                "url": "https://example.com/k1",
                            }
                        ],
                        "models": [
                            {
                                "name": "Model K1",
                                "total": 88.0,
                                "price_try": 4500.0,
                                "url": "https://example.com/k1",
                                "criteria_scores": {"demleme": 9, "malzeme": 8.5},
                            }
                        ],
                    },
                }
            )
            verify_mock = mock.AsyncMock(
                return_value={
                    "https://example.com/k1": {
                        "ok": True,
                        "url": "https://example.com/k1",
                        "price_try": 4500.0,
                        "shipping_try": 0.0,
                        "effective_price_try": 4500.0,
                        "list_price_try": 5000.0,
                        "seller_name": "Resmi Mağaza",
                        "seller_score": 9.8,
                        "seller_warning": None,
                        "in_stock": True,
                    }
                }
            )
            with (
                mock.patch.object(
                    bot_mod.storage,
                    "get_user_gemini_key",
                    return_value="AIzaSyMockUserKey1234567890abcdef",
                ),
                mock.patch.object(
                    bot_mod.ai_analyst,
                    "analyze_product_with_gemini",
                    analyze_mock,
                ),
                mock.patch.object(
                    bot_mod.live_verifier,
                    "verify_candidates_live",
                    verify_mock,
                ),
                mock.patch.object(
                    bot_mod.web_search,
                    "search_with_free_fallback",
                    new=mock.AsyncMock(return_value={"ok": False, "product_results": [], "complaint_results": []}),
                ),
                mock.patch.object(
                    bot_mod.html_exporter,
                    "build_analysis_html_report",
                    return_value=html_file,
                ) as export_mock,
            ):
                # 1. Adım: /analiz -> intake soruları + "⚡ Genel Değerlendir" butonu
                state1 = asyncio.run(bot_mod.cmd_analiz(upd, context))
                self.assertEqual(state1, bot_mod.ANALIZ_WAIT_INTAKE)
                msg.reply_text.assert_awaited_once()
                markup = msg.reply_text.await_args.kwargs.get("reply_markup")
                self.assertIsNotNone(markup)
                rows = getattr(markup, "inline_keyboard", None) or markup.args[0]
                btn = rows[0][0]
                cb_data = getattr(btn, "callback_data", None) or btn.kwargs.get("callback_data")
                self.assertEqual(cb_data, "analiz:skip_intake")

                # 2. Adım: "⚡ Genel Değerlendir" tıklaması -> 3 aşamalı pipeline + HTML belge
                cb_query = types.SimpleNamespace(
                    answer=mock.AsyncMock(),
                    message=msg,
                )
                cb_upd = types.SimpleNamespace(
                    callback_query=cb_query,
                    effective_chat=upd.effective_chat,
                    effective_user=upd.effective_user,
                    effective_message=msg,
                )
                state2 = asyncio.run(bot_mod.wizard_analiz_skip_intake(cb_upd, context))

        self.assertEqual(state2, bot_mod.ConversationHandler.END)
        cb_query.answer.assert_awaited_once()
        analyze_mock.assert_awaited_once()
        verify_mock.assert_awaited_once()
        export_mock.assert_called_once()
        msg.reply_document.assert_awaited_once()
        self.assertEqual(msg.reply_document.await_args.kwargs["filename"], html_file.name)
        sent_texts = [call.args[0] for call in msg.reply_text.await_args_list if call.args]
        self.assertTrue(any("[1/3]" in t for t in sent_texts))
        self.assertTrue(any("[2/3]" in t for t in sent_texts))
        self.assertTrue(any("[3/3]" in t for t in sent_texts))

    def test_public_analiz_allows_stranger_only_for_analiz_not_ekle_or_durum(self) -> None:
        bot_mod = _import_bot_module()
        stranger_id = 999999
        bot_data = {"allowed_chat_id": "12345"}

        with mock.patch.dict(bot_mod.os.environ, {"TELEGRAM_PUBLIC_ANALIZ": "true"}):
            # Yabancı kullanıcı /analiz'e erişebilmeli
            upd_analiz, msg_analiz = self._make_update(user_id=stranger_id, text="/analiz")
            ctx_analiz = types.SimpleNamespace(args=[], bot_data=bot_data, user_data={})
            with mock.patch.object(bot_mod.storage, "get_user_gemini_key", return_value=None):
                state = asyncio.run(bot_mod.cmd_analiz(upd_analiz, ctx_analiz))
            self.assertEqual(state, bot_mod.ANALIZ_WAIT_KEY)
            self.assertNotIn("yetkiniz yok", msg_analiz.reply_text.await_args.args[0])

            # Aynı yabancı kullanıcı /ekle ve /durum komutlarından reddedilmeli
            upd_ekle, msg_ekle = self._make_update(user_id=stranger_id, text="/ekle")
            ctx_ekle = types.SimpleNamespace(args=[], bot_data=bot_data, user_data={})
            asyncio.run(bot_mod.cmd_ekle(upd_ekle, ctx_ekle))
            self.assertIn("yetkiniz yok", msg_ekle.reply_text.await_args.args[0])

            upd_durum, msg_durum = self._make_update(user_id=stranger_id, text="/durum")
            ctx_durum = types.SimpleNamespace(args=[], bot_data=bot_data, user_data={})
            asyncio.run(bot_mod.cmd_durum(upd_durum, ctx_durum))
            self.assertIn("yetkiniz yok", msg_durum.reply_text.await_args.args[0])

    def test_keyless_commands_durum_and_ekle_work_without_gemini_key(self) -> None:
        bot_mod = _import_bot_module()
        bot_data = {"allowed_chat_id": "12345", "public_analiz": False}

        with mock.patch.object(bot_mod.storage, "get_user_gemini_key", return_value=None):
            upd_durum, msg_durum = self._make_update(user_id=12345, text="/durum")
            ctx_durum = types.SimpleNamespace(args=[], bot_data=bot_data, user_data={})
            with mock.patch.object(
                bot_mod.storage,
                "load_watchlist",
                return_value={"watchlist": []},
            ):
                asyncio.run(bot_mod.cmd_durum(upd_durum, ctx_durum))
            msg_durum.reply_text.assert_awaited_once()
            self.assertNotIn("Gemini API", msg_durum.reply_text.await_args.args[0])

            upd_ekle, msg_ekle = self._make_update(user_id=12345, text="/ekle")
            ctx_ekle = types.SimpleNamespace(args=[], bot_data=bot_data, user_data={})
            asyncio.run(bot_mod.cmd_ekle(upd_ekle, ctx_ekle))
            msg_ekle.reply_text.assert_awaited_once()
            self.assertIn("Kullanım", msg_ekle.reply_text.await_args.args[0])


class TestProfileLoader(unittest.TestCase):
    def test_load_all_profiles_reads_yaml_with_weights_and_questions(self) -> None:
        profiles = profile_loader.load_all_profiles()
        self.assertIn("ekran-kartı", profiles)
        self.assertIn("_generic", profiles)
        for name in ("ekran-kartı", "_generic"):
            prof = profiles[name]
            self.assertIsInstance(prof.get("weights"), dict)
            self.assertTrue(len(prof["weights"]) > 0, f"{name} weights boş olmamalı")
            self.assertIsInstance(prof.get("intake_questions"), list)
            self.assertTrue(len(prof["intake_questions"]) > 0, f"{name} intake_questions boş olmamalı")

    def test_select_profile_for_query_gpu_and_unknown_fallback(self) -> None:
        gpu_profile = profile_loader.select_profile_for_query("rtx 4070 ekran kartı")
        self.assertEqual(gpu_profile["category"], "ekran-kartı")

        generic_profile = profile_loader.select_profile_for_query("tamamen bilinmeyen uzay mekiği parçası")
        self.assertEqual(generic_profile["category"], "_generic")

    def test_extract_budget_from_query_ignores_4k_resolution(self) -> None:
        info = profile_loader.extract_budget_from_query("4K 144Hz monitör 15000 TL altı kesin")
        self.assertEqual(info["budget_try"], 15000.0)
        self.assertTrue(info["strict_budget"])


class TestLiveVerifier(unittest.TestCase):
    def test_is_search_url(self) -> None:
        self.assertTrue(live_verifier.is_search_url("https://www.amazon.com.tr/s?q=kulaklik"))
        self.assertTrue(live_verifier.is_search_url("https://www.trendyol.com/sr?q=monitor"))
        self.assertTrue(live_verifier.is_search_url("https://www.hepsiburada.com/ara?q=kahve"))
        self.assertFalse(live_verifier.is_search_url("https://www.amazon.com.tr/dp/B0EXAMPLE123"))

    def test_verify_candidates_live_shipping_low_seller_and_fake_discount(self) -> None:
        url_low_seller = "https://example.com/urun-1"
        url_search = "https://example.com/ara?q=test"

        async def fake_fetch(url: str, item_id: str | None = None) -> dict[str, object]:
            return {
                "ok": True,
                "url": url,
                "title": "Test Monitör",
                "price_try": 10000.0,
                "shipping_try": 150.0,
                "list_price_try": 10150.0,  # <= effective_price_try (10150) -> sahte indirim temizlenmeli
                "store": "UcuzPazar",
                "seller_score": 8.2,
                "in_stock": True,
            }

        with mock.patch.object(live_verifier.price_fetcher, "fetch_product_price", side_effect=fake_fetch):
            results = asyncio.run(
                live_verifier.verify_candidates_live(
                    [url_low_seller, url_search],
                    seller_min_score=9.0,
                )
            )

        self.assertIn(url_low_seller, results)
        res = results[url_low_seller]
        self.assertTrue(res["ok"])
        self.assertEqual(res["effective_price_try"], 10150.0)
        self.assertIsNotNone(res["seller_warning"])
        self.assertIn("8.2/10", res["seller_warning"])
        self.assertIsNone(res["list_price_try"])

        self.assertIn(url_search, results)
        self.assertFalse(results[url_search]["ok"])
        self.assertTrue(results[url_search]["is_search_url"])

    def test_reconcile_analysis_with_live_data_flags_price_mismatch_over_10pct(self) -> None:
        analysis = {
            "top3": [
                {
                    "name": "Model X",
                    "price_try": 10000.0,
                    "url": "https://example.com/model-x",
                }
            ],
            "models": [
                {
                    "name": "Model X",
                    "price_try": 10000.0,
                    "url": "https://example.com/model-x",
                }
            ],
        }
        live_results = {
            "https://example.com/model-x": {
                "ok": True,
                "url": "https://example.com/model-x",
                "price_try": 12000.0,
                "shipping_try": 0.0,
                "effective_price_try": 12000.0,
                "list_price_try": None,
                "seller_name": "Resmi Mağaza",
                "seller_score": 9.6,
                "seller_warning": None,
                "in_stock": True,
            }
        }

        reconciled = live_verifier.reconcile_analysis_with_live_data(analysis, live_results)
        self.assertEqual(reconciled["top3"][0]["price_try"], 12000.0)
        self.assertEqual(reconciled["models"][0]["price_try"], 12000.0)
        self.assertTrue(reconciled["top3"][0]["live_verified"])
        mismatch_conflicts = [c for c in reconciled["conflicts"] if c.get("type") == "price_mismatch"]
        self.assertTrue(len(mismatch_conflicts) >= 1)
        self.assertEqual(mismatch_conflicts[0]["live_price_try"], 12000.0)


class TestAiAnalystScoringAndStretch(unittest.TestCase):
    def test_compute_weighted_scores_deterministic_and_sorted(self) -> None:
        weights = {"performans": 50, "ekran": 30, "malzeme": 20}
        models = [
            {
                "name": "Düşük Model",
                "criteria_scores": {"performans": 6, "ekran": 7, "malzeme": 5},
            },
            {
                "name": "Yüksek Model",
                "criteria_scores": {"performans": 9, "ekran": 8, "malzeme": 9},
            },
        ]
        scored = ai_analyst.compute_weighted_scores(models, weights)
        self.assertEqual(len(scored), 2)
        self.assertEqual(scored[0]["name"], "Yüksek Model")
        self.assertEqual(scored[0]["total"], 87.0)
        self.assertEqual(scored[1]["name"], "Düşük Model")
        self.assertEqual(scored[1]["total"], 61.0)
        self.assertTrue(0.0 <= scored[0]["total"] <= 100.0)

    def test_apply_budget_and_stretch_separates_over_budget_winner(self) -> None:
        data = {
            "models": [
                {"name": "Üst Model", "total": 94.0, "price_try": 17000.0, "url": "https://example.com/ust"},
                {"name": "İyi Bütçe İçi", "total": 86.0, "price_try": 14500.0, "url": "https://example.com/ici1"},
                {"name": "Orta Bütçe İçi", "total": 80.0, "price_try": 13000.0, "url": "https://example.com/ici2"},
                {"name": "Ekonomik Bütçe İçi", "total": 75.0, "price_try": 11000.0, "url": "https://example.com/ici3"},
            ],
            "top3": [],
        }
        res = ai_analyst.apply_budget_and_stretch(
            data,
            budget_try=15000.0,
            strict_budget=True,
            stretch_budget_pct=20.0,
        )
        top3_names = [item["name"] for item in res["top3"]]
        self.assertEqual(top3_names, ["İyi Bütçe İçi", "Orta Bütçe İçi", "Ekonomik Bütçe İçi"])
        self.assertNotIn("Üst Model", top3_names)
        self.assertIn("stretch_recommendation", res)
        self.assertEqual(res["stretch_recommendation"]["name"], "Üst Model")
        self.assertEqual(res["stretch_recommendation"]["over_budget_try"], 2000.0)


class TestStorageSearchConfigAndQuota(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.patcher = mock.patch.object(storage, "DATA_DIR", self.data_dir)
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp_dir.cleanup()

    def test_search_config_crud_and_validation(self) -> None:
        self.assertIsNone(storage.get_user_search_config("111222"))
        self.assertFalse(storage.delete_user_search_config("111222"))

        # Geçersiz provider
        with self.assertRaises(ValueError):
            storage.set_user_search_config("111222", "bing", "key-123")

        # Boş api_key
        with self.assertRaises(ValueError):
            storage.set_user_search_config("111222", "serper", "   ")

        # google_cse için boş cx
        with self.assertRaises(ValueError):
            storage.set_user_search_config("111222", "google_cse", "AIzaGoogleKey123", "")

        # Serper kaydet + oku + sil
        storage.set_user_search_config(111222, "serper", "  serper-secret-key  ")
        cfg = storage.get_user_search_config("111222")
        self.assertEqual(
            cfg,
            {"provider": "serper", "api_key": "serper-secret-key", "cx": ""},
        )
        self.assertTrue(storage.delete_user_search_config("111222"))
        self.assertIsNone(storage.get_user_search_config("111222"))

        # Google CSE kaydet + oku
        storage.set_user_search_config("111222", "google_cse", " gkey-123 ", " cx-456 ")
        cfg_gcse = storage.get_user_search_config(111222)
        self.assertEqual(
            cfg_gcse,
            {"provider": "google_cse", "api_key": "gkey-123", "cx": "cx-456"},
        )

    def test_record_and_get_search_usage_today_google_cse_quota(self) -> None:
        initial = storage.get_search_usage_today("google_cse", scope="user:12345")
        self.assertEqual(initial["used_today"], 0)
        self.assertEqual(initial["daily_limit"], 100)
        self.assertEqual(initial["remaining_today"], 100)

        after_first = storage.record_search_usage("google_cse", queries_used=2, scope="user:12345")
        self.assertEqual(after_first["used_today"], 2)
        self.assertEqual(after_first["total_used"], 2)
        self.assertEqual(after_first["daily_limit"], 100)
        self.assertEqual(after_first["remaining_today"], 98)

        after_second = storage.record_search_usage("google_cse", queries_used=3, scope="user:12345")
        self.assertEqual(after_second["used_today"], 5)
        self.assertEqual(after_second["total_used"], 5)
        self.assertEqual(after_second["remaining_today"], 95)

        snapshot = storage.get_search_usage_today("google_cse", scope="user:12345")
        self.assertEqual(snapshot["used_today"], 5)
        self.assertEqual(snapshot["remaining_today"], 95)


class _MockHttpResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_MockHttpResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class TestWebSearch(unittest.TestCase):
    def test_serper_search_reads_credits_and_filters_search_urls(self) -> None:
        def fake_urlopen(req, timeout=15):
            url = req.full_url
            if url.endswith("/account"):
                return _MockHttpResponse({"credits": 2480})
            body = json.loads(req.data.decode("utf-8"))
            if "sikayetvar" in body.get("q", ""):
                return _MockHttpResponse(
                    {
                        "organic": [
                            {
                                "title": "Model X Şikayet",
                                "link": "https://www.sikayetvar.com/model-x-batarya",
                                "snippet": "Batarya 1 yılda zayıfladı.",
                            },
                            {
                                "title": "Arama Sayfası",
                                "link": "https://www.hepsiburada.com/ara?q=model+x",
                                "snippet": "Arama sonucu",
                            },
                        ]
                    }
                )
            return _MockHttpResponse(
                {
                    "organic": [
                        {
                            "title": "Model X Satış",
                            "link": "https://www.amazon.com.tr/dp/B000MODELX",
                            "snippet": "14.999 TL ücretsiz kargo",
                        },
                        {
                            "title": "Google Arama",
                            "link": "https://www.trendyol.com/sr?q=model+x",
                            "snippet": "Filtrelenmeli",
                        },
                    ]
                }
            )

        with mock.patch.object(web_search.urllib.request, "urlopen", side_effect=fake_urlopen):
            res = asyncio.run(
                web_search.search_product_and_complaints(
                    "Model X süpürge",
                    provider="serper",
                    api_key="serper-test-key",
                )
            )

        self.assertTrue(res["ok"])
        self.assertFalse(res["invalid_key"])
        self.assertEqual(res["provider"], "serper")
        self.assertEqual(res["queries_used"], 2)
        self.assertEqual(res["remaining_credits"], 2480)
        self.assertEqual(
            [item["url"] for item in res["product_results"]],
            ["https://www.amazon.com.tr/dp/B000MODELX"],
        )
        self.assertEqual(
            [item["url"] for item in res["complaint_results"]],
            ["https://www.sikayetvar.com/model-x-batarya"],
        )
        self.assertEqual(
            res["candidate_urls"],
            [
                "https://www.amazon.com.tr/dp/B000MODELX",
                "https://www.sikayetvar.com/model-x-batarya",
            ],
        )

    def test_google_cse_http_400_invalid_key_masks_secrets(self) -> None:
        secret_key = "AIzaSecretGoogleKey987654321"
        secret_cx = "cx-secret-998877"

        def fake_urlopen(req, timeout=15):
            err_body = json.dumps(
                {
                    "error": {
                        "code": 400,
                        "message": f"API key not valid. Please pass a valid API key. key={secret_key}&cx={secret_cx}",
                    }
                }
            ).encode("utf-8")
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=400,
                msg="Bad Request",
                hdrs={},
                fp=io.BytesIO(err_body),
            )

        with mock.patch.object(web_search.urllib.request, "urlopen", side_effect=fake_urlopen):
            res = asyncio.run(
                web_search.search_product_and_complaints(
                    "kahve makinesi",
                    provider="google_cse",
                    api_key=secret_key,
                    cx=secret_cx,
                )
            )

        self.assertFalse(res["ok"])
        self.assertTrue(res["invalid_key"])
        self.assertEqual(res["provider"], "google_cse")
        self.assertTrue(len(res["errors"]) >= 1)
        joined_errors = " ".join(res["errors"])
        self.assertNotIn(secret_key, joined_errors)
        self.assertNotIn(secret_cx, joined_errors)
        self.assertIn("***", joined_errors)


class TestBotSearchKeyAndQuota(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp_dir.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.bot_mod = _import_bot_module()
        self.patcher_top = mock.patch.object(storage, "DATA_DIR", self.data_dir)
        self.patcher_bot = mock.patch.object(self.bot_mod.storage, "DATA_DIR", self.data_dir)
        self.patcher_top.start()
        self.patcher_bot.start()

    def tearDown(self) -> None:
        self.patcher_bot.stop()
        self.patcher_top.stop()
        self.tmp_dir.cleanup()

    def _make_update(
        self,
        user_id: int = 12345,
        text: str = "/searchkey",
    ) -> tuple[types.SimpleNamespace, types.SimpleNamespace]:
        msg = types.SimpleNamespace(
            text=text,
            reply_text=mock.AsyncMock(),
            reply_document=mock.AsyncMock(),
            delete=mock.AsyncMock(),
        )
        upd = types.SimpleNamespace(
            effective_chat=types.SimpleNamespace(id=user_id, type="private"),
            effective_user=types.SimpleNamespace(id=user_id),
            effective_message=msg,
            message=msg,
        )
        return upd, msg

    def test_cmd_searchkey_and_sil_lifecycle(self) -> None:
        bot_mod = self.bot_mod

        # 1 argüman -> serper + ham mesaj silme denemesi
        upd1, msg1 = self._make_update(text="/searchkey serper-abc-123")
        ctx1 = types.SimpleNamespace(
            args=["serper-abc-123"],
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={},
        )
        asyncio.run(bot_mod.cmd_searchkey(upd1, ctx1))
        msg1.delete.assert_awaited_once()
        self.assertEqual(
            bot_mod.storage.get_user_search_config("12345"),
            {"provider": "serper", "api_key": "serper-abc-123", "cx": ""},
        )
        self.assertIn("Serper.dev", msg1.reply_text.await_args.args[0])

        # 2 argüman -> google_cse + ham mesaj silme denemesi
        upd2, msg2 = self._make_update(text="/searchkey gkey-xyz cx-999")
        ctx2 = types.SimpleNamespace(
            args=["gkey-xyz", "cx-999"],
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={},
        )
        asyncio.run(bot_mod.cmd_searchkey(upd2, ctx2))
        msg2.delete.assert_awaited_once()
        self.assertEqual(
            bot_mod.storage.get_user_search_config("12345"),
            {"provider": "google_cse", "api_key": "gkey-xyz", "cx": "cx-999"},
        )
        self.assertIn("Google Custom Search", msg2.reply_text.await_args.args[0])

        # /searchkey_sil -> kaydı siler, tekrar çağrıda bulunamadı döner
        upd3, msg3 = self._make_update(text="/searchkey_sil")
        ctx3 = types.SimpleNamespace(
            args=[],
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={},
        )
        asyncio.run(bot_mod.cmd_searchkey_sil(upd3, ctx3))
        self.assertIsNone(bot_mod.storage.get_user_search_config("12345"))
        self.assertIn("silindi", msg3.reply_text.await_args.args[0])

        upd4, msg4 = self._make_update(text="/searchkey_sil")
        asyncio.run(bot_mod.cmd_searchkey_sil(upd4, ctx3))
        self.assertIn("bulunamadı", msg4.reply_text.await_args.args[0])

    def test_wizard_analiz_skip_intake_uses_search_and_reports_quota(self) -> None:
        bot_mod = self.bot_mod
        bot_mod.storage.set_user_search_config("12345", "google_cse", "gkey-live-1", "cx-live-1")

        msg = types.SimpleNamespace(
            text="skip",
            reply_text=mock.AsyncMock(),
            reply_document=mock.AsyncMock(),
        )
        cb_query = types.SimpleNamespace(
            answer=mock.AsyncMock(),
            message=msg,
        )
        upd = types.SimpleNamespace(
            callback_query=cb_query,
            effective_chat=types.SimpleNamespace(id=12345, type="private"),
            effective_user=types.SimpleNamespace(id=12345),
            effective_message=msg,
        )
        context = types.SimpleNamespace(
            bot_data={"allowed_chat_id": "12345", "public_analiz": False},
            user_data={
                "analiz_query": "dikey süpürge",
                "analiz_profile": {"category": "dikey_supurge", "weights": {"emis": 60, "batarya": 40}},
                "analiz_budget_info": {"budget_try": 15000, "strict_budget": False},
            },
        )

        html_file = self.data_dir / "analiz_raporu.html"
        html_file.write_text("<html><body>Rapor</body></html>", encoding="utf-8")

        fake_search_res = {
            "ok": True,
            "invalid_key": False,
            "provider": "google_cse",
            "product_results": [
                {
                    "title": "Süpürge A",
                    "url": "https://example.com/supurge-a",
                    "snippet": "12.500 TL",
                }
            ],
            "complaint_results": [
                {
                    "title": "Süpürge A Yorum",
                    "url": "https://www.sikayetvar.com/supurge-a",
                    "snippet": "Tetik tuşu hassas",
                }
            ],
            "candidate_urls": ["https://example.com/supurge-a"],
            "queries_used": 2,
            "remaining_credits": None,
            "errors": [],
        }

        analyze_mock = mock.AsyncMock(
            return_value={
                "ok": True,
                "data": {
                    "title": "Dikey Süpürge",
                    "top3": [
                        {
                            "name": "Süpürge A",
                            "price_try": 12500.0,
                            "url": "https://example.com/supurge-a",
                        }
                    ],
                    "models": [
                        {
                            "name": "Süpürge A",
                            "price_try": 12500.0,
                            "url": "https://example.com/supurge-a",
                            "criteria_scores": {"emis": 9, "batarya": 8},
                        }
                    ],
                },
            }
        )
        verify_mock = mock.AsyncMock(
            return_value={
                "https://example.com/supurge-a": {
                    "ok": True,
                    "url": "https://example.com/supurge-a",
                    "price_try": 12500.0,
                    "shipping_try": 0.0,
                    "effective_price_try": 12500.0,
                    "list_price_try": None,
                    "seller_name": "Resmi Mağaza",
                    "seller_score": 9.7,
                    "seller_warning": None,
                    "in_stock": True,
                }
            }
        )

        # ai_analyst._build_prompt içinde search_results bağlamının da işlendiğini doğrula
        prompt_text = ai_analyst._build_prompt(
            "dikey süpürge",
            profile={"category": "dikey_supurge", "weights": {"emis": 60, "batarya": 40}},
            search_results=fake_search_res,
        )
        self.assertIn("Web Arama API Bulguları", prompt_text)
        self.assertIn("https://example.com/supurge-a", prompt_text)

        with (
            mock.patch.object(bot_mod.storage, "get_user_gemini_key", return_value="AIzaGeminiKeyTest1234567890"),
            mock.patch.object(
                bot_mod.web_search,
                "search_product_and_complaints",
                new=mock.AsyncMock(return_value=fake_search_res),
            ) as search_mock,
            mock.patch.object(
                bot_mod.storage,
                "record_search_usage",
                wraps=bot_mod.storage.record_search_usage,
            ) as record_usage_spy,
            mock.patch.object(bot_mod.live_verifier, "verify_candidates_live", new=verify_mock),
            mock.patch.object(bot_mod.ai_analyst, "analyze_product_with_gemini", new=analyze_mock),
            mock.patch.object(bot_mod.html_exporter, "build_analysis_html_report", return_value=html_file),
        ):
            state = asyncio.run(bot_mod.wizard_analiz_skip_intake(upd, context))

        self.assertEqual(state, bot_mod.ConversationHandler.END)
        search_mock.assert_awaited_once()
        record_usage_spy.assert_called_once_with("google_cse", 2, "user:12345")
        self.assertIs(analyze_mock.await_args.kwargs.get("search_results"), fake_search_res)

        sent_texts = [call.args[0] for call in msg.reply_text.await_args_list if call.args]
        summary_msg = sent_texts[-1]
        self.assertIn("Kalan Ücretsiz Hak", summary_msg)
        self.assertIn("Günlük Kalan: ~98/100", summary_msg)


if __name__ == "__main__":
    unittest.main()

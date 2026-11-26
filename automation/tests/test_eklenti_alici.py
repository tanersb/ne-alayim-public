"""Unit tests for .agents/tools/eklenti_alici.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib import error as urllib_error
from urllib import request as urllib_request

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / ".agents" / "tools"
SCRIPTS_DIR = ROOT / "automation" / "scripts"

for _p in (str(TOOLS_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import eklenti_alici  # noqa: E402
import fiyat_gozlem  # noqa: E402
import storage  # noqa: E402


class TestEklentiAliciValidation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.data_dir = self.tmp_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        # Create sample categories
        cat_a = self.data_dir / "buzdolabi"
        cat_a.mkdir()
        (cat_a / "buzdolabi_urunler.json").write_text("{}", encoding="utf-8")

        cat_b = self.data_dir / "kahve-makinesi"
        cat_b.mkdir()
        (cat_b / "fiyat_gozlemleri.jsonl").write_text("", encoding="utf-8")

        # Empty directory without *_urunler.json or fiyat_gozlemleri.jsonl should not appear
        (self.data_dir / "bos-klasor").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_list_categories_filters_valid_dirs(self) -> None:
        cats = eklenti_alici.list_categories(self.data_dir)
        self.assertEqual(cats, ["buzdolabi", "kahve-makinesi"])

    def test_path_traversal_rejected(self) -> None:
        bad_names = [
            "../secret",
            "..\\secret",
            "a/b",
            "a\\b",
            ".",
            "..",
            "",
            "buzdolabi/../etc",
            "Kategori",
            "kat egori",
        ]
        for bad in bad_names:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    eklenti_alici.validate_category(bad, self.data_dir)

    def test_search_url_rejected_in_gozlem_and_takip(self) -> None:
        search_urls = [
            "https://www.trendyol.com/sr?q=kahve+makinesi",
            "https://www.hepsiburada.com/ara?q=buzdolabi",
            "https://www.amazon.com.tr/s?k=supurge",
            "https://www.akakce.com/arama/?q=bosch",
            "https://www.mediamarkt.com.tr/tr/search.html?search?q=tv",
        ]
        for url in search_urls:
            with self.subTest(url=url):
                payload = {
                    "kategori": "buzdolabi",
                    "gozlem": {
                        "urun_id": "bosch-kgn56",
                        "tarih": "2026-11-26",
                        "satici": "Trendyol",
                        "satici_turu": "pazaryeri",
                        "fiyat": 39999.0,
                        "kaynak_url": url,
                        "kanit_turu": "browser",
                    },
                }
                with self.assertRaises(ValueError):
                    eklenti_alici.validate_and_save_observation(payload, self.data_dir)

                with self.assertRaises(ValueError):
                    eklenti_alici.validate_and_add_watch({"url": url})

    def test_valid_observation_appends_schema_compliant_jsonl(self) -> None:
        payload = {
            "kategori": "buzdolabi",
            "gozlem": {
                "urun_id": "bosch-kgn56nwd0n",
                "tarih": "2026-11-26",
                "satici": "Amazon.com.tr",
                "satici_turu": "resmi",
                "satici_puani": 9.8,
                "fiyat": 39977.6,
                "liste_fiyat": 44999.0,
                "kargo": 0,
                "taksit": None,
                "kaynak_url": "https://www.amazon.com.tr/dp/B09EXAMPLE",
                "kanit_turu": "browser",
                "not": "Peşin fiyatına 6 taksit",
            },
        }
        res = eklenti_alici.validate_and_save_observation(payload, self.data_dir)
        self.assertTrue(res["ok"])
        jsonl_path = self.data_dir / "buzdolabi" / "fiyat_gozlemleri.jsonl"
        self.assertTrue(jsonl_path.exists())

        rows = fiyat_gozlem.oku(jsonl_path)
        self.assertEqual(len(rows), 1)
        errors, _ = fiyat_gozlem.dogrula(rows)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["kanit_turu"], "browser")
        self.assertEqual(rows[0]["fiyat"], 39977.6)

    def test_invalid_price_rejected(self) -> None:
        for bad_price in (0, -100, "39999", True, None):
            with self.subTest(bad_price=bad_price):
                payload = {
                    "kategori": "buzdolabi",
                    "gozlem": {
                        "urun_id": "bosch-kgn56",
                        "tarih": "2026-11-26",
                        "satici": "Amazon.com.tr",
                        "satici_turu": "resmi",
                        "fiyat": bad_price,
                        "kaynak_url": "https://www.amazon.com.tr/dp/B09EXAMPLE",
                        "kanit_turu": "browser",
                    },
                }
                with self.assertRaises(ValueError):
                    eklenti_alici.validate_and_save_observation(payload, self.data_dir)


class TestEklentiAliciHTTP(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.data_dir = self.tmp_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "utu-masasi").mkdir()
        (self.data_dir / "utu-masasi" / "utu_urunler.json").write_text("{}", encoding="utf-8")

        self._orig_watchlist = storage.WATCHLIST_PATH
        storage.WATCHLIST_PATH = self.tmp_dir / "watchlist.json"

        self.server = eklenti_alici.create_server(
            host="127.0.0.1",
            port=0,
            data_dir=self.data_dir,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        storage.WATCHLIST_PATH = self._orig_watchlist
        self._tmp.cleanup()

    def test_bind_non_localhost_refused(self) -> None:
        with self.assertRaises(ValueError):
            eklenti_alici.create_server(host="0.0.0.0", port=0, data_dir=self.data_dir)

    def test_cors_allows_chrome_extension_and_blocks_web_origin(self) -> None:
        ext_origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        req = urllib_request.Request(
            f"http://127.0.0.1:{self.port}/kategoriler",
            headers={"Origin": ext_origin},
            method="OPTIONS",
        )
        with urllib_request.urlopen(req, timeout=3) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), ext_origin)

        bad_req = urllib_request.Request(
            f"http://127.0.0.1:{self.port}/kategoriler",
            headers={"Origin": "https://evil.example.com"},
            method="OPTIONS",
        )
        with self.assertRaises(urllib_error.HTTPError) as ctx:
            urllib_request.urlopen(bad_req, timeout=3)
        self.assertEqual(ctx.exception.code, 403)

    def test_http_get_kategoriler_and_post_gozlem_and_takip(self) -> None:
        ext_origin = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
        with urllib_request.urlopen(
            urllib_request.Request(
                f"http://127.0.0.1:{self.port}/kategoriler",
                headers={"Origin": ext_origin},
            ),
            timeout=3,
        ) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), ext_origin)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(body["kategoriler"], ["utu-masasi"])

        # POST /gozlem with path traversal should return 400
        bad_payload = json.dumps({
            "kategori": "../etc",
            "gozlem": {
                "urun_id": "test-urun",
                "satici": "MediaMarkt",
                "satici_turu": "resmi",
                "fiyat": 1500,
                "kaynak_url": "https://www.mediamarkt.com.tr/tr/product/_test-123.html",
            },
        }).encode("utf-8")
        req_bad = urllib_request.Request(
            f"http://127.0.0.1:{self.port}/gozlem",
            data=bad_payload,
            headers={"Content-Type": "application/json", "Origin": ext_origin},
            method="POST",
        )
        with self.assertRaises(urllib_error.HTTPError) as ctx:
            urllib_request.urlopen(req_bad, timeout=3)
        self.assertEqual(ctx.exception.code, 400)

        # POST /takip valid
        takip_payload = json.dumps({
            "url": "https://www.mediamarkt.com.tr/tr/product/_philips-utu-masasi-123.html",
            "product_name": "Philips Ütü Masası",
            "category": "utu-masasi",
        }).encode("utf-8")
        req_takip = urllib_request.Request(
            f"http://127.0.0.1:{self.port}/takip",
            data=takip_payload,
            headers={"Content-Type": "application/json", "Origin": ext_origin},
            method="POST",
        )
        with urllib_request.urlopen(req_takip, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            res = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(res["ok"])
            self.assertEqual(res["item"]["category"], "utu-masasi")

        wl = storage.load_watchlist()
        self.assertEqual(len(wl["watchlist"]), 1)


if __name__ == "__main__":
    unittest.main()

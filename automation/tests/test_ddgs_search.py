"""Unit tests for deedy5/ddgs zero-API-key metasearch fallback in web_search.py."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import web_search  # noqa: E402


class _FakeDDGS:
    def __init__(self, timeout: int = 15) -> None:
        self.timeout = timeout

    def text(self, query: str, region: str = "tr-tr", max_results: int = 8):
        if "şikayet" in query:
            return [
                {
                    "title": "Philips EP3347 Uzun Kullanım - DonanımHaber",
                    "href": "https://forum.donanimhaber.com/philips-ep3347-inceleme--123456",
                    "body": "6 aydır kullanıyorum, LatteGo temizliği çok pratik.",
                }
            ]
        return [
            {
                "title": "Philips EP3347/90 Akakçe",
                "href": "https://www.akakce.com/espresso-makinesi/en-ucuz-philips-3300-serisi-ep3347-90-tam-otomatik-fiyati,501787064.html",
                "body": "En ucuz 15.999 TL.",
            },
            {
                "title": "Arama Sayfası Filtrelenmeli",
                "href": "https://www.hepsiburada.com/ara?q=philips+ep3347",
                "body": "Arama sonucu",
            },
        ]


class TestDdgsWebSearch(unittest.TestCase):
    def test_ddgs_provider_works_without_api_key_and_filters_search_urls(self) -> None:
        with patch("ddgs.DDGS", _FakeDDGS):
            res = asyncio.run(web_search.search_product_and_complaints("Philips EP3347", "ddgs", ""))
        self.assertTrue(res["ok"])
        self.assertFalse(res["invalid_key"])
        self.assertEqual(res["provider"], "ddgs")
        self.assertEqual(len(res["product_results"]), 1)
        self.assertEqual(len(res["complaint_results"]), 1)
        self.assertTrue(all("/ara?" not in u for u in res["candidate_urls"]))

    def test_search_with_free_fallback_uses_ddgs_when_no_key(self) -> None:
        with patch("ddgs.DDGS", _FakeDDGS):
            res = asyncio.run(web_search.search_with_free_fallback("Philips EP3347", provider="serper", api_key=""))
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "ddgs")
        self.assertEqual(len(res["candidate_urls"]), 2)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for sayfa_onbellegi 24h TTL cache in .agents/tools/satinalirken_db.py."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[2] / ".agents" / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import satinalirken_db  # noqa: E402


class TestSayfaOnbellegi(unittest.TestCase):
    def test_save_and_hit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_cache.db"
            url = "https://www.technopat.net/sosyal/konu/ornek-inceleme.123/"
            satinalirken_db.onbellek_kaydet(
                url=url,
                icerik_md="# İnceleme\nMotor sesi düşük, malzeme kalitesi iyi.",
                kaynak="technopat",
                ttl_saat=24,
                db_path=db_path,
            )

            hit = satinalirken_db.onbellek_getir(url, db_path=db_path)
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertEqual(hit["url"], url)
            self.assertEqual(hit["icerik_md"], "# İnceleme\nMotor sesi düşük, malzeme kalitesi iyi.")
            self.assertEqual(hit["kaynak"], "technopat")
            self.assertEqual(hit["ttl_saat"], 24)
            parsed_ts = datetime.fromisoformat(hit["cekilme_ts"])
            self.assertIsNotNone(parsed_ts.tzinfo)

            miss = satinalirken_db.onbellek_getir("https://example.com/yok", db_path=db_path)
            self.assertIsNone(miss)

    def test_expired_ttl_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_cache.db"
            url = "https://forum.donanimhaber.com/eski-baslik"
            satinalirken_db.onbellek_kaydet(
                url=url,
                icerik_md="Eski teknik not",
                kaynak="donanimhaber",
                ttl_saat=24,
                db_path=db_path,
            )

            eski_ts = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    conn.execute(
                        "UPDATE sayfa_onbellegi SET cekilme_ts = ? WHERE url = ?",
                        (eski_ts, url),
                    )
            finally:
                conn.close()

            self.assertIsNone(satinalirken_db.onbellek_getir(url, db_path=db_path))

    def test_overwrite_updates_content_and_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_cache.db"
            url = "https://www.reddit.com/r/BuyItForLife/comments/abc"
            satinalirken_db.onbellek_kaydet(
                url=url,
                icerik_md="İlk sürüm içerik",
                kaynak="reddit",
                ttl_saat=24,
                db_path=db_path,
            )

            eski_ts = (datetime.now(timezone.utc) - timedelta(hours=23)).isoformat()
            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    conn.execute(
                        "UPDATE sayfa_onbellegi SET cekilme_ts = ? WHERE url = ?",
                        (eski_ts, url),
                    )
            finally:
                conn.close()

            satinalirken_db.onbellek_kaydet(
                url=url,
                icerik_md="Güncel sürüm içerik",
                kaynak="reddit-v2",
                ttl_saat=48,
                db_path=db_path,
            )

            hit = satinalirken_db.onbellek_getir(url, db_path=db_path)
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertEqual(hit["icerik_md"], "Güncel sürüm içerik")
            self.assertEqual(hit["kaynak"], "reddit-v2")
            self.assertEqual(hit["ttl_saat"], 48)
            self.assertGreater(
                datetime.fromisoformat(hit["cekilme_ts"]),
                datetime.fromisoformat(eski_ts),
            )

    def test_onbellek_temizle_deletes_only_expired_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_cache.db"
            taze_url = "https://example.com/taze"
            eski_url_1 = "https://example.com/eski-1"
            eski_url_2 = "https://example.com/eski-2"

            satinalirken_db.onbellek_kaydet(taze_url, "Taze içerik", kaynak="forum", ttl_saat=24, db_path=db_path)
            satinalirken_db.onbellek_kaydet(eski_url_1, "Eski 1", kaynak="forum", ttl_saat=24, db_path=db_path)
            satinalirken_db.onbellek_kaydet(eski_url_2, "Eski 2", kaynak="sikayet", ttl_saat=12, db_path=db_path)

            ts_26h = (datetime.now(timezone.utc) - timedelta(hours=26)).isoformat()
            ts_13h = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
            conn = sqlite3.connect(str(db_path))
            try:
                with conn:
                    conn.execute("UPDATE sayfa_onbellegi SET cekilme_ts = ? WHERE url = ?", (ts_26h, eski_url_1))
                    conn.execute("UPDATE sayfa_onbellegi SET cekilme_ts = ? WHERE url = ?", (ts_13h, eski_url_2))
            finally:
                conn.close()

            silinen = satinalirken_db.onbellek_temizle(db_path=db_path)
            self.assertEqual(silinen, 2)

            self.assertIsNotNone(satinalirken_db.onbellek_getir(taze_url, db_path=db_path))
            self.assertIsNone(satinalirken_db.onbellek_getir(eski_url_1, db_path=db_path))
            self.assertIsNone(satinalirken_db.onbellek_getir(eski_url_2, db_path=db_path))

            conn = sqlite3.connect(str(db_path))
            try:
                kalan = conn.execute("SELECT url FROM sayfa_onbellegi").fetchall()
            finally:
                conn.close()
            self.assertEqual([r[0] for r in kalan], [taze_url])


if __name__ == "__main__":
    unittest.main()

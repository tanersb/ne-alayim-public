"""Unit tests for .agents/tools/* V2 tools and DB helpers."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / ".agents" / "tools"
SCRIPTS_DIR = ROOT / "automation" / "scripts"

for _p in (str(TOOLS_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import durum_yonet  # noqa: E402
import eklenti_alici  # noqa: E402
import fiyat_gozlem  # noqa: E402
import satinalirken_db  # noqa: E402
import sepet_kampanya  # noqa: E402
import storage  # noqa: E402
import takip_koprusu  # noqa: E402


def _make_obs(
    urun_id: str = "test-urun",
    tarih: str = "2026-11-01",
    satici: str = "Amazon TR",
    satici_turu: str = "resmi",
    fiyat: float = 1000.0,
    liste_fiyat: float | None = None,
    satici_puani: float | None = 9.5,
    kargo: float | None = 0.0,
    kaynak_url: str = "https://www.amazon.com.tr/dp/B09TEST",
    kanit_turu: str = "browser",
) -> dict:
    return {
        "urun_id": urun_id,
        "tarih": tarih,
        "satici": satici,
        "satici_turu": satici_turu,
        "satici_puani": satici_puani,
        "fiyat": fiyat,
        "liste_fiyat": liste_fiyat,
        "kargo": kargo,
        "taksit": None,
        "kaynak_url": kaynak_url,
        "kanit_turu": kanit_turu,
    }


class TestFiyatGozlem(unittest.TestCase):
    def test_ekle_creates_parent_and_fixes_missing_trailing_newline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jsonl_path = Path(tmp) / "yeni" / "alt" / "fiyat_gozlemleri.jsonl"
            jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            first = _make_obs(tarih="2026-11-10", fiyat=1500.0)
            # Write without trailing newline
            jsonl_path.write_text(json.dumps(first, ensure_ascii=False), encoding="utf-8")

            second = _make_obs(tarih="2026-11-11", satici="Hepsiburada", fiyat=1450.0)
            fiyat_gozlem.ekle(jsonl_path, second)

            rows = fiyat_gozlem.oku(jsonl_path)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["fiyat"], 1500.0)
            self.assertEqual(rows[1]["fiyat"], 1450.0)

            # Also verify mkdir when parent directory does not exist at all
            nested_path = Path(tmp) / "yok" / "klasor" / "gozlemler.jsonl"
            fiyat_gozlem.ekle(nested_path, first)
            self.assertTrue(nested_path.exists())
            self.assertEqual(len(fiyat_gozlem.oku(nested_path)), 1)

    def test_akakce_arama_search_link_rejected(self) -> None:
        bad_urls = [
            "https://www.akakce.com/arama/?q=kahve",
            "https://www.akakce.com/arama/kahve-makinesi",
            "https://akakce.com/arama/",
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                errors, _ = fiyat_gozlem.dogrula([_make_obs(kaynak_url=url)])
                self.assertTrue(any("arama linki" in e for e in errors), errors)

    def test_ozet_14_day_threshold_and_low_seller_score(self) -> None:
        bugun = date(2026, 11, 20)
        # 1 day series
        o1 = fiyat_gozlem.ozet([_make_obs(tarih="2026-11-20", fiyat=1000.0, liste_fiyat=1300.0)], "test-urun", bugun=bugun)
        self.assertIsNotNone(o1)
        self.assertEqual(o1["seri"]["durum"], "Bugün Başladı (1 Günlük)")
        self.assertIn("Doğrulanamadı", o1["sahte_indirim"]["durum"])

        # 5 day series (< 14)
        obs_5 = [_make_obs(tarih=(bugun - timedelta(days=d)).isoformat(), fiyat=1000.0, liste_fiyat=1300.0) for d in range(5)]
        o5 = fiyat_gozlem.ozet(obs_5, "test-urun", bugun=bugun)
        self.assertEqual(o5["seri"]["durum"], "Yetersiz Seri (5 Günlük)")
        self.assertEqual(o5["sahte_indirim"]["durum"], "Doğrulanamadı (5 günlük seri)")

        # 14 day series + low seller score (< 9.0) still included as en_ucuz with warning
        obs_14 = [
            _make_obs(tarih=(bugun - timedelta(days=d)).isoformat(), fiyat=1300.0, liste_fiyat=1300.0)
            for d in range(1, 14)
        ]
        obs_14.append(
            _make_obs(
                tarih=bugun.isoformat(),
                satici="Ucuz Pazar",
                satici_turu="pazaryeri",
                satici_puani=8.4,
                fiyat=950.0,
                liste_fiyat=1300.0,
            )
        )
        o14 = fiyat_gozlem.ozet(obs_14, "test-urun", bugun=bugun)
        self.assertEqual(o14["seri"]["durum"], "DÜŞÜK")
        self.assertEqual(o14["sahte_indirim"]["durum"], "Doğrulandı")
        self.assertEqual(o14["en_ucuz"]["satici"], "Ucuz Pazar")
        self.assertTrue(o14["en_ucuz"]["satici_uyari"])

    def test_cli_ekle_with_taksit_json_and_simple_string(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jsonl_path = Path(tmp) / "gozlem.jsonl"
            rc1 = fiyat_gozlem.main(
                [
                    "ekle",
                    str(jsonl_path),
                    "--urun-id",
                    "urun-1",
                    "--satici",
                    "Amazon TR",
                    "--satici-turu",
                    "resmi",
                    "--fiyat",
                    "2500",
                    "--kaynak-url",
                    "https://www.amazon.com.tr/dp/B01",
                    "--kanit",
                    "browser",
                    "--tarih",
                    "2026-11-20",
                    "--taksit",
                    '[{"banka":"Maximum","taksit_sayisi":6,"vade_farki_try":0}]',
                ]
            )
            self.assertEqual(rc1, 0)

            rc2 = fiyat_gozlem.main(
                [
                    "ekle",
                    str(jsonl_path),
                    "--urun-id",
                    "urun-2",
                    "--satici",
                    "Hepsiburada",
                    "--satici-turu",
                    "yetkili",
                    "--fiyat",
                    "3000",
                    "--kaynak-url",
                    "https://www.hepsiburada.com/urun-p-123",
                    "--kanit",
                    "browser",
                    "--tarih",
                    "2026-11-20",
                    "--taksit",
                    "World 9 taksit",
                ]
            )
            self.assertEqual(rc2, 0)
            rows = fiyat_gozlem.oku(jsonl_path)
            self.assertEqual(rows[0]["taksit"], [{"banka": "Maximum", "taksit_sayisi": 6, "vade_farki_try": 0}])
            self.assertEqual(rows[1]["taksit"], [{"banka": "World", "taksit_sayisi": 9}])


class TestDurumYonet(unittest.TestCase):
    def test_mkdir_and_tamam_autoclears_bekleyen_isler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "nested" / "kahve-makinesi"
            s1 = durum_yonet.guncelle(folder, durum="arastirma", bekleyen=["fiyat topla", "yorum tara"])
            self.assertTrue((folder / "STATE.json").exists())
            self.assertEqual(s1["bekleyen_isler"], ["fiyat topla", "yorum tara"])

            # Transition to tamam without bekleyen -> auto-clears bekleyen_isler
            s2 = durum_yonet.guncelle(folder, durum="tamam", son_cikti="kahve_paneli.html")
            self.assertEqual(s2["durum"], "tamam")
            self.assertEqual(s2["bekleyen_isler"], [])
            self.assertEqual(s2["son_cikti"], "kahve_paneli.html")

            # Explicit CLI --bekleyen keeps explicit items even on tamam
            rc = durum_yonet.main(
                ["guncelle", str(folder), "--durum", "tamam", "--bekleyen", "fatura", "garanti"]
            )
            self.assertEqual(rc, 0)
            s3 = durum_yonet.oku(folder)
            self.assertEqual(s3["bekleyen_isler"], ["fatura", "garanti"])


class TestSepetKampanya(unittest.TestCase):
    def test_multi_campaign_brand_selection_and_expired_handling(self) -> None:
        bugun = date.today()
        gelecek = (bugun + timedelta(days=15)).isoformat()
        gecmis = (bugun - timedelta(days=2)).isoformat()

        payload = {
            "schema_version": 1,
            "kampanyalar": [
                {
                    "id": "normod-eski",
                    "marka": "Normod",
                    "baslik": "Süresi Dolmuş %30",
                    "bitis_tarihi": gecmis,
                    "kademeler": [{"min_tutar_try": 10000, "indirim_pct": 30}],
                },
                {
                    "id": "normod-dusuk",
                    "marka": "Normod",
                    "baslik": "Standart %10",
                    "bitis_tarihi": gelecek,
                    "kademeler": [{"min_tutar_try": 10000, "indirim_pct": 10}],
                },
                {
                    "id": "normod-yuksek",
                    "marka": "Normod",
                    "baslik": "Büyük Sepet %20",
                    "bitis_tarihi": gelecek,
                    "kademeler": [{"min_tutar_try": 10000, "indirim_pct": 20}],
                },
                {
                    "id": "normod-orta",
                    "marka": "Normod",
                    "baslik": "Orta %15",
                    "bitis_tarihi": gelecek,
                    "kademeler": [{"min_tutar_try": 10000, "indirim_pct": 15}],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "kampanyalar.json"
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

            yuklenen = sepet_kampanya.yukle_kampanyalar(p)
            self.assertIn("normod", yuklenen)
            self.assertEqual(yuklenen["normod"]["id"], "normod-yuksek")

            errs, warns = sepet_kampanya.dogrula_kampanyalar(p)
            self.assertEqual(errs, [])
            self.assertTrue(any("süresi doldu" in w for w in warns), warns)


class TestSatinalirkenDB(unittest.TestCase):
    def test_tr_lower_turkish_characters_and_cli_db_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "turkish.db"
            urun_json = Path(tmp) / "urunler.json"
            gozlem_jsonl = Path(tmp) / "fiyat_gozlemleri.jsonl"

            urun_json.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "kategori": "İç Mekan Aydınlatma",
                        "profil": "_generic",
                        "updated_at": "2026-11-20",
                        "urunler": [
                            {
                                "id": "isik-1",
                                "kategori": "İç Mekan Aydınlatma",
                                "marka": "IŞIKÇELİK",
                                "model": "Şişli Güneş Lambası",
                                "specs": {
                                    "malzeme": {"value": "Özel Çelik Gövde"},
                                    "güç_w": {"value": 18},
                                },
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            gozlem_jsonl.write_text(
                json.dumps(
                    _make_obs(
                        urun_id="isik-1",
                        tarih="2026-11-20",
                        satici="İSTANBUL MAĞAZA",
                        fiyat=1250.0,
                    ),
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            res = satinalirken_db.iceri_aktar_json(urun_json, gozlem_jsonl, db_path=db_path)
            self.assertEqual(res["urunler"], 1)

            # Query with lowercase/mixed Turkish characters
            by_brand = satinalirken_db.sorgula(marka="ışıkçelik", db_path=db_path)
            self.assertEqual(len(by_brand), 1)
            self.assertEqual(by_brand[0]["id"], "isik-1")

            by_cat = satinalirken_db.sorgula(kategori="iç mekan aydınlatma", db_path=db_path)
            self.assertEqual(len(by_cat), 1)

            by_spec = satinalirken_db.sorgula(ozellik_ara="özel çelik", db_path=db_path)
            self.assertEqual(len(by_spec), 1)

            by_model = satinalirken_db.sorgula(ozellik_ara="şişli güneş", db_path=db_path)
            self.assertEqual(len(by_model), 1)

            # Test --db on subcommand and onbellek-temizle subcommand
            satinalirken_db.onbellek_kaydet("https://example.com/old", "eski", ttl_saat=0, db_path=db_path)
            rc_sorgula = satinalirken_db.main(["sorgula", "--marka", "ışıkçelik", "--db", str(db_path)])
            self.assertEqual(rc_sorgula, 0)
            rc_clean = satinalirken_db.main(["onbellek-temizle", "--db", str(db_path)])
            self.assertEqual(rc_clean, 0)


class TestTakipKoprusu(unittest.TestCase):
    def test_url_fallback_and_min_target_floor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "kategori"
            folder.mkdir()
            (folder / "panel_config.json").write_text(
                json.dumps(
                    {
                        "urunler_file": "urunler.json",
                        "gozlemler_file": "fiyat_gozlemleri.jsonl",
                        "picks": [{"id": "ucuz-kalem"}, {"id": "kombo-set"}],
                    }
                ),
                encoding="utf-8",
            )
            (folder / "urunler.json").write_text(
                json.dumps(
                    {
                        "kategori": "aksesuar",
                        "urunler": [
                            {"id": "ucuz-kalem", "marka": "Mini", "model": "Kablo Tutucu"},
                            {
                                "id": "kombo-set",
                                "marka": "Set",
                                "model": "Masa Seti",
                                "linkler": [{"etiket": "Parça 1", "url": "https://example.com/parca-1"}],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            (folder / "fiyat_gozlemleri.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            _make_obs(
                                urun_id="ucuz-kalem",
                                tarih="2026-11-20",
                                fiyat=4.0,
                                kaynak_url="https://example.com/ucuz-kalem",
                            )
                        ),
                        json.dumps(
                            _make_obs(
                                urun_id="kombo-set",
                                tarih="2026-11-20",
                                fiyat=500.0,
                                kaynak_url=None,
                                kanit_turu="kullanici_foto",
                            )
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            orig_wl = storage.WATCHLIST_PATH
            storage.WATCHLIST_PATH = Path(tmp) / "watchlist.json"
            try:
                res = takip_koprusu.takibe_al(folder)
                self.assertEqual(len(res["eklenen"]), 2)
                wl = storage.load_watchlist()["watchlist"]
                by_name = {x["product"]: x for x in wl}
                self.assertEqual(by_name["Mini Kablo Tutucu"]["target_price_try"], 1.0)
                self.assertEqual(by_name["Mini Kablo Tutucu"]["trusted_url"], "https://example.com/ucuz-kalem")
                self.assertEqual(by_name["Set Masa Seti"]["trusted_url"], "https://example.com/parca-1")
            finally:
                storage.WATCHLIST_PATH = orig_wl


class TestEklentiAliciSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.data_dir = self.tmp_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._orig_watchlist = storage.WATCHLIST_PATH
        storage.WATCHLIST_PATH = self.tmp_dir / "watchlist.json"

        self.server = eklenti_alici.create_server(host="127.0.0.1", port=0, data_dir=self.data_dir)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        storage.WATCHLIST_PATH = self._orig_watchlist
        self._tmp.cleanup()

    def test_host_header_dns_rebinding_rejected(self) -> None:
        for bad_host in (f"evil.com:{self.port}", f"127.0.0.1.evil.com:{self.port}", "localhost.attacker"):
            with self.subTest(bad_host=bad_host):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
                try:
                    conn.putrequest("GET", "/kategoriler", skip_host=True)
                    conn.putheader("Host", bad_host)
                    conn.endheaders()
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 403)
                finally:
                    conn.close()

        # localhost:<port> must succeed
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.putrequest("GET", "/kategoriler", skip_host=True)
            conn.putheader("Host", f"localhost:{self.port}")
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
        finally:
            conn.close()

    def test_takip_rejects_invalid_category(self) -> None:
        for bad_cat in ("../etc", "Bad Cat", "a/b"):
            with self.subTest(bad_cat=bad_cat):
                with self.assertRaises(ValueError):
                    eklenti_alici.validate_and_add_watch(
                        {
                            "url": "https://www.amazon.com.tr/dp/B09TEST",
                            "product_name": "Test Ürün",
                            "category": bad_cat,
                        }
                    )


if __name__ == "__main__":
    unittest.main()

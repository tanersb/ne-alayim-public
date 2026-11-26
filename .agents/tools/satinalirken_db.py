#!/usr/bin/env python3
"""
SatınAlırken — Ortak SQLite depolama ve sorgulama katmanı (data/satinalirken.db).

Tek dosya, taşınabilir, sıfır dış bağımlılıklı (yalnızca stdlib sqlite3) veri katmanı:
  - urunler: ortak çekirdek alanlar (id, kategori, marka, model, url, gorsel, puan, ...)
  - specs: kategoriye özel ölçü/özellikler (anahtar-değer + not + kaynak + güven)
  - fiyat_gozlemleri: tarihli, satıcılı, kanıtlı fiyat serisi
  - rehberler: kategori rehber tabloları

CLI Kullanımı:
  python .agents/tools/satinalirken_db.py ice-aktar <urunler.json> [fiyat_gozlemleri.jsonl]
  python .agents/tools/satinalirken_db.py watchlist-aktar <watchlist.json>
  python .agents/tools/satinalirken_db.py sorgula [--kategori K] [--max-fiyat N] [--ozellik Q] [--marka M]
  python .agents/tools/satinalirken_db.py csv-aktar <cikti.csv> [--kategori K] [--max-fiyat N] [--ozellik Q]
  python .agents/tools/satinalirken_db.py ozet
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT / "data" / "satinalirken.db"

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

DDL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS urunler (
    id TEXT PRIMARY KEY,
    kategori TEXT NOT NULL,
    profil TEXT NOT NULL,
    marka TEXT NOT NULL,
    model TEXT NOT NULL,
    url TEXT,
    gorsel_url TEXT,
    gorsel_kaynak TEXT,
    ekleyen TEXT NOT NULL DEFAULT 'Kullanıcı',
    puan REAL,
    dayaniklilik_notu TEXT,
    degerlendirme_json TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS specs (
    urun_id TEXT NOT NULL REFERENCES urunler(id) ON DELETE CASCADE,
    anahtar TEXT NOT NULL,
    deger_text TEXT,
    deger_num REAL,
    not_text TEXT,
    source_url TEXT,
    confidence TEXT,
    PRIMARY KEY (urun_id, anahtar)
);

CREATE TABLE IF NOT EXISTS fiyat_gozlemleri (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    urun_id TEXT NOT NULL REFERENCES urunler(id) ON DELETE CASCADE,
    tarih TEXT NOT NULL,
    satici TEXT NOT NULL,
    satici_turu TEXT NOT NULL,
    satici_puani REAL,
    fiyat REAL NOT NULL,
    liste_fiyat REAL,
    kargo REAL,
    taksit_json TEXT,
    kaynak_url TEXT,
    kanit_turu TEXT NOT NULL,
    not_text TEXT
);

CREATE TABLE IF NOT EXISTS rehberler (
    kategori TEXT NOT NULL,
    anahtar TEXT NOT NULL,
    veri_json TEXT NOT NULL,
    PRIMARY KEY (kategori, anahtar)
);

CREATE TABLE IF NOT EXISTS sayfa_onbellegi (
    url TEXT PRIMARY KEY,
    icerik_md TEXT NOT NULL,
    kaynak TEXT DEFAULT '',
    cekilme_ts TEXT NOT NULL,
    ttl_saat INTEGER NOT NULL DEFAULT 24
);

CREATE INDEX IF NOT EXISTS idx_urunler_kategori ON urunler(kategori);
CREATE INDEX IF NOT EXISTS idx_urunler_marka ON urunler(marka);
CREATE INDEX IF NOT EXISTS idx_specs_anahtar ON specs(anahtar);
CREATE INDEX IF NOT EXISTS idx_gozlem_urun_tarih ON fiyat_gozlemleri(urun_id, tarih DESC);
"""


def db_yolu_sec(db_path: str | Path | None = None) -> Path:
    if db_path:
        return Path(db_path)
    env_path = os.environ.get("SATINALIRKEN_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def _tr_lower(val: Any) -> str | None:
    if val is None:
        return None
    return str(val).replace("İ", "i").replace("I", "ı").lower().replace("i\u0307", "i")


def baglan(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Veritabanına bağlanır, TR_LOWER fonksiyonunu kaydeder ve şemayı (yoksa) oluşturur."""
    path = db_yolu_sec(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.create_function("TR_LOWER", 1, _tr_lower)
    conn.executescript(DDL)
    return conn


def _sanitize_csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _gozlem_var_mi(conn: sqlite3.Connection, g: dict[str, Any]) -> int | None:
    row = conn.execute(
        """
        SELECT id, fiyat FROM fiyat_gozlemleri
        WHERE urun_id = ? AND substr(tarih, 1, 10) = ? AND TR_LOWER(satici) = TR_LOWER(?)
        ORDER BY id DESC LIMIT 1
        """,
        (g["urun_id"], g["tarih"][:10], g["satici"]),
    ).fetchone()
    return (row["id"], row["fiyat"]) if row else None


def gozlem_ekle(conn: sqlite3.Connection, g: dict[str, Any], guncelle_dusukse: bool = True) -> str:
    """Tek fiyat gözlemini ekler. Aynı gün/satıcıda daha düşük fiyat gelirse günceller."""
    mevcut = _gozlem_var_mi(conn, g)
    taksit_str = json.dumps(g["taksit"], ensure_ascii=False) if g.get("taksit") else None
    if mevcut:
        gid, eski_fiyat = mevcut
        if guncelle_dusukse and float(g["fiyat"]) < float(eski_fiyat):
            conn.execute(
                """
                UPDATE fiyat_gozlemleri
                SET fiyat = ?, liste_fiyat = COALESCE(?, liste_fiyat),
                    kargo = COALESCE(?, kargo), taksit_json = COALESCE(?, taksit_json),
                    kaynak_url = COALESCE(?, kaynak_url), kanit_turu = ?,
                    not_text = COALESCE(?, not_text), tarih = ?
                WHERE id = ?
                """,
                (
                    float(g["fiyat"]),
                    g.get("liste_fiyat"),
                    g.get("kargo"),
                    taksit_str,
                    g.get("kaynak_url"),
                    g["kanit_turu"],
                    g.get("not"),
                    g["tarih"],
                    gid,
                ),
            )
            return "updated"
        return "skipped"

    conn.execute(
        """
        INSERT INTO fiyat_gozlemleri (
            urun_id, tarih, satici, satici_turu, satici_puani,
            fiyat, liste_fiyat, kargo, taksit_json, kaynak_url, kanit_turu, not_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            g["urun_id"],
            g["tarih"],
            g["satici"],
            g["satici_turu"],
            g.get("satici_puani"),
            float(g["fiyat"]),
            g.get("liste_fiyat"),
            g.get("kargo"),
            taksit_str,
            g.get("kaynak_url"),
            g["kanit_turu"],
            g.get("not"),
        ),
    )
    return "inserted"


def iceri_aktar_json(
    urunler_json_path: str | Path,
    gozlemler_jsonl_path: str | Path | None = None,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    """Ortak şemadaki urunler.json ve yanındaki fiyat_gozlemleri.jsonl dosyasını SQLite'a aktarır."""
    upath = Path(urunler_json_path)
    data = json.loads(upath.read_text(encoding="utf-8"))
    if gozlemler_jsonl_path is None:
        aday = upath.with_name("fiyat_gozlemleri.jsonl")
        if aday.exists():
            gozlemler_jsonl_path = aday

    urun_say, spec_say, gozlem_ek, gozlem_gunc = 0, 0, 0, 0
    with contextlib.closing(baglan(db_path)) as conn, conn:
        for u in data["urunler"]:
            gorsel = u.get("gorsel") or {}
            ev = u.get("degerlendirme") or {}
            conn.execute(
                """
                INSERT INTO urunler (
                    id, kategori, profil, marka, model, url,
                    gorsel_url, gorsel_kaynak, ekleyen, puan,
                    dayaniklilik_notu, degerlendirme_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kategori = excluded.kategori,
                    profil = excluded.profil,
                    marka = excluded.marka,
                    model = excluded.model,
                    url = excluded.url,
                    gorsel_url = excluded.gorsel_url,
                    gorsel_kaynak = excluded.gorsel_kaynak,
                    ekleyen = excluded.ekleyen,
                    puan = excluded.puan,
                    dayaniklilik_notu = excluded.dayaniklilik_notu,
                    degerlendirme_json = excluded.degerlendirme_json,
                    updated_at = excluded.updated_at
                """,
                (
                    u["id"],
                    u["kategori"],
                    data["profil"],
                    u["marka"],
                    u["model"],
                    u.get("url"),
                    gorsel.get("url"),
                    gorsel.get("kaynak"),
                    u.get("ekleyen", "Kullanıcı"),
                    u.get("puan"),
                    ev.get("dayaniklilik_notu"),
                    json.dumps(ev, ensure_ascii=False) if ev else None,
                    data["updated_at"],
                ),
            )
            urun_say += 1

            conn.execute("DELETE FROM specs WHERE urun_id = ?", (u["id"],))
            for anahtar, hucre in u["specs"].items():
                val = hucre.get("value")
                deger_num = float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None
                deger_text = None if val is None else str(val)
                conn.execute(
                    """
                    INSERT INTO specs (urun_id, anahtar, deger_text, deger_num, not_text, source_url, confidence)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["id"],
                        anahtar,
                        deger_text,
                        deger_num,
                        hucre.get("note"),
                        hucre.get("source_url"),
                        hucre.get("confidence"),
                    ),
                )
                spec_say += 1

        for anahtar, val in (data.get("rehber") or {}).items():
            conn.execute(
                """
                INSERT INTO rehberler (kategori, anahtar, veri_json)
                VALUES (?, ?, ?)
                ON CONFLICT(kategori, anahtar) DO UPDATE SET veri_json = excluded.veri_json
                """,
                (data["kategori"], anahtar, json.dumps(val, ensure_ascii=False)),
            )

        if gozlemler_jsonl_path and Path(gozlemler_jsonl_path).exists():
            for line in Path(gozlemler_jsonl_path).read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                g = json.loads(line)
                res = gozlem_ekle(conn, g)
                if res == "inserted":
                    gozlem_ek += 1
                elif res == "updated":
                    gozlem_gunc += 1
        conn.commit()
    return {"urunler": urun_say, "specs": spec_say, "gozlem_eklenen": gozlem_ek, "gozlem_guncellenen": gozlem_gunc}


def iceri_aktar_watchlist(watchlist_json_path: str | Path, db_path: str | Path | None = None) -> dict[str, int]:
    """automation/data/watchlist.json içindeki izlenen ürünleri ve son fiyatlarını SQLite'a ekler."""
    wdata = json.loads(Path(watchlist_json_path).read_text(encoding="utf-8"))
    items = wdata.get("watchlist", [])
    updated_at = wdata.get("updated_at") or date.today().isoformat()
    urun_say, gozlem_ek = 0, 0

    with contextlib.closing(baglan(db_path)) as conn, conn:
        for item in items:
            uid = item["id"]
            product = item.get("product") or uid
            brand = product.split()[0] if product.split() else "Bilinmiyor"
            kategori = item.get("category") or "genel"
            url = item.get("trusted_url")
            conn.execute(
                """
                INSERT INTO urunler (
                    id, kategori, profil, marka, model, url,
                    ekleyen, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'Bot', ?)
                ON CONFLICT(id) DO UPDATE SET
                    url = COALESCE(excluded.url, urunler.url),
                    updated_at = excluded.updated_at
                """,
                (uid, kategori, kategori, brand, product, url, updated_at),
            )
            urun_say += 1

            fiyat = item.get("last_checked_price_try")
            if isinstance(fiyat, (int, float)) and fiyat > 0:
                res = gozlem_ekle(
                    conn,
                    {
                        "urun_id": uid,
                        "tarih": updated_at,
                        "satici": "Watchlist Son Kontrol",
                        "satici_turu": "pazaryeri",
                        "satici_puani": None,
                        "fiyat": float(fiyat),
                        "liste_fiyat": None,
                        "kargo": None,
                        "taksit": None,
                        "kaynak_url": url,
                        "kanit_turu": "katalog",
                        "not": "watchlist.json üzerinden aktarıldı",
                    },
                )
                if res == "inserted":
                    gozlem_ek += 1
        conn.commit()
    return {"urunler": urun_say, "gozlem_eklenen": gozlem_ek}


def bot_fiyat_kaydet(
    product: str,
    store: str,
    price_try: float,
    list_price_try: float | None = None,
    store_url: str | None = None,
    source_type: str = "daily_bot",
    shipping_try: float | None = None,
    tarih: str | None = None,
    db_path: str | Path | None = None,
) -> bool:
    """
    automation/scripts/storage.py -> append_history_row() tarafından çağrılan köprü.
    Ürün adı eşleşirse ilgili urun_id'ye yazar; yoksa bot-<slug> ürünü oluşturup fiyat gözlemini kaydeder.
    """
    clean_product = product.strip()
    if not clean_product or price_try <= 0:
        return False
    tarih_str = tarih or date.today().isoformat()
    kanit_map = {
        "daily_bot": "api",
        "manual_scan": "browser",
        "akakce": "akakce",
        "api_anything": "api",
    }
    kanit = kanit_map.get(source_type, "katalog")

    with contextlib.closing(baglan(db_path)) as conn, conn:
        row = conn.execute(
            "SELECT id FROM urunler WHERE TR_LOWER(model) = TR_LOWER(?) OR TR_LOWER(marka || ' ' || model) = TR_LOWER(?) LIMIT 1",
            (clean_product, clean_product),
        ).fetchone()
        if row:
            uid = row["id"]
        else:
            import re

            slug = re.sub(r"[^a-z0-9]+", "-", clean_product.lower()).strip("-")[:48] or "urun"
            uid = f"bot-{slug}"
            marka = clean_product.split()[0] if clean_product.split() else "Bilinmiyor"
            conn.execute(
                """
                INSERT OR IGNORE INTO urunler (id, kategori, profil, marka, model, url, ekleyen, updated_at)
                VALUES (?, 'bot-takip', '_generic', ?, ?, ?, 'Bot', ?)
                """,
                (uid, marka, clean_product, store_url, tarih_str),
            )

        gozlem_ekle(
            conn,
            {
                "urun_id": uid,
                "tarih": tarih_str,
                "satici": store.strip() or "Bilinmeyen Satıcı",
                "satici_turu": "resmi" if "resmi" in store.lower() else "pazaryeri",
                "satici_puani": None,
                "fiyat": float(price_try),
                "liste_fiyat": float(list_price_try) if list_price_try else None,
                "kargo": float(shipping_try) if shipping_try is not None else None,
                "taksit": None,
                "kaynak_url": store_url or None,
                "kanit_turu": kanit,
                "not": f"bot source_type={source_type}",
            },
        )
        conn.commit()
    return True


def sorgula(
    kategori: str | None = None,
    max_fiyat: float | None = None,
    min_puan: float | None = None,
    marka: str | None = None,
    ozellik_ara: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """
    Tüm kategorilerde ürün + en güncel en ucuz fiyat + eşleşen özellikler üzerinden SQL sorgusu.
    Örn: sorgula(max_fiyat=60000, ozellik_ara="masif")
    """
    sql = """
    WITH son_satici AS (
        SELECT g.*,
               ROW_NUMBER() OVER (PARTITION BY g.urun_id, TR_LOWER(g.satici) ORDER BY g.tarih DESC, g.id DESC) AS rn
        FROM fiyat_gozlemleri g
    ),
    en_ucuz AS (
        SELECT urun_id,
               MIN(fiyat + COALESCE(kargo, 0)) AS en_ucuz_toplam,
               MAX(tarih) AS son_fiyat_tarihi
        FROM son_satici
        WHERE rn = 1
        GROUP BY urun_id
    )
    SELECT u.id, u.kategori, u.marka, u.model, u.puan, u.url,
           e.en_ucuz_toplam, e.son_fiyat_tarihi,
           (SELECT satici FROM son_satici s
            WHERE s.urun_id = u.id AND s.rn = 1
            ORDER BY (s.fiyat + COALESCE(s.kargo, 0)) ASC LIMIT 1) AS en_ucuz_satici
    FROM urunler u
    LEFT JOIN en_ucuz e ON e.urun_id = u.id
    WHERE 1=1
    """
    params: list[Any] = []
    if kategori:
        sql += " AND TR_LOWER(u.kategori) = TR_LOWER(?)"
        params.append(kategori)
    if marka:
        sql += " AND TR_LOWER(u.marka) = TR_LOWER(?)"
        params.append(marka)
    if min_puan is not None:
        sql += " AND u.puan >= ?"
        params.append(min_puan)
    if max_fiyat is not None:
        sql += " AND e.en_ucuz_toplam IS NOT NULL AND e.en_ucuz_toplam <= ?"
        params.append(max_fiyat)
    if ozellik_ara:
        like = f"%{_tr_lower(ozellik_ara)}%"
        sql += """
        AND (
            TR_LOWER(u.model) LIKE ?
            OR TR_LOWER(COALESCE(u.dayaniklilik_notu, '')) LIKE ?
            OR EXISTS (
                SELECT 1 FROM specs sp
                WHERE sp.urun_id = u.id
                  AND (TR_LOWER(COALESCE(sp.deger_text, '')) LIKE ? OR TR_LOWER(sp.anahtar) LIKE ?)
            )
        )
        """
        params.extend([like, like, like, like])

    sql += " ORDER BY COALESCE(u.puan, 0) DESC, COALESCE(e.en_ucuz_toplam, 999999999) ASC"

    with contextlib.closing(baglan(db_path)) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def csv_aktar(
    out_csv_path: str | Path,
    kategori: str | None = None,
    max_fiyat: float | None = None,
    ozellik_ara: str | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Sorgu sonucunu CSV Injection korumalı olarak CSV dosyasına yazar."""
    sonuclar = sorgula(kategori=kategori, max_fiyat=max_fiyat, ozellik_ara=ozellik_ara, db_path=db_path)
    cols = ["id", "kategori", "marka", "model", "puan", "en_ucuz_toplam", "en_ucuz_satici", "son_fiyat_tarihi", "url"]
    out = Path(out_csv_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        for r in sonuclar:
            writer.writerow({k: _sanitize_csv_cell(r.get(k)) for k in cols})
    return len(sonuclar)


def ozet_istatistik(db_path: str | Path | None = None) -> dict[str, Any]:
    with contextlib.closing(baglan(db_path)) as conn:
        kats = [
            dict(r)
            for r in conn.execute(
                "SELECT kategori, COUNT(*) AS urun_sayisi FROM urunler GROUP BY kategori ORDER BY urun_sayisi DESC"
            ).fetchall()
        ]
        spec_cnt = conn.execute("SELECT COUNT(*) FROM specs").fetchone()[0]
        obs_cnt = conn.execute("SELECT COUNT(*) FROM fiyat_gozlemleri").fetchone()[0]
        return {"kategoriler": kats, "toplam_spec": spec_cnt, "toplam_gozlem": obs_cnt}


def _onbellek_suresi_doldu_mu(cekilme_ts: str, ttl_saat: int, simdi: datetime) -> bool:
    """UTC ISO zaman damgasının TTL süresini aşıp aşmadığını denetler."""
    if ttl_saat <= 0:
        return True
    try:
        ts_norm = cekilme_ts.strip()
        if ts_norm.endswith("Z"):
            ts_norm = ts_norm[:-1] + "+00:00"
        cekilme_dt = datetime.fromisoformat(ts_norm)
        if cekilme_dt.tzinfo is None:
            cekilme_dt = cekilme_dt.replace(tzinfo=timezone.utc)
        else:
            cekilme_dt = cekilme_dt.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError):
        return True
    return simdi >= cekilme_dt + timedelta(hours=ttl_saat)


def onbellek_kaydet(
    url: str,
    icerik_md: str,
    kaynak: str = "",
    ttl_saat: int = 24,
    db_path: Path | None = None,
) -> None:
    """Forum/inceleme/teknik sayfa metnini 24 saatlik (varsayılan) TTL ile önbelleğe yazar."""
    cekilme_ts = datetime.now(timezone.utc).isoformat()
    with contextlib.closing(baglan(db_path)) as conn, conn:
        conn.execute(
            """
            INSERT INTO sayfa_onbellegi (url, icerik_md, kaynak, cekilme_ts, ttl_saat)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                icerik_md = excluded.icerik_md,
                kaynak = excluded.kaynak,
                cekilme_ts = excluded.cekilme_ts,
                ttl_saat = excluded.ttl_saat
            """,
            (url, icerik_md, kaynak, cekilme_ts, int(ttl_saat)),
        )


def onbellek_getir(url: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """URL önbellekte varsa ve TTL süresi dolmamışsa sözlük döndürür; yoksa veya süresi dolmuşsa None."""
    simdi = datetime.now(timezone.utc)
    with contextlib.closing(baglan(db_path)) as conn:
        row = conn.execute(
            """
            SELECT url, icerik_md, kaynak, cekilme_ts, ttl_saat
            FROM sayfa_onbellegi
            WHERE url = ?
            """,
            (url,),
        ).fetchone()

    if row is None:
        return None
    if _onbellek_suresi_doldu_mu(row["cekilme_ts"], int(row["ttl_saat"]), simdi):
        return None
    return {
        "url": row["url"],
        "icerik_md": row["icerik_md"],
        "kaynak": row["kaynak"],
        "cekilme_ts": row["cekilme_ts"],
        "ttl_saat": int(row["ttl_saat"]),
    }


def onbellek_temizle(db_path: Path | None = None) -> int:
    """TTL süresi dolmuş önbellek satırlarını siler ve silinen satır sayısını döndürür."""
    simdi = datetime.now(timezone.utc)
    with contextlib.closing(baglan(db_path)) as conn:
        rows = conn.execute("SELECT url, cekilme_ts, ttl_saat FROM sayfa_onbellegi").fetchall()
        silinecekler = [
            (r["url"],)
            for r in rows
            if _onbellek_suresi_doldu_mu(r["cekilme_ts"], int(r["ttl_saat"]), simdi)
        ]
        if not silinecekler:
            return 0
        with conn:
            conn.executemany("DELETE FROM sayfa_onbellegi WHERE url = ?", silinecekler)
        return len(silinecekler)


def main(argv: list[str]) -> int:
    db_parent = argparse.ArgumentParser(add_help=False)
    db_parent.add_argument(
        "--db",
        default=argparse.SUPPRESS,
        help="Özel SQLite dosya yolu (varsayılan: data/satinalirken.db)",
    )

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=None, help="Özel SQLite dosya yolu (varsayılan: data/satinalirken.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ice-aktar", parents=[db_parent])
    p.add_argument("urunler_json")
    p.add_argument("gozlemler_jsonl", nargs="?")

    p = sub.add_parser("watchlist-aktar", parents=[db_parent])
    p.add_argument("watchlist_json")

    p = sub.add_parser("sorgula", parents=[db_parent])
    p.add_argument("--kategori")
    p.add_argument("--max-fiyat", type=float)
    p.add_argument("--min-puan", type=float)
    p.add_argument("--marka")
    p.add_argument("--ozellik")

    p = sub.add_parser("csv-aktar", parents=[db_parent])
    p.add_argument("cikti_csv")
    p.add_argument("--kategori")
    p.add_argument("--max-fiyat", type=float)
    p.add_argument("--ozellik")

    sub.add_parser("ozet", parents=[db_parent])
    sub.add_parser("onbellek-temizle", parents=[db_parent])

    args = ap.parse_args(argv)
    if args.cmd == "ice-aktar":
        res = iceri_aktar_json(args.urunler_json, args.gozlemler_jsonl, db_path=args.db)
        print("İçe aktarıldı:", json.dumps(res, ensure_ascii=False))
    elif args.cmd == "watchlist-aktar":
        res = iceri_aktar_watchlist(args.watchlist_json, db_path=args.db)
        print("Watchlist aktarıldı:", json.dumps(res, ensure_ascii=False))
    elif args.cmd == "sorgula":
        rows = sorgula(
            kategori=args.kategori,
            max_fiyat=args.max_fiyat,
            min_puan=args.min_puan,
            marka=args.marka,
            ozellik_ara=args.ozellik,
            db_path=args.db,
        )
        print(f"Bulunan: {len(rows)} ürün")
        for r in rows:
            fiyat = f"{int(round(r['en_ucuz_toplam'])):,} TL".replace(",", ".") if r["en_ucuz_toplam"] else "veri yok"
            print(f" - [{r['kategori']}] {r['marka']} {r['model']} | {fiyat} ({r['en_ucuz_satici'] or '-'}) | puan={r['puan']}")
    elif args.cmd == "csv-aktar":
        n = csv_aktar(args.cikti_csv, kategori=args.kategori, max_fiyat=args.max_fiyat, ozellik_ara=args.ozellik, db_path=args.db)
        print(f"CSV yazıldı: {args.cikti_csv} ({n} satır)")
    elif args.cmd == "ozet":
        print(json.dumps(ozet_istatistik(db_path=args.db), ensure_ascii=False, indent=2))
    elif args.cmd == "onbellek-temizle":
        silinen = onbellek_temizle(db_path=args.db)
        print(f"Önbellek temizlendi: {silinen} süresi dolmuş kayıt silindi.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

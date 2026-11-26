#!/usr/bin/env python3
"""
SatınAlırken — Araştırma klasöründeki ilk 3 öneriyi tek komutla Telegram takip listesine
(automation/data/watchlist.json) ekleyen köprü.

Kullanım:
    python .agents/tools/takip_koprusu.py data/masa-karsilastirma
    python .agents/tools/takip_koprusu.py data/koltuk-karsilastirma --hedef-oran 0.90
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = Path(__file__).resolve().parent
AUTO_SCRIPTS = ROOT / "automation" / "scripts"

sys.path.insert(0, str(TOOLS_DIR))
sys.path.insert(0, str(AUTO_SCRIPTS))

import fiyat_gozlem as fg  # noqa: E402
import storage  # noqa: E402


def takibe_al(folder: Path, hedef_oran: float = 0.92) -> dict[str, list[str]]:
    cfg = json.loads((folder / "panel_config.json").read_text(encoding="utf-8"))
    raw = json.loads((folder / cfg["urunler_file"]).read_text(encoding="utf-8"))
    gozlemler = fg.oku(folder / cfg.get("gozlemler_file", "fiyat_gozlemleri.jsonl"))
    by_id = {u["id"]: u for u in raw["urunler"]}

    wl_data = storage.load_watchlist()
    mevcut_adlar = {item.get("product", "").casefold() for item in wl_data.get("watchlist", [])}
    mevcut_idler = {item.get("id", "") for item in wl_data.get("watchlist", [])}

    eklenen, atlanan = [], []
    for pk in cfg["picks"]:
        uid = pk["id"]
        u = by_id.get(uid)
        if not u:
            atlanan.append(f"{uid} (ürün bulunamadı)")
            continue
        oz = fg.ozet(gozlemler, uid)
        if not oz:
            atlanan.append(f"{uid} (fiyat gözlemi yok)")
            continue
        ilk_link = next((x.get("url") for x in (u.get("linkler") or []) if isinstance(x, dict) and x.get("url")), None)
        url = oz["en_ucuz"].get("kaynak_url") or u.get("url") or ilk_link
        if not url:
            atlanan.append(f"{uid} (URL yok)")
            continue
        fiyat = oz["en_ucuz"]["toplam"]
        tam_ad = f"{u['marka']} {u['model']}"
        if uid in mevcut_idler or tam_ad.casefold() in mevcut_adlar:
            atlanan.append(f"{uid} (zaten takipte)")
            continue
        hedef = max(1.0, round(fiyat * hedef_oran, -1))  # %8 indirim hedefi, 10 TL'ye yuvarlı; en az 1 TL
        storage.add_watch_item(
            url=url,
            target_price=hedef,
            product_name=tam_ad,
            category=raw["kategori"],
        )
        eklenen.append(f"{tam_ad} (güncel {int(fiyat)} TL -> hedef {int(hedef)} TL)")

    return {"eklenen": eklenen, "atlanan": atlanan}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("klasor", help="Kategori klasörü (örn. data/masa-karsilastirma)")
    ap.add_argument("--hedef-oran", type=float, default=0.92, help="Güncel fiyata göre hedef oranı (varsayılan 0.92 = %8 düşüş)")
    args = ap.parse_args(argv)
    res = takibe_al(Path(args.klasor), hedef_oran=args.hedef_oran)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

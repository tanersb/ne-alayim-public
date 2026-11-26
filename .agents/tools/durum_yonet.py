#!/usr/bin/env python3
"""
SatınAlırken — Kategori oturum durumu (STATE.json) yöneticisi.

Durumlar: intake -> arastirma -> dogrulama -> panel -> tamam

Kullanım:
    python .agents/tools/durum_yonet.py goster data/masa-karsilastirma
    python .agents/tools/durum_yonet.py guncelle data/masa-karsilastirma --durum tamam --cikti masa_karsilastirma_paneli.html
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

DURUMLAR = ("intake", "arastirma", "dogrulama", "panel", "tamam")


def state_yolu(folder: Path) -> Path:
    return Path(folder) / "STATE.json"


def oku(folder: Path) -> dict:
    p = state_yolu(folder)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {
        "kategori": Path(folder).name,
        "durum": "intake",
        "guncellenme": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "bekleyen_isler": [],
        "tamamlananlar": [],
        "son_cikti": None,
    }


def guncelle(
    folder: Path,
    durum: str | None = None,
    bekleyen: list[str] | None = None,
    tamamlanan_ekle: str | None = None,
    son_cikti: str | None = None,
) -> dict:
    klasor = Path(folder)
    klasor.mkdir(parents=True, exist_ok=True)
    s = oku(klasor)
    if durum:
        if durum not in DURUMLAR:
            raise ValueError(f"Geçersiz durum: {durum}. Seçenekler: {DURUMLAR}")
        s["durum"] = durum
        if durum == "tamam" and bekleyen is None:
            s["bekleyen_isler"] = []
    if bekleyen is not None:
        s["bekleyen_isler"] = bekleyen
    if tamamlanan_ekle and tamamlanan_ekle not in s["tamamlananlar"]:
        s["tamamlananlar"].append(tamamlanan_ekle)
    if son_cikti is not None:
        s["son_cikti"] = son_cikti
    s["guncellenme"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    state_yolu(klasor).write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return s


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("goster")
    p.add_argument("klasor")

    p = sub.add_parser("guncelle")
    p.add_argument("klasor")
    p.add_argument("--durum", choices=DURUMLAR)
    p.add_argument("--bekleyen", nargs="*", help="Bekleyen işler listesi")
    p.add_argument("--tamamlanan")
    p.add_argument("--cikti")

    args = ap.parse_args(argv)
    if args.cmd == "goster":
        print(json.dumps(oku(Path(args.klasor)), ensure_ascii=False, indent=2))
    elif args.cmd == "guncelle":
        res = guncelle(
            Path(args.klasor),
            durum=args.durum,
            bekleyen=args.bekleyen,
            tamamlanan_ekle=args.tamamlanan,
            son_cikti=args.cikti,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

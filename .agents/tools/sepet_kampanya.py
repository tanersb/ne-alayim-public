#!/usr/bin/env python3
"""
SatınAlırken — Marka / Sepet Kampanyası ve Toplu Alım Optimizasyon Motoru.

Tekli alım ile farklı kategorilerden (ör. koltuk + masa) aynı markada yapılan
toplu alımların kademeli sepet indirimi, havale indirimi ve sonraki eşik fırsatını hesaplar.

Kullanım:
    python .agents/tools/sepet_kampanya.py hesapla Normod 79240
    python .agents/tools/sepet_kampanya.py paket normod-klem normod-lyno-acilir
    python .agents/tools/sepet_kampanya.py paket --havale normod-klem normod-lyno-acilir
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KAMPANYA_PATH = ROOT / "data" / "kampanyalar.json"
KAMPANYA_SCHEMA_PATH = ROOT / ".agents" / "schema" / "kampanya.schema.json"
TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import satinalirken_db as sdb  # noqa: E402


def dogrula_kampanyalar(path: Path | None = None, uyari_gun: int = 5) -> tuple[list[str], list[str]]:
    """kampanyalar.json dosyasını şema, kademe tutarlılığı ve bitis_tarihi açısından doğrular."""
    p = path or DEFAULT_KAMPANYA_PATH
    if not p.exists():
        return [], [f"{p.name} bulunamadı (kampanya tanımlı değil)"]
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return ["Eksik paket: pip install jsonschema"], []

    errors, warnings = [], []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"Dosya okunamadı: {exc}"], []

    schema = json.loads(KAMPANYA_SCHEMA_PATH.read_text(encoding="utf-8"))
    for err in Draft202012Validator(schema).iter_errors(data):
        where = "/".join(str(x) for x in err.absolute_path) or "(kök)"
        errors.append(f"şema: {where}: {err.message[:140]}")
    if errors:
        return errors, warnings

    bugun = date.today()
    seen_ids = set()
    for k in data.get("kampanyalar", []):
        kid = k["id"]
        if kid in seen_ids:
            errors.append(f"{kid}: kampanya id tekrar ediyor")
        seen_ids.add(kid)

        bitis = k.get("bitis_tarihi")
        if bitis:
            try:
                kalan = (date.fromisoformat(bitis[:10]) - bugun).days
                if kalan < 0:
                    warnings.append(f"{kid} ({k['marka']}): kampanya süresi doldu ({bitis}) — güncellenmeli veya kaldırılmalı")
                elif kalan <= uyari_gun:
                    warnings.append(f"{kid} ({k['marka']}): kampanya {kalan} gün içinde bitiyor ({bitis})")
            except ValueError:
                errors.append(f"{kid}: geçersiz bitis_tarihi '{bitis}'")
        else:
            warnings.append(f"{kid} ({k['marka']}): bitis_tarihi yok (süresiz/belirsiz)")

        for idx, kd in enumerate(k.get("kademeler", []), 1):
            if kd.get("indirim_try") is None and kd.get("indirim_pct") is None:
                errors.append(f"{kid} kademe {idx}: indirim_try veya indirim_pct zorunlu")
    return errors, warnings


def _norm_marka(marka: str) -> str:
    return marka.replace("İ", "i").replace("I", "ı").casefold()


def _kampanya_avantaj_skoru(k: dict[str, Any]) -> tuple[float, float, float]:
    max_pct = 0.0
    max_amt = 0.0
    for kd in k.get("kademeler", []):
        min_t = float(kd.get("min_tutar_try") or 0.0)
        if kd.get("indirim_pct") is not None:
            pct = float(kd["indirim_pct"])
            amt = min_t * pct / 100.0
        elif kd.get("indirim_try") is not None:
            amt = float(kd["indirim_try"])
            pct = (amt / min_t * 100.0) if min_t > 0 else (100.0 if amt > 0 else 0.0)
        else:
            pct, amt = 0.0, 0.0
        max_pct = max(max_pct, pct)
        max_amt = max(max_amt, amt)
    havale = float(k.get("havale_indirim_pct") or 0.0)
    return (max_pct, max_amt, havale)


def yukle_kampanyalar(path: Path | None = None) -> dict[str, dict[str, Any]]:
    p = path or DEFAULT_KAMPANYA_PATH
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    bugun = date.today().isoformat()
    out: dict[str, dict[str, Any]] = {}
    for k in data.get("kampanyalar", []):
        bitis = k.get("bitis_tarihi")
        if bitis and bitis < bugun:
            continue  # Süresi dolmuş kampanyayı otomatik dışla
        key = _norm_marka(k["marka"])
        if key not in out or _kampanya_avantaj_skoru(k) > _kampanya_avantaj_skoru(out[key]):
            out[key] = k
    return out


def _kademe_indirimi(kademe: dict[str, Any], tutar: float) -> float:
    if kademe.get("indirim_try"):
        return float(kademe["indirim_try"])
    if kademe.get("indirim_pct"):
        return round(tutar * float(kademe["indirim_pct"]) / 100.0, 2)
    return 0.0


def sepet_hesapla(
    kampanya: dict[str, Any],
    brut_tutar: float,
    havale: bool = False,
) -> dict[str, Any]:
    """Verilen brüt tutar için aktif kademeyi, indirimi ve bir sonraki eşiği hesaplar."""
    kademeler = sorted(kampanya["kademeler"], key=lambda x: x["min_tutar_try"])
    aktif = None
    sonraki = None
    for idx, k in enumerate(kademeler):
        lo = k["min_tutar_try"]
        hi = k.get("max_tutar_try")
        if brut_tutar >= lo and (hi is None or brut_tutar < hi or (lo == 0 and brut_tutar <= hi)):
            aktif = k
            if idx + 1 < len(kademeler):
                sonraki = kademeler[idx + 1]
            break
    if aktif is None and brut_tutar >= kademeler[-1]["min_tutar_try"]:
        aktif = kademeler[-1]

    sepet_ind = _kademe_indirimi(aktif, brut_tutar) if aktif else 0.0
    ara_tutar = max(0.0, brut_tutar - sepet_ind)

    havale_ind = 0.0
    if havale and kampanya.get("havale_indirim_pct"):
        baz = ara_tutar if kampanya.get("havale_sepetle_birlesir", True) else brut_tutar
        havale_ind = round(baz * float(kampanya["havale_indirim_pct"]) / 100.0, 2)

    net_tutar = max(0.0, round(ara_tutar - havale_ind, 2))

    sonraki_bilgi = None
    if sonraki:
        eksik = round(sonraki["min_tutar_try"] - brut_tutar, 2)
        sonraki_ind = _kademe_indirimi(sonraki, sonraki["min_tutar_try"])
        ek_kazanc = round(sonraki_ind - sepet_ind, 2)
        sonraki_bilgi = {
            "esik_try": sonraki["min_tutar_try"],
            "eksik_try": max(0.0, eksik),
            "yeni_indirim_try": sonraki_ind,
            "ek_indirim_kazanci_try": ek_kazanc,
            "etiket": sonraki.get("etiket", ""),
        }

    return {
        "marka": kampanya["marka"],
        "baslik": kampanya["baslik"],
        "bitis_tarihi": kampanya.get("bitis_tarihi"),
        "brut_try": brut_tutar,
        "aktif_kademe": aktif.get("etiket", "") if aktif else "",
        "sepet_indirimi_try": sepet_ind,
        "havale_indirimi_try": havale_ind,
        "net_try": net_tutar,
        "toplam_tasarruf_try": round(brut_tutar - net_tutar, 2),
        "sonraki_kademe": sonraki_bilgi,
    }


def paket_analiz(urun_idleri: list[str], havale: bool = False, db_path: str | Path | None = None) -> dict[str, Any]:
    """satinalirken.db içinden ürünleri çeker, markaya göre gruplayıp tekli vs toplu sepeti karşılaştırır."""
    kampanyalar = yukle_kampanyalar()
    urunler = sdb.sorgula(db_path=db_path)
    by_id = {u["id"]: u for u in urunler}

    secilenler = []
    eksikler = []
    for uid in urun_idleri:
        if uid not in by_id:
            eksikler.append(uid)
        else:
            secilenler.append(by_id[uid])

    marka_grup: dict[str, list[dict[str, Any]]] = {}
    for u in secilenler:
        marka_grup.setdefault(u["marka"], []).append(u)

    gruplar = []
    toplam_brut, toplam_tekli_net, toplam_paket_net = 0.0, 0.0, 0.0
    for marka, items in marka_grup.items():
        brut = sum(float(x.get("en_ucuz_toplam") or 0) for x in items)
        toplam_brut += brut
        k = kampanyalar.get(_norm_marka(marka))
        if not k or brut <= 0:
            toplam_tekli_net += brut
            toplam_paket_net += brut
            gruplar.append({"marka": marka, "urunler": [x["id"] for x in items], "brut_try": brut, "kampanya": None})
            continue

        # Tekli alımda her ürün ayrı sepet olsaydı ne kadar indirim alırdı?
        tekli_net = sum(sepet_hesapla(k, float(x.get("en_ucuz_toplam") or 0), havale=havale)["net_try"] for x in items)
        paket = sepet_hesapla(k, brut, havale=havale)
        toplam_tekli_net += tekli_net
        toplam_paket_net += paket["net_try"]
        gruplar.append(
            {
                "marka": marka,
                "urunler": [x["id"] for x in items],
                "brut_try": brut,
                "tekli_net_try": round(tekli_net, 2),
                "paket_hesap": paket,
                "birlestirme_ek_kazanci_try": round(tekli_net - paket["net_try"], 2),
            }
        )

    return {
        "eksik_id": eksikler,
        "toplam_brut_try": round(toplam_brut, 2),
        "toplam_tekli_net_try": round(toplam_tekli_net, 2),
        "toplam_paket_net_try": round(toplam_paket_net, 2),
        "toplu_alim_ek_avantaji_try": round(toplam_tekli_net - toplam_paket_net, 2),
        "gruplar": gruplar,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("hesapla")
    p.add_argument("marka")
    p.add_argument("tutar", type=float)
    p.add_argument("--havale", action="store_true")

    p = sub.add_parser("paket")
    p.add_argument("urun_idleri", nargs="+")
    p.add_argument("--havale", action="store_true")
    p.add_argument("--db")

    p = sub.add_parser("dogrula")
    p.add_argument("dosya", nargs="?", help="Varsayılan: data/kampanyalar.json")

    args = ap.parse_args(argv)
    if args.cmd == "dogrula":
        errs, warns = dogrula_kampanyalar(Path(args.dosya) if args.dosya else None)
        print(f"[{'HATA' if errs else 'TAMAM'}] kampanyalar  hata={len(errs)} uyarı={len(warns)}")
        for e in errs:
            print("   x", e)
        for w in warns:
            print("   !", w)
        return 1 if errs else 0
    if args.cmd == "hesapla":
        k = yukle_kampanyalar().get(_norm_marka(args.marka))
        if not k:
            print(f"{args.marka} için aktif kampanya yok.")
            return 1
        print(json.dumps(sepet_hesapla(k, args.tutar, havale=args.havale), ensure_ascii=False, indent=2))
    elif args.cmd == "paket":
        print(json.dumps(paket_analiz(args.urun_idleri, havale=args.havale, db_path=args.db), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

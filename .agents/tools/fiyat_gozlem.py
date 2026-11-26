#!/usr/bin/env python3
"""
SatınAlırken — fiyat gözlemi katmanı.

Kütüphane olarak:
    import fiyat_gozlem as fg
    g = fg.oku("data/masa-karsilastirma/fiyat_gozlemleri.jsonl")
    o = fg.ozet(g, "normod-lyno-acilir")

Komut satırı:
    python .agents/tools/fiyat_gozlem.py dogrula  <jsonl> [urunler.json]
    python .agents/tools/fiyat_gozlem.py ozet     <jsonl> [urun_id]
    python .agents/tools/fiyat_gozlem.py ekle     <jsonl> --urun-id ID --satici AD --satici-turu resmi \\
          --fiyat 46648 --kanit browser --kaynak-url https://... [--liste-fiyat N --kargo N --not "..."]

Kurallar (AGENTS.md):
  Kural 3  satici_puani < 9.0 -> uyarı, sıralamadan çıkarılmaz
  Kural 4  kaynak_url arama linki olamaz
  Kural 5  sıralama kargo dahil toplam ile yapılır
  Kural 9  seri 14 günden kısaysa DÜŞÜK/NORMAL tahmini yapılmaz; liste fiyatı doğrulanamadı denir
"""

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

try:
    from jsonschema import Draft202012Validator
except ImportError:
    sys.exit("Eksik paket: pip install jsonschema")

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / ".agents" / "schema" / "fiyat_gozlemi.schema.json"
SEARCH_LINK = re.compile(r"[?&]q=|/ara\?|/sr\?|/search\?|akakce\.com/arama(?:/|\?|$)", re.I)

MIN_SERI_GUN = 14  # DÜŞÜK/NORMAL/YÜKSEK ve liste fiyatı doğrulaması için gereken gün sayısı
BAYAT_GUN = 7  # bundan eski gözlem "bayat" etiketi alır (silinmez)
SATICI_PUAN_ESIK = 9.0
RESMI_TURLER = {"resmi", "yetkili"}


def tarih_of(s):
    return date.fromisoformat(s[:10])


def oku(path):
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for no, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{p.name} satır {no}: geçersiz JSON ({exc})") from exc
    return out


def ekle(path, gozlem):
    """Doğrulayıp dosyanın sonuna ekler. Hata varsa ValueError."""
    errors, _ = dogrula([gozlem])
    if errors:
        raise ValueError("; ".join(errors))
    yol = Path(path)
    yol.parent.mkdir(parents=True, exist_ok=True)
    needs_nl = False
    if yol.exists() and yol.stat().st_size > 0:
        with yol.open("rb") as rf:
            rf.seek(-1, 2)
            if rf.read(1) != b"\n":
                needs_nl = True
    with yol.open("a", encoding="utf-8") as fh:
        if needs_nl:
            fh.write("\n")
        fh.write(json.dumps(gozlem, ensure_ascii=False) + "\n")


def dogrula(gozlemler, urun_idleri=None):
    errors, warnings = [], []
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    seen = {}
    bugun = date.today()
    for i, g in enumerate(gozlemler, 1):
        bad = False
        for err in validator.iter_errors(g):
            where = "/".join(str(x) for x in err.absolute_path) or "(kök)"
            errors.append(f"gözlem {i}: {where}: {err.message[:140]}")
            bad = True
        if bad:
            continue
        if g["kaynak_url"] and SEARCH_LINK.search(g["kaynak_url"]):
            errors.append(f"gözlem {i} ({g['urun_id']}): kaynak_url arama linki gibi görünüyor")
        try:
            if tarih_of(g["tarih"]) > bugun:
                errors.append(f"gözlem {i} ({g['urun_id']}): tarih gelecekte ({g['tarih']})")
        except ValueError:
            errors.append(f"gözlem {i} ({g['urun_id']}): geçersiz tarih {g['tarih']}")
        if urun_idleri is not None and g["urun_id"] not in urun_idleri:
            errors.append(f"gözlem {i}: bilinmeyen urun_id '{g['urun_id']}'")
        if g.get("liste_fiyat") and g["liste_fiyat"] < g["fiyat"]:
            warnings.append(f"gözlem {i} ({g['urun_id']}): liste_fiyat fiyattan düşük")
        if g["kanit_turu"] in ("browser", "api", "akakce", "katalog") and not g["kaynak_url"]:
            errors.append(f"gözlem {i} ({g['urun_id']}): kanit_turu '{g['kanit_turu']}' için kaynak_url zorunlu")
        key = (g["urun_id"], g["tarih"][:10], g["satici"])
        if key in seen:
            warnings.append(f"gözlem {i} ({g['urun_id']}): aynı gün aynı satıcı için ikinci kayıt (snapshot_per_day: 1)")
        seen[key] = i
    return errors, warnings


def ozet(gozlemler, urun_id, bugun=None, pencere_gun=90):
    """Bir ürünün en güncel durumunu, geçmişini ve sahte indirim kontrolünü döndürür. Gözlem yoksa None."""
    bugun = bugun or date.today()
    g = [x for x in gozlemler if x["urun_id"] == urun_id and tarih_of(x["tarih"]) <= bugun]
    if not g:
        return None
    g.sort(key=lambda x: x["tarih"])

    son_satici = {}
    for x in g:
        son_satici[x["satici"]] = x
    guncel = []
    for x in son_satici.values():
        yas = (bugun - tarih_of(x["tarih"])).days
        puan = x.get("satici_puani")
        guncel.append(
            {
                **x,
                "toplam": x["fiyat"] + (x.get("kargo") or 0),
                "yas_gun": yas,
                "bayat": yas > BAYAT_GUN,
                "satici_uyari": puan is not None and puan < SATICI_PUAN_ESIK,
            }
        )
    guncel.sort(key=lambda x: x["toplam"])
    en_ucuz = guncel[0]
    resmiler = [x for x in guncel if x["satici_turu"] in RESMI_TURLER]
    en_ucuz_resmi = resmiler[0] if resmiler else None

    gunluk = {}
    for x in g:
        d = tarih_of(x["tarih"])
        if (bugun - d).days <= pencere_gun:
            gunluk[d] = min(gunluk.get(d, x["fiyat"]), x["fiyat"])
    seri = sorted(gunluk.items())
    n = len(seri)
    degerler = [v for _, v in seri]

    if n <= 1:
        durum = "Bugün Başladı (1 Günlük)"
    elif n < MIN_SERI_GUN:
        durum = f"Yetersiz Seri ({n} Günlük)"
    else:
        lo, hi, son = min(degerler), max(degerler), degerler[-1]
        pos = 0.5 if hi == lo else (son - lo) / (hi - lo)
        durum = "DÜŞÜK" if pos <= 0.2 else "YÜKSEK" if pos >= 0.8 else "NORMAL"

    liste = en_ucuz.get("liste_fiyat") or next((x["liste_fiyat"] for x in guncel if x.get("liste_fiyat")), None)
    if not liste:
        sahte = {"durum": "Liste fiyatı yok", "indirim_orani": None}
    else:
        oran = round((1 - en_ucuz["fiyat"] / liste) * 100, 1)
        if n < MIN_SERI_GUN:
            sahte = {"durum": f"Doğrulanamadı ({n} günlük seri)", "indirim_orani": oran}
        elif max(degerler) >= liste * 0.95:
            sahte = {"durum": "Doğrulandı", "indirim_orani": oran}
        else:
            sahte = {"durum": "Şüpheli (liste fiyatı gözlemlerde hiç görülmedi)", "indirim_orani": oran}

    return {
        "urun_id": urun_id,
        "son_tarih": g[-1]["tarih"][:10],
        "guncel": guncel,
        "en_ucuz": en_ucuz,
        "en_ucuz_resmi": en_ucuz_resmi,
        "seri": {
            "gun_sayisi": n,
            "min": min(degerler),
            "max": max(degerler),
            "ort": round(sum(degerler) / n, 2),
            "noktalar": [(d.isoformat(), v) for d, v in seri],
            "durum": durum,
        },
        "sahte_indirim": sahte,
        "gozlemler": g,
    }


def _tl(v):
    return f"{int(round(v)):,}".replace(",", ".") + " TL"


def _cli_ozet(args):
    gozlemler = oku(args.jsonl)
    ids = [args.urun_id] if args.urun_id else sorted({x["urun_id"] for x in gozlemler})
    for uid in ids:
        o = ozet(gozlemler, uid)
        if not o:
            print(f"{uid}: gözlem yok")
            continue
        e, r = o["en_ucuz"], o["en_ucuz_resmi"]
        print(f"{uid}: en ucuz {_tl(e['toplam'])} ({e['satici']})"
              + (f" | en ucuz resmi {_tl(r['toplam'])} ({r['satici']})" if r else "")
              + f" | seri: {o['seri']['durum']} | liste: {o['sahte_indirim']['durum']}"
              + (" | BAYAT" if e["bayat"] else ""))
    return 0


def _cli_dogrula(args):
    ids = None
    if args.urunler:
        data = json.loads(Path(args.urunler).read_text(encoding="utf-8"))
        ids = {u["id"] for u in data["urunler"]}
    errors, warnings = dogrula(oku(args.jsonl), ids)
    print(f"[{'HATA' if errors else 'TAMAM'}] {args.jsonl}  hata={len(errors)} uyarı={len(warnings)}")
    for e in errors:
        print("   x", e)
    for w in warnings[:15]:
        print("   !", w)
    return 1 if errors else 0


def _parse_taksit(raw):
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, int) and not isinstance(parsed, bool):
            return [{"banka": "Genel", "taksit_sayisi": parsed}]
        raise ValueError("--taksit geçerli JSON dizi/nesne veya 'Banka N' biçiminde olmalıdır.")
    except json.JSONDecodeError:
        m = re.search(r"(\d+)", text)
        if not m:
            raise ValueError("--taksit içinde taksit sayısı (en az 2) bulunamadı.")
        sayi = int(m.group(1))
        banka = (text[:m.start()] + text[m.end():]).strip(" -:,;()").strip()
        banka = re.sub(r"\btaksit\b", "", banka, flags=re.IGNORECASE).strip(" -:,;()") or "Genel"
        return [{"banka": banka, "taksit_sayisi": sayi}]


def _cli_ekle(args):
    try:
        taksit = _parse_taksit(args.taksit)
    except ValueError as exc:
        print("HATA:", exc)
        return 1
    g = {
        "urun_id": args.urun_id,
        "tarih": args.tarih or datetime.now().strftime("%Y-%m-%d"),
        "satici": args.satici,
        "satici_turu": args.satici_turu,
        "satici_puani": args.satici_puani,
        "fiyat": args.fiyat,
        "liste_fiyat": args.liste_fiyat,
        "kargo": args.kargo,
        "taksit": taksit,
        "kaynak_url": args.kaynak_url,
        "kanit_turu": args.kanit,
    }
    if args.not_:
        g["not"] = args.not_
    try:
        ekle(args.jsonl, g)
    except ValueError as exc:
        print("HATA:", exc)
        return 1
    print("Eklendi:", json.dumps(g, ensure_ascii=False))
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dogrula")
    p.add_argument("jsonl")
    p.add_argument("urunler", nargs="?")
    p.set_defaults(fn=_cli_dogrula)
    p = sub.add_parser("ozet")
    p.add_argument("jsonl")
    p.add_argument("urun_id", nargs="?")
    p.set_defaults(fn=_cli_ozet)
    p = sub.add_parser("ekle")
    p.add_argument("jsonl")
    p.add_argument("--urun-id", required=True)
    p.add_argument("--satici", required=True)
    p.add_argument("--satici-turu", required=True, choices=["resmi", "yetkili", "pazaryeri", "magaza"])
    p.add_argument("--satici-puani", type=float)
    p.add_argument("--fiyat", type=float, required=True)
    p.add_argument("--liste-fiyat", type=float)
    p.add_argument("--kargo", type=float)
    p.add_argument("--taksit", help="JSON dizi/nesne veya basit ifade (örn. 'Maximum 6')")
    p.add_argument("--kaynak-url")
    p.add_argument("--kanit", required=True, choices=["browser", "api", "akakce", "katalog", "kullanici_foto"])
    p.add_argument("--tarih")
    p.add_argument("--not", dest="not_")
    p.set_defaults(fn=_cli_ekle)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

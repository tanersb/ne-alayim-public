#!/usr/bin/env python3
"""
SatınAlırken — ortak ürün şeması doğrulayıcısı.

Kullanım:
    python .agents/tools/urun_dogrula.py data/masa-karsilastirma/masa_urunler.json [daha_fazla.json ...]

Kontroller:
  1. JSON Schema (.agents/schema/urun.schema.json)
  2. Her ürünün specs anahtarları, profildeki required_specs'i kapsıyor mu
  3. Bulunamayan veri (value null) `note: "veri yok ..."` taşıyor mu (AGENTS.md Kural 9)
  4. url arama linki mi (AGENTS.md Kural 4: ?q=, /ara?, /sr?)
  5. id'ler benzersiz mi, ürün kategorisi dosya kategorisiyle aynı mı

Çıkış kodu: hata varsa 1, yoksa 0. Uyarılar çıkış kodunu etkilemez.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

try:
    import yaml
    from jsonschema import Draft202012Validator
except ImportError:
    sys.exit("Eksik paket: pip install pyyaml jsonschema")

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / ".agents" / "schema" / "urun.schema.json"
PROFILES_DIR = ROOT / ".agents" / "profiles"
SEARCH_LINK = re.compile(r"[?&]q=|/ara\?|/sr\?|/search\?", re.I)


def load_profile(name):
    p = PROFILES_DIR / f"{name}.yaml"
    if not p.exists():
        return None, f"Profil bulunamadı: {p.relative_to(ROOT)}"
    return yaml.safe_load(p.read_text(encoding="utf-8")), None


def validate_file(path):
    errors, warnings = [], []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"Dosya okunamadı: {exc}"], []

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for err in sorted(Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(x) for x in err.absolute_path) or "(kök)"
        errors.append(f"şema: {where}: {err.message[:160]}")
    if errors:
        return errors, warnings

    profile, perr = load_profile(data["profil"])
    if perr:
        return [perr], warnings
    required = profile.get("required_specs", [])
    shelf_months = int(profile.get("data_shelf_life_months", 12))
    bugun = date.today()

    seen = set()
    for u in data["urunler"]:
        uid = u["id"]
        if uid in seen:
            errors.append(f"{uid}: id tekrar ediyor")
        seen.add(uid)
        if u["kategori"] != data["kategori"]:
            errors.append(f"{uid}: kategori '{u['kategori']}' dosya kategorisi '{data['kategori']}' ile aynı değil")
        if u["url"] and SEARCH_LINK.search(u["url"]):
            errors.append(f"{uid}: url arama linki gibi görünüyor ({u['url'][:60]})")
        for lk in u.get("linkler", []):
            if SEARCH_LINK.search(lk["url"]):
                errors.append(f"{uid}: linkler '{lk['etiket']}' arama linki gibi görünüyor")
        if not u["url"] and not u.get("linkler"):
            warnings.append(f"{uid}: url yok (Link: Veri Yok)")
        if not u["gorsel"]:
            warnings.append(f"{uid}: görsel yok")
        specs = u["specs"]
        for key in required:
            if key not in specs:
                errors.append(f"{uid}: zorunlu spec eksik: {key}")
        for key, cell in specs.items():
            if cell["value"] is None and not str(cell.get("note", "")).lower().startswith("veri yok"):
                errors.append(f"{uid}: specs.{key} boş ama note 'veri yok' ile başlamıyor")
            if cell["value"] is None and cell.get("dogrulama") and cell["dogrulama"] != "tahmin-yok":
                errors.append(f"{uid}: specs.{key} boş ama dogrulama '{cell['dogrulama']}' (tahmin-yok olmalı)")
            if cell.get("cekilme_tarihi"):
                try:
                    yas_gun = (bugun - date.fromisoformat(cell["cekilme_tarihi"][:10])).days
                    if yas_gun > shelf_months * 30:
                        warnings.append(f"{uid}: specs.{key} bayat ({yas_gun} gün önce çekilmiş, limit {shelf_months} ay)")
                except ValueError:
                    errors.append(f"{uid}: specs.{key} geçersiz cekilme_tarihi")
            if key not in required:
                warnings.append(f"{uid}: specs.{key} profilde tanımlı değil (fazladan)")
        kirilim = u.get("puan_kirilimi")
        if kirilim:
            for k in kirilim:
                if k["puan"] > k["maks"]:
                    errors.append(f"{uid}: puan_kirilimi '{k['kriter']}' puanı ({k['puan']}) maks'tan ({k['maks']}) büyük")
            if u.get("puan") is not None and abs(sum(k["puan"] for k in kirilim) - u["puan"]) > 0.01:
                errors.append(f"{uid}: puan_kirilimi toplamı puan ({u['puan']}) ile eşleşmiyor")

    # Yanındaki fiyat_gozlemleri.jsonl varsa onu da doğrula (ürün kaydında fiyat tutulmaz).
    obs_path = Path(path).with_name("fiyat_gozlemleri.jsonl")
    if obs_path.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import fiyat_gozlem

        try:
            obs = fiyat_gozlem.oku(obs_path)
        except ValueError as exc:
            errors.append(str(exc))
        else:
            o_err, o_warn = fiyat_gozlem.dogrula(obs, seen)
            errors += [f"fiyat: {e}" for e in o_err]
            warnings += [f"fiyat: {w}" for w in o_warn]
            with_price = {g["urun_id"] for g in obs}
            for uid in sorted(seen - with_price):
                warnings.append(f"{uid}: hiç fiyat gözlemi yok")
    else:
        warnings.append("fiyat_gozlemleri.jsonl yok (hiçbir üründe fiyat verisi yok)")
    return errors, warnings


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    code = 0
    for f in argv:
        errors, warnings = validate_file(f)
        status = "HATA" if errors else "TAMAM"
        print(f"[{status}] {f}  hata={len(errors)} uyarı={len(warnings)}")
        for e in errors:
            print("   x", e)
        for w in warnings[:15]:
            print("   !", w)
        if len(warnings) > 15:
            print(f"   ! ... {len(warnings) - 15} uyarı daha")
        if errors:
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Türkçe e-ticaret ürün/SKU eşleştirici (rapidfuzz/RapidFuzz, MIT + katı model kodu kapısı).

Farklı mağazalardaki başlıkları ("Philips EP3347/90 3300 LatteGo" <-> "Philips 3300 Serisi EP3347")
eşleştirir; ancak alt model kodu çakışan ürünleri ("EP3347/90" vs "EP3343/90") yüksek benzerlik
puanına rağmen kesinlikle reddeder.

Kullanım (CLI):
    python automation/scripts/sku_matcher.py "Başlık 1" "Başlık 2"
"""

from __future__ import annotations

import json
import re
import sys
from difflib import SequenceMatcher
from typing import Any

_TR_FOLD = str.maketrans({
    "İ": "i",
    "I": "i",
    "ı": "i",
    "Ğ": "g",
    "ğ": "g",
    "Ü": "u",
    "ü": "u",
    "Ş": "s",
    "ş": "s",
    "Ö": "o",
    "ö": "o",
    "Ç": "c",
    "ç": "c",
})

# Alfanümerik SKU/model kodları: hem harf hem rakam içeren en az 3 karakterli token'lar
# (ör. EP3347/90, MZ-V9P2T0BW, WH-1000XM5, 55QN90D, ECAM290.81.TB, Q10, Q100)
_COMPOUND_SKU_RE = re.compile(
    r"(?<![a-z0-9])([a-z0-9]{1,10}(?:[-/.][a-z0-9]{1,10}){0,3})(?![a-z0-9])"
)
# Birim/ölçü veya genel teknik arayüz ifadelerini model kodu sanmamak için hariç tut
_UNIT_NOISE_RE = re.compile(
    r"^(?:\d+(?:[.,]\d+)?(?:w|gb|tb|mb|kb|hz|khz|mhz|ghz|cm|mm|ml|lt|l|kg|gr|g|bar|rpm|db|v|a|mah|wh|k|in|inc|tl|pcs|nm|ms|ns|mbps|gbps)"
    r"|[a-z]?\d{1,3}x\d{1,3}|x\d{1,2}|\d+/\d+)$"
)
_SPEC_NOISE_SET = frozenset({
    "m2", "m.2", "gen3", "gen4", "gen5", "pcie3", "pcie4", "pcie5",
    "pcie3.0", "pcie4.0", "pcie5.0", "gen3.0", "gen4.0", "gen5.0",
    "ddr3", "ddr4", "ddr5", "usb2", "usb3", "usb4", "usb3.0", "usb3.1", "usb3.2",
    "wifi5", "wifi6", "wifi6e", "wifi7", "bt5", "bt5.0", "bt5.2", "bt5.3", "bt5.4",
    "hdmi2", "hdmi2.0", "hdmi2.1", "dp1.4", "dp2.1", "2280", "2230", "2242",
    "v2", "v3", "v4", "s2", "s3", "3d", "4k", "8k", "2k",
})
_CAPACITY_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(tb|gb)\b")
_TIER_TOKENS = frozenset({"pro", "evo", "plus", "ultra", "mini", "lite", "max", "air", "se", "fe"})
_HEATSINK_TOKENS = frozenset({"heatsink", "sogutuculu"})


def normalize_tr(text: str) -> str:
    """Türkçe karakterleri sadeleştirir, küçük harfe çevirir ve noktalama/birim gürültüsünü temizler."""
    s = (text or "").replace("\u0307", "").translate(_TR_FOLD).lower()
    # "2 TB" -> "2tb", "512 GB" -> "512gb"
    s = re.sub(r"\b(\d+)\s+(tb|gb|mb|w|hz|mm|cm|lt|ml|kg|bar)\b", r"\1\2", s)
    s = re.sub(r"[/._\-]+", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _is_valid_sku_token(tok: str) -> bool:
    if len(tok) < 3:
        return False
    # Hem en az 1 harf hem en az 1 rakam içermeli
    if not (re.search(r"[a-z]", tok) and re.search(r"\d", tok)):
        return False
    plain = re.sub(r"[-/.]+", "", tok)
    if tok in _SPEC_NOISE_SET or plain in _SPEC_NOISE_SET:
        return False
    if _UNIT_NOISE_RE.match(tok) or _UNIT_NOISE_RE.match(plain):
        return False
    # Sadece "gen-4" / "pcie-4" / "seri-3" gibi kelimeleri ele
    if re.match(r"^(?:gen|pcie|pci|usb|ddr|wifi|hdmi|tip|type|seri|serisi|nesil|bar|kat)[-.]?\d", tok):
        return False
    return True


def extract_model_codes(text: str) -> list[str]:
    """Başlıktaki belirgin alfanümerik model/SKU kodlarını çıkarır (MZ-V9P2T0BW, EP3347/90, WH-1000XM5 vb.)."""
    raw = (text or "").replace("\u0307", "").translate(_TR_FOLD).lower()
    # "CEG 7304" gibi boşlukla ayrılmış harf+4 rakam kalıbını birleştir
    compact = re.sub(r"\b([a-z]{2,4})\s+(\d{3,5})\b", r"\1\2", raw)
    # "2 TB" gibi kapasiteleri birleştir ki birim filtresi temiz elesin
    compact = re.sub(r"\b(\d+)\s+(tb|gb|mb|w|hz|mm|cm|lt|ml|kg|bar)\b", r"\1\2", compact)

    found: list[str] = []
    seen: set[str] = set()
    for m in _COMPOUND_SKU_RE.finditer(compact):
        tok = m.group(1).strip("-/.")
        if not _is_valid_sku_token(tok):
            continue
        # "7450-6900mb" gibi hız aralıklarını ele
        if re.match(r"^\d{3,5}-\d{3,5}[a-z]{1,4}$", tok):
            continue
        if tok not in seen:
            seen.add(tok)
            found.append(tok)
    return found


def _extract_capacities(text: str) -> set[str]:
    s = (text or "").replace("\u0307", "").translate(_TR_FOLD).lower()
    caps: set[str] = set()
    for val, unit in _CAPACITY_RE.findall(s):
        norm_val = val.replace(",", ".").rstrip("0").rstrip(".") if "." in val.replace(",", ".") else val
        caps.add(f"{norm_val}{unit}")
    return caps


def _extract_tier_conflict(norm_a: str, norm_b: str) -> str | None:
    toks_a = set(norm_a.split())
    toks_b = set(norm_b.split())
    tiers_a = toks_a & _TIER_TOKENS
    tiers_b = toks_b & _TIER_TOKENS
    if tiers_a and tiers_b and tiers_a != tiers_b:
        return f"Alt seri çakışması: {sorted(tiers_a)} != {sorted(tiers_b)}"
    hs_a = bool(toks_a & _HEATSINK_TOKENS)
    hs_b = bool(toks_b & _HEATSINK_TOKENS)
    if hs_a != hs_b:
        return "Soğutuculu (Heatsink) varyant farkı"
    return None


def _fuzzy_score(norm_a: str, norm_b: str) -> float:
    if not norm_a or not norm_b:
        return 0.0
    try:
        from rapidfuzz import fuzz  # type: ignore[import-not-found]

        ts = float(fuzz.token_set_ratio(norm_a, norm_b))
        wr = float(fuzz.WRatio(norm_a, norm_b))
        score = round(0.6 * ts + 0.4 * wr, 2)
    except ImportError:
        score = round(SequenceMatcher(None, norm_a, norm_b).ratio() * 100.0, 2)

    # Tek kelimelik genel başlıkların ("Philips") uzun ürün başlığıyla 96 puan almasını engelle
    len_a = len(norm_a.split())
    len_b = len(norm_b.split())
    if min(len_a, len_b) == 1 and max(len_a, len_b) >= 3:
        score = min(score, 55.0)
    return score


def _codes_compatible(ca: str, cb: str) -> bool:
    """İki SKU kodunun aynı ürüne işaret edip etmediğini sınır-duyarlı kontrol eder."""
    if ca == cb:
        return True
    # Ayraç sınırında önek eşleşmesi: "ep3347" <-> "ep3347/90", "ecam290" <-> "ecam290.81.tb"
    # Ancak "ep3347/90" vs "ep3347/40" veya "q10" vs "q100" EŞLEŞMEZ!
    for short, long in ((ca, cb), (cb, ca)):
        if long.startswith(short) and len(long) > len(short):
            next_ch = long[len(short)]
            if next_ch in ("/", ".", "-"):
                return True
    return False


def _has_sku_conflict(codes_a: list[str], codes_b: list[str]) -> bool:
    """İki tarafta da model kodu varsa ve uyumlu eşleşme yoksa çakışma bildirir."""
    if not codes_a or not codes_b:
        return False
    for ca in codes_a:
        for cb in codes_b:
            if _codes_compatible(ca, cb):
                return False
    return True


def match_product_titles(
    title_a: str,
    title_b: str,
    *,
    threshold: float = 78.0,
) -> dict[str, Any]:
    """İki ürün başlığını RapidFuzz + katı model kodu, kapasite ve alt-seri kapısıyla karşılaştırır."""
    norm_a = normalize_tr(title_a)
    norm_b = normalize_tr(title_b)
    codes_a = extract_model_codes(title_a)
    codes_b = extract_model_codes(title_b)
    score = _fuzzy_score(norm_a, norm_b)

    if _has_sku_conflict(codes_a, codes_b):
        return {
            "matched": False,
            "score": score,
            "sku_conflict": True,
            "codes_a": codes_a,
            "codes_b": codes_b,
            "reason": f"Model kodu çakışması: {codes_a} != {codes_b}",
        }

    caps_a = _extract_capacities(title_a)
    caps_b = _extract_capacities(title_b)
    if caps_a and caps_b and not (caps_a & caps_b):
        return {
            "matched": False,
            "score": score,
            "sku_conflict": True,
            "codes_a": codes_a,
            "codes_b": codes_b,
            "reason": f"Kapasite çakışması: {sorted(caps_a)} != {sorted(caps_b)}",
        }

    tier_err = _extract_tier_conflict(norm_a, norm_b)
    if tier_err:
        return {
            "matched": False,
            "score": score,
            "sku_conflict": True,
            "codes_a": codes_a,
            "codes_b": codes_b,
            "reason": tier_err,
        }

    # Uyumlu model kodu varsa eşiği hafifçe ödüllendir (en fazla 100)
    shared = any(_codes_compatible(ca, cb) for ca in codes_a for cb in codes_b)
    eff_score = min(100.0, round(score + (6.0 if shared else 0.0), 2))
    matched = eff_score >= threshold
    return {
        "matched": matched,
        "score": eff_score,
        "sku_conflict": False,
        "codes_a": codes_a,
        "codes_b": codes_b,
        "reason": "Eşleşti" if matched else f"Benzerlik eşik altında ({eff_score} < {threshold})",
    }


def find_best_match(
    query_title: str,
    candidates: list[dict[str, Any]],
    *,
    name_key: str = "model",
    brand_key: str = "marka",
    threshold: float = 78.0,
) -> dict[str, Any] | None:
    """Aday listesi içinde çakışmasız en yüksek puanlı ürünü döndürür."""
    best: dict[str, Any] | None = None
    best_score = -1.0
    for cand in candidates:
        brand = str(cand.get(brand_key) or "").strip()
        model = str(cand.get(name_key) or "").strip()
        full_name = f"{brand} {model}".strip() if brand and brand.lower() not in model.lower() else model
        res = match_product_titles(query_title, full_name, threshold=threshold)
        if res["matched"] and res["score"] > best_score:
            best_score = res["score"]
            best = {"candidate": cand, "match": res}
    return best


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit('Kullanım: python automation/scripts/sku_matcher.py "Başlık 1" "Başlık 2"')
    out = match_product_titles(sys.argv[1], sys.argv[2])
    print(json.dumps(out, ensure_ascii=False, indent=2))

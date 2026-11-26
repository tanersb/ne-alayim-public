"""SatınAlırken Telegram Bot v2 — Doğal Türkçe Niyet Yönlendirici (Intent Router).

LLM veya harici API gerektirmeden (<1 ms), yalnızca Python standart kütüphanesi ile
Telegram kullanıcı mesajlarını sınıflandırır.
"""

from __future__ import annotations

import re
from typing import Any

# URL yakalama ve sondaki noktalama temizliği
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_URL_TRAILING_PUNCT = ",.;:)>]\"'"

# Türkçe kelime karakterleri (harf + rakam)
_ALNUM_PATTERN = re.compile(r"[0-9a-zA-ZçğıöşüÇĞİÖŞÜ]")
_PUNCT_EDGE_PATTERN = re.compile(r"^[\s.,!?:;\"'()\[\]{}\-–—/]+|[\s.,!?:;\"'()\[\]{}\-–—/]+$")
_MULTI_SPACE_PATTERN = re.compile(r"\s+")

# Tam eşleşme veya net komut ifadeleri (Türkçe küçük harf normalize)
_LIST_EXACT = frozenset(
    {
        "listem",
        "liste",
        "takip listem",
        "takip listesi",
        "neler var",
        "durum",
        "son durum",
        "durum ne",
        "ürünlerim",
        "listeyi göster",
        "listemi göster",
        "ürünleri göster",
        "ne takip ediyorum",
        "takip ettiklerim",
    }
)
_LIST_PHRASE_PATTERN = re.compile(
    r"(?:^|\s)(?:takip\s+listem|listeyi\s+göster|listemi\s+göster|ne\s+takip\s+ediyorum|takip\s+ettiklerim|ürünlerim|neler\s+var)(?:\s|$)"
)

_SCAN_EXACT = frozenset(
    {
        "tara",
        "şimdi tara",
        "fiyatlara bak",
        "fiyatları güncelle",
        "fiyatları tara",
        "fiyatları kontrol et",
        "güncelle",
        "şimdi güncelle",
        "kontrol et",
        "yenile",
    }
)
_SCAN_PHRASE_PATTERN = re.compile(
    r"(?:^|\s)(?:şimdi\s+tara|fiyatlara\s+bak|fiyatları\s+güncelle|fiyatları\s+tara|fiyatları\s+kontrol\s+et|şimdi\s+güncelle)(?:\s|$)"
)

_TOTAL_EXACT = frozenset(
    {
        "toplam",
        "sepet",
        "sepetim",
        "hepsi ne kadar",
        "hepsi kaç tl",
        "toplam ne kadar",
        "toplam kaç tl",
        "toplam tutar",
        "toplam fiyat",
        "sepet toplam",
        "sepet toplamı",
        "pc toplam",
    }
)
_TOTAL_PHRASE_PATTERN = re.compile(
    r"(?:^|\s)(?:hepsi\s+ne\s+kadar|hepsi\s+kaç\s+tl|toplam\s+ne\s+kadar|toplam\s+kaç\s+tl|toplam\s+tutar|sepet\s+toplamı?|pc\s+toplam|sepetim)(?:\s|$)"
)

# Grafik / fiyat geçmişi ifadeleri (ek almış halleri dahil)
_CHART_PATTERN = re.compile(
    r"(?:^|\s)(?:fiyat\s+geçmişi(?:ni)?|fiyat\s+geçmiş|grafiği(?:ni)?|grafik|geçmişi(?:ni)?|geçmiş)(?=\s|$)"
)
_CHART_NOISE_PATTERN = re.compile(
    r"(?:^|\s)(?:göster|çiz|çıkar|ver|at|bak|bakar\s+mısın)(?=\s|$)"
)

# Silme / takipten çıkarma ifadeleri
_DELETE_PATTERN = re.compile(
    r"(?:^|\s)(?:listeden\s+çıkar|takipten\s+çıkar|takibi\s+bırak|kaldır|sil)(?=\s|$)"
)

# Selamlama ve yardım ifadeleri
_CHAT_HELP_EXACT = frozenset(
    {
        "merhaba",
        "merhabalar",
        "selam",
        "selamlar",
        "slm",
        "mrb",
        "naber",
        "nasılsın",
        "günaydın",
        "iyi günler",
        "iyi akşamlar",
        "yardım",
        "yardim",
        "ne yapabilirsin",
        "neler yapabilirsin",
        "nasıl kullanılır",
        "nasil kullanilir",
        "komutlar",
        "komutlar neler",
        "help",
        "hey",
        "hi",
        "hello",
    }
)
_CHAT_HELP_PHRASE_PATTERN = re.compile(
    r"(?:^|\s)(?:ne\s+yapabilirsin|neler\s+yapabilirsin|nasıl\s+kullanılır|nasil\s+kullanilir|yardım\s+et|komutlar\s+neler)(?:\s|$)"
)

# Arama sorgusu başındaki ve sonundaki Türkçe dolgu ifadeleri
_SEARCH_LEADING_FILLERS = (
    "en ucuz",
    "fiyatı",
    "fiyat",
    "bul",
    "ara",
    "bak",
    "bakar mısın",
)
_SEARCH_TRAILING_FILLERS = (
    "bakar mısın",
    "en ucuz",
    "ne kadar",
    "kaç tl",
    "kaç lira",
    "fiyatı",
    "fiyat",
    "var mı",
    "bul",
    "ara",
    "bak",
)


def _tr_lower(text: str) -> str:
    """Türkçe kurallarına uygun küçük harf normalizasyonu (İ->i, I->ı)."""
    cleaned = text.replace("I\u0307", "i").replace("i\u0307", "i")
    return cleaned.replace("İ", "i").replace("I", "ı").lower()


def _normalize_for_match(text: str) -> str:
    """Eşleştirme için Türkçe küçük harfe çevirir, noktalama ve fazla boşlukları temizler."""
    lowered = _tr_lower(text)
    cleaned = re.sub(r"[?!.,;:\"'()\[\]{}]+", " ", lowered)
    return _MULTI_SPACE_PATTERN.sub(" ", cleaned).strip()


def _remove_spans(original: str, spans: list[tuple[int, int]]) -> str:
    """Verilen (start, end) aralıklarını metinden çıkarıp boşlukları düzenler."""
    if not spans:
        return _MULTI_SPACE_PATTERN.sub(" ", original).strip()

    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    parts: list[str] = []
    cursor = 0
    for start, end in merged:
        parts.append(original[cursor:start])
        parts.append(" ")
        cursor = end
    parts.append(original[cursor:])

    result = _MULTI_SPACE_PATTERN.sub(" ", "".join(parts)).strip()
    return _PUNCT_EDGE_PATTERN.sub("", result).strip()


def _clean_aligned_source(text: str) -> tuple[str, str]:
    """Orijinal metni ve onunla 1-1 indeks hizalı Türkçe küçük harfli halini döndürür."""
    base = text.replace("I\u0307", "İ").replace("i\u0307", "i")
    base = re.sub(r"[?!.,;:\"'()\[\]{}]+", " ", base)
    base = _MULTI_SPACE_PATTERN.sub(" ", base).strip()
    norm = _tr_lower(base)
    return base, norm


def _extract_target(text: str, primary_pattern: re.Pattern[str], extra_pattern: re.Pattern[str] | None = None) -> str:
    """Komut kelimelerini çıkararak kalan ürün adını veya sıra numarasını döndürür."""
    base, norm = _clean_aligned_source(text)
    spans = [m.span() for m in primary_pattern.finditer(norm)]
    if extra_pattern is not None:
        spans.extend(m.span() for m in extra_pattern.finditer(norm))
    return _remove_spans(base, spans)


def _clean_search_query(text: str) -> str:
    """Ürün arama sorgusunun başındaki ve sonundaki Türkçe dolgu ifadelerini temizler."""
    base = text.replace("I\u0307", "İ").replace("i\u0307", "i")
    base = _MULTI_SPACE_PATTERN.sub(" ", base).strip()

    changed = True
    while changed and base:
        changed = False
        stripped = _PUNCT_EDGE_PATTERN.sub("", base).strip()
        if stripped != base:
            base = stripped
            changed = True
            if not base:
                break

        norm = _tr_lower(base)

        for filler in _SEARCH_LEADING_FILLERS:
            if norm == filler:
                return ""
            prefix = filler + " "
            if norm.startswith(prefix):
                base = base[len(prefix) :].strip()
                changed = True
                break
        if changed:
            continue

        for filler in _SEARCH_TRAILING_FILLERS:
            if norm == filler:
                return ""
            suffix = " " + filler
            if norm.endswith(suffix):
                base = base[: len(base) - len(suffix)].strip()
                changed = True
                break

    return _PUNCT_EDGE_PATTERN.sub("", base).strip()


def extract_clean_urls(text: str) -> list[str]:
    """Metin içindeki tüm http/https URL'lerini sırayla ve tekilleştirerek çıkarır.

    URL sonlarındaki ``,.;:)>]"'`` noktalama işaretleri temizlenir.
    """
    if not isinstance(text, str) or not text:
        return []

    urls: list[str] = []
    seen: set[str] = set()
    for match in _URL_PATTERN.finditer(text):
        candidate = match.group(0).rstrip(_URL_TRAILING_PUNCT)
        # Sadece şemadan ibaret olmayan geçerli bir URL olmalı
        scheme_end = candidate.find("://") + 3
        if len(candidate) <= scheme_end:
            continue
        if candidate not in seen:
            seen.add(candidate)
            urls.append(candidate)
    return urls


def classify_message(text: str) -> dict[str, Any]:
    """Kullanıcı mesajını sınıflandırır ve yapılandırılmış yönlendirme sözlüğü döndürür.

    Dönüş formatı her zaman:
        ``{"intent": str, "urls": list[str], "query": str, "target": str, "raw": str}``
    """
    raw = text if isinstance(text, str) else ""
    result: dict[str, Any] = {
        "intent": "unknown",
        "urls": [],
        "query": "",
        "target": "",
        "raw": raw,
    }

    stripped = raw.strip()
    if not stripped:
        return result

    # 1. Öncelik: URL / Link tespiti
    urls = extract_clean_urls(stripped)
    if urls:
        result["intent"] = "links"
        result["urls"] = urls
        return result

    norm = _normalize_for_match(stripped)
    if not norm:
        return result

    # 2. Öncelik: Takip listesi / durum
    if norm in _LIST_EXACT or _LIST_PHRASE_PATTERN.search(norm):
        result["intent"] = "list"
        return result

    # 3. Öncelik: Fiyat tarama / güncelleme
    if norm in _SCAN_EXACT or _SCAN_PHRASE_PATTERN.search(norm):
        result["intent"] = "scan"
        return result

    # 4. Öncelik: Toplam / sepet hesabı
    if norm in _TOTAL_EXACT or _TOTAL_PHRASE_PATTERN.search(norm):
        result["intent"] = "total"
        return result

    # 5. Öncelik: Grafik / fiyat geçmişi
    if _CHART_PATTERN.search(norm):
        result["intent"] = "chart"
        result["target"] = _extract_target(stripped, _CHART_PATTERN, _CHART_NOISE_PATTERN)
        return result

    # 6. Öncelik: Silme / takibi bırakma
    if _DELETE_PATTERN.search(norm):
        result["intent"] = "delete"
        result["target"] = _extract_target(stripped, _DELETE_PATTERN)
        return result

    # 7. Öncelik: Selamlama / yardım
    if norm in _CHAT_HELP_EXACT or _CHAT_HELP_PHRASE_PATTERN.search(norm):
        result["intent"] = "chat_help"
        return result

    # 8. Öncelik: Ürün arama sorgusu (en az 2 anlamlı karakter)
    meaningful_chars = _ALNUM_PATTERN.findall(stripped)
    if len(meaningful_chars) < 2:
        return result

    query = _clean_search_query(stripped)
    if len(_ALNUM_PATTERN.findall(query)) >= 2:
        result["intent"] = "search"
        result["query"] = query
        return result

    return result

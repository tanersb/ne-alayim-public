"""İki ürün arasında hızlı canlı fiyat, kronik sorun ve F/P karşılaştırma modülü.

Yalnızca Python standart kütüphanesi ve mevcut `scripts` modüllerini kullanır.
API anahtarı olmasa dahi Akakçe üzerinden sıfır-API fiyat karşılaştırması yapar;
Gemini API anahtarı tanımlıysa kısa, dürüst Türkçe kıyaslama ve kronik şikayet
özeti ekler.
"""

from __future__ import annotations

import asyncio
import html
import json
import math
import os
import re
import urllib.error
from typing import Any

try:
    from . import akakce_search, shopping_finder, vision_reader
except ImportError:
    try:
        from scripts import akakce_search, shopping_finder, vision_reader  # type: ignore[no-redef]
    except ImportError:
        import akakce_search  # type: ignore[no-redef]
        import shopping_finder  # type: ignore[no-redef]
        import vision_reader  # type: ignore[no-redef]

GEMINI_COMPARE_MODEL = os.getenv("GEMINI_COMPARE_MODEL") or os.getenv("GEMINI_MODEL") or "gemini-3-flash-preview"
_COMPARE_FALLBACK_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
)
_GEMINI_API_BASE = getattr(
    vision_reader,
    "GEMINI_API_BASE",
    "https://generativelanguage.googleapis.com/v1beta/models",
)

_COMPARE_SYSTEM_INSTRUCTION = """Sen Türkiye tüketici elektroniği ve ürün karşılaştırma konusunda uzman, dürüst bir satın alma analistisin.
Sana iki ürün (ve varsa güncel Türkiye fiyatları) verilecek. Kısa, tarafsız ve gerçekçi bir karşılaştırma yap.

Kesin Kurallar:
- Yalnızca Türkçe yaz.
- Kesinlikle teknik özellik, test sonucu veya kronik şikayet UYDURMA.
- Bir ürün için bilinen gerçek bir kronik sorun yoksa veya emin değilsen ilgili listeye yalnızca ["veri yok"] yaz.
- Her artı ve kronik sorun maddesi kısa (en fazla 1 cümle) ve somut olsun (en fazla 3 madde).
- Fiyat bilgisi verildiyse fiyat/performans (F/P) dengesini mutlaka değerlendir.
- Yanıtın yalnızca geçerli bir JSON nesnesi olsun; markdown veya ek açıklama ekleme.

İstenen JSON şeması:
{
  "winner": "Kazanan ürün adı veya 'Kullanıma Göre Değişir'",
  "summary": "İki ürün arasındaki temel farkları özetleyen 2-3 cümle",
  "pros_a": ["Ürün A öne çıkan artı 1", "Ürün A öne çıkan artı 2"],
  "pros_b": ["Ürün B öne çıkan artı 1", "Ürün B öne çıkan artı 2"],
  "chronic_issues_a": ["Ürün A bilinen kronik sorun veya 'veri yok'"],
  "chronic_issues_b": ["Ürün B bilinen kronik sorun veya 'veri yok'"],
  "verdict": "Tek cümlelik net satın alma kararı"
}"""

_WHITESPACE_RE = re.compile(r"\s+")
_LEADING_CMD_RE = re.compile(
    r"^/(?:karsilastir|karşılaştır|compare|vs|kiyasla|kıyasla)(?:@\w+)?\s*",
    re.IGNORECASE,
)
_VS_SPLIT_RE = re.compile(r"\s+(?:vs\.?|v\.s\.?|versus)\s+", re.IGNORECASE)
_MI_YOKSA_SPLIT_RE = re.compile(
    r"\s+(?:mı|mi|mu|mü)\s+yoksa\s+",
    re.IGNORECASE,
)
_MI_PARTICLE_RE = re.compile(r"(?:^|\s)(mı|mi|mu|mü)(?=$|[\s,?.!])", re.IGNORECASE)
_COMPARE_CUE_RE = re.compile(
    r"\b(?:karşılaştır\w*|karsilastir\w*|kıyasla\w*|kiyasla\w*|hangisi\w*|arasında\w*|arasinda\w*|fark[ıi]?)\b",
    re.IGNORECASE,
)
_ILE_VE_SPLIT_RE = re.compile(r"\s+(?:ile|ve)\s+", re.IGNORECASE)

_LEADING_FILLERS: tuple[str, ...] = (
    "hangisi daha iyi",
    "hangisi daha mantıklı",
    "hangisi daha mantikli",
    "hangisini almalıyım",
    "hangisini almaliyim",
    "hangisini alayım",
    "hangisini alayim",
    "hangisi alınır",
    "hangisi alinir",
    "hangisi",
    "karşılaştırma",
    "karsilastirma",
    "karşılaştır",
    "karsilastir",
    "kıyaslama",
    "kiyaslama",
    "kıyasla",
    "kiyasla",
    "sizce",
    "acaba",
    "lütfen",
    "lutfen",
    "bana",
    "yoksa",
    "daha iyi",
    "iyi",
)

_TRAILING_FILLERS: tuple[str, ...] = (
    "hangisi daha mantıklı",
    "hangisi daha mantikli",
    "hangisini almalıyım",
    "hangisini almaliyim",
    "hangisini alayım",
    "hangisini alayim",
    "hangisi daha iyi",
    "hangisi alınmalı",
    "hangisi alinmali",
    "hangisi alınır",
    "hangisi alinir",
    "hangisi iyi",
    "hangisi",
    "karşılaştırması",
    "karsilastirmasi",
    "karşılaştırma",
    "karsilastirma",
    "karşılaştırır mısın",
    "karsilastirir misin",
    "karşılaştır",
    "karsilastir",
    "kıyaslama",
    "kiyaslama",
    "kıyasla",
    "kiyasla",
    "arasındaki fark ne",
    "arasindaki fark ne",
    "arasındaki fark",
    "arasindaki fark",
    "arasında",
    "arasinda",
    "alınır mı",
    "alinir mi",
    "alınmalı",
    "alinmali",
    "alınır",
    "alinir",
    "daha iyi",
    "önerir misin",
    "onerir misin",
    "önerirsin",
    "onerirsin",
    "tavsiye",
    "sizce",
    "acaba",
    "lütfen",
    "lutfen",
)

_LEADING_FILLER_RE = re.compile(
    r"^(?:" + "|".join(re.escape(f) for f in _LEADING_FILLERS) + r")(?=$|[\s,?.!:;-])",
    re.IGNORECASE,
)
_TRAILING_FILLER_RE = re.compile(
    r"(?:^|[\s,?.!:;-])(?:" + "|".join(re.escape(f) for f in _TRAILING_FILLERS) + r")$",
    re.IGNORECASE,
)
_TRAILING_PARTICLE_RE = re.compile(
    r"(?:^|[\s,])(?:mı|mi|mu|mü)$",
    re.IGNORECASE,
)
_PUNCT_EDGE_RE = re.compile(r"^[\s?!.,:;\"'`\-–—]+|[\s?!.,:;\"'`\-–—]+$")


def _mask_secrets(text: str, *secrets: str) -> str:
    """Hata mesajlarındaki tüm API anahtarlarını maskeler."""
    masked = str(text or "")
    for secret in secrets:
        clean_secret = (secret or "").strip()
        if not clean_secret:
            continue
        if hasattr(vision_reader, "_mask_api_key"):
            masked = vision_reader._mask_api_key(masked, clean_secret)
        if hasattr(shopping_finder, "_mask_secrets"):
            masked = shopping_finder._mask_secrets(masked, clean_secret)
        masked = masked.replace(clean_secret, "***")

    if hasattr(vision_reader, "_mask_api_key"):
        masked = vision_reader._mask_api_key(masked, "")
    masked = re.sub(
        r"([?&](?:key|cx|api_key)=)[^&\s]+",
        r"\1***",
        masked,
        flags=re.IGNORECASE,
    )
    return masked


def _clean_item_fragment(fragment: str, *, strip_trailing_particle: bool = False) -> str:
    """Ürün adı parçasındaki dolgu kelimelerini ve kenar noktalama işaretlerini temizler."""
    text = _WHITESPACE_RE.sub(" ", (fragment or "")).strip()
    if not text:
        return ""

    for _ in range(6):
        prev = text
        text = _PUNCT_EDGE_RE.sub("", text).strip()
        text = _LEADING_FILLER_RE.sub("", text).strip()
        text = _PUNCT_EDGE_RE.sub("", text).strip()
        text = _TRAILING_FILLER_RE.sub("", text).strip()
        if strip_trailing_particle:
            text = _PUNCT_EDGE_RE.sub("", text).strip()
            text = _TRAILING_PARTICLE_RE.sub("", text).strip()
        text = _PUNCT_EDGE_RE.sub("", text).strip()
        if text == prev:
            break

    return _WHITESPACE_RE.sub(" ", text).strip()


def _finalize_pair(raw_a: str, raw_b: str, *, strip_particles: bool = False) -> tuple[str, str] | None:
    """Ayrıştırılmış iki ürün adını temizler ve minimum uzunluk kuralını doğrular."""
    item_a = _clean_item_fragment(raw_a, strip_trailing_particle=strip_particles)
    item_b = _clean_item_fragment(raw_b, strip_trailing_particle=strip_particles)
    if len(item_a) < 2 or len(item_b) < 2:
        return None
    if item_a.lower() == item_b.lower():
        return None
    return (item_a, item_b)


def parse_comparison_query(text: str) -> tuple[str, str] | None:
    """Türkçe ürün karşılaştırma sorgusunu `(item_a, item_b)` ikilisine ayrıştırır.

    Desteklenen kalıplar:
    - "RTX 5060 vs RX 9060 XT" / "RTX 5060 vs. 4060 Ti"
    - "RTX 5060 mı 4060 Ti mı?" / "Ryzen 5 7500F mi 5600 mü" / "A mu B mu"
    - "A mı yoksa B mı" / "A mi yoksa B"
    - "MSI A650BN ile Corsair CX650 karşılaştır"
    """
    if not isinstance(text, str):
        return None

    cleaned = _WHITESPACE_RE.sub(" ", text).strip()
    if not cleaned:
        return None
    cleaned = _LEADING_CMD_RE.sub("", cleaned).strip()
    if len(cleaned) < 5:
        return None

    # 1) "vs" / "vs." / "versus"
    vs_parts = _VS_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(vs_parts) == 2:
        pair = _finalize_pair(vs_parts[0], vs_parts[1], strip_particles=True)
        if pair is not None:
            return pair

    # 2) "A mı yoksa B (mı)"
    yoksa_parts = _MI_YOKSA_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(yoksa_parts) == 2:
        pair = _finalize_pair(yoksa_parts[0], yoksa_parts[1], strip_particles=True)
        if pair is not None:
            return pair

    # 3) "A ile B karşılaştır" / "A ve B hangisi" (karşılaştırma ipucu şart)
    if _COMPARE_CUE_RE.search(cleaned):
        # Önce baştaki/sondaki dolgu ifadeleri soyup "ile/ve" ayrımını netleştir
        stripped_for_ile = _clean_item_fragment(cleaned, strip_trailing_particle=True)
        ile_parts = _ILE_VE_SPLIT_RE.split(stripped_for_ile, maxsplit=1)
        if len(ile_parts) == 2:
            pair = _finalize_pair(ile_parts[0], ile_parts[1], strip_particles=True)
            if pair is not None:
                return pair

    # 4) "A mı B mı?" / "Ryzen 5 7500F mi 5600 mü" / "A mu B mu"
    # "Xiaomi Mi 14" gibi model adlarındaki "Mi" ile yanlış eşleşmeyi önlemek için:
    # Sonda ikinci bir soru eki (mı/mi/mu/mü) veya arada virgül/soru işareti aranır.
    body = _PUNCT_EDGE_RE.sub("", cleaned).strip()
    for _ in range(4):
        prev_body = body
        body = _TRAILING_FILLER_RE.sub("", body).strip()
        body = _PUNCT_EDGE_RE.sub("", body).strip()
        if body == prev_body:
            break

    has_trailing_particle = bool(_TRAILING_PARTICLE_RE.search(body))
    if has_trailing_particle:
        body_without_end = _TRAILING_PARTICLE_RE.sub("", body).strip()
        matches = list(_MI_PARTICLE_RE.finditer(body_without_end))
        # Sağdan sola dene: "Xiaomi Mi 14 mi S24 mü" -> "Xiaomi Mi 14" vs "S24"
        for match in reversed(matches):
            left_raw = body_without_end[: match.start()]
            right_raw = body_without_end[match.end() :]
            pair = _finalize_pair(left_raw, right_raw, strip_particles=False)
            if pair is not None:
                return pair

    # Sonda ek olmasa da "A mı, B?" gibi açık ayırıcı varsa yakala
    punct_mi_match = re.search(
        r"(.+?)\s+(?:mı|mi|mu|mü)\s*[,?/]\s*(.+)",
        body,
        flags=re.IGNORECASE,
    )
    if punct_mi_match:
        pair = _finalize_pair(
            punct_mi_match.group(1),
            punct_mi_match.group(2),
            strip_particles=True,
        )
        if pair is not None:
            return pair

    return None


def _is_valid_http_url(url: str) -> bool:
    lower = (url or "").strip().lower()
    return lower.startswith("http://") or lower.startswith("https://")


def _extract_cheapest_price(offer_res: dict[str, Any] | None) -> float | None:
    """Fiyat arama sonucundan pozitif en ucuz TL fiyatını çıkarır."""
    if not isinstance(offer_res, dict):
        return None
    cheapest = offer_res.get("cheapest_offer")
    if isinstance(cheapest, dict):
        raw_price = cheapest.get("price_try")
        if isinstance(raw_price, (int, float)) and not isinstance(raw_price, bool):
            val = float(raw_price)
            if math.isfinite(val) and val > 0:
                return round(val, 2)
    return None


def _format_try(amount: float) -> str:
    """Float TRY tutarını Türkçe binlik/ondalık formatında yazar."""
    if hasattr(shopping_finder, "_format_try"):
        return shopping_finder._format_try(amount)
    rounded = round(float(amount), 2)
    if rounded.is_integer():
        return f"{int(rounded):,}".replace(",", ".") + " TL"
    whole, frac = f"{rounded:,.2f}".split(".")
    return f"{whole.replace(',', '.')},{frac} TL"


async def _fetch_item_offers(
    query: str,
    serper_api_key: str,
    timeout: int,
) -> dict[str, Any]:
    """Tek ürün için önce Serper (key varsa), boşsa veya key yoksa Akakçe (API'siz) arar."""
    clean_query = _WHITESPACE_RE.sub(" ", (query or "")).strip()
    clean_serper = (serper_api_key or "").strip()
    per_req_timeout = max(5, min(int(timeout), 15))

    serper_res: dict[str, Any] | None = None
    if clean_serper:
        try:
            serper_res = await shopping_finder.find_cheapest_offers(
                clean_query,
                serper_api_key=clean_serper,
                max_results=5,
                timeout=per_req_timeout,
            )
            if serper_res.get("error"):
                serper_res["error"] = _mask_secrets(str(serper_res["error"]), clean_serper)
            if serper_res.get("ok") and _extract_cheapest_price(serper_res) is not None:
                return serper_res
        except Exception as exc:
            serper_res = {
                "ok": False,
                "query": clean_query,
                "offers": [],
                "cheapest_offer": None,
                "trusted_offer": None,
                "fallback_links": [],
                "provider": "serper_shopping",
                "error": _mask_secrets(str(exc), clean_serper),
            }

    try:
        akakce_res = await akakce_search.search_akakce_free(
            clean_query,
            max_results=5,
            timeout=per_req_timeout,
        )
    except Exception as exc:
        akakce_res = {
            "ok": False,
            "query": clean_query,
            "offers": [],
            "cheapest_offer": None,
            "trusted_offer": None,
            "fallback_links": [],
            "provider": "akakce_free",
            "error": _mask_secrets(str(exc), clean_serper),
        }

    if akakce_res.get("ok") and (
        _extract_cheapest_price(akakce_res) is not None or akakce_res.get("offers")
    ):
        return akakce_res

    # Akakçe boş döndüyse ama Serper yedek link bulduysa onu koru
    if isinstance(serper_res, dict) and serper_res.get("ok") and serper_res.get("fallback_links"):
        return serper_res

    return akakce_res


def _normalize_str_list(value: Any, *, default_if_empty: str | None = None) -> list[str]:
    """Gemini JSON listesindeki metinleri temizler, en fazla 3 madde döndürür."""
    items: list[str] = []
    if isinstance(value, list):
        for elem in value:
            cleaned = _WHITESPACE_RE.sub(" ", str(elem or "")).strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
    elif isinstance(value, str):
        cleaned = _WHITESPACE_RE.sub(" ", value).strip()
        if cleaned:
            items.append(cleaned)

    if not items and default_if_empty is not None:
        return [default_if_empty]
    return items[:3]


def _extract_gemini_json(resp_text: str) -> dict[str, Any]:
    """Gemini generateContent HTTP gövdesinden JSON nesnesini çıkarır."""
    envelope = json.loads(resp_text)
    if hasattr(vision_reader, "_extract_candidate_text"):
        raw_text = vision_reader._extract_candidate_text(envelope)
    else:
        candidates = envelope.get("candidates") or []
        parts = (
            candidates[0].get("content", {}).get("parts", [])
            if candidates and isinstance(candidates[0], dict)
            else []
        )
        raw_text = "\n".join(
            p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
        ).strip()

    if hasattr(vision_reader, "_extract_json_object"):
        return vision_reader._extract_json_object(raw_text)

    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Gemini yanıtı JSON nesnesi değil.")
    return parsed


def _fetch_gemini_comparison_sync(
    item_a: str,
    item_b: str,
    price_a: float | None,
    price_b: float | None,
    api_key: str,
    timeout: int,
) -> tuple[dict[str, Any] | None, str | None]:
    """Gemini REST API ile kısa karşılaştırma + kronik şikayet özeti alır."""
    price_a_str = _format_try(price_a) if price_a is not None else "veri yok"
    price_b_str = _format_try(price_b) if price_b is not None else "veri yok"

    user_prompt = (
        f"Ürün A: {item_a} (Güncel TR en ucuz fiyat: {price_a_str})\n"
        f"Ürün B: {item_b} (Güncel TR en ucuz fiyat: {price_b_str})\n\n"
        "Bu iki ürünü performans, kalite, fiyat/performans ve bilinen kronik şikayetler "
        "açısından karşılaştır. Bilinmeyen veya emin olunmayan kronik sorunlar için 'veri yok' yaz."
    )

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": _COMPARE_SYSTEM_INSTRUCTION}]},
        "contents": [
            {
                "role": "user",
                "parts": [{"text": user_prompt}],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.2,
        },
    }

    primary_model = (
        os.getenv("GEMINI_COMPARE_MODEL")
        or os.getenv("GEMINI_MODEL")
        or GEMINI_COMPARE_MODEL
        or "gemini-3-flash-preview"
    ).strip()
    candidate_models: list[str] = []
    for m in (primary_model, *_COMPARE_FALLBACK_MODELS):
        cm = (m or "").strip()
        if cm and cm not in candidate_models:
            candidate_models.append(cm)

    ok = False
    status = 0
    resp_text = ""
    for cand_model in candidate_models:
        endpoint = f"{_GEMINI_API_BASE}/{cand_model}:generateContent?key={api_key}"
        try:
            ok, status, resp_text = vision_reader._post_generate_content(
                endpoint,
                payload,
                max(5, int(timeout)),
            )
        except urllib.error.URLError as exc:
            return None, f"Gemini bağlantı hatası: {_mask_secrets(str(exc.reason), api_key)}"
        except TimeoutError:
            return None, f"Gemini isteği {timeout} saniye içinde zaman aşımına uğradı."
        except Exception as exc:
            return None, f"Gemini beklenmeyen hata: {_mask_secrets(str(exc), api_key)}"
        if ok or status not in (404, 503):
            break

    if not ok:
        if status in (401, 403):
            return None, "Gemini API anahtarı geçersiz veya yetkisiz."
        if status == 429:
            return None, "Gemini API kota sınırı (429) aşıldı."
        safe_detail = _mask_secrets(resp_text, api_key)[:240]
        return None, f"Gemini HTTP {status} hatası: {safe_detail}"

    try:
        parsed = _extract_gemini_json(resp_text)
    except Exception as exc:
        return None, f"Gemini yanıtı ayrıştırılamadı: {_mask_secrets(str(exc), api_key)}"

    winner = _WHITESPACE_RE.sub(" ", str(parsed.get("winner") or "")).strip() or "Kullanıma Göre Değişir"
    summary = _WHITESPACE_RE.sub(" ", str(parsed.get("summary") or "")).strip()
    verdict = _WHITESPACE_RE.sub(" ", str(parsed.get("verdict") or "")).strip()

    analysis = {
        "winner": winner,
        "summary": summary or "veri yok",
        "pros_a": _normalize_str_list(parsed.get("pros_a"), default_if_empty="veri yok"),
        "pros_b": _normalize_str_list(parsed.get("pros_b"), default_if_empty="veri yok"),
        "chronic_issues_a": _normalize_str_list(
            parsed.get("chronic_issues_a"),
            default_if_empty="veri yok",
        ),
        "chronic_issues_b": _normalize_str_list(
            parsed.get("chronic_issues_b"),
            default_if_empty="veri yok",
        ),
        "verdict": verdict or winner,
        "model": GEMINI_COMPARE_MODEL,
    }
    return analysis, None


async def run_quick_compare(
    item_a: str,
    item_b: str,
    serper_api_key: str = "",
    gemini_api_key: str = "",
    timeout: int = 20,
) -> dict[str, Any]:
    """İki ürün için paralel canlı fiyat araması ve isteğe bağlı Gemini karşılaştırması yapar."""
    clean_a = _WHITESPACE_RE.sub(" ", (item_a or "")).strip()
    clean_b = _WHITESPACE_RE.sub(" ", (item_b or "")).strip()
    req_timeout = max(5, int(timeout))

    if len(clean_a) < 2 or len(clean_b) < 2:
        return {
            "ok": False,
            "item_a": clean_a,
            "item_b": clean_b,
            "result_a": None,
            "result_b": None,
            "price_a_try": None,
            "price_b_try": None,
            "price_diff_try": None,
            "cheaper_item": None,
            "cheaper_side": None,
            "analysis": None,
            "analysis_error": None,
            "error": "Karşılaştırma için her iki ürün adı da en az 2 karakter olmalıdır.",
        }

    # 1) İki ürün için paralel canlı fiyat araması
    result_a, result_b = await asyncio.gather(
        _fetch_item_offers(clean_a, serper_api_key, req_timeout),
        _fetch_item_offers(clean_b, serper_api_key, req_timeout),
    )

    price_a = _extract_cheapest_price(result_a)
    price_b = _extract_cheapest_price(result_b)

    price_diff_try: float | None = None
    cheaper_item: str | None = None
    cheaper_side: str | None = None
    if price_a is not None and price_b is not None:
        price_diff_try = round(abs(price_a - price_b), 2)
        if price_a < price_b:
            cheaper_item = clean_a
            cheaper_side = "A"
        elif price_b < price_a:
            cheaper_item = clean_b
            cheaper_side = "B"
        else:
            cheaper_item = None
            cheaper_side = "equal"

    # 2) Gemini API anahtarı varsa kısa karşılaştırma + kronik sorun özeti al
    analysis: dict[str, Any] | None = None
    analysis_error: str | None = None
    clean_gemini = (gemini_api_key or "").strip()
    if clean_gemini:
        analysis, analysis_error = await asyncio.to_thread(
            _fetch_gemini_comparison_sync,
            clean_a,
            clean_b,
            price_a,
            price_b,
            clean_gemini,
            req_timeout,
        )
        if analysis_error:
            analysis_error = _mask_secrets(analysis_error, clean_gemini, serper_api_key)

    has_any_price_or_link = bool(
        (isinstance(result_a, dict) and result_a.get("ok"))
        or (isinstance(result_b, dict) and result_b.get("ok"))
    )
    overall_ok = has_any_price_or_link or (analysis is not None)

    error_msg: str | None = None
    if not overall_ok:
        err_parts = [
            str(r.get("error"))
            for r in (result_a, result_b)
            if isinstance(r, dict) and r.get("error")
        ]
        if analysis_error:
            err_parts.append(analysis_error)
        error_msg = _mask_secrets(
            " | ".join(err_parts) if err_parts else "Her iki ürün için de güncel veri alınamadı.",
            serper_api_key,
            gemini_api_key,
        )

    return {
        "ok": overall_ok,
        "item_a": clean_a,
        "item_b": clean_b,
        "result_a": result_a,
        "result_b": result_b,
        "price_a_try": price_a,
        "price_b_try": price_b,
        "price_diff_try": price_diff_try,
        "cheaper_item": cheaper_item,
        "cheaper_side": cheaper_side,
        "analysis": analysis,
        "analysis_error": analysis_error,
        "error": error_msg,
    }


def _format_offer_line(label: str, item_name: str, offer_res: dict[str, Any] | None) -> str:
    """Tek bir ürünün en ucuz fiyat + tıklanabilir mağaza satırını Telegram HTML olarak üretir."""
    name_esc = html.escape(item_name or "Ürün", quote=True)
    if not isinstance(offer_res, dict):
        return f"{label} <b>{name_esc}</b>: Canlı fiyat bulunamadı"

    cheapest = offer_res.get("cheapest_offer")
    if isinstance(cheapest, dict) and isinstance(cheapest.get("price_try"), (int, float)):
        price_str = html.escape(_format_try(float(cheapest["price_try"])), quote=True)
        seller_raw = str(cheapest.get("seller") or "Mağaza").strip()
        seller_esc = html.escape(seller_raw, quote=True)
        badge = "🛡️ " if cheapest.get("is_trusted") else ""
        url = str(cheapest.get("url") or "").strip()
        link_part = (
            f' — <a href="{html.escape(url, quote=True)}">Mağazaya Git</a>'
            if _is_valid_http_url(url)
            else ""
        )
        return f"{label} <b>{name_esc}</b>: <b>{price_str}</b> ({badge}{seller_esc}){link_part}"

    fallback_links = offer_res.get("fallback_links") or []
    if isinstance(fallback_links, list) and fallback_links:
        first_link = fallback_links[0]
        if isinstance(first_link, dict):
            url = str(first_link.get("url") or "").strip()
            seller_esc = html.escape(str(first_link.get("seller") or "Mağaza").strip(), quote=True)
            if _is_valid_http_url(url):
                return (
                    f'{label} <b>{name_esc}</b>: Canlı fiyat yok '
                    f'(<a href="{html.escape(url, quote=True)}">{seller_esc}</a>)'
                )

    return f"{label} <b>{name_esc}</b>: Canlı fiyat bulunamadı"


def _format_bullets(items: Any) -> str:
    """Kısa madde listesini tek satırda okunaklı HTML metnine dönüştürür."""
    if not isinstance(items, list) or not items:
        return "veri yok"
    cleaned = [html.escape(str(x).strip(), quote=True) for x in items if str(x or "").strip()]
    if not cleaned:
        return "veri yok"
    return " • ".join(cleaned[:3])


def format_compare_result_html(compare_res: dict[str, Any]) -> str:
    """Karşılaştırma sonucunu şık, kısa ve güvenli Telegram HTML kartına dönüştürür."""
    res = compare_res if isinstance(compare_res, dict) else {}
    item_a = str(res.get("item_a") or "Ürün A").strip()
    item_b = str(res.get("item_b") or "Ürün B").strip()
    item_a_esc = html.escape(item_a, quote=True)
    item_b_esc = html.escape(item_b, quote=True)

    lines: list[str] = [f"⚖️ <b>{item_a_esc} vs {item_b_esc}</b>", ""]

    # Canlı fiyat satırları
    lines.append(_format_offer_line("🅰️", item_a, res.get("result_a")))
    lines.append(_format_offer_line("🅱️", item_b, res.get("result_b")))

    # Fiyat farkı özeti
    price_diff = res.get("price_diff_try")
    cheaper_item = res.get("cheaper_item")
    cheaper_side = res.get("cheaper_side")
    if isinstance(price_diff, (int, float)) and math.isfinite(float(price_diff)):
        if float(price_diff) > 0 and cheaper_item:
            diff_esc = html.escape(_format_try(float(price_diff)), quote=True)
            cheaper_esc = html.escape(str(cheaper_item), quote=True)
            lines.append(f"💸 <b>Fiyat Farkı:</b> {diff_esc} (<b>{cheaper_esc}</b> daha ucuz)")
        elif cheaper_side == "equal":
            lines.append("💸 <b>Fiyat Farkı:</b> İki ürün şu an aynı fiyatta.")

    # Gemini karşılaştırma & kronik sorun özeti
    analysis = res.get("analysis")
    if isinstance(analysis, dict):
        summary = str(analysis.get("summary") or "").strip()
        if summary and summary.lower() != "veri yok":
            lines.append("")
            lines.append(f"📝 {html.escape(summary, quote=True)}")

        lines.append("")
        lines.append(f"✅ <b>{item_a_esc} Artıları:</b> {_format_bullets(analysis.get('pros_a'))}")
        lines.append(f"✅ <b>{item_b_esc} Artıları:</b> {_format_bullets(analysis.get('pros_b'))}")

        lines.append("")
        lines.append(
            f"⚠️ <b>Kronik Sorunlar ({item_a_esc}):</b> "
            f"{_format_bullets(analysis.get('chronic_issues_a'))}"
        )
        lines.append(
            f"⚠️ <b>Kronik Sorunlar ({item_b_esc}):</b> "
            f"{_format_bullets(analysis.get('chronic_issues_b'))}"
        )

        verdict = str(analysis.get("verdict") or analysis.get("winner") or "").strip()
        if verdict:
            lines.append("")
            lines.append(f"🏆 <b>Net Karar:</b> {html.escape(verdict, quote=True)}")
    elif not res.get("ok") and res.get("error"):
        lines.append("")
        lines.append(f"⚠️ {html.escape(str(res['error']), quote=True)}")

    out: list[str] = []
    total = 0
    for ln in lines:
        add_len = len(ln) + (1 if out else 0)
        if total + add_len > 3950:
            out.append("…")
            break
        out.append(ln)
        total += add_len
    return "\n".join(out)

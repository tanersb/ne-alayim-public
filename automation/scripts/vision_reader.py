"""Gemini Vision REST API tabanlı ürün görseli ve fiyat etiketi okuyucu.

Harici bağımlılık gerektirmez; yalnızca Python standart kütüphanesini kullanır.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import urllib.error
import urllib.request
from typing import Any

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_VISION_MODEL = (
    os.getenv("GEMINI_VISION_MODEL")
    or os.getenv("GEMINI_MODEL")
    or "gemini-3-flash-preview"
)
_VISION_FALLBACK_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
)
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB

_API_KEY_PATTERN = re.compile(r"(?:AIza[0-9A-Za-z_\-]{10,}|AQ\.[0-9A-Za-z._\-]{15,})")
_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_KEY_ERROR_HINTS = (
    "api_key_invalid",
    "api key not valid",
    "invalid api key",
    "api key expired",
    "api key",
    "permission_denied",
    "unauthenticated",
)

_SYSTEM_INSTRUCTION = """Sen Türkiye e-ticaret ve tüketici ürünleri konusunda uzman bir görsel analiz asistanısın.
Sana gönderilen ürün fotoğrafını, kutu etiketini, mağaza raf etiketini veya e-ticaret ekran görüntüsünü inceleyip ürünü en yüksek doğrulukla tanımlarsın.

Kurallar:
- Yalnızca görselde ve varsa kullanıcı notunda gerçekten görünen/okunan bilgileri kullan; uydurma model kodu yazma.
- Marka ve tam model kodunu (kapasite, watt, bellek, beden/numara gibi ayırt edici kodlar dahil) mümkün olduğunca eksiksiz çıkar.
- `search_query` alanını Akakçe, Cimri, Hepsiburada, Trendyol ve Amazon TR'de en isabetli sonucu verecek sade ve temiz Türkçe/global arama sorgusu olarak oluştur (gereksiz pazarlama sıfatlarını çıkar).
- Görselde TL cinsinden görünür bir fiyat etiketi veya satış fiyatı varsa `detected_price_try` alanına sayısal değer olarak yaz (ör. 4299.90); yoksa `null` dön.
- `confidence` alanı yalnızca `"yüksek"`, `"orta"` veya `"düşük"` değerlerinden biri olmalıdır.
- Yanıtın yalnızca geçerli bir JSON nesnesi olsun; markdown veya ek açıklama yazma.

İstenen JSON şeması:
{
  "brand": "Marka adı (örn. MSI, Apple, Nike) veya boş string",
  "model": "Tam model kodu / seri (örn. MAG A650BN 650W) veya boş string",
  "product_name": "Kısa ve net ürün adı (örn. MSI MAG A650BN 650W 80+ Bronze Güç Kaynağı)",
  "search_query": "Türkiye e-ticaret sitelerinde en doğru sonucu verecek temiz arama sorgusu",
  "detected_price_try": 0.0 veya null,
  "category": "Kısa Türkçe kategori adı (örn. güç kaynağı, ekran kartı, ayakkabı, telefon)",
  "confidence": "yüksek | orta | düşük",
  "notes": "Varsa kısa ek not (kapasite, renk, kutu/etiket detayı vb.)"
}"""


def _mask_api_key(text: str, api_key: str = "") -> str:
    """Metin veya hata mesajı içindeki Gemini API anahtarını maskeler."""
    masked = str(text or "")
    if api_key:
        replacement = "AQ.***" if api_key.startswith("AQ.") else "AIza***"
        masked = masked.replace(api_key, replacement)
    return _API_KEY_PATTERN.sub(
        lambda m: "AQ.***" if m.group(0).startswith("AQ.") else "AIza***",
        masked,
    )


def _base_result(
    *,
    ok: bool = False,
    brand: str = "",
    model: str = "",
    product_name: str = "",
    search_query: str = "",
    detected_price_try: float | None = None,
    category: str = "",
    confidence: str = "düşük",
    notes: str = "",
    error: str | None = None,
    invalid_key: bool = False,
) -> dict[str, Any]:
    """Standart dönüş şemasını üretir."""
    return {
        "ok": ok,
        "brand": brand,
        "model": model,
        "product_name": product_name,
        "search_query": search_query,
        "detected_price_try": detected_price_try,
        "category": category,
        "confidence": confidence,
        "notes": notes,
        "error": error,
        "invalid_key": invalid_key,
    }


def _extract_json_object(text: str) -> dict[str, Any]:
    """Model yanıtından markdown kod bloklarını temizleyip JSON nesnesini parse eder."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Gemini yanıtı boş döndü.")

    fence_match = _FENCE_PATTERN.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(cleaned[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Gemini yanıtı geçerli bir JSON nesnesi içermiyor.")


def _parse_price_try(value: Any) -> float | None:
    """Fiyat alanını güvenli biçimde pozitif float'a çevirir; geçersizse None döner."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return round(num, 2) if math.isfinite(num) and num > 0 else None

    raw = str(value).strip()
    if not raw:
        return None
    cleaned = re.sub(r"[^\d.,]", "", raw)
    if not cleaned:
        return None

    # Türkçe biçim (12.499,90) vs uluslararası biçim (12,499.90)
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) in (1, 2):
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")
    elif "." in cleaned:
        parts = cleaned.split(".")
        if len(parts[-1]) == 3 and len(parts[0]) >= 1:
            cleaned = cleaned.replace(".", "")

    try:
        num = float(cleaned)
    except ValueError:
        return None
    return round(num, 2) if num > 0 else None


def _normalize_confidence(value: Any) -> str:
    """Güven seviyesini yüksek/orta/düşük değerlerine normalize eder."""
    text = str(value or "").strip().lower()
    if text in ("yüksek", "yuksek", "high"):
        return "yüksek"
    if text in ("orta", "medium", "med"):
        return "orta"
    return "düşük"


def _clean_str(value: Any) -> str:
    """Alanı güvenli ve temiz tek satır/boşluk düzeninde string'e çevirir."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _extract_candidate_text(response_data: dict[str, Any]) -> str:
    """Gemini generateContent yanıtındaki metin parçalarını birleştirir."""
    candidates = response_data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0]
    if not isinstance(first, dict):
        return ""
    content = first.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ""
    texts: list[str] = []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            texts.append(part["text"])
    return "\n".join(texts).strip()


def _is_api_key_error(status: int, detail: str) -> bool:
    """HTTP durum kodu ve yanıt metnine göre API key hatası olup olmadığını belirler."""
    if status in (401, 403):
        return True
    if status == 400:
        lower_detail = (detail or "").lower()
        return any(hint in lower_detail for hint in _KEY_ERROR_HINTS)
    return False


def _post_generate_content(
    endpoint: str,
    payload: dict[str, Any],
    timeout: int,
) -> tuple[bool, int, str]:
    """Tek bir generateContent HTTP POST çağrısı yapar: (ok, status_code, body_or_error)."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            return True, status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:
            detail = str(exc)
        return False, int(exc.code), detail


def _analyze_product_image_sync(
    image_bytes: bytes,
    mime_type: str,
    api_key: str,
    model: str,
    caption: str,
    timeout: int,
) -> dict[str, Any]:
    """Gemini Vision REST API çağrısını senkron olarak yürütür ve çıktıyı normalize eder."""
    b64_data = base64.b64encode(image_bytes).decode("ascii")

    user_prompt = (
        "Bu görseldeki ürünü analiz et ve istenen JSON şemasına uygun şekilde "
        "marka, model, ürün adı, temiz Türkiye e-ticaret arama sorgusu, görünür TL fiyat, "
        "kategori, güven seviyesi ve kısa ek not bilgilerini çıkar."
    )
    clean_caption = _clean_str(caption)
    if clean_caption:
        user_prompt += f"\nKullanıcının görsele eklediği not: {clean_caption}"

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": _SYSTEM_INSTRUCTION}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": b64_data,
                        }
                    },
                    {"text": user_prompt},
                ],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    candidate_models: list[str] = []
    for m in (model, *_VISION_FALLBACK_MODELS):
        cm = (m or "").strip()
        if cm and cm not in candidate_models:
            candidate_models.append(cm)

    ok = False
    status = 0
    resp_text = ""
    for cand_model in candidate_models:
        endpoint = f"{GEMINI_API_BASE}/{cand_model}:generateContent?key={api_key}"
        try:
            ok, status, resp_text = _post_generate_content(endpoint, payload, timeout)
        except urllib.error.URLError as exc:
            safe_reason = _mask_api_key(str(exc.reason), api_key)
            return _base_result(
                ok=False,
                error=f"Gemini Vision API bağlantı hatası: {safe_reason}",
                invalid_key=False,
            )
        except TimeoutError:
            return _base_result(
                ok=False,
                error=f"Gemini Vision API isteği {timeout} saniye içinde zaman aşımına uğradı.",
                invalid_key=False,
            )
        except Exception as exc:
            safe_err = _mask_api_key(str(exc), api_key)
            return _base_result(
                ok=False,
                error=f"Gemini Vision API beklenmeyen hata: {safe_err}",
                invalid_key=False,
            )
        if ok:
            break
        # 404 (model yok) veya 503 (yoğunluk) durumunda sıradaki yedek modele geç
        if status not in (404, 503):
            break

    if not ok:
        if _is_api_key_error(status, resp_text):
            return _base_result(
                ok=False,
                error="Gemini API anahtarı geçersiz veya yetkisiz.",
                invalid_key=True,
            )
        if status == 429:
            return _base_result(
                ok=False,
                error="Gemini API kota sınırı (429) aşıldı. Lütfen biraz sonra tekrar deneyin.",
                invalid_key=False,
            )
        safe_detail = _mask_api_key(resp_text, api_key)[:300]
        return _base_result(
            ok=False,
            error=f"Gemini Vision API HTTP {status} hatası: {safe_detail}",
            invalid_key=False,
        )

    try:
        envelope = json.loads(resp_text)
        raw_text = _extract_candidate_text(envelope)
        parsed = _extract_json_object(raw_text)
    except Exception as exc:
        safe_err = _mask_api_key(str(exc), api_key)
        return _base_result(
            ok=False,
            error=f"Gemini Vision yanıtı ayrıştırılamadı: {safe_err}",
            invalid_key=False,
        )

    brand = _clean_str(parsed.get("brand"))
    model_code = _clean_str(parsed.get("model"))
    product_name = _clean_str(parsed.get("product_name"))
    search_query = _clean_str(parsed.get("search_query"))
    detected_price_try = _parse_price_try(parsed.get("detected_price_try"))
    category = _clean_str(parsed.get("category"))
    confidence = _normalize_confidence(parsed.get("confidence"))
    notes = _clean_str(parsed.get("notes"))

    if not product_name:
        product_name = _clean_str(f"{brand} {model_code}") or search_query
    if not search_query:
        search_query = _clean_str(f"{brand} {model_code}") or product_name

    if not product_name and not search_query:
        return _base_result(
            ok=False,
            brand=brand,
            model=model_code,
            product_name="",
            search_query="",
            detected_price_try=detected_price_try,
            category=category,
            confidence=confidence,
            notes=notes,
            error="Görselden net bir ürün tespit edilemedi.",
            invalid_key=False,
        )

    return _base_result(
        ok=True,
        brand=brand,
        model=model_code,
        product_name=product_name,
        search_query=search_query,
        detected_price_try=detected_price_try,
        category=category,
        confidence=confidence,
        notes=notes,
        error=None,
        invalid_key=False,
    )


async def analyze_product_image(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    api_key: str = "",
    model: str | None = None,
    caption: str = "",
    timeout: int = 30,
) -> dict[str, Any]:
    """Ürün görselini Gemini Vision REST API ile analiz edip yapılandırılmış sözlük döner."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return _base_result(
            ok=False,
            error="Gemini API anahtarı tanımlı değil.",
            invalid_key=True,
        )

    if not isinstance(image_bytes, (bytes, bytearray)) or len(image_bytes) == 0:
        return _base_result(
            ok=False,
            error="Görsel verisi boş.",
            invalid_key=False,
        )

    if len(image_bytes) > MAX_IMAGE_BYTES:
        return _base_result(
            ok=False,
            error="Görsel boyutu 10 MB sınırını aşıyor.",
            invalid_key=False,
        )

    active_mime = (mime_type or "image/jpeg").strip().lower()
    env_model = (os.getenv("GEMINI_VISION_MODEL") or os.getenv("GEMINI_MODEL") or "").strip()
    active_model = (model or env_model or "gemini-3-flash-preview").strip() or "gemini-3-flash-preview"
    active_timeout = max(5, int(timeout))

    return await asyncio.to_thread(
        _analyze_product_image_sync,
        bytes(image_bytes),
        active_mime,
        clean_key,
        active_model,
        caption,
        active_timeout,
    )

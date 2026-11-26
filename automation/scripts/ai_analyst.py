"""Gemini REST API + Google Search Grounding tabanlı Türkiye satın alma analiz motoru.

Harici bağımlılık gerektirmez; yalnızca Python standart kütüphanesini kullanır.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import urllib.error
import urllib.request
from typing import Any

try:
    from . import profile_loader
except ImportError:  # pragma: no cover - doğrudan script dizininden çalıştırma yedeği
    import profile_loader  # type: ignore[no-redef]

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
_FALLBACK_MODELS = ("gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-flash-latest")
_API_KEY_PATTERN = re.compile(r"(?:AIza[0-9A-Za-z_\-]{10,}|AQ\.[0-9A-Za-z._\-]{15,})")
_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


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
        candidate = cleaned[start : end + 1]
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Gemini yanıtı geçerli bir JSON nesnesi içermiyor.")


def _to_finite_float(value: Any) -> float | None:
    """Değeri sonlu float'a çevirir; geçersizse None döndürür."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _parse_price_try(item: dict[str, Any]) -> float | None:
    """Model veya top3 öğesinden sayısal TL fiyatını çıkarır."""
    direct = _to_finite_float(item.get("price_try"))
    if direct is not None and direct > 0:
        return direct

    raw_price = item.get("price")
    if isinstance(raw_price, (int, float)):
        val = _to_finite_float(raw_price)
        return val if val is not None and val > 0 else None

    if not isinstance(raw_price, str):
        return None

    match = re.search(r"(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)", raw_price)
    if not match:
        return None
    token = match.group(1)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", token):
        token = token.replace(".", "").replace(",", ".")
    elif "," in token and "." not in token:
        token = token.replace(",", ".")
    parsed = _to_finite_float(token)
    return parsed if parsed is not None and parsed > 0 else None


def _build_prompt(
    query: str,
    profile: dict[str, Any] | None = None,
    user_answers: dict[str, Any] | str | None = None,
    budget_info: dict[str, Any] | None = None,
    live_seed_results: list[dict[str, Any]] | dict[str, Any] | None = None,
    search_results: dict[str, Any] | None = None,
) -> str:
    """Kategori profili, kullanıcı yanıtları, bütçe ve canlı link verisiyle Türkçe prompt üretir."""
    active_profile = profile or {}
    category = str(active_profile.get("category") or "_generic")
    weights = active_profile.get("weights") or {}
    required_specs = active_profile.get("required_specs") or []
    complaint_taxonomy = active_profile.get("complaint_taxonomy") or {}
    red_flags = active_profile.get("red_flags") or []
    stretch_pct = active_profile.get("stretch_budget_pct", 20)

    context_blocks: list[str] = [
        f"Kategori Profili: {category}",
        f"Ağırlık Kriterleri (weights): {json.dumps(weights, ensure_ascii=False)}",
        f"Zorunlu Teknik Özellikler (required_specs): {json.dumps(required_specs, ensure_ascii=False)}",
        f"Şikayet Taksonomisi (complaint_taxonomy): {json.dumps(complaint_taxonomy, ensure_ascii=False)}",
        f"Kırmızı Bayraklar (red_flags): {json.dumps(red_flags, ensure_ascii=False)}",
        f"Ekstra Öneri Bütçe Esnekliği (stretch_budget_pct): %{stretch_pct}",
    ]

    if user_answers:
        answers_text = (
            user_answers
            if isinstance(user_answers, str)
            else json.dumps(user_answers, ensure_ascii=False)
        )
        context_blocks.append(f"Kullanıcı Yanıtları: {answers_text}")
    else:
        context_blocks.append(
            "Kullanıcı Yanıtları: Genel Değerlendirme modu (kullanıcı ek yanıt vermedi; kategori varsayılanlarını kullan)."
        )

    if budget_info and budget_info.get("budget_try"):
        budget_try = budget_info["budget_try"]
        strict_flag = bool(budget_info.get("strict_budget"))
        limit_mode = "Kesin Limit (ana kazanan bütçe içinde kalmalı)" if strict_flag else "Esnek Bütçe"
        context_blocks.append(
            f"Bütçe Bilgisi: {budget_try} TL ({limit_mode}; gerekirse en fazla %{stretch_pct} üstünde seviye atlatan ekstra öneri belirt)"
        )
    else:
        context_blocks.append("Bütçe Bilgisi: Belirtilmedi (genel F/P ve segment dengesi)")

    if live_seed_results:
        context_blocks.append(
            f"Kullanıcı Linkinden Canlı Çekilen Fiyat/Satıcı Verisi (öncelikli gerçek referans): "
            f"{json.dumps(live_seed_results, ensure_ascii=False)}"
        )

    if isinstance(search_results, dict):
        prod_items = search_results.get("product_results") or []
        comp_items = search_results.get("complaint_results") or []
        trimmed_products = [
            {
                "title": str(it.get("title") or "")[:120],
                "url": str(it.get("url") or "")[:240],
                "snippet": str(it.get("snippet") or "")[:220],
            }
            for it in prod_items[:6]
            if isinstance(it, dict)
        ]
        trimmed_complaints = [
            {
                "title": str(it.get("title") or "")[:120],
                "url": str(it.get("url") or "")[:240],
                "snippet": str(it.get("snippet") or "")[:220],
            }
            for it in comp_items[:4]
            if isinstance(it, dict)
        ]
        if trimmed_products or trimmed_complaints:
            search_payload = {
                "product_results": trimmed_products,
                "complaint_results": trimmed_complaints,
            }
            serialized_search = json.dumps(search_payload, ensure_ascii=False)[:3500]
            context_blocks.append(
                "Web Arama API Bulguları (GERÇEK URL ve kullanıcı şikayeti özetleri — "
                "öncelikli olarak bu gerçek URL'leri ve bulguları kullan, uydurma URL üretme): "
                f"{serialized_search}"
            )

    weight_keys = list(weights.keys()) if isinstance(weights, dict) and weights else ["Performans", "Kalite", "F/P"]
    criteria_scores_example = {k: 8.5 for k in weight_keys}
    context_section = "\n".join(f"- {line}" for line in context_blocks)

    return f"""Sen Türkiye piyasası odaklı uzman bir satın alma ve ürün analiz asistanısın.
Kullanıcı sorgusu: "{query}"

Bağlam ve Kategori Cetveli:
{context_section}

Görevin:
1. Google Search aracını kullanarak bu ürün/kategori için Türkiye piyasasındaki güncel fiyatları, teknik özellikleri, kullanıcı şikayetlerini (Şikayetvar, forumlar, YouTube/yorumlar), yetkili/resmi satıcıları, kargo/taksit ve varsa gizli ek masrafları (filtre, keçe, adaptör, sarf malzeme vb.) araştır.
2. En mantıklı modelleri karşılaştır, en iyi ilk 3 seçimi belirle ve her biri için kanıta dayalı artı/eksi değerlendirmesi yap.
3. Arama linkleri (?q=, /ara?, /sr?) KESİNLİKLE yasaktır; yalnızca doğrudan ürün veya resmi mağaza URL'si ver. Emin olmadığın veriyi uydurma ("veri yok" veya null yaz).
4. Her model için kategori ağırlık anahtarlarına (`{", ".join(weight_keys)}`) karşılık `criteria_scores` (0-10 arası sayısal puanlar), 2-3 yıllık TCO (`tco_note`), gizli ek masraf uyarısı (`extra_cost_warning`), kutu içeriği (`box_contents`), banka bazlı taksit notu (`installment_note`), satıcı adı (`seller_name`), satıcı puanı (`seller_score`) ve sayısal TL fiyatı (`price_try`) alanlarını doldur.
5. Yanıt olarak SADECE aşağıdaki şemaya birebir uyan **saf JSON** döndür. Başka hiçbir açıklama, giriş/çıkış cümlesi veya ek metin yazma:

{{
  "title": "Kategori / Ürün Başlığı",
  "budget_note": "Genel Değerlendirme veya Bütçe Özeti",
  "summary_text": "Kısa 2-3 cümlelik net karar özeti",
  "warning_banner": "Varsa fiyat tuzağı / sakın alma / dikkat uyarısı",
  "top3": [
    {{
      "badge": "🏆 1. SEÇİM (EN İYİ F/P)",
      "score": 90.0,
      "name": "Ürün Adı",
      "description": "Kısa kanıtlı açıklama (artı/eksi/şikayet)",
      "spec_line_1": "Ölçü/Özellik özeti",
      "spec_line_2": "Kargo / TCO / Satıcı özeti",
      "price": "1.484 TL",
      "price_try": 1484.0,
      "url": "https://..."
    }}
  ],
  "models": [
    {{
      "name": "Ürün Adı",
      "note": "Kısa not",
      "total": 90.0,
      "criteria_scores": {json.dumps(criteria_scores_example, ensure_ascii=False)},
      "sub1": "9.0",
      "sub2": "8.5",
      "sub3": "9.0",
      "price": "1.484 TL",
      "price_try": 1484.0,
      "seller_name": "Satıcı Adı",
      "seller_score": 9.4,
      "installment_note": "Vade farksız 3-6 taksit",
      "tco_note": "2-3 yıllık tahmini sarf/elektrik maliyeti",
      "extra_cost_warning": "Varsa kutudan çıkmayan parça veya ek masraf",
      "box_contents": "Kutu içeriği özeti",
      "url": "https://...",
      "risk": "Kullanıcı şikayetleri & risk özeti"
    }}
  ],
  "criteria_labels": {json.dumps(weight_keys, ensure_ascii=False)}
}}"""


def compute_weighted_scores(
    models: list[dict[str, Any]],
    weights: dict[str, Any],
) -> list[dict[str, Any]]:
    """Modellerin ``criteria_scores`` (veya ``sub1/2/3``) puanlarını ağırlıklarla 0-100 ölçeğinde hesaplar."""
    if not models:
        return []

    numeric_weights: dict[str, float] = {}
    if isinstance(weights, dict):
        for key, raw_w in weights.items():
            w_val = _to_finite_float(raw_w)
            if w_val is not None and w_val > 0:
                numeric_weights[str(key)] = w_val

    weight_sum = sum(numeric_weights.values())
    norm_weights = (
        {k: (v / weight_sum) * 100.0 for k, v in numeric_weights.items()}
        if weight_sum > 0
        else {}
    )

    scored_models: list[dict[str, Any]] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        item = dict(model)
        criteria = item.get("criteria_scores")

        total_score: float | None = None

        if isinstance(criteria, dict) and norm_weights:
            matched_sum = 0.0
            matched_weight = 0.0
            for key, w_norm in norm_weights.items():
                s_val = _to_finite_float(criteria.get(key))
                if s_val is not None:
                    clamped = max(0.0, min(10.0, s_val))
                    matched_sum += (clamped / 10.0) * w_norm
                    matched_weight += w_norm
            if matched_weight > 0:
                total_score = (matched_sum / matched_weight) * 100.0
        elif isinstance(criteria, dict) and not norm_weights:
            vals = [
                max(0.0, min(10.0, v))
                for v in (_to_finite_float(val) for val in criteria.values())
                if v is not None
            ]
            if vals:
                total_score = (sum(vals) / len(vals)) * 10.0

        if total_score is None:
            sub_vals = [
                _to_finite_float(item.get("sub1")),
                _to_finite_float(item.get("sub2")),
                _to_finite_float(item.get("sub3")),
            ]
            if norm_weights:
                weight_list = list(norm_weights.values())
                paired_sum = 0.0
                paired_weight = 0.0
                for idx, s_val in enumerate(sub_vals):
                    if s_val is not None and idx < len(weight_list):
                        clamped = max(0.0, min(10.0, s_val))
                        paired_sum += (clamped / 10.0) * weight_list[idx]
                        paired_weight += weight_list[idx]
                if paired_weight > 0:
                    total_score = (paired_sum / paired_weight) * 100.0
            else:
                valid_subs = [max(0.0, min(10.0, s)) for s in sub_vals if s is not None]
                if valid_subs:
                    total_score = (sum(valid_subs) / len(valid_subs)) * 10.0

        if total_score is None:
            existing_total = _to_finite_float(item.get("total"))
            total_score = existing_total if existing_total is not None else 0.0

        item["total"] = round(total_score, 1)
        scored_models.append(item)

    scored_models.sort(key=lambda m: _to_finite_float(m.get("total")) or 0.0, reverse=True)
    return scored_models


def _model_to_top3_entry(model: dict[str, Any], rank: int) -> dict[str, Any]:
    """Model sözlüğünü top3 kart formatına dönüştürür."""
    badges = (
        "🏆 1. SEÇİM (EN İYİ F/P)",
        "🥈 2. SEÇİM (GÜÇLÜ ALTERNATİF)",
        "🥉 3. SEÇİM (EKONOMİK / DENGELİ)",
    )
    badge = badges[rank] if rank < len(badges) else f"#{rank + 1} SEÇİM"
    price_val = _parse_price_try(model)
    price_str = model.get("price") or (f"{price_val:,.0f} TL".replace(",", ".") if price_val else "veri yok")
    spec_2_parts = [
        p
        for p in (
            model.get("seller_name"),
            model.get("installment_note"),
            model.get("tco_note"),
        )
        if p
    ]
    return {
        "badge": badge,
        "score": round(_to_finite_float(model.get("total")) or 0.0, 1),
        "name": model.get("name", "Bilinmeyen Model"),
        "description": model.get("note") or model.get("risk") or "",
        "spec_line_1": model.get("box_contents") or model.get("note") or "",
        "spec_line_2": " | ".join(str(p) for p in spec_2_parts),
        "price": price_str,
        "price_try": price_val,
        "url": model.get("url", ""),
    }


def apply_budget_and_stretch(
    data: dict[str, Any],
    budget_try: float | None = None,
    strict_budget: bool = False,
    stretch_budget_pct: float = 20.0,
) -> dict[str, Any]:
    """Kesin bütçe limiti varsa ana ``top3``'ü bütçe içinden seçer; üstün modeli ``stretch_recommendation``'a alır."""
    result = dict(data)
    if not budget_try or budget_try <= 0 or not strict_budget:
        return result

    models = [m for m in (result.get("models") or []) if isinstance(m, dict)]
    if not models:
        return result

    within_budget: list[dict[str, Any]] = []
    over_budget: list[dict[str, Any]] = []
    for model in models:
        price = _parse_price_try(model)
        if price is None or price <= budget_try:
            within_budget.append(model)
        else:
            over_budget.append(model)

    existing_top3_by_name = {
        str(item.get("name", "")).strip().lower(): item
        for item in (result.get("top3") or [])
        if isinstance(item, dict) and item.get("name")
    }

    new_top3: list[dict[str, Any]] = []
    for idx, model in enumerate(within_budget[:3]):
        key = str(model.get("name", "")).strip().lower()
        if key in existing_top3_by_name:
            entry = dict(existing_top3_by_name[key])
            entry["score"] = round(_to_finite_float(model.get("total")) or _to_finite_float(entry.get("score")) or 0.0, 1)
            new_top3.append(entry)
        else:
            new_top3.append(_model_to_top3_entry(model, idx))

    if new_top3:
        result["top3"] = new_top3

    best_within_score = max(
        (_to_finite_float(m.get("total")) or 0.0 for m in within_budget),
        default=0.0,
    )
    max_stretch_price = budget_try * (1.0 + (max(0.0, float(stretch_budget_pct)) / 100.0))

    stretch_candidates: list[dict[str, Any]] = []
    for model in over_budget:
        price = _parse_price_try(model)
        score = _to_finite_float(model.get("total")) or 0.0
        if price is not None and budget_try < price <= max_stretch_price and score > best_within_score:
            stretch_candidates.append(model)

    if stretch_candidates:
        stretch_candidates.sort(
            key=lambda m: _to_finite_float(m.get("total")) or 0.0,
            reverse=True,
        )
        best_stretch = dict(stretch_candidates[0])
        stretch_price = _parse_price_try(best_stretch) or budget_try
        over_try = round(stretch_price - budget_try, 2)
        over_pct = round((over_try / budget_try) * 100.0, 1)
        stretch_payload = {
            "name": best_stretch.get("name", ""),
            "score": round(_to_finite_float(best_stretch.get("total")) or 0.0, 1),
            "price": best_stretch.get("price") or f"{stretch_price:,.0f} TL".replace(",", "."),
            "price_try": stretch_price,
            "over_budget_try": over_try,
            "over_budget_pct": over_pct,
            "url": best_stretch.get("url", ""),
            "note": (
                f"Bütçenin %{over_pct} ({over_try:,.0f} TL) üzerinde ancak "
                f"{round(_to_finite_float(best_stretch.get('total')) or 0.0, 1)} puanla seviye atlatan ekstra öneri."
            ),
        }
        result["stretch_recommendation"] = stretch_payload
        existing_banner = str(result.get("warning_banner") or "").strip()
        stretch_banner = (
            f"Ekstra Öneri: {stretch_payload['name']} ({stretch_payload['price']}, "
            f"Puan: {stretch_payload['score']}) bütçenin %{over_pct} üzerinde seviye atlatıyor."
        )
        result["warning_banner"] = (
            f"{existing_banner} | {stretch_banner}" if existing_banner else stretch_banner
        )

    return result


def _post_generate_content(
    endpoint: str,
    payload: dict[str, Any],
    api_key: str,
    timeout: int,
) -> tuple[bool, int, str]:
    """Tek bir generateContent HTTP POST çağrısı yapar: (ok, status_code, body_or_error)."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "x-goog-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, int(getattr(resp, "status", 200)), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:
            detail = str(exc)
        return False, int(exc.code), detail


def _request_gemini_sync(
    query: str,
    api_key: str,
    model: str,
    timeout: int,
    profile: dict[str, Any] | None = None,
    user_answers: dict[str, Any] | str | None = None,
    budget_info: dict[str, Any] | None = None,
    live_seed_results: list[dict[str, Any]] | dict[str, Any] | None = None,
    search_results: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gemini generateContent REST çağrısını senkron olarak yürütür (model & grounding fallback destekli)."""
    active_profile = profile if profile is not None else profile_loader.select_profile_for_query(query)
    active_budget = budget_info if budget_info is not None else profile_loader.extract_budget_from_query(query)

    prompt_text = _build_prompt(
        query,
        profile=active_profile,
        user_answers=user_answers,
        budget_info=active_budget,
        live_seed_results=live_seed_results,
        search_results=search_results,
    )

    candidate_models = [model] + [m for m in _FALLBACK_MODELS if m != model]
    raw_body: str | None = None
    used_grounding = True
    last_err: dict[str, Any] | None = None

    try:
        for cand_model in candidate_models:
            endpoint = f"{GEMINI_API_BASE}/{cand_model}:generateContent"
            base_payload: dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.2},
            }
            ok, status, resp_text = _post_generate_content(endpoint, base_payload, api_key, timeout)
            if ok:
                raw_body = resp_text
                used_grounding = True
                break

            if status in (401, 403):
                return {
                    "ok": False,
                    "invalid_key": True,
                    "error": "Gemini API anahtarı geçersiz veya yetkisiz.",
                }

            if status == 400:
                lower_detail = resp_text.lower()
                if "google_search" not in lower_detail and "tool" not in lower_detail:
                    return {
                        "ok": False,
                        "invalid_key": True,
                        "error": "Gemini API anahtarı geçersiz veya yetkisiz.",
                    }
                # google_search aracı bu anahtar/modelde desteklenmiyorsa araçsız tekrar dene
                no_tool_payload = {
                    "contents": base_payload["contents"],
                    "generationConfig": base_payload["generationConfig"],
                }
                ok2, status2, resp2 = _post_generate_content(endpoint, no_tool_payload, api_key, timeout)
                if ok2:
                    raw_body = resp2
                    used_grounding = False
                    break
                status, resp_text = status2, resp2

            if status == 429:
                # Ücretsiz katmanda google_search kotası 0 olabiliyor; araçsız dene
                no_tool_payload = {
                    "contents": base_payload["contents"],
                    "generationConfig": base_payload["generationConfig"],
                }
                ok2, status2, resp2 = _post_generate_content(endpoint, no_tool_payload, api_key, timeout)
                if ok2:
                    raw_body = resp2
                    used_grounding = False
                    break
                if status2 in (404, 503):
                    last_err = {
                        "ok": False,
                        "invalid_key": False,
                        "error": f"Gemini API HTTP {status2} hatası: {_mask_api_key(resp2, api_key)[:300]}",
                    }
                    continue
                if status2 == 429:
                    last_err = {
                        "ok": False,
                        "invalid_key": False,
                        "error": "Gemini API ücretsiz kota sınırı (429) aşıldı. Birkaç dakika sonra tekrar deneyin.",
                    }
                    continue

            if status in (404, 503):
                last_err = {
                    "ok": False,
                    "invalid_key": False,
                    "error": f"Gemini API HTTP {status} hatası: {_mask_api_key(resp_text, api_key)[:300]}",
                }
                continue

            safe_detail = _mask_api_key(resp_text, api_key)[:300]
            return {
                "ok": False,
                "invalid_key": False,
                "error": f"Gemini API HTTP {status} hatası: {safe_detail}",
            }
    except urllib.error.URLError as exc:
        safe_reason = _mask_api_key(str(exc.reason), api_key)
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Gemini API bağlantı hatası: {safe_reason}",
        }
    except TimeoutError:
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Gemini API isteği {timeout} saniye içinde zaman aşımına uğradı.",
        }
    except Exception as exc:
        safe_err = _mask_api_key(str(exc), api_key)
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Beklenmeyen istek hatası: {safe_err}",
        }

    if raw_body is None:
        return last_err or {
            "ok": False,
            "invalid_key": False,
            "error": "Gemini API uygun bir modelden yanıt alamadı.",
        }

    try:
        response_json = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Gemini API ham JSON yanıtı çözümlenemedi: {exc}",
        }

    candidates = response_json.get("candidates") or []
    if not candidates:
        block_reason = (response_json.get("promptFeedback") or {}).get("blockReason")
        reason_text = f" (Sebep: {block_reason})" if block_reason else ""
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Gemini yanıt adayı üretmedi{reason_text}.",
        }

    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text_chunks = [
        part.get("text", "")
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ]
    combined_text = "\n".join(text_chunks).strip()

    try:
        parsed_dict = _extract_json_object(combined_text)
    except Exception as exc:
        safe_err = _mask_api_key(str(exc), api_key)
        return {
            "ok": False,
            "invalid_key": False,
            "error": f"Gemini çıktısı JSON olarak ayrıştırılamadı: {safe_err}",
        }

    weights = active_profile.get("weights") or {}
    if isinstance(parsed_dict.get("models"), list) and parsed_dict["models"]:
        parsed_dict["models"] = compute_weighted_scores(parsed_dict["models"], weights)

    parsed_dict.setdefault("category", active_profile.get("category", "_generic"))
    if not parsed_dict.get("criteria_labels") and isinstance(weights, dict) and weights:
        parsed_dict["criteria_labels"] = list(weights.keys())

    stretch_pct = _to_finite_float(active_profile.get("stretch_budget_pct"))
    parsed_dict = apply_budget_and_stretch(
        parsed_dict,
        budget_try=_to_finite_float((active_budget or {}).get("budget_try")),
        strict_budget=bool((active_budget or {}).get("strict_budget")),
        stretch_budget_pct=stretch_pct if stretch_pct is not None else 20.0,
    )

    if not used_grounding:
        parsed_dict["grounding_fallback"] = True
        note = "ℹ️ Google Search Grounding ücretsiz kotada kapalı olduğu için standart model bilgisi + canlı link doğrulama kullanıldı."
        existing_warn = str(parsed_dict.get("warning_banner") or "").strip()
        parsed_dict["warning_banner"] = f"{existing_warn} | {note}" if existing_warn else note

    return {"ok": True, "data": parsed_dict}


async def analyze_product_with_gemini(
    query: str,
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
    timeout: int = 60,
    profile: dict[str, Any] | None = None,
    user_answers: dict[str, Any] | str | None = None,
    budget_info: dict[str, Any] | None = None,
    live_seed_results: list[dict[str, Any]] | dict[str, Any] | None = None,
    search_results: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gemini Search Grounding kullanarak kategori profili destekli satın alma analizi yapar."""
    clean_query = (query or "").strip()
    clean_key = (api_key or "").strip()

    if not clean_key:
        return {
            "ok": False,
            "invalid_key": True,
            "error": "Gemini API anahtarı geçersiz veya yetkisiz.",
        }
    if not clean_query:
        return {
            "ok": False,
            "invalid_key": False,
            "error": "Analiz için ürün veya kategori sorgusu boş olamaz.",
        }

    return await asyncio.to_thread(
        _request_gemini_sync,
        clean_query,
        clean_key,
        model,
        timeout,
        profile,
        user_answers,
        budget_info,
        live_seed_results,
        search_results,
    )

"""Google Shopping (Serper.dev) üzerinden TR fiyat ve satıcı bulucu."""

from __future__ import annotations

import asyncio
import html
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:
    from . import price_fetcher
except ImportError:
    try:
        from scripts import price_fetcher  # type: ignore[no-redef]
    except ImportError:
        try:
            import price_fetcher  # type: ignore[no-redef]
        except ImportError:
            price_fetcher = None  # type: ignore[assignment]

_SERPER_SHOPPING_URL = "https://google.serper.dev/shopping"
_SERPER_SEARCH_URL = "https://google.serper.dev/search"
_USER_AGENT = "SatinAlirken-ShoppingFinder/1.0"
_SEARCH_URL_PATTERNS = ("?q=", "&q=", "/ara?", "/sr?")

TRUSTED_SELLER_KEYWORDS: tuple[str, ...] = (
    "amazon.com.tr",
    "hepsiburada",
    "vatanbilgisayar",
    "vatan bilgisayar",
    "itopya",
    "incehesap",
    "teknosa",
    "mediamarkt",
    "sinerji",
    "gaming.gen.tr",
    "qp.com.tr",
    "troy",
    "pt.com.tr",
    "apple",
    "samsung",
    "dyson",
    "bosch",
    "arcelik",
    "beko",
    "migros",
    "a101",
    "bim",
    "decathlon",
)

_TR_CHAR_MAP = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Ş": "s",
        "ş": "s",
        "Ğ": "g",
        "ğ": "g",
        "Ü": "u",
        "ü": "u",
        "Ö": "o",
        "ö": "o",
        "Ç": "c",
        "ç": "c",
    }
)


def _normalize_text(text: str) -> str:
    """Türkçe karakterleri ASCII karşılıklarına indirgeyerek küçük harfe çevirir."""
    folded = (text or "").translate(_TR_CHAR_MAP).lower()
    # "İ".lower() kaynaklı birleşik nokta karakterini temizle
    folded = folded.replace("\u0307", "")
    return re.sub(r"\s+", " ", folded).strip()


def _mask_secrets(text: str, *secrets: str) -> str:
    """Hata mesajlarındaki API anahtarlarını maskeler."""
    masked = str(text)
    for secret in secrets:
        if secret:
            masked = masked.replace(secret, "***")
    masked = re.sub(
        r"([?&](?:key|cx|api_key)=)[^&\s]+",
        r"\1***",
        masked,
        flags=re.IGNORECASE,
    )
    return masked


def _parse_price(raw: Any) -> float | None:
    """Mevcut price_fetcher.parse_turkish_price ile fiyatı float TRY'ye çevirir."""
    if price_fetcher is not None and hasattr(price_fetcher, "parse_turkish_price"):
        return price_fetcher.parse_turkish_price(raw)

    # Fallback: price_fetcher import edilemezse temel TR fiyat ayrıştırıcı
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if math.isfinite(val) and val > 0 else None

    text = str(raw).strip()
    if not text:
        return None
    has_try = bool(re.search(r"(?i)\b(?:try|tl)\b", text) or "₺" in text)
    has_foreign = bool(re.search(r"(?i)(?:[$€£]|\b(?:usd|eur|gbp)\b)", text))
    if has_foreign and not has_try:
        return None

    cleaned = re.sub(r"(?i)\b(?:try|tl)\b", "", text).replace("₺", "").strip()
    match = re.search(r"\d[\d.,\s]*\d|\d+", cleaned)
    if not match:
        return None
    num_str = re.sub(r"\s+", "", match.group(0))
    if "." in num_str and "," in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        num_str = num_str.replace(",", ".") if len(parts) == 2 and len(parts[1]) in (1, 2) else num_str.replace(",", "")
    elif "." in num_str:
        parts = num_str.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            num_str = num_str.replace(".", "")

    try:
        val = float(num_str)
        return round(val, 2) if math.isfinite(val) and val > 0 else None
    except ValueError:
        return None


def _is_valid_http_url(url: str) -> bool:
    lower = (url or "").strip().lower()
    return lower.startswith("http://") or lower.startswith("https://")


def _is_search_url(url: str) -> bool:
    lower = (url or "").strip().lower()
    if not _is_valid_http_url(lower):
        return True
    return any(pattern in lower for pattern in _SEARCH_URL_PATTERNS)


def _canonical_url_key(url: str) -> str:
    """URL bazlı tekilleştirme için temel anahtar üretir."""
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = parsed.path.rstrip("/")
        # Tracking parametrelerini atıp anlamlı query parametrelerini koru
        kept_params = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith(("utm_", "gclid", "srsltid", "ref", "fbclid"))
        ]
        query = urllib.parse.urlencode(sorted(kept_params))
        return f"{host}{path}?{query}" if query else f"{host}{path}"
    except Exception:
        return (url or "").strip().lower()


def is_trusted_seller(seller: str, url: str) -> bool:
    """Satıcı adı veya mağaza domain'i güvenilir/yetkili TR listesindeyse True döner."""
    norm_seller = _normalize_text(seller)
    host = ""
    if url:
        try:
            host = _normalize_text(urllib.parse.urlsplit(url.strip()).hostname or "")
        except Exception:
            host = ""

    host_labels = [lbl for lbl in host.split(".") if lbl and lbl != "www"]

    for kw in TRUSTED_SELLER_KEYWORDS:
        norm_kw = _normalize_text(kw)
        if not norm_kw:
            continue

        # 1) Domain eşleşmesi (ürün slug'ındaki marka adıyla yanlış eşleşmeyi önler)
        if host:
            if "." in norm_kw:
                if host == norm_kw or host.endswith("." + norm_kw):
                    return True
            else:
                kw_compact = norm_kw.replace(" ", "")
                if any(lbl == kw_compact or lbl.startswith(kw_compact + "-") for lbl in host_labels):
                    return True
                # Örn: troyestore.com, mediamarkt.com.tr, vatanbilgisayar.com
                if len(kw_compact) >= 4 and any(lbl.startswith(kw_compact) for lbl in host_labels):
                    return True

        # 2) Satıcı adı eşleşmesi (kelime sınırı ile)
        if norm_seller:
            if "." in norm_kw:
                if norm_kw in norm_seller:
                    return True
            else:
                if re.search(rf"(?:^|[^a-z0-9]){re.escape(norm_kw)}(?:[^a-z0-9]|$)", norm_seller):
                    return True

    return False


def _post_serper_sync(
    endpoint: str,
    payload_dict: dict[str, Any],
    api_key: str,
    timeout: int = 12,
) -> dict[str, Any]:
    """Serper.dev endpoint'ine senkron POST isteği atar; API anahtarını maskeler."""
    body = json.dumps(payload_dict).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            parsed_data = json.loads(resp.read().decode("utf-8", errors="replace"))
        data = parsed_data if isinstance(parsed_data, dict) else {}
        return {"ok": True, "data": data, "invalid_key": False, "error": None}
    except urllib.error.HTTPError as exc:
        body_text = ""
        try:
            raw_body = exc.read()
            body_text = raw_body.decode("utf-8", errors="replace") if raw_body else ""
        except Exception:
            body_text = ""
        status = getattr(exc, "code", None)
        detail = _mask_secrets(body_text or str(exc.reason or exc), api_key)[:240]
        return {
            "ok": False,
            "data": {},
            "invalid_key": status in (401, 403),
            "error": f"HTTP {status}: {detail}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "data": {},
            "invalid_key": False,
            "error": _mask_secrets(str(exc), api_key),
        }


def _extract_seller_from_url(url: str) -> str:
    """Satıcı adı boşsa URL host bilgisinden okunabilir mağaza adı çıkarır."""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def _parse_shopping_offers(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Serper /shopping yanıtını normalize eder, fiyata göre sıralar ve tekilleştirir."""
    parsed: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue

        price_try = _parse_price(item.get("price"))
        if price_try is None:
            price_try = _parse_price(item.get("extractedPrice"))
        if price_try is None or price_try <= 0:
            continue

        url = str(item.get("link") or "").strip()
        if not _is_valid_http_url(url) or _is_search_url(url):
            continue

        title = str(item.get("title") or "").strip()
        seller = str(item.get("source") or "").strip() or _extract_seller_from_url(url)
        delivery_note = str(item.get("delivery") or "").strip()

        raw_rating = item.get("rating")
        rating: float | None = None
        if isinstance(raw_rating, (int, float)) and not isinstance(raw_rating, bool):
            val = float(raw_rating)
            if math.isfinite(val) and val > 0:
                rating = round(val, 2)
        elif isinstance(raw_rating, str) and raw_rating.strip():
            try:
                val = float(raw_rating.strip().replace(",", "."))
                if math.isfinite(val) and val > 0:
                    rating = round(val, 2)
            except ValueError:
                rating = None

        parsed.append(
            {
                "title": title,
                "price_try": price_try,
                "seller": seller,
                "url": url,
                "is_trusted": is_trusted_seller(seller, url),
                "delivery_note": delivery_note,
                "rating": rating,
            }
        )

    # En ucuz öne; eşit fiyatta güvenilir/yetkili satıcı öne gelsin
    parsed.sort(key=lambda o: (o["price_try"], 0 if o["is_trusted"] else 1))

    deduped: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_seller_prices: set[tuple[str, float]] = set()

    for offer in parsed:
        url_key = _canonical_url_key(offer["url"])
        seller_price_key = (_normalize_text(offer["seller"]), round(offer["price_try"], 2))
        if url_key in seen_urls or seller_price_key in seen_seller_prices:
            continue
        seen_urls.add(url_key)
        seen_seller_prices.add(seller_price_key)
        deduped.append(offer)

    return deduped


def _parse_fallback_links(raw_items: list[dict[str, Any]], max_results: int) -> list[dict[str, Any]]:
    """Serper /search yedek sonuçlarından tıklanabilir mağaza linklerini çıkarır."""
    clean_links: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("link") or "").strip()
        if not _is_valid_http_url(url) or _is_search_url(url):
            continue
        url_key = _canonical_url_key(url)
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)

        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        seller = _extract_seller_from_url(url)
        clean_links.append(
            {
                "title": title or seller or "Mağaza Bağlantısı",
                "url": url,
                "snippet": snippet,
                "seller": seller,
                "is_trusted": is_trusted_seller(seller, url),
            }
        )

    return clean_links[:max_results]


async def find_cheapest_offers(
    query: str,
    serper_api_key: str = "",
    max_results: int = 5,
    reference_price_try: float | None = None,
    timeout: int = 12,
) -> dict[str, Any]:
    """Serper Google Shopping (ve gerekirse web arama yedeği) ile en ucuz TR tekliflerini bulur."""
    clean_query = (query or "").strip()
    limit = max(1, int(max_results))
    req_timeout = max(1, int(timeout))

    ref_price: float | None = None
    if reference_price_try is not None and not isinstance(reference_price_try, bool):
        try:
            ref_val = float(reference_price_try)
            if math.isfinite(ref_val) and ref_val > 0:
                ref_price = round(ref_val, 2)
        except (TypeError, ValueError):
            ref_price = None

    base_result: dict[str, Any] = {
        "ok": False,
        "query": clean_query,
        "offers": [],
        "cheapest_offer": None,
        "trusted_offer": None,
        "reference_price_try": ref_price,
        "savings_try": None,
        "savings_pct": None,
        "fallback_links": [],
        "provider": "serper_shopping",
        "error": None,
    }

    if not clean_query:
        base_result["error"] = "Arama sorgusu boş."
        return base_result

    api_key = (serper_api_key or "").strip()
    if not api_key:
        base_result["error"] = "Serper API anahtarı tanımlı değil."
        return base_result

    shopping_payload = {
        "q": clean_query,
        "gl": "tr",
        "hl": "tr",
        "num": 15,
    }
    shopping_resp = await asyncio.to_thread(
        _post_serper_sync,
        _SERPER_SHOPPING_URL,
        shopping_payload,
        api_key,
        req_timeout,
    )

    shopping_error: str | None = shopping_resp.get("error")
    all_offers: list[dict[str, Any]] = []
    if shopping_resp.get("ok"):
        raw_shopping = shopping_resp.get("data", {}).get("shopping") or []
        if isinstance(raw_shopping, list):
            all_offers = _parse_shopping_offers(raw_shopping)

    if all_offers:
        offers = all_offers[:limit]
        cheapest_offer = offers[0]
        trusted_offer = next((o for o in offers if o["is_trusted"]), None)
        if trusted_offer is None:
            trusted_offer = next((o for o in all_offers if o["is_trusted"]), None)

        savings_try: float | None = None
        savings_pct: float | None = None
        if ref_price is not None and ref_price > 0:
            savings_try = round(ref_price - cheapest_offer["price_try"], 2)
            savings_pct = round((savings_try / ref_price) * 100.0, 1)

        base_result.update(
            {
                "ok": True,
                "offers": offers,
                "cheapest_offer": cheapest_offer,
                "trusted_offer": trusted_offer,
                "savings_try": savings_try,
                "savings_pct": savings_pct,
                "provider": "serper_shopping",
                "error": None,
            }
        )
        return base_result

    # API anahtarı geçersizse yedek aramaya gerek yok
    if shopping_resp.get("invalid_key"):
        base_result["error"] = shopping_error or "Geçersiz Serper API anahtarı."
        return base_result

    # Yedek: Serper organik arama ile güvenilir TR mağaza linkleri topla
    fallback_query = (
        f"{clean_query} fiyat "
        "site:akakce.com OR site:hepsiburada.com OR site:amazon.com.tr OR site:trendyol.com"
    )
    fallback_payload = {
        "q": fallback_query,
        "gl": "tr",
        "hl": "tr",
        "num": max(10, limit * 2),
    }
    fallback_resp = await asyncio.to_thread(
        _post_serper_sync,
        _SERPER_SEARCH_URL,
        fallback_payload,
        api_key,
        req_timeout,
    )

    fallback_links: list[dict[str, Any]] = []
    if fallback_resp.get("ok"):
        raw_organic = fallback_resp.get("data", {}).get("organic") or []
        if isinstance(raw_organic, list):
            fallback_links = _parse_fallback_links(raw_organic, limit)

    if fallback_links:
        base_result.update(
            {
                "ok": True,
                "fallback_links": fallback_links,
                "provider": "serper_search_fallback",
                "error": None,
            }
        )
        return base_result

    base_result["provider"] = "serper_search_fallback"
    base_result["error"] = (
        fallback_resp.get("error")
        or shopping_error
        or "Fiyatlı teklif veya mağaza linki bulunamadı."
    )
    return base_result


def _format_try(amount: float) -> str:
    """Float TRY tutarını Türkçe binlik/ondalık formatında yazar."""
    rounded = round(float(amount), 2)
    if rounded.is_integer():
        return f"{int(rounded):,}".replace(",", ".") + " TL"
    whole, frac = f"{rounded:,.2f}".split(".")
    return f"{whole.replace(',', '.')},{frac} TL"


def _resolve_product_title(
    shopping_res: dict[str, Any],
    product_info: dict[str, Any] | None,
) -> str:
    if isinstance(product_info, dict):
        for key in ("product_name", "name", "title"):
            val = str(product_info.get(key) or "").strip()
            if val:
                return val
        brand = str(product_info.get("brand") or "").strip()
        model = str(product_info.get("model") or "").strip()
        combined = " ".join(part for part in (brand, model) if part).strip()
        if combined:
            return combined
    return str(shopping_res.get("query") or "Ürün").strip()


def _fit_telegram_html(lines: list[str], max_len: int = 3950) -> str:
    """Satır bütünlüğünü bozmadan Telegram 4096 karakter sınırı içinde kalır."""
    out: list[str] = []
    total = 0
    for ln in lines:
        add_len = len(ln) + (1 if out else 0)
        if total + add_len > max_len:
            out.append("…")
            break
        out.append(ln)
        total += add_len
    return "\n".join(out)


def format_shopping_result_html(
    shopping_res: dict[str, Any],
    product_info: dict[str, Any] | None = None,
) -> str:
    """Alışveriş arama sonucunu Telegram HTML kartı olarak formatlar."""
    res = shopping_res if isinstance(shopping_res, dict) else {}
    product_title = html.escape(_resolve_product_title(res, product_info), quote=True)

    offers = res.get("offers") or []
    fallback_links = res.get("fallback_links") or []
    cheapest_offer = res.get("cheapest_offer")
    trusted_offer = res.get("trusted_offer")

    ref_price = res.get("reference_price_try")
    if ref_price is None and isinstance(product_info, dict):
        for key in ("reference_price_try", "detected_price_try", "label_price_try", "price_try"):
            candidate = _parse_price(product_info.get(key))
            if candidate is not None:
                ref_price = candidate
                break

    lines: list[str] = [f"🛒 <b>{product_title}</b>"]

    # Etiket fiyatı vs internet en ucuz karşılaştırması
    if ref_price is not None and isinstance(cheapest_offer, dict) and cheapest_offer.get("price_try"):
        cheapest_price = float(cheapest_offer["price_try"])
        savings_try = res.get("savings_try")
        savings_pct = res.get("savings_pct")
        if savings_try is None:
            savings_try = round(float(ref_price) - cheapest_price, 2)
        if savings_pct is None and float(ref_price) > 0:
            savings_pct = round((float(savings_try) / float(ref_price)) * 100.0, 1)

        lines.append(
            f"🏷️ Etiket: <b>{html.escape(_format_try(float(ref_price)))}</b>  |  "
            f"🌐 İnternet En Ucuz: <b>{html.escape(_format_try(cheapest_price))}</b>"
        )
        if float(savings_try) > 0:
            pct_str = f" (%{abs(float(savings_pct)):.1f})" if savings_pct is not None else ""
            lines.append(
                f"🎉 <b>İnternette {html.escape(_format_try(float(savings_try)))}{html.escape(pct_str)} daha ucuz!</b>"
            )
        else:
            diff = abs(float(savings_try))
            if diff > 0:
                lines.append(
                    f"👍 <b>Etiket fiyatı gayet iyi!</b> "
                    f"(İnternetten {html.escape(_format_try(diff))} daha avantajlı)"
                )
            else:
                lines.append("👍 <b>Etiket fiyatı gayet iyi!</b> (İnternetle aynı seviyede)")
    elif ref_price is not None:
        lines.append(f"🏷️ Etiket Fiyatı: <b>{html.escape(_format_try(float(ref_price)))}</b>")

    if offers:
        lines.append("")
        lines.append("💰 <b>En Ucuz Teklifler:</b>")
        for idx, offer in enumerate(offers, start=1):
            if not isinstance(offer, dict):
                continue
            seller_raw = str(offer.get("seller") or "Mağaza").strip()
            seller_esc = html.escape(seller_raw, quote=True)
            price_val = offer.get("price_try")
            price_esc = html.escape(_format_try(float(price_val))) if price_val else "Fiyat yok"
            badge = "🛡️ Yetkili/Güvenilir" if offer.get("is_trusted") else "🏷️ Satıcı"
            url = str(offer.get("url") or "").strip()
            link_part = (
                f' — <a href="{html.escape(url, quote=True)}">Mağazaya Git</a>'
                if _is_valid_http_url(url)
                else ""
            )

            extras: list[str] = []
            delivery_note = str(offer.get("delivery_note") or "").strip()
            if delivery_note:
                extras.append(html.escape(delivery_note, quote=True))
            rating = offer.get("rating")
            if rating is not None:
                extras.append(f"⭐ {html.escape(str(rating))}")
            extra_str = f"\n   <i>{' • '.join(extras)}</i>" if extras else ""

            lines.append(
                f"{idx}. <b>{price_esc}</b> — {seller_esc} ({badge}){link_part}{extra_str}"
            )

        # En ucuz satıcı güvenilir listede değilse, en ucuz güvenilir satıcıyı ayrıca vurgula
        if (
            isinstance(cheapest_offer, dict)
            and not cheapest_offer.get("is_trusted")
            and isinstance(trusted_offer, dict)
            and trusted_offer.get("price_try")
        ):
            t_seller = html.escape(str(trusted_offer.get("seller") or "Yetkili Satıcı"), quote=True)
            t_price = html.escape(_format_try(float(trusted_offer["price_try"])))
            t_url = str(trusted_offer.get("url") or "").strip()
            t_link = (
                f' — <a href="{html.escape(t_url, quote=True)}">Mağazaya Git</a>'
                if _is_valid_http_url(t_url)
                else ""
            )
            lines.append("")
            lines.append(
                f"🛡️ <b>En Ucuz Yetkili/Güvenilir:</b> {t_price} ({t_seller}){t_link}"
            )

        return _fit_telegram_html(lines)

    if fallback_links:
        lines.append("")
        lines.append("🔎 <b>Canlı fiyat listesi bulunamadı, doğrudan mağaza bağlantıları:</b>")
        for idx, item in enumerate(fallback_links, start=1):
            if not isinstance(item, dict):
                continue
            title_esc = html.escape(str(item.get("title") or "Mağaza"), quote=True)
            seller_esc = html.escape(str(item.get("seller") or ""), quote=True)
            badge = "🛡️ Yetkili/Güvenilir" if item.get("is_trusted") else "🏷️ Satıcı"
            url = str(item.get("url") or "").strip()
            link_part = (
                f'<a href="{html.escape(url, quote=True)}">Mağazaya Git</a>'
                if _is_valid_http_url(url)
                else ""
            )
            seller_part = f" ({seller_esc} • {badge})" if seller_esc else f" ({badge})"
            lines.append(f"{idx}. {title_esc}{seller_part} — {link_part}")
        return _fit_telegram_html(lines)

    err_msg = html.escape(
        str(res.get("error") or "Bu ürün için güncel teklif bulunamadı."),
        quote=True,
    )
    lines.append("")
    lines.append(f"⚠️ {err_msg}")
    return _fit_telegram_html(lines)

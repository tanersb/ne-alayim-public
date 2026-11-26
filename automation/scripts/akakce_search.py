"""API anahtarı gerektirmeyen ücretsiz Akakçe canlı ürün ve fiyat arayıcı.

Önce hafif HTTP (urllib) ile `akakce.com` arama sonuçlarını çeker; bot koruması
veya boş sonuç durumunda isteğe bağlı Playwright (headless Chromium) fallback
kullanır. Dönen sözlük `shopping_finder.find_cheapest_offers` ile birebir uyumludur.
"""

from __future__ import annotations

import asyncio
import gzip
import html
import logging
import math
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

logger = logging.getLogger(__name__)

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

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - bs4 opsiyoneldir, yoksa regex kullanılır
    BeautifulSoup = None  # type: ignore[assignment]

_AKAKCE_BASE_URL = "https://www.akakce.com"
_AKAKCE_SEARCH_URL = "https://www.akakce.com/arama/?q="

_DESKTOP_USER_AGENT: str = (
    getattr(price_fetcher, "DESKTOP_USER_AGENT", None)
    or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_BOT_BLOCK_SIGNATURES: tuple[str, ...] = tuple(
    getattr(
        price_fetcher,
        "BOT_BLOCK_SIGNATURES",
        (
            "just a moment",
            "attention required",
            "cf-browser-verification",
            "robot check",
            "erişim engellendi",
            "olağandışı trafik",
            "verify you are human",
        ),
    )
)

_SEARCH_URL_PATTERNS: tuple[str, ...] = ("?q=", "&q=", "/ara?", "/arama", "/sr?")

# Regex fallback kalıpları
_LI_BLOCK_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.IGNORECASE | re.DOTALL)
_PRODUCT_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']*-fiyati,\d+[^"\']*)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TITLE_ATTR_RE = re.compile(r'\btitle=["\']([^"\']+)["\']', re.IGNORECASE)
_PRICE_SPAN_RE = re.compile(
    r'<span\b[^>]*class=["\'][^"\']*\bpt_v\d+\b[^"\']*["\'][^>]*>(.*?)</span>',
    re.IGNORECASE | re.DOTALL,
)
_TRY_PRICE_TEXT_RE = re.compile(
    r"\b\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?\s*(?:TL|₺)\b",
    re.IGNORECASE,
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")


def _parse_price(raw: Any) -> float | None:
    """Mevcut price_fetcher.parse_turkish_price ile fiyatı float TRY'ye çevirir."""
    if price_fetcher is not None and hasattr(price_fetcher, "parse_turkish_price"):
        return price_fetcher.parse_turkish_price(raw)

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
    token = re.sub(r"\s+", "", match.group(0))

    if "," in token and "." in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        parts = token.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            token = f"{parts[0]}.{parts[1]}"
        else:
            token = token.replace(",", "")
    elif "." in token:
        parts = token.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            token = token.replace(".", "")

    try:
        val = float(token)
    except ValueError:
        return None
    return round(val, 2) if math.isfinite(val) and val > 0 else None


def _clean_text(text: str) -> str:
    """HTML entity ve fazla boşlukları temizler."""
    if not text:
        return ""
    unescaped = html.unescape(text)
    return _WHITESPACE_RE.sub(" ", unescaped).strip()


def _strip_tags(fragment: str, *, keep_space: bool = True) -> str:
    """HTML etiketlerini kaldırıp metni döner."""
    sep = " " if keep_space else ""
    return _clean_text(_TAG_STRIP_RE.sub(sep, fragment or ""))


def _normalize_akakce_product_url(href: str) -> str | None:
    """Göreli veya tam Akakçe ürün bağlantısını doğrular ve normalize eder.

    Arama linklerini (?q=, /arama, /ara?, /sr?) kesinlikle reddeder; yalnızca
    doğrudan Akakçe ürün sayfalarını (-fiyati,) kabul eder.
    """
    raw = (href or "").strip()
    if not raw or raw.startswith(("#", "javascript:", "mailto:")):
        return None

    full_url = urllib.parse.urljoin(_AKAKCE_BASE_URL, raw)
    parsed = urllib.parse.urlparse(full_url)
    if parsed.scheme not in ("http", "https"):
        return None

    host = (parsed.netloc or "").lower()
    if host not in ("www.akakce.com", "akakce.com"):
        return None

    lower_full = full_url.lower()
    if any(pattern in lower_full for pattern in _SEARCH_URL_PATTERNS):
        return None

    path = parsed.path or ""
    if "-fiyati," not in path.lower():
        return None

    # Query ve fragment'ı temizleyerek kanonik doğrudan ürün URL'si üret
    return f"{_AKAKCE_BASE_URL}{path}"


def _looks_like_bot_block(html_text: str) -> bool:
    """Sayfanın bot koruması / Cloudflare engeli döndürüp döndürmediğini kontrol eder."""
    if not html_text:
        return True
    sample = html_text[:8000].lower()
    return any(sig in sample for sig in _BOT_BLOCK_SIGNATURES)


def _extract_price_from_fragment(fragment: str) -> float | None:
    """HTML parçasından önce Akakçe fiyat etiketini, yoksa TL/₺ desenini ayrıştırır."""
    for match in _PRICE_SPAN_RE.finditer(fragment):
        # 12.499<i>,90 TL</i> yapısında araya boşluk girmeden birleştir
        raw_price = _strip_tags(match.group(1), keep_space=False)
        parsed = _parse_price(raw_price)
        if parsed is not None:
            return parsed

    plain = _strip_tags(fragment, keep_space=True)
    for match in _TRY_PRICE_TEXT_RE.finditer(plain):
        parsed = _parse_price(match.group(0))
        if parsed is not None:
            return parsed
    return None


def _parse_with_bs4(html_text: str) -> list[dict[str, Any]]:
    """BeautifulSoup ile Akakçe arama HTML'inden ürün kartlarını çıkarır."""
    assert BeautifulSoup is not None
    soup = BeautifulSoup(html_text, "html.parser")
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    # Önce <li> kartları içindeki ürün linklerini tara
    candidates = soup.select('li:has(a[href*="-fiyati,"])')
    if not candidates:
        candidates = soup.select('a[href*="-fiyati,"]')

    for node in candidates:
        anchor = node if getattr(node, "name", None) == "a" else node.select_one('a[href*="-fiyati,"]')
        if anchor is None:
            continue

        url = _normalize_akakce_product_url(str(anchor.get("href") or ""))
        if not url or url in seen_urls:
            continue

        # Ürün başlığı: öncelik h3 / .pn_v8 -> anchor[title] -> anchor metni
        title = ""
        if node is not anchor:
            title_el = node.select_one("h3, .pn_v8, .pn_v9, [class*='pn_v']")
            if title_el is not None:
                title = _clean_text(title_el.get_text(" ", strip=True))
        if not title:
            title = _clean_text(str(anchor.get("title") or ""))
        if not title:
            title = _clean_text(anchor.get_text(" ", strip=True))
        if not title or len(title) < 2:
            continue

        # Fiyat: öncelik .pt_v9 / .pt_v8 / [class*='pt_v']
        price_try: float | None = None
        search_scope = node if node is not anchor else (anchor.parent or anchor)
        for price_el in search_scope.select(".pt_v9, .pt_v8, [class*='pt_v'], .price"):
            # Ondalık <i>,90 TL</i> etiketini ayırmadan birleştir
            raw_price = _clean_text(price_el.get_text("", strip=True))
            parsed = _parse_price(raw_price)
            if parsed is not None:
                price_try = parsed
                break

        if price_try is None:
            scope_text = _clean_text(search_scope.get_text(" ", strip=True))
            for match in _TRY_PRICE_TEXT_RE.finditer(scope_text):
                parsed = _parse_price(match.group(0))
                if parsed is not None:
                    price_try = parsed
                    break

        seen_urls.add(url)
        items.append(
            {
                "title": title,
                "price_try": price_try,
                "seller": "Akakçe",
                "url": url,
                "is_trusted": True,
                "delivery_note": "",
                "rating": None,
            }
        )

    return items


def _parse_with_regex(html_text: str) -> list[dict[str, Any]]:
    """BeautifulSoup yoksa saf regex ile Akakçe ürün kartlarını çıkarır."""
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    # 1) <li> bloklarından ürün + fiyat eşleştir
    for li_match in _LI_BLOCK_RE.finditer(html_text):
        block = li_match.group(1)
        if "-fiyati," not in block.lower():
            continue
        anchor_match = _PRODUCT_ANCHOR_RE.search(block)
        if not anchor_match:
            continue

        url = _normalize_akakce_product_url(anchor_match.group(1))
        if not url or url in seen_urls:
            continue

        full_tag = anchor_match.group(0)
        title_attr = _TITLE_ATTR_RE.search(full_tag)
        title = _clean_text(title_attr.group(1)) if title_attr else ""
        if not title:
            h3_match = re.search(r"<h3\b[^>]*>(.*?)</h3>", block, re.IGNORECASE | re.DOTALL)
            if h3_match:
                title = _strip_tags(h3_match.group(1), keep_space=True)
        if not title:
            title = _strip_tags(anchor_match.group(2), keep_space=True)
        if not title or len(title) < 2:
            continue

        price_try = _extract_price_from_fragment(block)
        seen_urls.add(url)
        items.append(
            {
                "title": title,
                "price_try": price_try,
                "seller": "Akakçe",
                "url": url,
                "is_trusted": True,
                "delivery_note": "",
                "rating": None,
            }
        )

    # 2) <li> bulunamadıysa doğrudan <a href="...-fiyati,..."> eşleşmelerinden topla
    if not items:
        for anchor_match in _PRODUCT_ANCHOR_RE.finditer(html_text):
            url = _normalize_akakce_product_url(anchor_match.group(1))
            if not url or url in seen_urls:
                continue

            full_tag = anchor_match.group(0)
            title_attr = _TITLE_ATTR_RE.search(full_tag)
            title = _clean_text(title_attr.group(1)) if title_attr else ""
            if not title:
                title = _strip_tags(anchor_match.group(2), keep_space=True)
            if not title or len(title) < 2:
                continue

            window = html_text[anchor_match.start() : anchor_match.end() + 600]
            price_try = _extract_price_from_fragment(window)
            seen_urls.add(url)
            items.append(
                {
                    "title": title,
                    "price_try": price_try,
                    "seller": "Akakçe",
                    "url": url,
                    "is_trusted": True,
                    "delivery_note": "",
                    "rating": None,
                }
            )

    return items


def _parse_akakce_search_html(html_text: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Akakçe arama HTML metninden doğrudan ürün linklerini ve TL fiyatlarını ayrıştırır.

    Duplicate URL'leri eler, fiyatı olanları artan fiyat sırasıyla öne alır.
    """
    if not html_text or not isinstance(html_text, str):
        return []

    limit = max(1, int(max_results))
    if BeautifulSoup is not None:
        raw_items = _parse_with_bs4(html_text)
    else:
        raw_items = _parse_with_regex(html_text)

    if not raw_items:
        return []

    # Fiyatı olanları öne (artan fiyat), olmayanları orijinal sırasıyla arkaya al
    priced = [item for item in raw_items if isinstance(item.get("price_try"), (int, float))]
    unpriced = [item for item in raw_items if not isinstance(item.get("price_try"), (int, float))]
    priced.sort(key=lambda item: float(item["price_try"]))

    return (priced + unpriced)[:limit]


def _decode_http_body(raw_bytes: bytes, content_encoding: str, charset: str) -> str:
    """Gzip/deflate sıkıştırmalı HTTP yanıt gövdesini güvenli şekilde metne çevirir."""
    encoding = (content_encoding or "").lower()
    data = raw_bytes
    if "gzip" in encoding:
        try:
            data = gzip.decompress(raw_bytes)
        except OSError:
            data = raw_bytes
    elif "deflate" in encoding:
        try:
            data = zlib.decompress(raw_bytes)
        except zlib.error:
            try:
                data = zlib.decompress(raw_bytes, -zlib.MAX_WBITS)
            except zlib.error:
                data = raw_bytes

    try:
        return data.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _fetch_akakce_http_sync(search_url: str, timeout: int) -> tuple[str | None, int | None, str | None]:
    """Standart urllib ile Akakçe arama sayfasını çeker."""
    req = urllib.request.Request(
        search_url,
        headers={
            "User-Agent": _DESKTOP_USER_AGENT,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
            "Referer": f"{_AKAKCE_BASE_URL}/",
            "Upgrade-Insecure-Requests": "1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=max(3, int(timeout))) as resp:
            status = getattr(resp, "status", 200)
            raw_bytes = resp.read()
            content_encoding = resp.headers.get("Content-Encoding", "")
            charset = resp.headers.get_content_charset() or "utf-8"
            text = _decode_http_body(raw_bytes, content_encoding, charset)
            return text, int(status), None
    except urllib.error.HTTPError as exc:
        return None, int(exc.code), f"Akakçe HTTP {exc.code} hatası döndürdü."
    except urllib.error.URLError as exc:
        return None, None, f"Akakçe bağlantı hatası: {exc.reason}"
    except TimeoutError:
        return None, None, "Akakçe HTTP isteği zaman aşımına uğradı."
    except Exception as exc:  # pragma: no cover - beklenmeyen ağ hatası
        return None, None, f"Akakçe HTTP hatası: {exc}"


async def _fetch_akakce_playwright(search_url: str, timeout: int) -> tuple[str | None, str | None]:
    """HTTP engellenirse hafif headless Chromium ile Akakçe arama HTML'ini çeker."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return None, "Playwright kurulu olmadığı için tarayıcı yedeği çalıştırılamadı."

    browser = None
    context = None
    timeout_ms = max(4000, int(timeout) * 1000)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
            )
            context = await browser.new_context(
                user_agent=_DESKTOP_USER_AGENT,
                locale="tr-TR",
                timezone_id="Europe/Istanbul",
                viewport={"width": 1280, "height": 800},
                extra_http_headers={"Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7"},
            )
            page = await context.new_page()
            await page.goto(search_url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                await page.wait_for_selector(
                    'a[href*="-fiyati,"]',
                    timeout=min(5000, timeout_ms),
                )
            except Exception:
                # Seçici zaman aşımına uğrasa bile mevcut DOM içeriğini yine de parse et
                pass
            content = await page.content()
            return content, None
    except Exception as exc:
        logger.debug("Akakçe Playwright fallback hatası: %s", exc)
        return None, f"Playwright ile Akakçe sayfası açılamadı: {exc}"
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass


def _build_response(
    query: str,
    offers: list[dict[str, Any]],
    error: str | None = None,
) -> dict[str, Any]:
    """`shopping_finder.find_cheapest_offers` ile birebir uyumlu sonuç sözlüğü üretir."""
    priced_offers = [
        offer for offer in offers if isinstance(offer.get("price_try"), (int, float))
    ]
    cheapest_offer = priced_offers[0] if priced_offers else (offers[0] if offers else None)
    trusted_offer = next(
        (offer for offer in priced_offers if offer.get("is_trusted")),
        cheapest_offer,
    )

    return {
        "ok": bool(offers),
        "query": query,
        "offers": offers,
        "cheapest_offer": cheapest_offer,
        "trusted_offer": trusted_offer,
        "reference_price_try": None,
        "savings_try": None,
        "savings_pct": None,
        "fallback_links": [],
        "provider": "akakce_free",
        "error": None if offers else (error or "Akakçe üzerinde eşleşen ürün bulunamadı."),
    }


def _rank_offers_by_query(query: str, offers: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Sorgu kelimeleriyle (özellikle model kodu) daha çok eşleşen ürünleri öne alır, sonra fiyata göre sıralar."""
    q_tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) >= 2]
    if not q_tokens or len(offers) <= 1:
        return offers[:limit]

    def _score(item: dict[str, Any]) -> tuple[int, int, float]:
        hay = f"{item.get('title', '')} {item.get('url', '')}".lower()
        hits = sum(1 for tok in q_tokens if tok in hay)
        # Alfanümerik model kodları (örn. a650bn, 7500f, 5060) ekstra ağırlıklı
        model_hits = sum(
            1 for tok in q_tokens if any(c.isdigit() for c in tok) and tok in hay
        )
        price = item.get("price_try")
        has_price = 1 if isinstance(price, (int, float)) and price > 0 else 0
        price_val = float(price) if has_price else float("inf")
        return (-(model_hits * 3 + hits), -has_price, price_val)

    ranked = sorted(offers, key=_score)
    return ranked[:limit]


async def search_akakce_free(
    query: str,
    max_results: int = 5,
    timeout: int = 12,
) -> dict[str, Any]:
    """API anahtarı olmadan doğrudan Akakçe'den canlı ürün linklerini ve TL fiyatlarını çeker."""
    cleaned_query = _clean_text(query)
    if not cleaned_query:
        return _build_response("", [], error="Arama sorgusu boş olamaz.")

    limit = max(1, int(max_results))
    search_url = f"{_AKAKCE_SEARCH_URL}{urllib.parse.quote_plus(cleaned_query)}"
    errors: list[str] = []

    # 1. Aşama: Hafif HTTP isteği
    html_text, status_code, http_err = await asyncio.to_thread(
        _fetch_akakce_http_sync,
        search_url,
        timeout,
    )

    http_blocked = False
    if html_text and not _looks_like_bot_block(html_text):
        offers = _parse_akakce_search_html(html_text, max_results=max(limit * 3, 15))
        if offers:
            return _build_response(cleaned_query, _rank_offers_by_query(cleaned_query, offers, limit))
    else:
        if status_code in (403, 429, 503) or (html_text and _looks_like_bot_block(html_text)):
            http_blocked = True
            errors.append(
                f"Akakçe HTTP isteği bot korumasına takıldı (durum: {status_code or 'engel'})."
            )
        elif http_err:
            errors.append(http_err)

    # 2. Aşama: HTTP engellendiyse veya 0 sonuç döndüyse Playwright fallback
    pw_html, pw_err = await _fetch_akakce_playwright(search_url, timeout=timeout)
    if pw_html and not _looks_like_bot_block(pw_html):
        offers = _parse_akakce_search_html(pw_html, max_results=max(limit * 3, 15))
        if offers:
            return _build_response(cleaned_query, _rank_offers_by_query(cleaned_query, offers, limit))
    elif pw_html and _looks_like_bot_block(pw_html):
        errors.append("Akakçe tarayıcı isteği de bot korumasına takıldı.")
    elif pw_err:
        errors.append(pw_err)

    if errors:
        combined_error = " ".join(errors)
    elif http_blocked:
        combined_error = "Akakçe bot koruması nedeniyle canlı ürün listesi alınamadı."
    else:
        combined_error = (
            f"'{cleaned_query}' için Akakçe üzerinde doğrudan ürün sonucu bulunamadı."
        )

    return _build_response(cleaned_query, [], error=combined_error)

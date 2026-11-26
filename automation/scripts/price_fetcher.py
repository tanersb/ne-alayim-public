"""
Günlük Fiyat Çekici (2. Aşama - Playwright + JSON-LD + OpenGraph + CSS)
watchlist.json içindeki aktif ürünleri tarar; JSON-LD, OpenGraph ve site bazlı
CSS seçicilerden güncel fiyatı, liste fiyatını, satıcıyı ve kargo bilgisini çeker.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import ipaddress
import json
import logging
import math
import os
import re
import shlex
import shutil
import socket
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

logger = logging.getLogger(__name__)

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - test ortamında bs4 yoksa güvenli hata yönetimi
    BeautifulSoup = None  # type: ignore[assignment]

try:
    from scripts.storage import safe_chart_id
except ImportError:
    try:
        from storage import safe_chart_id
    except ImportError:
        def safe_chart_id(item_id: str) -> str:
            """Grafik dosya adı için güvenli ASCII ID üretir."""
            if not item_id:
                return "chart"
            return (
                "".join(
                    c if (c.isascii() and c.isalnum()) or c in ("-", "_") else "_"
                    for c in str(item_id)
                )
                or "chart"
            )

BASE_DIR = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

DATA_DIR = BASE_DIR / "data"
WATCHLIST_PATH = DATA_DIR / "watchlist.json"
STORAGE_STATE_PATH = DATA_DIR / "browser_state.json"

DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

BOT_BLOCK_SIGNATURES = (
    "just a moment",
    "attention required",
    "cf-browser-verification",
    "robot check",
    "enter the characters you see below",
    "aşağıda gördüğünüz karakterleri girin",
    "validatecaptcha",
    "captcha",
    "access denied",
    "you don't have permission",
    "erişim engellendi",
    "olağandışı trafik",
    "verify you are human",
)


def parse_price_structured(raw: Any, *, default_currency: str = "TRY") -> dict[str, Any]:
    """scrapinghub/price-parser (BSD-3-Clause) ile fiyat metninden kesin Decimal ve para birimi çıkarır."""
    from decimal import Decimal

    text = str(raw or "").strip()
    if not text or re.search(r"(?:^|[\s(])-\s*\d", text):
        return {"ok": False, "amount": None, "amount_float": None, "currency": None}

    # Para birimi ipucu
    cur_hint = None
    if re.search(r"(?i)\b(?:try|tl)\b", text) or "₺" in text:
        cur_hint = "TRY"
    elif "€" in text or re.search(r"(?i)\beur\b", text):
        cur_hint = "EUR"
    elif "$" in text or re.search(r"(?i)\busd\b", text):
        cur_hint = "USD"
    elif "£" in text or re.search(r"(?i)\bgbp\b", text):
        cur_hint = "GBP"

    # Türkçe/Avrupa virgül ondalığı vs ABD nokta ondalığı seçimi
    use_comma_dec = cur_hint in ("TRY", "EUR", None) and (
        "," in text and ("." not in text or text.rfind(",") > text.rfind("."))
    )
    try:
        from price_parser import Price  # type: ignore[import-not-found]

        if use_comma_dec:
            parsed = Price.fromstring(text, decimal_separator=",")
        elif cur_hint in ("TRY", "EUR") and re.search(r"\d\.\d{3}(?!\d)", text) and "," not in text:
            # Örn: "15.999 TL" -> binlik ayırıcı nokta
            parsed = Price.fromstring(text, decimal_separator=",")
        else:
            parsed = Price.fromstring(text)

        if parsed.amount is not None and parsed.amount > 0:
            dec_val = parsed.amount if isinstance(parsed.amount, Decimal) else Decimal(str(parsed.amount))
            raw_cur = (parsed.currency or "").strip().upper()
            cur_map = {"TL": "TRY", "₺": "TRY", "TRY": "TRY", "€": "EUR", "EUR": "EUR", "$": "USD", "USD": "USD", "£": "GBP", "GBP": "GBP"}
            currency = cur_hint or cur_map.get(raw_cur) or default_currency
            return {
                "ok": True,
                "amount": dec_val,
                "amount_float": round(float(dec_val), 2),
                "currency": currency,
            }
    except ImportError:
        pass
    except Exception:
        pass

    fallback = parse_turkish_price(text) if cur_hint in ("TRY", None) else None
    if fallback is not None:
        return {
            "ok": True,
            "amount": Decimal(f"{fallback:.2f}"),
            "amount_float": fallback,
            "currency": cur_hint or default_currency,
        }
    return {"ok": False, "amount": None, "amount_float": None, "currency": cur_hint}


def parse_turkish_price(raw: Any, *, from_structured: bool = False) -> float | None:
    """Türkçe veya yapısal (JSON-LD/OG) fiyat metnini float TRY değerine çevirir."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if math.isfinite(val) and val > 0 else None

    text = str(raw).strip()
    if not text:
        return None

    has_try_marker = bool(re.search(r"(?i)\b(?:try|tl)\b", text) or "₺" in text)
    has_foreign_currency = bool(re.search(r"(?i)(?:[$€£]|\b(?:usd|eur|gbp)\b)", text))
    if has_foreign_currency and not has_try_marker:
        return None

    # Para birimi ve gereksiz karakterleri temizle
    cleaned = re.sub(r"(?i)\b(try|tl)\b", "", text)
    cleaned = cleaned.replace("₺", "").strip()
    match = re.search(r"\d[\d.,\s]*\d|\d+", cleaned)
    if not match:
        return None

    num_str = re.sub(r"\s+", "", match.group(0))

    if from_structured and re.fullmatch(r"\d+(?:\.\d+)?", num_str):
        val = float(num_str)
        return round(val, 2) if math.isfinite(val) and val > 0 else None

    if "." in num_str and "," in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            # Örn: 2.526,90 -> 2526.90
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            # Örn: 2,526.90 -> 2526.90
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            num_str = num_str.replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "." in num_str:
        parts = num_str.split(".")
        # Örn: 2.526 (TR binlik ayracı) vs 2526.90 (ondalık)
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            num_str = num_str.replace(".", "")

    try:
        val = float(num_str)
        return round(val, 2) if math.isfinite(val) and val > 0 else None
    except ValueError:
        return None


def parse_seller_score(raw: Any) -> float | None:
    """Satıcı puanını (%98, 4,8/5, 9,5/10, 10 üzerinden 9,5 vb.) 0-10 aralığına normalize eder."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if math.isfinite(val) and 0 <= val <= 10 else None

    text = str(raw).strip()
    if not text:
        return None

    def _to_float(token: str) -> float | None:
        try:
            val = float(token.replace(",", "."))
            return val if math.isfinite(val) else None
        except ValueError:
            return None

    pct_match = re.search(r"%\s*(-?\d+(?:[.,]\d+)?)|(-?\d+(?:[.,]\d+)?)\s*%", text)
    if pct_match:
        pct = _to_float(pct_match.group(1) or pct_match.group(2))
        if pct is not None and 0 <= pct <= 100:
            return round(pct / 10.0, 2)
        return None

    ratio_match = re.search(r"(-?\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)", text)
    if ratio_match:
        num = _to_float(ratio_match.group(1))
        denom = _to_float(ratio_match.group(2))
        if num is not None and denom is not None and denom > 0:
            score = (num / denom) * 10.0
            return round(score, 2) if 0 <= score <= 10 else None
        return None

    over_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*üzerinden\s*(-?\d+(?:[.,]\d+)?)",
        text,
        flags=re.IGNORECASE,
    )
    if over_match:
        denom = _to_float(over_match.group(1))
        num = _to_float(over_match.group(2))
        if num is not None and denom is not None and denom > 0:
            score = (num / denom) * 10.0
            return round(score, 2) if 0 <= score <= 10 else None
        return None

    plain_match = re.search(r"-?\d+(?:[.,]\d+)?", text)
    if plain_match:
        val = _to_float(plain_match.group(0))
        if val is not None and 0 <= val <= 10:
            return round(val, 2)
    return None


_CONDITIONAL_SHIPPING_RE = re.compile(
    r"(?:\b(?:üzeri|üstü|altı)\b.*\b(?:ücretsiz|bedava)\b"
    r"|\b(?:ücretsiz|bedava)\b.*\b(?:üzeri|üstü)\b"
    r"|\bücretsiz\s+iade\b)",
    re.IGNORECASE,
)
_THRESHOLD_CLAUSE_RE = re.compile(
    r"(?:\d[\d.,\s]*(?:tl|try|₺)?\s*(?:ve\s+)?(?:üzeri|üstü)\s*(?:kargo\s*)?(?:ücretsiz|bedava)?(?:\s*kargo)?"
    r"|\b(?:üzeri|üstü)\s*(?:kargo\s*)?(?:ücretsiz|bedava)(?:\s*kargo)?"
    r"|\bücretsiz\s+iade\b)",
    re.IGNORECASE,
)
_EXPLICIT_TL_PRICE_RE = re.compile(
    r"(?:\d[\d.,\s]*\s*(?:tl|try|₺)|₺\s*\d[\d.,\s]*)",
    re.IGNORECASE,
)
_UNCONDITIONAL_FREE_SHIPPING_RE = re.compile(
    r"(?:\bücretsiz\s+kargo\b|\bkargo\s+ücretsiz\b|\bkargo\s+bedava\b|\bbedava\s+kargo\b|\bkargo\s+dahil\b)",
    re.IGNORECASE,
)


def parse_shipping_cost(note: str | None) -> float | None:
    """Kargo notundan TRY cinsinden kargo ücretini ayrıştırır; koşulsuz ücretsizse 0.0 döner."""
    if note is None:
        return None
    text = str(note).strip()
    if not text:
        return None

    lowered = text.replace("İ", "i").replace("I", "ı").lower().replace("i\u0307", "i")
    if _CONDITIONAL_SHIPPING_RE.search(lowered):
        stripped = _THRESHOLD_CLAUSE_RE.sub(" ", lowered)
        if re.search(r"\b(?:üzeri|üstü|altı)\b", lowered) or not _UNCONDITIONAL_FREE_SHIPPING_RE.search(stripped):
            tl_match = _EXPLICIT_TL_PRICE_RE.search(stripped)
            return parse_turkish_price(tl_match.group(0)) if tl_match else None
        return 0.0

    if _UNCONDITIONAL_FREE_SHIPPING_RE.search(lowered):
        return 0.0

    return parse_turkish_price(text)


def _detect_bot_block(status_code: int | None, html: str, title: str = "") -> str | None:
    if status_code is not None and status_code in (403, 429, 503):
        return f"HTTP {status_code} bot koruması veya erişim engeli"
    if status_code is not None and status_code >= 400:
        return f"HTTP {status_code} hatası"

    haystack = f"{title}\n{html[:8000]}".lower()
    for sig in BOT_BLOCK_SIGNATURES:
        if sig in haystack:
            return f"Bot koruması algılandı ({sig})"
    return None


def _iter_json_ld_objects(data: Any):
    """JSON-LD içindeki tüm sözlük düğümlerini (@graph ve listeler dahil) gezer."""
    if isinstance(data, list):
        for item in data:
            yield from _iter_json_ld_objects(item)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from _iter_json_ld_objects(data["@graph"])
        if "mainEntity" in data:
            yield from _iter_json_ld_objects(data["mainEntity"])


def _is_product_type(node_type: Any) -> bool:
    if isinstance(node_type, str):
        return node_type.lower() in ("product", "productgroup")
    if isinstance(node_type, list):
        return any(str(t).lower() in ("product", "productgroup") for t in node_type)
    return False


def _extract_offer_fields(offers: Any) -> dict[str, Any]:
    """Offer veya AggregateOffer yapısından fiyat, para birimi, stok ve satıcıyı okur."""
    if isinstance(offers, list):
        saw_out_of_stock = False
        for item in offers:
            if isinstance(item, dict):
                res = _extract_offer_fields(item)
                if res.get("price_try") is not None:
                    return res
                if res.get("out_of_stock"):
                    saw_out_of_stock = True
        return {"out_of_stock": True} if saw_out_of_stock else {}

    if not isinstance(offers, dict):
        return {}

    sub_offers = offers.get("offers")
    has_sub_offers = (
        (isinstance(sub_offers, list) and any(isinstance(o, dict) for o in sub_offers))
        or isinstance(sub_offers, dict)
    )
    if has_sub_offers:
        # Alt teklifler varsa önce onları kontrol et; hiçbiri stokta değilse
        # dış AggregateOffer'ın lowPrice değerine düşme.
        return _extract_offer_fields(sub_offers)

    availability = offers.get("availability")
    avail_norm = str(availability or "").strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    if "outofstock" in avail_norm or "soldout" in avail_norm or "discontinued" in avail_norm:
        return {"out_of_stock": True, "availability": availability}

    price_spec = offers.get("priceSpecification")
    if isinstance(price_spec, list):
        price_spec = next((ps for ps in price_spec if isinstance(ps, dict)), None)

    raw_currency = offers.get("priceCurrency")
    if not raw_currency and isinstance(price_spec, dict):
        raw_currency = price_spec.get("priceCurrency")
    currency = str(raw_currency or "TRY").upper()
    if currency not in ("TRY", "TL", ""):
        return {}

    raw_price = offers.get("price")
    if raw_price is None or raw_price == "":
        raw_price = offers.get("lowPrice")
    if (raw_price is None or raw_price == "") and isinstance(price_spec, dict):
        raw_price = price_spec.get("price")
        if raw_price is None or raw_price == "":
            raw_price = price_spec.get("minPrice")

    price_try = parse_turkish_price(raw_price, from_structured=True)
    if price_try is None:
        return {}

    seller_raw = offers.get("seller")
    store = None
    if isinstance(seller_raw, dict):
        store = seller_raw.get("name")
    elif isinstance(seller_raw, str):
        store = seller_raw

    return {
        "price_try": price_try,
        "price_currency": currency,
        "availability": availability,
        "store": store.strip() if isinstance(store, str) and store.strip() else None,
    }


def extract_json_ld(soup: Any) -> dict[str, Any]:
    """Sayfadaki <script type='application/ld+json'> bloklarından Product/Offer çıkarır."""
    result: dict[str, Any] = {}
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw_text = script.string or script.get_text() or ""
        raw_text = raw_text.strip()
        if not raw_text:
            continue
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            continue

        for node in _iter_json_ld_objects(parsed):
            if not _is_product_type(node.get("@type")):
                continue
            if node.get("name") and not result.get("title"):
                result["title"] = str(node["name"]).strip()
            offer_data = _extract_offer_fields(node.get("offers"))
            if offer_data.get("price_try") is not None:
                result.pop("out_of_stock", None)
                result.update(offer_data)
                return result
            if offer_data.get("out_of_stock"):
                result["out_of_stock"] = True
    return result


_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_TS_PRICE_PAIR_RE = re.compile(
    r"\[\s*(\d{10,13}(?:\.\d+)?)\s*,\s*(?:\"([^\"]+)\"|'([^']+)'|(\d+(?:\.\d+)?))\s*\]"
)
_DATE_PRICE_OBJ_RE = re.compile(
    r"\{[^{}]*?[\"']date[\"']\s*:\s*[\"'](\d{4}-\d{2}-\d{2})[\"'][^{}]*?[\"']price(?:_try)?[\"']\s*:\s*(?:\"([^\"]+)\"|'([^']+)'|(\d+(?:\.\d+)?))[^{}]*?\}",
    re.IGNORECASE,
)
_PRICE_DATE_OBJ_RE = re.compile(
    r"\{[^{}]*?[\"']price(?:_try)?[\"']\s*:\s*(?:\"([^\"]+)\"|'([^']+)'|(\d+(?:\.\d+)?))[^{}]*?[\"']date[\"']\s*:\s*[\"'](\d{4}-\d{2}-\d{2})[\"'][^{}]*?\}",
    re.IGNORECASE,
)


def extract_external_history(html_text: str) -> list[dict[str, Any]]:
    """HTML <script> bloklarından hazır fiyat geçmişi serisini (YYYY-MM-DD, price_try) çıkarır."""
    if not html_text:
        return []

    by_date: dict[str, float] = {}
    for script_match in _SCRIPT_BLOCK_RE.finditer(html_text):
        script_body = script_match.group(1)
        if not script_body:
            continue

        for m in _TS_PRICE_PAIR_RE.finditer(script_body):
            raw_ts = m.group(1)
            raw_price = m.group(2) or m.group(3) or m.group(4)
            try:
                ts_sec = float(raw_ts)
            except ValueError:
                continue
            if ts_sec > 1e11:
                ts_sec /= 1000.0
            try:
                dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
            if not (2020 <= dt.year <= 2035):
                continue
            price_try = parse_turkish_price(raw_price, from_structured=True)
            if price_try is not None and price_try > 0:
                by_date[dt.strftime("%Y-%m-%d")] = price_try

        for m in _DATE_PRICE_OBJ_RE.finditer(script_body):
            date_str = m.group(1)
            raw_price = m.group(2) or m.group(3) or m.group(4)
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                continue
            if not (2020 <= dt.year <= 2035):
                continue
            price_try = parse_turkish_price(raw_price, from_structured=True)
            if price_try is not None and price_try > 0:
                by_date[date_str] = price_try

        for m in _PRICE_DATE_OBJ_RE.finditer(script_body):
            raw_price = m.group(1) or m.group(2) or m.group(3)
            date_str = m.group(4)
            try:
                dt = datetime.strptime(date_str, "%Y-%m-%d")
            except ValueError:
                continue
            if not (2020 <= dt.year <= 2035):
                continue
            price_try = parse_turkish_price(raw_price, from_structured=True)
            if price_try is not None and price_try > 0:
                by_date[date_str] = price_try

    return [{"date": d, "price_try": by_date[d]} for d in sorted(by_date)]


def _first_text(soup: Any, selectors: tuple[str, ...]) -> str | None:
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            txt = el.get_text(" ", strip=True)
            if txt:
                return txt
    return None


def _first_meta(soup: Any, prop_names: tuple[str, ...]) -> str | None:
    for prop in prop_names:
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            val = str(tag["content"]).strip()
            if val:
                return val
    return None


def _detect_site_key(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "akakce.com" in host:
        return "akakce"
    if "amazon.com.tr" in host or "amazon." in host:
        return "amazon"
    if "hepsiburada.com" in host:
        return "hepsiburada"
    if "trendyol.com" in host:
        return "trendyol"
    if "n11.com" in host:
        return "n11"
    if "mediamarkt.com.tr" in host or "mediamarkt." in host:
        return "mediamarkt"
    if "teknosa.com" in host or "teknosa." in host:
        return "teknosa"
    return "generic"


SITE_SELECTORS: dict[str, dict[str, tuple[str, ...]]] = {
    "akakce": {
        "title": (".pdt_v8 h1", "h1"),
        "price": ("#PD_v8 .pt_v8", ".pt_v8", ".pt_v9"),
        "cart_price": (),
        "list_price": (".pdt_v8 del", ".pt_old_v8"),
        "store": (".v_v8 b", ".v_v8", ".s_v8"),
        "seller_score": (".p_v8",),
        "shipping": (".k_v8", ".free_v8"),
    },
    "amazon": {
        "title": ("#productTitle", "h1#title"),
        "price": (
            "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
            ".priceToPay .a-offscreen",
            "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
            ".a-price .a-offscreen",
            "#priceblock_ourprice",
        ),
        "cart_price": (),
        "list_price": (
            ".basisPrice .a-offscreen",
            ".a-text-price .a-offscreen",
        ),
        "store": ("#sellerProfileTriggerId", "#merchant-info"),
        "seller_score": (),
        "shipping": ("#mir-layout-DELIVERY_BLOCK", "#deliveryBlockMessage"),
    },
    "hepsiburada": {
        "title": ("h1#product-name", "h1[data-test-id='title']", "h1"),
        "price": ("[data-test-id='price-current-price']", "#offering-price", ".product-price"),
        "cart_price": (
            "[data-test-id='checkout-price']",
            "[data-test-id='basket-price']",
            "[data-test-id='campaign-price']",
            ".checkout-price",
            ".extra-discount-price",
            ".sepette-fiyat",
        ),
        "list_price": (
            "[data-test-id='price-prev-price']",
            ".price-old",
            "[data-test-id='price-area'] del",
            ".product-price-wrapper del",
            ".price-wrapper del",
        ),
        "store": ("[data-test-id='merchant-name']", ".merchant-name a", ".merchant-name"),
        "seller_score": ("[data-test-id='merchant-rating']", ".merchant-rating"),
        "shipping": ("[data-test-id='shipping-info']", ".shipping-info"),
    },
    "trendyol": {
        "title": ("h1.pr-new-br", "h1[data-testid='product-title']", "h1"),
        "price": (".prc-dsc", ".prc-slg", "[data-testid='price-current-price']"),
        "cart_price": (
            ".pr-bx-pr-dsc .prc-dsc",
            ".campaign-price-wrapper .new-price",
            ".campaign-price",
            "[data-testid='basket-price']",
            ".basket-price",
            ".sepette-indirim-fiyat",
        ),
        "list_price": (
            ".prc-org",
            ".prc-strikethrough",
            ".pr-bx-pr-dsc del",
            ".product-price-container del",
            ".price-container del",
        ),
        "store": (".merchant-name", "[data-testid='merchant-name']", ".seller-name-text"),
        "seller_score": (".sl-pn", "[data-testid='seller-score']"),
        "shipping": (".free-cargo", ".cargo-badge"),
    },
    "n11": {
        "title": ("h1.proName", "h1[itemprop='name']", "h1"),
        "price": (".newPrice ins", ".newPrice", "[itemprop='price']"),
        "cart_price": (
            ".basketPrice ins",
            ".basketPrice",
            ".unf-p-summary-price .basketPrice",
            "[data-test-id='basket-price']",
            ".cart-price",
        ),
        "list_price": (
            ".oldPrice del",
            ".oldPrice",
            ".unf-p-summary-price del",
            ".priceContainer del",
            ".proDetailArea .price del",
        ),
        "store": (".sallerInfo .unf-p-seller-name", ".sellerName", ".shopName a", ".shopName"),
        "seller_score": (".sallerInfo .point", ".sellerPoint", ".rateScore"),
        "shipping": (".cargoBadge", ".freeShipping", ".cargo-info"),
    },
    "mediamarkt": {
        "title": ("h1[data-test='product-title']", "h1[itemprop='name']", "h1"),
        "price": (
            "[data-test='branded-price-whole-value']",
            "[data-test='mms-product-price']",
            "[itemprop='price']",
        ),
        "cart_price": (),
        "list_price": (
            "[data-test='branded-price-strike-through-value']",
            "[data-test='branded-price-strike-through']",
            "[data-test='mms-strike-price']",
            ".strike-price",
        ),
        "store": ("[data-test='mms-seller-name']", "[itemprop='seller']"),
        "seller_score": (),
        "shipping": ("[data-test='mms-delivery-info']", "[data-test='delivery-info']"),
    },
    "teknosa": {
        "title": ("h1.pdp-title", "h1[itemprop='name']", "h1"),
        "price": (
            ".prc-last",
            ".pdp-price .prc",
            "[data-testid='product-price']",
            "[itemprop='price']",
        ),
        "cart_price": (),
        "list_price": (
            ".prc-first",
            ".pdp-price .prc-first",
            ".old-price",
        ),
        "store": (".pdp-seller-name a", ".pdp-seller-name", "[itemprop='seller']"),
        "seller_score": (".pdp-seller-point", ".seller-point"),
        "shipping": (".pdp-delivery-info", ".delivery-info", "[class*='shipping']"),
    },
    "generic": {
        "title": ("h1",),
        "price": ("[itemprop='price']", ".price", ".product-price"),
        "cart_price": (),
        "list_price": ("del", "s", "[class*='old-price']", "[class*='list-price']"),
        "store": ("[itemprop='seller']", ".seller-name", ".merchant-name"),
        "seller_score": (),
        "shipping": ("[class*='shipping']", "[class*='kargo']"),
    },
}


_CART_DISCOUNT_BLACKLIST_RE = re.compile(
    r"\b(?:kupon|indirim\s*kodu|indirim|kazanç|iade|bonus|hediye|kod|puan|papel|taksit|vade|ay|kargo|üzeri|ücretsiz|bedava|teslimat)\b"
    r"|\d+\s*[x×]\s*\d+"
)
_CART_CURRENCY_RE = re.compile(r"(?:\btl\b|\btry\b|₺)", re.IGNORECASE)
_CART_PURE_PRICE_RE = re.compile(r"^\s*(?:\d{4,}(?:,\d{1,2})?|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{1,3},\d{1,2})\s*$")


def _normalize_tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _is_valid_cart_price_text(text: str | None) -> bool:
    """Sepet indirim düğümündeki metnin kupon/taksit/kargo değil gerçek fiyat metni olduğunu doğrular."""
    if not text:
        return False
    stripped = text.strip()
    if not stripped or len(stripped) > 80:
        return False
    if _CART_DISCOUNT_BLACKLIST_RE.search(_normalize_tr_lower(stripped)):
        return False
    if not (_CART_CURRENCY_RE.search(stripped) or _CART_PURE_PRICE_RE.fullmatch(stripped)):
        return False
    parsed = parse_turkish_price(stripped)
    return parsed is not None and parsed > 0


def _extract_cart_discount_price(
    soup: Any,
    site_key: str,
    selectors: dict[str, tuple[str, ...]],
    base_price: float | None = None,
) -> float | None:
    """Trendyol, Hepsiburada ve N11 için sepette indirimli fiyatı ayrıştırır."""
    fallback_selectors: tuple[str, ...] = ()
    if site_key in ("trendyol", "hepsiburada", "n11"):
        fallback_selectors = (
            "[class*='basket-price']",
            "[class*='checkout-price']",
            "[class*='campaign-price']",
            "[data-testid*='basket']",
            "[data-test-id*='checkout']",
            "[data-test-id*='basket']",
        )

    for sel in (*selectors.get("cart_price", ()), *fallback_selectors):
        for el in soup.select(sel):
            raw_text = el.get_text(" ", strip=True)
            if not _is_valid_cart_price_text(raw_text):
                continue
            parsed = parse_turkish_price(raw_text)
            if parsed is None or parsed <= 0:
                continue
            if base_price is not None and (parsed >= base_price or parsed < base_price * 0.40):
                continue
            return parsed

    return None


_NEXT_DATA_PRICE_KEYS = (
    "price_try",
    "currentPrice",
    "salesPrice",
    "sellingPrice",
    "onlinePrice",
    "discountedPrice",
    "finalPrice",
    "priceAmount",
    "price",
)
_NEXT_DATA_LIST_PRICE_KEYS = (
    "list_price_try",
    "strikePrice",
    "oldPrice",
    "listPrice",
    "regularPrice",
    "previousPrice",
    "wasPrice",
)
_NEXT_DATA_SKIP_KEYS = {
    "strikeprice",
    "oldprice",
    "listprice",
    "regularprice",
    "previousprice",
    "wasprice",
    "shippingprice",
    "deliveryfee",
    "shippingcost",
    "monthlyprice",
    "installmentprice",
    "installments",
    "discount",
    "discountamount",
    "coupon",
    "minprice",
    "maxprice",
    "warranty",
}


def extract_next_data(soup: Any) -> dict[str, Any]:
    """<script id='__NEXT_DATA__'> JSON içinden yedek ürün ve fiyat bilgisi çıkarır."""
    script = soup.find("script", attrs={"id": "__NEXT_DATA__"})
    if not script:
        return {}
    raw_text = (script.string or script.get_text() or "").strip()
    if not raw_text:
        return {}
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return {}

    found_price: float | None = None
    found_list_price: float | None = None
    found_title: str | None = None

    def _currency_ok(node: dict[str, Any]) -> bool:
        raw_cur = node.get("currency") or node.get("priceCurrency") or node.get("currencyCode")
        if raw_cur is None:
            return True
        cur = str(raw_cur).strip().upper()
        return cur in ("", "TRY", "TL", "₺")

    def _walk(node: Any, in_price_ctx: bool = False) -> None:
        nonlocal found_price, found_list_price, found_title
        if isinstance(node, list):
            for item in node:
                _walk(item, in_price_ctx=in_price_ctx)
                if found_price is not None:
                    return
            return
        if not isinstance(node, dict) or not _currency_ok(node):
            return

        if found_title is None:
            for tkey in ("productName", "title", "name"):
                tval = node.get(tkey)
                if isinstance(tval, str) and len(tval.strip()) >= 3:
                    if any(k in node for k in ("price", "currentPrice", "salesPrice", "offers", "sku", "productId")):
                        found_title = tval.strip()
                        break

        if found_list_price is None:
            for lkey in _NEXT_DATA_LIST_PRICE_KEYS:
                if lkey in node:
                    lval = node[lkey]
                    if isinstance(lval, dict) and _currency_ok(lval):
                        lval = lval.get("amount") or lval.get("value") or lval.get("price")
                    parsed_lp = parse_turkish_price(lval, from_structured=True)
                    if parsed_lp is not None and parsed_lp > 0:
                        found_list_price = parsed_lp
                        break

        if found_price is None:
            candidate_keys = list(_NEXT_DATA_PRICE_KEYS)
            if in_price_ctx or any(k in node for k in ("currency", "priceCurrency", "currencyCode")):
                candidate_keys.extend(["amount", "value"])
            for pkey in candidate_keys:
                if pkey not in node:
                    continue
                pval = node[pkey]
                if isinstance(pval, dict):
                    if _currency_ok(pval):
                        _walk(pval, in_price_ctx=True)
                    if found_price is not None:
                        return
                elif not isinstance(pval, list):
                    parsed_p = parse_turkish_price(pval, from_structured=True)
                    if parsed_p is not None and parsed_p > 0:
                        found_price = parsed_p
                        return

        for k, v in node.items():
            kl = str(k).lower()
            if kl in _NEXT_DATA_SKIP_KEYS:
                continue
            if isinstance(v, (dict, list)):
                next_ctx = in_price_ctx or ("price" in kl)
                _walk(v, in_price_ctx=next_ctx)
                if found_price is not None:
                    return

    _walk(data)
    res: dict[str, Any] = {}
    if found_price is not None:
        res["price_try"] = found_price
    if found_list_price is not None:
        res["list_price_try"] = found_list_price
    if found_title:
        res["title"] = found_title
    return res


def parse_product_html(html: str, url: str) -> dict[str, Any]:
    """HTML içeriğinden JSON-LD, OpenGraph, CSS seçiciler ve __NEXT_DATA__ ile ürün bilgisini çıkarır."""
    if BeautifulSoup is None:
        return {"ok": False, "error": "beautifulsoup4 (bs4) paketi kurulu değil", "url": url}

    soup = BeautifulSoup(html, "html.parser")
    json_ld = extract_json_ld(soup)

    site_key = _detect_site_key(url)
    selectors = SITE_SELECTORS.get(site_key, SITE_SELECTORS["generic"])

    title = (
        json_ld.get("title")
        or _first_meta(soup, ("og:title", "twitter:title"))
        or _first_text(soup, selectors["title"])
        or (soup.title.get_text(strip=True) if soup.title else None)
    )

    if json_ld.get("out_of_stock"):
        store = (
            json_ld.get("store")
            or _first_text(soup, selectors["store"])
            or _first_meta(soup, ("og:site_name",))
            or (site_key if site_key != "generic" else None)
        )
        return {
            "ok": True,
            "in_stock": False,
            "out_of_stock": True,
            "title": title,
            "price_try": None,
            "list_price_try": None,
            "store": store,
            "seller_score": None,
            "shipping_note": None,
            "shipping_try": None,
            "url": url,
        }

    price_try = json_ld.get("price_try")
    if price_try is None:
        og_currency = _first_meta(soup, ("product:price:currency", "og:price:currency"))
        og_currency_norm = str(og_currency or "").strip().upper()
        if not og_currency_norm or og_currency_norm in ("TRY", "TL", "₺"):
            og_price = _first_meta(soup, ("product:price:amount", "og:price:amount"))
            price_try = parse_turkish_price(og_price, from_structured=True)
    if price_try is None:
        css_price = _first_text(soup, selectors["price"])
        price_try = parse_turkish_price(css_price)
    if price_try is None:
        itemprop_el = soup.select_one("[itemprop='price'][content]")
        if itemprop_el and itemprop_el.get("content"):
            price_try = parse_turkish_price(itemprop_el.get("content"), from_structured=True)

    next_data: dict[str, Any] = {}
    if price_try is None:
        next_data = extract_next_data(soup)
        price_try = next_data.get("price_try")
        if not title and next_data.get("title"):
            title = next_data["title"]

    list_price_raw = _first_text(soup, selectors["list_price"])
    list_price_try = parse_turkish_price(list_price_raw)
    if list_price_try is None and next_data.get("list_price_try") is not None:
        list_price_try = next_data["list_price_try"]
    if list_price_try is not None and price_try is not None and list_price_try <= price_try:
        list_price_try = None

    cart_price_try = _extract_cart_discount_price(
        soup, site_key, selectors, base_price=price_try
    )
    if cart_price_try is not None:
        if price_try is None:
            price_try = cart_price_try
        elif cart_price_try < price_try:
            list_price_try = price_try
            price_try = cart_price_try

    store = (
        json_ld.get("store")
        or _first_text(soup, selectors["store"])
        or _first_meta(soup, ("og:site_name",))
        or (site_key if site_key != "generic" else None)
    )

    seller_score_raw = _first_text(soup, selectors["seller_score"])
    seller_score = parse_seller_score(seller_score_raw)
    shipping_note = _first_text(soup, selectors["shipping"])
    shipping_try = parse_shipping_cost(shipping_note)

    if price_try is None:
        return {"ok": False, "error": "Sayfadan geçerli bir fiyat okunamadı", "url": url}

    payload: dict[str, Any] = {
        "ok": True,
        "title": title,
        "price_try": price_try,
        "list_price_try": list_price_try,
        "store": store,
        "seller_score": seller_score,
        "shipping_note": shipping_note,
        "shipping_try": shipping_try,
        "url": url,
    }
    external_history = extract_external_history(html)
    if external_history:
        payload["external_history"] = external_history
    return payload


def _mask_proxy_credentials(text: str) -> str:
    """Hata mesajlarındaki proxy kimlik bilgilerini (user:pass@) maskeler."""
    return re.sub(r"://[^/@\s]+@", "://***@", str(text))


def _parse_proxy_config(proxy_url: str | None = None) -> dict[str, str] | None:
    """PROXY_URL ortam değişkenini Playwright proxy sözlüğüne dönüştürür."""
    raw = (proxy_url if proxy_url is not None else os.getenv("PROXY_URL", "")).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.hostname:
        return {"server": raw}
    port_part = f":{parsed.port}" if parsed.port else ""
    cfg: dict[str, str] = {"server": f"{parsed.scheme}://{parsed.hostname}{port_part}"}
    if parsed.username:
        cfg["username"] = unquote(parsed.username)
    if parsed.password:
        cfg["password"] = unquote(parsed.password)
    return cfg


BLOCKED_RESOURCE_TYPES = {"image", "font", "media"}
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Loopback, private, link-local, multicast, reserved, unspecified ve CGNAT IP'lerini engeller."""
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None:
        ip_obj = mapped
    if (
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return True
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NETWORK:
        return True
    return False


def is_public_http_url(url: str) -> tuple[bool, str]:
    """URL'nin yalnızca genel internete açık HTTP(S) hedeflerine yöneldiğini doğrular (SSRF koruması)."""
    if not isinstance(url, str) or not url.strip():
        return False, "Boş veya geçersiz URL"
    raw = url.strip()
    if "\\" in raw:
        return False, "URL içinde ters eğik çizgi (\\) yasaktır"

    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError as exc:
        return False, f"Geçersiz URL/port: {exc}"

    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        return False, f"İzin verilmeyen protokol: {scheme or 'yok'}"

    if parsed.username is not None or parsed.password is not None:
        return False, "URL içinde kullanıcı adı/parola bilgisi yasaktır"

    host = parsed.hostname
    if not host:
        return False, "Geçerli ana bilgisayar adı (hostname) yok"

    host_clean = host.strip("[]")
    try:
        ip_obj = ipaddress.ip_address(host_clean)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_disallowed_ip(ip_obj):
            return False, f"Yasaklı IP adresi: {ip_obj}"
        return True, ""

    host_lower = host.lower().rstrip(".")
    if host_lower == "localhost" or host_lower.endswith(".localhost"):
        return False, "localhost adresi yasaktır"

    target_port = port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return False, f"DNS çözümleme hatası: {exc}"

    if not addr_info:
        return False, "DNS kaydı bulunamadı"

    for _, _, _, _, sockaddr in addr_info:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"Geçersiz çözümlenmiş IP: {ip_str}"
        if _is_disallowed_ip(resolved_ip):
            return False, f"Yasaklı hedef IP çözümlendi: {resolved_ip}"

    return True, ""


async def _abort_heavy_resources(
    route: Any,
    host_ssrf_cache: dict[tuple[str, int], tuple[bool, str]] | None = None,
) -> None:
    """RAM ve hız optimizasyonu için görsel, font ve medya isteklerini engeller; SSRF kontrolü uygular."""
    try:
        req = route.request
        req_url = str(getattr(req, "url", "") or "")
        is_nav_fn = getattr(req, "is_navigation_request", None)
        is_nav = bool(is_nav_fn()) if callable(is_nav_fn) else False

        if not is_nav and req.resource_type in BLOCKED_RESOURCE_TYPES:
            await route.abort()
            return

        if req_url.lower().startswith(("http://", "https://")) or is_nav:
            cache_key: tuple[str, int] | None = None
            try:
                parsed = urlparse(req_url)
                scheme = (parsed.scheme or "").lower()
                hostname = (parsed.hostname or "").lower().rstrip(".")
                if (
                    hostname
                    and scheme in {"http", "https"}
                    and parsed.username is None
                    and parsed.password is None
                ):
                    port = parsed.port or (443 if scheme == "https" else 80)
                    cache_key = (hostname, port)
            except ValueError:
                cache_key = None

            if (
                not is_nav
                and host_ssrf_cache is not None
                and cache_key is not None
                and cache_key in host_ssrf_cache
            ):
                ok_url, reason = host_ssrf_cache[cache_key]
            else:
                ok_url, reason = await asyncio.to_thread(is_public_http_url, req_url)
                if host_ssrf_cache is not None and cache_key is not None:
                    host_ssrf_cache[cache_key] = (ok_url, reason)

            if not ok_url:
                logger.warning("SSRF koruması alt isteği/yönlendirmeyi engelledi (%s): %s", req_url, reason)
                await route.abort()
                return

        await route.continue_()
    except Exception:
        pass


def _is_valid_storage_state(path: Path) -> bool:
    """browser_state.json dosyasının geçerli bir JSON sözlüğü olup olmadığını kontrol eder."""
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(parsed, dict)
    except Exception:
        return False


def _is_session_crash_error(error_msg: Any) -> bool:
    if not error_msg:
        return False
    text = str(error_msg).lower()
    return any(
        sig in text
        for sig in (
            "targetclosederror",
            "target page, context or browser has been closed",
            "browser has been closed",
            "context has been closed",
            "connection closed",
        )
    )


def _is_session_crash_exception(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    if name == "targetclosederror":
        return True
    if name == "error" and _is_session_crash_error(str(exc)):
        return True
    return _is_session_crash_error(str(exc))


class BrowserPriceSession:
    """Tek bir Chromium tarayıcı ve cookie oturumu üzerinden sekmelerle fiyat çeker."""

    def __init__(self, context: Any) -> None:
        self._context = context

    async def fetch(self, url: str, item_id: str | None = None) -> dict[str, Any]:
        ok_url, reason = await asyncio.to_thread(is_public_http_url, url)
        if not ok_url:
            return {"ok": False, "url": url, "error": f"Güvenlik engeli (SSRF): {reason}"}

        page = None
        host_ssrf_cache: dict[tuple[str, int], tuple[bool, str]] = {}

        async def _route_handler(route: Any) -> None:
            await _abort_heavy_resources(route, host_ssrf_cache)

        try:
            page = await self._context.new_page()
            await page.route("**/*", _route_handler)
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(1200)

            final_url = str(getattr(page, "url", "") or "")
            if final_url.lower().startswith(("http://", "https://")):
                ok_final, final_reason = await asyncio.to_thread(is_public_http_url, final_url)
                if not ok_final:
                    return {
                        "ok": False,
                        "url": url,
                        "error": f"Güvenlik engeli (SSRF yönlendirme): {final_reason}",
                    }

            status_code = response.status if response else None
            html = await page.content()
            page_title = await page.title()

            block_error = _detect_bot_block(status_code, html, page_title)
            if block_error:
                return {"ok": False, "error": block_error, "url": url}

            if item_id:
                try:
                    safe_id = safe_chart_id(str(item_id))
                    chart_selectors = (
                        "[class*='history'] canvas",
                        "[id*='history'] canvas",
                        "[class*='price-chart'] canvas",
                        "[class*='chart']",
                        "[id*='chart']",
                    )
                    saved_chart = False
                    for sel in chart_selectors:
                        if saved_chart:
                            break
                        locator = page.locator(sel)
                        count = min(await locator.count(), 5)
                        for idx in range(count):
                            el = locator.nth(idx)
                            if not await el.is_visible():
                                continue
                            box = await el.bounding_box()
                            if box and box.get("width", 0) >= 150 and box.get("height", 0) >= 80:
                                charts_dir = DATA_DIR / "charts"
                                charts_dir.mkdir(parents=True, exist_ok=True)
                                await el.screenshot(path=str(charts_dir / f"ext_chart_{safe_id}.png"))
                                saved_chart = True
                                break
                except Exception as exc:
                    logger.debug("Grafik ekran görüntüsü alınamadı (%s): %s", url, exc)

            return parse_product_html(html, url)
        except Exception as exc:
            return {"ok": False, "error": _mask_proxy_credentials(f"{type(exc).__name__}: {exc}"), "url": url}
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass


@asynccontextmanager
async def open_browser_session(proxy_url: str | None = None):
    """Tek bir Playwright Chromium örneği + cookie kalıcılığı (browser_state.json) açar."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError("playwright paketi kurulu değil") from exc

    browser = None
    context = None
    proxy_cfg = _parse_proxy_config(proxy_url)
    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    }
    if proxy_cfg:
        launch_kwargs["proxy"] = proxy_cfg

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(**launch_kwargs)
            context_kwargs: dict[str, Any] = {
                "user_agent": DESKTOP_USER_AGENT,
                "locale": "tr-TR",
                "timezone_id": "Europe/Istanbul",
                "viewport": {"width": 1366, "height": 768},
            }
            if STORAGE_STATE_PATH.exists():
                if _is_valid_storage_state(STORAGE_STATE_PATH):
                    context_kwargs["storage_state"] = str(STORAGE_STATE_PATH)
                else:
                    try:
                        STORAGE_STATE_PATH.unlink()
                    except OSError as exc:
                        logger.debug("Bozuk browser_state.json silinemedi: %s", exc)

            try:
                context = await browser.new_context(**context_kwargs)
            except Exception as exc:
                if "storage_state" not in context_kwargs:
                    raise
                logger.warning("browser_state.json yüklenemedi, sıfırlanıyor: %s", _mask_proxy_credentials(str(exc)))
                try:
                    STORAGE_STATE_PATH.unlink()
                except OSError as unlink_exc:
                    logger.debug("browser_state.json silinemedi: %s", unlink_exc)
                context_kwargs.pop("storage_state", None)
                context = await browser.new_context(**context_kwargs)

            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
            yield BrowserPriceSession(context)
        finally:
            if context is not None:
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    await context.storage_state(path=str(STORAGE_STATE_PATH))
                except Exception as exc:
                    logger.warning("browser_state.json kaydedilemedi: %s", _mask_proxy_credentials(str(exc)))
                try:
                    await context.close()
                except Exception as exc:
                    logger.debug("Tarayıcı bağlamı kapatılırken hata: %s", exc)
            if browser is not None:
                try:
                    await browser.close()
                except Exception as exc:
                    logger.debug("Tarayıcı kapatılırken hata: %s", exc)


def _is_api_anything_enabled() -> bool:
    """API_ANYTHING_ENABLED ortam değişkeninin aktif olup olmadığını döndürür."""
    return os.getenv("API_ANYTHING_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _build_api_anything_command(url: str) -> list[str] | None:
    """npx kuruluysa domain bazlı veya varsayılan api-anything komutunu oluşturur."""
    npx_path = shutil.which("npx")
    if not npx_path:
        return None

    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    site_key = _detect_site_key(url)

    template: str | None = None
    raw_map = os.getenv("API_ANYTHING_COMMANDS", "").strip()
    if raw_map:
        try:
            cmd_map = json.loads(raw_map)
            if isinstance(cmd_map, dict):
                for key in (domain, site_key, "default"):
                    val = cmd_map.get(key)
                    if isinstance(val, str) and val.strip():
                        template = val.strip()
                        break
        except json.JSONDecodeError:
            pass

    if not template:
        env_cmd = os.getenv("API_ANYTHING_COMMAND", "").strip()
        if env_cmd:
            template = env_cmd

    if not template:
        return None

    has_url_placeholder = "{url}" in template
    is_windows = os.name == "nt"
    try:
        parts = shlex.split(template, posix=not is_windows)
    except ValueError:
        return None
    if is_windows:
        cleaned_parts: list[str] = []
        for part in parts:
            if len(part) >= 2 and part[0] == part[-1] and part[0] in ('"', "'"):
                cleaned_parts.append(part[1:-1])
            else:
                cleaned_parts.append(part)
        parts = cleaned_parts

    domain_or_site = domain or site_key
    resolved_parts: list[str] = []
    for part in parts:
        if part == "{url}":
            resolved_parts.append(url)
        else:
            resolved_parts.append(
                part.replace("{url}", url)
                .replace("{domain}", domain_or_site)
                .replace("{site}", site_key)
            )
    parts = resolved_parts

    if not parts:
        return None
    if parts[0].lower() in ("npx", "npx.cmd"):
        parts[0] = npx_path
    if not has_url_placeholder:
        parts.append(f"url={url}")
    if is_windows and parts[0].lower().endswith((".cmd", ".bat")):
        # Node.js + npx-cli.js dogrudan calistirilabiliyorsa cmd.exe (& karakteri) riskinden kacin
        node_exe = shutil.which("node")
        npx_cli = Path(parts[0]).resolve().parent / "node_modules" / "npm" / "bin" / "npx-cli.js"
        if node_exe and npx_cli.exists():
            parts = [node_exe, str(npx_cli), *parts[1:]]
        else:
            if any("\r" in p or "\n" in p for p in parts):
                logger.warning("api-anything komutunda geçersiz satır sonu karakteri reddedildi")
                return None
            escaped = [
                p.replace("^", "^^")
                .replace("&", "^&")
                .replace("|", "^|")
                .replace("<", "^<")
                .replace(">", "^>")
                .replace("(", "^(")
                .replace(")", "^)")
                .replace('"', '^"')
                .replace("!", "^!")
                .replace("%", "^%")
                for p in parts
            ]
            parts = ["cmd.exe", "/c", *escaped]
    return parts


def _parse_api_anything_payload(stdout_text: str, url: str) -> dict[str, Any] | None:
    """api-anything CLI JSON çıktısından standart fiyat sözlüğü üretir."""
    text = stdout_text.strip()
    if not text:
        return None

    parsed: Any = None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                return None

    if isinstance(parsed, list):
        parsed = next((item for item in parsed if isinstance(item, dict)), None)

    if not isinstance(parsed, dict) or parsed.get("ok") is False:
        return None

    candidate: dict[str, Any] = parsed
    data_field = parsed.get("data")
    if isinstance(data_field, dict):
        candidate = data_field
    elif isinstance(data_field, list) and data_field and isinstance(data_field[0], dict):
        candidate = data_field[0]

    raw_in_stock = candidate.get("in_stock")
    if raw_in_stock is None:
        raw_in_stock = parsed.get("in_stock")
    raw_availability = candidate.get("availability") or parsed.get("availability")
    avail_norm = str(raw_availability or "").strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    if (raw_in_stock is False) or (
        "outofstock" in avail_norm or "soldout" in avail_norm or "discontinued" in avail_norm
    ):
        shipping_note = candidate.get("shipping_note") or candidate.get("shipping")
        return {
            "ok": True,
            "in_stock": False,
            "out_of_stock": True,
            "title": candidate.get("title") or candidate.get("name") or parsed.get("title"),
            "price_try": None,
            "list_price_try": None,
            "store": candidate.get("store") or candidate.get("seller") or parsed.get("store"),
            "seller_score": None,
            "shipping_note": shipping_note,
            "shipping_try": parse_shipping_cost(shipping_note),
            "url": url,
            "source": "api-anything",
        }

    raw_currency = (
        candidate.get("currency")
        or candidate.get("priceCurrency")
        or parsed.get("currency")
        or parsed.get("priceCurrency")
    )
    if raw_currency is not None:
        currency_norm = str(raw_currency).strip().upper()
        if currency_norm and currency_norm not in ("TRY", "TL", "₺"):
            return None

    raw_price = (
        candidate.get("price_try")
        or candidate.get("price")
        or candidate.get("current_price")
        or parsed.get("price_try")
        or parsed.get("price")
    )
    price_try = parse_turkish_price(raw_price, from_structured=True)
    if price_try is None or price_try <= 0:
        return None

    raw_list_price = (
        candidate.get("list_price_try")
        or candidate.get("list_price")
        or candidate.get("old_price")
    )
    list_price_try = parse_turkish_price(raw_list_price, from_structured=True)
    if list_price_try is not None and list_price_try <= price_try:
        list_price_try = None

    seller_score = parse_seller_score(candidate.get("seller_score"))
    shipping_note = candidate.get("shipping_note") or candidate.get("shipping")
    shipping_try = parse_shipping_cost(shipping_note)

    return {
        "ok": True,
        "title": candidate.get("title") or candidate.get("name") or parsed.get("title"),
        "price_try": price_try,
        "list_price_try": list_price_try,
        "store": candidate.get("store") or candidate.get("seller") or parsed.get("store"),
        "seller_score": seller_score,
        "shipping_note": shipping_note,
        "shipping_try": shipping_try,
        "url": url,
        "source": "api-anything",
    }


async def fetch_via_api_anything(url: str, *, timeout: float = 15.0) -> dict[str, Any] | None:
    """Opsiyonel `npx -y api-anything call` köprüsüyle güvenli (timeout=15s) fiyat çeker."""
    if not url or not url.strip():
        return None

    ok_url, reason = await asyncio.to_thread(is_public_http_url, url)
    if not ok_url:
        logger.warning("SSRF koruması api-anything çağrısını engelledi (%s): %s", url, reason)
        return None

    cmd = _build_api_anything_command(url.strip())
    if not cmd:
        return None

    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        logger.warning("api-anything zaman aşımına uğradı (%s)", url)
        return None
    except Exception as exc:
        logger.warning(
            "api-anything çalıştırılamadı (%s): %s",
            url,
            _mask_proxy_credentials(f"{type(exc).__name__}: {exc}"),
        )
        return None
    finally:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception as kill_exc:
                logger.debug("api-anything süreci sonlandırılamadı: %s", kill_exc)

    if proc.returncode != 0:
        logger.debug("api-anything sıfır dışı çıkış kodu döndürdü (%s): %s", proc.returncode, url)
        return None

    return _parse_api_anything_payload(
        stdout_bytes.decode("utf-8", errors="replace"),
        url,
    )


async def fetch_via_curl_cffi(url: str, *, timeout: float = 15.0) -> dict[str, Any] | None:
    """Hızlı TLS parmak izi taklidi (curl_cffi) ile ürün sayfasını çeker."""
    ok_url, reason = await asyncio.to_thread(is_public_http_url, url)
    if not ok_url:
        logger.warning("SSRF koruması curl_cffi çağrısını engelledi (%s): %s", url, reason)
        return None
    try:
        from curl_cffi.requests import AsyncSession
    except ImportError:
        return None

    try:
        async with AsyncSession(impersonate="chrome", timeout=timeout) as session:
            resp = await session.get(
                url,
                allow_redirects=True,
                headers={"Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7"},
            )
            final_url = str(getattr(resp, "url", "") or url)
            if final_url.lower().startswith(("http://", "https://")):
                ok_final, final_reason = await asyncio.to_thread(is_public_http_url, final_url)
                if not ok_final:
                    logger.warning("SSRF yönlendirme engeli curl_cffi (%s): %s", final_url, final_reason)
                    return None
            html_text = resp.text or ""
            if _detect_bot_block(resp.status_code, html_text):
                return None
            parsed = parse_product_html(html_text, final_url)
            if parsed.get("ok") and parsed.get("price_try") is not None:
                parsed["fetch_layer"] = "curl_cffi"
                return parsed
    except Exception as exc:
        logger.debug("curl_cffi hatası (%s): %s", url, _mask_proxy_credentials(str(exc)))
    return None


async def fetch_via_scrapling(url: str, *, timeout: float = 25.0) -> dict[str, Any] | None:
    """Anti-detect tarayıcı katmanı (Scrapling StealthyFetcher) ile ürün sayfasını çeker."""
    ok_url, reason = await asyncio.to_thread(is_public_http_url, url)
    if not ok_url:
        logger.warning("SSRF koruması Scrapling çağrısını engelledi (%s): %s", url, reason)
        return None
    try:
        from scrapling.fetchers import StealthyFetcher
    except ImportError:
        return None

    try:
        page = await StealthyFetcher.async_fetch(url, headless=True, timeout=int(timeout * 1000))
        html_text = str(getattr(page, "html_content", None) or getattr(page, "body", "") or "")
        status_code = getattr(page, "status", None)
        if _detect_bot_block(status_code, html_text):
            return None
        parsed = parse_product_html(html_text, url)
        if parsed.get("ok") and parsed.get("price_try") is not None:
            parsed["fetch_layer"] = "scrapling"
            return parsed
    except Exception as exc:
        logger.debug("Scrapling hatası (%s): %s", url, _mask_proxy_credentials(str(exc)))
    return None


async def fetch_product_price(url: str, item_id: str | None = None) -> dict[str, Any]:
    """Kademeli akış: (api-anything) -> curl_cffi -> Playwright -> Scrapling -> api-anything."""
    ok_url, reason = await asyncio.to_thread(is_public_http_url, url)
    if not ok_url:
        return {"ok": False, "url": url, "error": f"Güvenlik engeli (SSRF): {reason}"}

    tried_api_anything = False
    if _is_api_anything_enabled():
        tried_api_anything = True
        api_res = await fetch_via_api_anything(url)
        if api_res and api_res.get("ok"):
            return api_res

    curl_res = await fetch_via_curl_cffi(url)
    if curl_res and curl_res.get("ok"):
        return curl_res

    try:
        async with open_browser_session() as session:
            result = await session.fetch(url, item_id=item_id)
    except RuntimeError as exc:
        result = {"ok": False, "error": _mask_proxy_credentials(str(exc)), "url": url}
    except Exception as exc:
        result = {"ok": False, "error": _mask_proxy_credentials(f"{type(exc).__name__}: {exc}"), "url": url}

    err_msg = str(result.get("error") or "")
    if not result.get("ok") and "Güvenlik engeli (SSRF" not in err_msg:
        scrapling_res = await fetch_via_scrapling(url)
        if scrapling_res and scrapling_res.get("ok"):
            return scrapling_res
        if not tried_api_anything:
            api_res = await fetch_via_api_anything(url)
            if api_res and api_res.get("ok"):
                return api_res
    return result


async def fetch_all_active(watchlist: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Watchlist içindeki tüm aktif ürünleri TEK tarayıcı oturumunda sekmelerle çeker."""
    active_items = [item for item in watchlist if item.get("active", True)]
    if not active_items:
        return []

    api_enabled = _is_api_anything_enabled()
    failed_api_indices: set[int] = set()
    results: list[dict[str, Any]] = []
    idx = 0
    restarts = 0
    max_restarts = 2

    while idx < len(active_items):
        if api_enabled and idx not in failed_api_indices:
            item = active_items[idx]
            url = item.get("trusted_url") or item.get("url")
            if url:
                api_res = await fetch_via_api_anything(url)
                if api_res and api_res.get("ok"):
                    api_res["id"] = item.get("id")
                    api_res["product"] = item.get("product")
                    results.append(api_res)
                    idx += 1
                    continue
                failed_api_indices.add(idx)

        browser_dead = False
        dead_error = ""
        try:
            async with open_browser_session() as session:
                while idx < len(active_items):
                    item = active_items[idx]
                    url = item.get("trusted_url") or item.get("url")
                    if not url:
                        results.append({
                            "ok": False,
                            "error": "trusted_url eksik",
                            "id": item.get("id"),
                            "product": item.get("product"),
                            "url": "",
                        })
                        idx += 1
                        continue

                    if api_enabled and idx not in failed_api_indices:
                        api_res = await fetch_via_api_anything(url)
                        if api_res and api_res.get("ok"):
                            api_res["id"] = item.get("id")
                            api_res["product"] = item.get("product")
                            results.append(api_res)
                            idx += 1
                            continue
                        failed_api_indices.add(idx)

                    fetched = await session.fetch(url, item_id=item.get("id"))
                    if not fetched.get("ok") and _is_session_crash_error(fetched.get("error")):
                        if restarts < max_restarts:
                            restarts += 1
                            break
                        browser_dead = True
                        dead_error = str(fetched.get("error") or "Tarayıcı oturumu kapandı")
                        break

                    fetched_error = str(fetched.get("error") or "")
                    if not fetched.get("ok") and "Güvenlik engeli (SSRF" not in fetched_error:
                        scrapling_res = await fetch_via_scrapling(url)
                        if scrapling_res and scrapling_res.get("ok"):
                            fetched = scrapling_res
                        elif not api_enabled:
                            api_res = await fetch_via_api_anything(url)
                            if api_res and api_res.get("ok"):
                                fetched = api_res

                    fetched["id"] = item.get("id")
                    fetched["product"] = item.get("product")
                    results.append(fetched)
                    idx += 1
                    await asyncio.sleep(0.5)
        except RuntimeError as exc:
            for item_pos, item in enumerate(active_items[idx:], start=idx):
                url = item.get("trusted_url") or item.get("url") or ""
                if url and (not api_enabled or item_pos not in failed_api_indices):
                    api_res = await fetch_via_api_anything(url)
                    if api_res and api_res.get("ok"):
                        api_res["id"] = item.get("id")
                        api_res["product"] = item.get("product")
                        results.append(api_res)
                        continue
                results.append({
                    "ok": False,
                    "error": _mask_proxy_credentials(str(exc)),
                    "id": item.get("id"),
                    "product": item.get("product"),
                    "url": url,
                })
            break
        except Exception as exc:
            if _is_session_crash_exception(exc):
                if restarts < max_restarts:
                    restarts += 1
                    continue
                browser_dead = True
                dead_error = _mask_proxy_credentials(f"{type(exc).__name__}: {exc}")
            else:
                if idx >= len(active_items):
                    break
                item = active_items[idx]
                url = item.get("trusted_url") or item.get("url") or ""
                fallback_res = await fetch_via_api_anything(url) if (url and not api_enabled) else None
                if fallback_res and fallback_res.get("ok"):
                    fallback_res["id"] = item.get("id")
                    fallback_res["product"] = item.get("product")
                    results.append(fallback_res)
                else:
                    results.append({
                        "ok": False,
                        "error": _mask_proxy_credentials(f"{type(exc).__name__}: {exc}"),
                        "id": item.get("id"),
                        "product": item.get("product"),
                        "url": url,
                    })
                idx += 1

        if browser_dead:
            for item_pos, item in enumerate(active_items[idx:], start=idx):
                url = item.get("trusted_url") or item.get("url") or ""
                if url and (not api_enabled or item_pos not in failed_api_indices):
                    api_res = await fetch_via_api_anything(url)
                    if api_res and api_res.get("ok"):
                        api_res["id"] = item.get("id")
                        api_res["product"] = item.get("product")
                        results.append(api_res)
                        continue
                results.append({
                    "ok": False,
                    "error": dead_error,
                    "id": item.get("id"),
                    "product": item.get("product"),
                    "url": url,
                })
            break

    return results


def run_fetch() -> None:
    if not WATCHLIST_PATH.exists():
        print("watchlist.json bulunamadı.")
        return

    data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
    watchlist = data.get("watchlist", [])
    active_count = sum(1 for item in watchlist if item.get("active", True))
    print(f"[price_fetcher] {active_count} aktif ürün taranıyor...")

    results = asyncio.run(fetch_all_active(watchlist))
    for res in results:
        if res.get("ok"):
            print(f"[OK] {res.get('product') or res.get('title')}: {res['price_try']} TL ({res.get('store')})")
        else:
            print(f"[ERR] {res.get('product')}: {res.get('error')}")


if __name__ == "__main__":
    run_fetch()

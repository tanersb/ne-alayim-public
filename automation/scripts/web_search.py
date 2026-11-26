"""Zero-dependency web search providers (Serper.dev & Google CSE) for SatınAlırken."""

from __future__ import annotations

import asyncio
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_SERPER_SEARCH_URL = "https://google.serper.dev/search"
_SERPER_ACCOUNT_URL = "https://google.serper.dev/account"
_GOOGLE_CSE_URL = "https://www.googleapis.com/customsearch/v1"

_SEARCH_URL_PATTERNS = ("?q=", "&q=", "/ara?", "/sr?")
_COMPLAINT_SITES = (
    "site:sikayetvar.com OR site:eksisozluk.com OR site:technopat.net "
    "OR site:donanimhaber.com OR site:techolay.net"
)
_USER_AGENT = "SatinAlirken-WebSearch/1.0"


def _mask_secrets(text: str, *secrets: str) -> str:
    """Mask API keys, CX identifiers, and query-param secrets in error messages."""
    masked = str(text)
    for secret in secrets:
        if secret:
            masked = masked.replace(secret, "***")
    masked = re.sub(r"([?&](?:key|cx|api_key)=)[^&\s]+", r"\1***", masked, flags=re.IGNORECASE)
    return masked


def _is_search_url(url: str) -> bool:
    """Return True if the URL looks like an internal marketplace search page."""
    lower = (url or "").strip().lower()
    if not (lower.startswith("http://") or lower.startswith("https://")):
        return True
    return any(pattern in lower for pattern in _SEARCH_URL_PATTERNS)


def _normalize_items(
    raw_items: list[dict[str, Any]],
    *,
    title_key: str,
    url_key: str,
    snippet_key: str,
    filter_search_urls: bool,
) -> list[dict[str, str]]:
    """Normalize provider-specific search items into a uniform structure."""
    normalized: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get(url_key) or "").strip()
        if not url:
            continue
        if filter_search_urls and _is_search_url(url):
            continue
        title = str(item.get(title_key) or "").strip()
        snippet = str(item.get(snippet_key) or "").strip()
        normalized.append({"title": title, "url": url, "snippet": snippet})
    return normalized


def _parse_http_error(
    exc: urllib.error.HTTPError,
    provider: str,
    *secrets: str,
) -> dict[str, Any]:
    """Convert an HTTPError into a structured, secret-masked error payload."""
    body_text = ""
    try:
        raw_body = exc.read()
        body_text = raw_body.decode("utf-8", errors="replace") if raw_body else ""
    except Exception:
        body_text = ""

    status = getattr(exc, "code", None)
    invalid_key = status in (401, 403)
    if (
        not invalid_key
        and provider == "google_cse"
        and status == 400
        and ("api key not valid" in body_text.lower() or "keyinvalid" in body_text.lower())
    ):
        invalid_key = True

    detail = _mask_secrets(body_text[:240] or str(exc.reason or exc), *secrets)
    return {
        "ok": False,
        "items": [],
        "invalid_key": invalid_key,
        "error": f"HTTP {status}: {detail}",
    }


def _search_serper_sync(
    query: str,
    api_key: str,
    num: int = 8,
    timeout: int = 15,
) -> dict[str, Any]:
    """Execute a synchronous search query against Serper.dev."""
    payload = json.dumps({"q": query, "gl": "tr", "hl": "tr", "num": max(1, num)}).encode("utf-8")
    req = urllib.request.Request(
        _SERPER_SEARCH_URL,
        data=payload,
        method="POST",
        headers={
            "X-API-KEY": api_key,
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        organic = data.get("organic") or []
        return {"ok": True, "items": organic, "invalid_key": False, "error": None}
    except urllib.error.HTTPError as exc:
        return _parse_http_error(exc, "serper", api_key)
    except Exception as exc:
        return {
            "ok": False,
            "items": [],
            "invalid_key": False,
            "error": _mask_secrets(str(exc), api_key),
        }


def _fetch_serper_credits_sync(api_key: str, timeout: int = 8) -> int | None:
    """Fetch remaining Serper.dev credits; silently return None on any error."""
    req = urllib.request.Request(
        _SERPER_ACCOUNT_URL,
        method="GET",
        headers={
            "X-API-KEY": api_key,
            "User-Agent": _USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        for field in ("balance", "credits"):
            val = data.get(field)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return int(val)
        return None
    except Exception:
        return None


def _search_google_cse_sync(
    query: str,
    api_key: str,
    cx: str,
    num: int = 8,
    timeout: int = 15,
) -> dict[str, Any]:
    """Execute a synchronous search query against Google Custom Search JSON API."""
    clamped_num = min(max(1, num), 10)
    params = urllib.parse.urlencode(
        {
            "key": api_key,
            "cx": cx,
            "q": query,
            "gl": "tr",
            "lr": "lang_tr",
            "num": clamped_num,
        }
    )
    url = f"{_GOOGLE_CSE_URL}?{params}"
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = data.get("items") or []
        return {"ok": True, "items": items, "invalid_key": False, "error": None}
    except urllib.error.HTTPError as exc:
        return _parse_http_error(exc, "google_cse", api_key, cx)
    except Exception as exc:
        return {
            "ok": False,
            "items": [],
            "invalid_key": False,
            "error": _mask_secrets(str(exc), api_key, cx),
        }


def _search_ddgs_sync(
    query: str,
    num: int = 8,
    timeout: int = 15,
) -> dict[str, Any]:
    """Execute a free, zero-API-key metasearch via deedy5/ddgs (MIT)."""
    try:
        from ddgs import DDGS  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "items": [],
            "invalid_key": False,
            "error": "ddgs kurulu değil (pip install ddgs).",
        }

    try:
        raw = DDGS(timeout=timeout).text(query, region="tr-tr", max_results=max(1, num))
        items = list(raw) if raw else []
        return {"ok": True, "items": items, "invalid_key": False, "error": None}
    except Exception as exc:
        return {
            "ok": False,
            "items": [],
            "invalid_key": False,
            "error": str(exc),
        }


def _dedupe_candidate_urls(
    product_results: list[dict[str, str]],
    complaint_results: list[dict[str, str]],
    limit: int = 6,
) -> list[str]:
    """Collect up to `limit` unique, direct product/review URLs."""
    seen: set[str] = set()
    urls: list[str] = []
    for entry in [*product_results, *complaint_results]:
        url = entry.get("url", "").strip()
        if not url or url in seen or _is_search_url(url):
            continue
        seen.add(url)
        urls.append(url)
        if len(urls) >= limit:
            break
    return urls


async def search_product_and_complaints(
    query: str,
    provider: str,
    api_key: str,
    cx: str = "",
    timeout: int = 15,
) -> dict[str, Any]:
    """Run quota-friendly product + complaint searches and normalize results."""
    clean_query = " ".join((query or "").split()).strip()
    norm_provider = (provider or "").strip().lower()

    if not clean_query:
        return {
            "ok": False,
            "invalid_key": False,
            "provider": norm_provider,
            "product_results": [],
            "complaint_results": [],
            "candidate_urls": [],
            "queries_used": 0,
            "remaining_credits": None,
            "errors": ["Empty search query."],
        }

    if norm_provider not in ("serper", "google_cse", "ddgs"):
        return {
            "ok": False,
            "invalid_key": False,
            "provider": norm_provider,
            "product_results": [],
            "complaint_results": [],
            "candidate_urls": [],
            "queries_used": 0,
            "remaining_credits": None,
            "errors": [f"Unsupported search provider: {norm_provider}"],
        }

    if norm_provider != "ddgs" and not api_key:
        return {
            "ok": False,
            "invalid_key": True,
            "provider": norm_provider,
            "product_results": [],
            "complaint_results": [],
            "candidate_urls": [],
            "queries_used": 0,
            "remaining_credits": None,
            "errors": ["Missing API key."],
        }

    if norm_provider == "google_cse" and not cx:
        return {
            "ok": False,
            "invalid_key": False,
            "provider": norm_provider,
            "product_results": [],
            "complaint_results": [],
            "candidate_urls": [],
            "queries_used": 0,
            "remaining_credits": None,
            "errors": ["Google CSE requires a non-empty cx parameter."],
        }

    product_query = f"{clean_query} fiyat satın al"
    complaint_query = f"{clean_query} yorum şikayet {_COMPLAINT_SITES}"

    if norm_provider == "serper":
        prod_coro = asyncio.to_thread(_search_serper_sync, product_query, api_key, 8, timeout)
        comp_coro = asyncio.to_thread(_search_serper_sync, complaint_query, api_key, 5, timeout)
        credits_coro = asyncio.to_thread(_fetch_serper_credits_sync, api_key, 8)
        prod_res, comp_res, remaining_credits = await asyncio.gather(
            prod_coro, comp_coro, credits_coro
        )
        product_results = _normalize_items(
            prod_res["items"],
            title_key="title",
            url_key="link",
            snippet_key="snippet",
            filter_search_urls=True,
        )
        complaint_results = _normalize_items(
            comp_res["items"],
            title_key="title",
            url_key="link",
            snippet_key="snippet",
            filter_search_urls=True,
        )
    elif norm_provider == "ddgs":
        prod_coro = asyncio.to_thread(_search_ddgs_sync, product_query, 8, timeout)
        comp_coro = asyncio.to_thread(_search_ddgs_sync, complaint_query, 5, timeout)
        prod_res, comp_res = await asyncio.gather(prod_coro, comp_coro)
        remaining_credits = None
        product_results = _normalize_items(
            prod_res["items"],
            title_key="title",
            url_key="href",
            snippet_key="body",
            filter_search_urls=True,
        )
        complaint_results = _normalize_items(
            comp_res["items"],
            title_key="title",
            url_key="href",
            snippet_key="body",
            filter_search_urls=True,
        )
    else:
        prod_coro = asyncio.to_thread(
            _search_google_cse_sync, product_query, api_key, cx, 8, timeout
        )
        comp_coro = asyncio.to_thread(
            _search_google_cse_sync, complaint_query, api_key, cx, 5, timeout
        )
        prod_res, comp_res = await asyncio.gather(prod_coro, comp_coro)
        remaining_credits = None
        product_results = _normalize_items(
            prod_res["items"],
            title_key="title",
            url_key="link",
            snippet_key="snippet",
            filter_search_urls=True,
        )
        complaint_results = _normalize_items(
            comp_res["items"],
            title_key="title",
            url_key="link",
            snippet_key="snippet",
            filter_search_urls=True,
        )

    errors = [
        _mask_secrets(err, api_key, cx)
        for err in (prod_res.get("error"), comp_res.get("error"))
        if err
    ]
    ok = bool(prod_res.get("ok") or comp_res.get("ok"))
    invalid_key = bool(prod_res.get("invalid_key") or comp_res.get("invalid_key"))
    candidate_urls = _dedupe_candidate_urls(product_results, complaint_results, limit=6)

    return {
        "ok": ok,
        "invalid_key": invalid_key,
        "provider": norm_provider,
        "product_results": product_results,
        "complaint_results": complaint_results,
        "candidate_urls": candidate_urls,
        "queries_used": 2,
        "remaining_credits": remaining_credits,
        "errors": errors,
    }


async def search_with_free_fallback(
    query: str,
    provider: str = "",
    api_key: str = "",
    cx: str = "",
    timeout: int = 15,
) -> dict[str, Any]:
    """Önce yapılandırılmış API (Serper/CSE) dener; anahtar yoksa veya hata alırsa ücretsiz ddgs'e düşer."""
    norm_provider = (provider or "").strip().lower()
    if norm_provider in ("serper", "google_cse") and api_key:
        primary = await search_product_and_complaints(
            query, norm_provider, api_key, cx=cx, timeout=timeout
        )
        if primary.get("ok") and (primary.get("product_results") or primary.get("complaint_results")):
            return primary
    return await search_product_and_complaints(query, "ddgs", "", timeout=timeout)


if __name__ == "__main__":
    import sys as _sys

    if len(_sys.argv) < 2:
        _sys.exit('Kullanım: python automation/scripts/web_search.py "ürün adı"')
    _res = asyncio.run(search_with_free_fallback(" ".join(_sys.argv[1:])))
    print(json.dumps(_res, ensure_ascii=False, indent=2))

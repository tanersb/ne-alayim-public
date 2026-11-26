"""Canlı fiyat doğrulama, arama linki tespiti ve Guard/Verifier birleştirme modülü."""

from __future__ import annotations

import asyncio
import copy
import math
import re
from typing import Any, Sequence
from urllib.parse import parse_qs, urlparse

try:
    from . import price_fetcher, sku_matcher
except ImportError:  # pragma: no cover - doğrudan script dizininden çalıştırma yedeği
    try:
        from automation.scripts import price_fetcher, sku_matcher  # type: ignore[no-redef]
    except ImportError:
        import price_fetcher  # type: ignore[no-redef]
        import sku_matcher  # type: ignore[no-redef]


_URL_PATTERN = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)
_SEARCH_QUERY_MARKERS = ("?q=", "&q=", "/ara?", "/sr?", "/arama?", "search?")
_SEARCH_PATH_SUFFIXES = ("/ara", "/sr", "/arama", "/search")


def is_search_url(url: str) -> bool:
    """Verilen URL'nin arama sayfası linki veya geçersiz şema olup olmadığını tespit eder."""
    if not isinstance(url, str):
        return True
    cleaned = url.strip()
    if not cleaned:
        return True

    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return True

    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return True

    lowered = cleaned.lower()
    if any(marker in lowered for marker in _SEARCH_QUERY_MARKERS):
        return True

    path_lower = parsed.path.rstrip("/").lower()
    if path_lower in _SEARCH_PATH_SUFFIXES or any(
        path_lower.endswith(suffix) for suffix in _SEARCH_PATH_SUFFIXES
    ):
        return True

    query_params = parse_qs(parsed.query, keep_blank_values=True)
    if "q" in {k.lower() for k in query_params}:
        return True

    return False


def extract_urls_from_text(text: str) -> list[str]:
    """Metin içindeki http/https URL'lerini sırasını koruyarak ve tekilleştirerek çıkarır."""
    if not isinstance(text, str) or not text.strip():
        return []

    seen: set[str] = set()
    urls: list[str] = []
    for match in _URL_PATTERN.findall(text):
        cleaned = match.rstrip(".,;:!?")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def _to_positive_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return round(num, 2)


def _to_non_negative_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num < 0:
        return None
    return round(num, 2)


def _extract_candidate_url(candidate: dict[str, Any] | str) -> tuple[str, str | None]:
    if isinstance(candidate, str):
        return candidate.strip(), None
    if isinstance(candidate, dict):
        raw_url = candidate.get("store_url") or candidate.get("url") or candidate.get("link") or ""
        item_id = candidate.get("id") or candidate.get("item_id")
        return str(raw_url).strip(), str(item_id) if item_id is not None else None
    return "", None


def _normalize_live_result(
    url: str,
    raw: dict[str, Any],
    seller_min_score: float,
) -> dict[str, Any]:
    ok = bool(raw.get("ok"))
    price_try = _to_positive_float(raw.get("price_try"))
    shipping_try = _to_non_negative_float(raw.get("shipping_try"))
    effective_price_try = (
        round(price_try + (shipping_try or 0.0), 2) if price_try is not None else None
    )

    list_price_try = _to_positive_float(raw.get("list_price_try"))
    if (
        list_price_try is not None
        and effective_price_try is not None
        and list_price_try <= effective_price_try
    ):
        list_price_try = None

    seller_score = _to_non_negative_float(raw.get("seller_score"))
    seller_warning: str | None = None
    if seller_score is not None and seller_score < seller_min_score:
        seller_warning = f"⚠️ Satıcı Puanı Düşük ({seller_score:.1f}/10)"

    out_of_stock = bool(raw.get("out_of_stock")) or (raw.get("in_stock") is False)
    in_stock = False if out_of_stock else (True if ok and price_try is not None else raw.get("in_stock"))

    return {
        "ok": ok and price_try is not None,
        "url": url,
        "title": raw.get("title"),
        "price_try": price_try,
        "shipping_try": shipping_try,
        "shipping_note": raw.get("shipping_note"),
        "effective_price_try": effective_price_try,
        "list_price_try": list_price_try,
        "seller_name": raw.get("store") or raw.get("seller_name"),
        "seller_score": seller_score,
        "seller_warning": seller_warning,
        "in_stock": in_stock,
        "error": raw.get("error"),
        "source": raw.get("source"),
    }


async def verify_candidates_live(
    candidates: Sequence[dict[str, Any] | str],
    seller_min_score: float = 9.0,
    max_concurrency: int = 3,
) -> dict[str, dict[str, Any]]:
    """Aday ürün URL'lerini eşzamanlılık sınırı ile canlı olarak doğrular."""
    semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
    results: dict[str, dict[str, Any]] = {}
    targets: list[tuple[str, str | None]] = []
    seen_urls: set[str] = set()

    for candidate in candidates:
        url, item_id = _extract_candidate_url(candidate)
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)

        if is_search_url(url):
            results[url] = {
                "ok": False,
                "url": url,
                "is_search_url": True,
                "price_try": None,
                "shipping_try": None,
                "effective_price_try": None,
                "list_price_try": None,
                "seller_name": None,
                "seller_score": None,
                "seller_warning": None,
                "in_stock": None,
                "error": "Arama linki doğrudan ürün linki olarak kabul edilmez",
            }
            continue

        targets.append((url, item_id))

    async def _fetch_one(url: str, item_id: str | None) -> tuple[str, dict[str, Any]]:
        async with semaphore:
            try:
                raw = await price_fetcher.fetch_product_price(url, item_id=item_id)
                if not isinstance(raw, dict):
                    raw = {"ok": False, "error": "Geçersiz price_fetcher yanıtı", "url": url}
            except Exception as exc:
                raw = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "url": url}
            return url, _normalize_live_result(url, raw, seller_min_score)

    if targets:
        fetched = await asyncio.gather(*(_fetch_one(u, iid) for u, iid in targets))
        for url, payload in fetched:
            results[url] = payload

    return results


def _reconcile_item(
    item: dict[str, Any],
    live_results: dict[str, dict[str, Any]],
    conflicts: list[dict[str, Any]],
) -> None:
    raw_url = str(item.get("store_url") or item.get("url") or item.get("link") or "").strip()
    model_name = str(item.get("model") or item.get("name") or item.get("title") or "Bilinmeyen Model")
    live = live_results.get(raw_url) if raw_url else None

    if (
        raw_url
        and not is_search_url(raw_url)
        and isinstance(live, dict)
        and live.get("ok")
        and live.get("effective_price_try") is not None
    ):
        candidate_name = str(item.get("name") or item.get("model") or item.get("title") or "").strip()
        live_title = str(live.get("title") or "").strip()
        if candidate_name and live_title:
            sku_res = sku_matcher.match_product_titles(candidate_name, live_title)
            if sku_res.get("sku_conflict"):
                reason = str(sku_res.get("reason") or "Model kodu / varyant uyuşmazlığı")
                conflicts.append(
                    {
                        "type": "sku_mismatch",
                        "model": model_name,
                        "url": raw_url,
                        "live_title": live_title,
                        "reason": reason,
                        "message": (
                            f"{model_name}: Canlı sayfa başlığı ({live_title}) ile ürün modeli "
                            f"uyuşmuyor ({reason}); fiyat güncellenmedi."
                        ),
                    }
                )
                item["live_verified"] = False
                item["sku_mismatch"] = True
                item["verification_badge"] = f"⚠️ Sayfa/Model Uyuşmazlığı ({reason})"
                return

        live_effective = float(live["effective_price_try"])
        estimated_price = _to_positive_float(item.get("price_try") or item.get("price"))

        if estimated_price is not None:
            diff_ratio = abs(live_effective - estimated_price) / estimated_price
            if diff_ratio > 0.10:
                conflicts.append(
                    {
                        "type": "price_mismatch",
                        "model": model_name,
                        "url": raw_url,
                        "estimated_price_try": estimated_price,
                        "live_price_try": live_effective,
                        "diff_pct": round(diff_ratio * 100, 1),
                        "message": (
                            f"{model_name}: Tahmini fiyat ({estimated_price:.2f} TL) ile canlı sepet "
                            f"fiyatı ({live_effective:.2f} TL) arasında %{diff_ratio * 100:.1f} fark var."
                        ),
                    }
                )

        if live.get("in_stock") is False:
            conflicts.append(
                {
                    "type": "out_of_stock",
                    "model": model_name,
                    "url": raw_url,
                    "message": f"{model_name}: Canlı kontrolde ürün stok dışı görünüyor.",
                }
            )

        item["price_try"] = live_effective
        if "price" in item:
            item["price"] = live_effective
        item["base_price_try"] = live.get("price_try")
        item["live_verified"] = True
        item["shipping_try"] = live.get("shipping_try")
        item["seller_name"] = live.get("seller_name") or item.get("seller_name")
        item["seller_score"] = live.get("seller_score")
        item["seller_warning"] = live.get("seller_warning")
        item["in_stock"] = live.get("in_stock")
        item["verification_badge"] = "✅ Canlı Doğrulandı"

        if live.get("list_price_try") is not None:
            item["list_price_try"] = live["list_price_try"]
        else:
            existing_list = _to_positive_float(item.get("list_price_try"))
            if existing_list is not None and existing_list <= live_effective:
                item["list_price_try"] = None
        return

    item["live_verified"] = False
    item["verification_badge"] = "⚠️ Web Araması (Canlı Doğrulanamadı)"

    if raw_url and is_search_url(raw_url):
        item["search_url_detected"] = True
        conflicts.append(
            {
                "type": "search_url",
                "model": model_name,
                "url": raw_url,
                "message": f"{model_name}: Doğrudan ürün linki yerine arama linki tespit edildi ({raw_url}).",
            }
        )


def reconcile_analysis_with_live_data(
    analysis_data: dict[str, Any],
    live_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Analiz çıktısındaki top3 ve models kalemlerini canlı doğrulama sonuçlarıyla birleştirir."""
    reconciled = copy.deepcopy(analysis_data) if isinstance(analysis_data, dict) else {}
    existing_conflicts = reconciled.get("conflicts")
    conflicts: list[dict[str, Any]] = (
        list(existing_conflicts) if isinstance(existing_conflicts, list) else []
    )

    for section_key in ("top3", "models"):
        section = reconciled.get(section_key)
        if not isinstance(section, list):
            continue
        for entry in section:
            if isinstance(entry, dict):
                _reconcile_item(entry, live_results, conflicts)

    reconciled["conflicts"] = conflicts
    return reconciled

"""Thread-safe shopping bundle (sepet) persistence, summary, and drop alert engine."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re
import threading
from typing import Any

BUNDLES_PATH = Path(__file__).resolve().parent.parent / "data" / "bundles.json"

_bundles_lock = threading.RLock()

_TR_ASCII_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "I": "i",
        "İ": "i",
        "i": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify_bundle_name(name: str) -> str:
    """Normalize Turkish characters and convert a bundle name into a comparison slug."""
    cleaned = str(name or "").strip().translate(_TR_ASCII_MAP).lower()
    return re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")


def _to_positive_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0 or num != num:  # reject non-positive and NaN
        return None
    return num


def _clone_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(bundle.get("name") or ""),
        "slug": str(bundle.get("slug") or _slugify_bundle_name(str(bundle.get("name") or ""))),
        "item_ids": [str(item_id) for item_id in bundle.get("item_ids", []) if str(item_id).strip()],
        "last_total_try": _to_positive_float(bundle.get("last_total_try")),
        "created_at": str(bundle.get("created_at") or ""),
        "updated_at": str(bundle.get("updated_at") or ""),
    }


def _default_payload() -> dict[str, Any]:
    return {
        "updated_at": _now_iso(),
        "bundles": [],
    }


def _load_payload_unlocked() -> dict[str, Any]:
    path = Path(BUNDLES_PATH)
    if not path.exists():
        return _default_payload()
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError:
        return _default_payload()
    if not raw_text.strip():
        return _default_payload()
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        return _default_payload()

    if isinstance(parsed, list):
        bundles = [_clone_bundle(b) for b in parsed if isinstance(b, dict)]
        return {"updated_at": _now_iso(), "bundles": bundles}
    if isinstance(parsed, dict):
        raw_bundles = parsed.get("bundles")
        bundles = (
            [_clone_bundle(b) for b in raw_bundles if isinstance(b, dict)]
            if isinstance(raw_bundles, list)
            else []
        )
        return {
            "updated_at": str(parsed.get("updated_at") or _now_iso()),
            "bundles": bundles,
        }
    return _default_payload()


def _save_payload_unlocked(payload: dict[str, Any]) -> None:
    path = Path(BUNDLES_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload["updated_at"] = _now_iso()
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _find_bundle_index(bundles: list[dict[str, Any]], name: str) -> int | None:
    raw_name = str(name or "").strip()
    if not raw_name:
        return None
    target_slug = _slugify_bundle_name(raw_name)
    target_lower = raw_name.casefold()
    for idx, bundle in enumerate(bundles):
        bundle_name = str(bundle.get("name") or "").strip()
        bundle_slug = str(bundle.get("slug") or _slugify_bundle_name(bundle_name))
        if target_slug and bundle_slug == target_slug:
            return idx
        if bundle_name.casefold() == target_lower:
            return idx
    return None


def list_bundles() -> list[dict[str, Any]]:
    """Return all saved bundles."""
    with _bundles_lock:
        payload = _load_payload_unlocked()
        return [_clone_bundle(b) for b in payload["bundles"]]


def get_bundle(name: str) -> dict[str, Any] | None:
    """Find a bundle by Turkish-insensitive name or slug."""
    with _bundles_lock:
        payload = _load_payload_unlocked()
        idx = _find_bundle_index(payload["bundles"], name)
        if idx is None:
            return None
        return _clone_bundle(payload["bundles"][idx])


def add_items_to_bundle(bundle_name: str, item_ids: list[str]) -> dict[str, Any]:
    """Create bundle if missing and append unique item_ids in order."""
    clean_name = str(bundle_name or "").strip()
    if not clean_name:
        raise ValueError("bundle_name boş olamaz")

    cleaned_ids: list[str] = []
    seen_input: set[str] = set()
    for raw_id in item_ids or []:
        item_id = str(raw_id or "").strip()
        if item_id and item_id not in seen_input:
            seen_input.add(item_id)
            cleaned_ids.append(item_id)

    with _bundles_lock:
        payload = _load_payload_unlocked()
        bundles = payload["bundles"]
        idx = _find_bundle_index(bundles, clean_name)
        now = _now_iso()

        if idx is None:
            bundle: dict[str, Any] = {
                "name": clean_name,
                "slug": _slugify_bundle_name(clean_name),
                "item_ids": list(cleaned_ids),
                "last_total_try": None,
                "created_at": now,
                "updated_at": now,
            }
            bundles.append(bundle)
        else:
            bundle = bundles[idx]
            existing = set(bundle["item_ids"])
            for item_id in cleaned_ids:
                if item_id not in existing:
                    bundle["item_ids"].append(item_id)
                    existing.add(item_id)
            bundle["updated_at"] = now

        _save_payload_unlocked(payload)
        return _clone_bundle(bundle)


def remove_item_from_bundle(bundle_name: str, item_id: str) -> bool:
    """Remove a single item_id from a bundle. Returns True if removed."""
    clean_item_id = str(item_id or "").strip()
    if not clean_item_id:
        return False

    with _bundles_lock:
        payload = _load_payload_unlocked()
        bundles = payload["bundles"]
        idx = _find_bundle_index(bundles, bundle_name)
        if idx is None:
            return False

        bundle = bundles[idx]
        if clean_item_id not in bundle["item_ids"]:
            return False

        bundle["item_ids"] = [x for x in bundle["item_ids"] if x != clean_item_id]
        bundle["updated_at"] = _now_iso()
        _save_payload_unlocked(payload)
        return True


def delete_bundle(bundle_name: str) -> bool:
    """Delete a bundle by name or slug. Returns True if deleted."""
    with _bundles_lock:
        payload = _load_payload_unlocked()
        bundles = payload["bundles"]
        idx = _find_bundle_index(bundles, bundle_name)
        if idx is None:
            return False

        bundles.pop(idx)
        _save_payload_unlocked(payload)
        return True


def calculate_bundle_summary(
    bundle: dict[str, Any],
    watchlist_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute item breakdown, total TRY, and delta against bundle's last_total_try."""
    watchlist_by_id: dict[str, dict[str, Any]] = {}
    for entry in watchlist_items or []:
        if not isinstance(entry, dict):
            continue
        entry_id = str(entry.get("id") or "").strip()
        if entry_id:
            watchlist_by_id[entry_id] = entry

    item_ids = [str(x).strip() for x in (bundle.get("item_ids") or []) if str(x).strip()]
    resolved_items: list[dict[str, Any]] = []
    total_try = 0.0
    priced_count = 0

    for item_id in item_ids:
        matched = watchlist_by_id.get(item_id)
        if matched is None:
            resolved_items.append(
                {
                    "id": item_id,
                    "name": item_id,
                    "price_try": None,
                    "url": "",
                    "found_in_watchlist": False,
                }
            )
            continue

        price_try = _to_positive_float(matched.get("last_checked_price_try"))
        if price_try is not None:
            total_try += price_try
            priced_count += 1

        resolved_items.append(
            {
                "id": item_id,
                "name": str(matched.get("product") or matched.get("name") or item_id),
                "price_try": round(price_try, 2) if price_try is not None else None,
                "url": str(matched.get("trusted_url") or matched.get("url") or matched.get("store_url") or "").strip(),
                "found_in_watchlist": True,
            }
        )

    total_try = round(total_try, 2)
    total_count = len(item_ids)
    missing_count = total_count - priced_count
    previous_total_try = _to_positive_float(bundle.get("last_total_try"))

    delta_try: float | None = None
    delta_pct: float | None = None
    if previous_total_try is not None and priced_count > 0:
        delta_try = round(total_try - previous_total_try, 2)
        delta_pct = round((delta_try / previous_total_try) * 100.0, 2)

    bundle_name = str(bundle.get("name") or "")
    return {
        "bundle_name": bundle_name,
        "slug": str(bundle.get("slug") or _slugify_bundle_name(bundle_name)),
        "items": resolved_items,
        "total_try": total_try,
        "priced_count": priced_count,
        "total_count": total_count,
        "missing_count": missing_count,
        "previous_total_try": round(previous_total_try, 2) if previous_total_try is not None else None,
        "delta_try": delta_try,
        "delta_pct": delta_pct,
    }


def evaluate_bundle_drop_alerts(
    watchlist_items: list[dict[str, Any]],
    min_drop_try: float = 250.0,
    min_drop_pct: float = 3.0,
) -> list[dict[str, Any]]:
    """Scan all bundles, trigger alerts on meaningful total drops, and update last_total_try."""
    alerts: list[dict[str, Any]] = []
    with _bundles_lock:
        payload = _load_payload_unlocked()
        bundles = payload["bundles"]
        changed = False
        now = _now_iso()

        for bundle in bundles:
            summary = calculate_bundle_summary(bundle, watchlist_items)
            if summary["priced_count"] < 1:
                continue

            total_try = summary["total_try"]
            previous_total_try = summary["previous_total_try"]
            prev_priced_count = bundle.get("last_priced_count")
            same_item_coverage = prev_priced_count is None or int(prev_priced_count) == int(summary["priced_count"])

            if previous_total_try is not None and previous_total_try > 0 and same_item_coverage:
                drop_try = round(previous_total_try - total_try, 2)
                drop_pct = round((drop_try / previous_total_try) * 100.0, 2)
                if drop_try > 0 and (drop_try >= min_drop_try or drop_pct >= min_drop_pct):
                    alerts.append(
                        {
                            **summary,
                            "drop_try": drop_try,
                            "drop_pct": drop_pct,
                            "summary": summary,
                        }
                    )

            if bundle.get("last_total_try") != total_try or bundle.get("last_priced_count") != summary["priced_count"]:
                bundle["last_total_try"] = total_try
                bundle["last_priced_count"] = summary["priced_count"]
                bundle["updated_at"] = now
                changed = True

        if changed:
            _save_payload_unlocked(payload)

    return alerts


def _format_try(amount: float) -> str:
    """Format a TRY numeric amount with Turkish thousand/decimal separators."""
    rounded = round(float(amount), 2)
    if rounded.is_integer():
        formatted = f"{int(rounded):,}".replace(",", ".")
    else:
        formatted = f"{rounded:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{formatted} TL"


def _is_safe_http_url(url: str) -> bool:
    lowered = url.strip().lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def format_bundle_summary_html(summary: dict[str, Any]) -> str:
    """Format a bundle summary dict as clean, escaped Telegram HTML."""
    bundle_name = html.escape(str(summary.get("bundle_name") or "Adsız Sepet"), quote=True)
    items = summary.get("items") or []
    total_try = float(summary.get("total_try") or 0.0)
    priced_count = int(summary.get("priced_count") or 0)
    total_count = int(summary.get("total_count") or len(items))
    missing_count = int(summary.get("missing_count") or max(total_count - priced_count, 0))
    previous_total_try = summary.get("previous_total_try")
    delta_try = summary.get("delta_try")
    delta_pct = summary.get("delta_pct")

    lines: list[str] = [f"🧺 <b>Sepet Özeti: {bundle_name}</b>"]

    if not items:
        lines.append("<i>Bu sepette henüz ürün bulunmuyor.</i>")
    else:
        lines.append("")
        for idx, item in enumerate(items, start=1):
            raw_name = str(item.get("name") or item.get("id") or "Ürün")
            escaped_name = html.escape(raw_name, quote=True)
            raw_url = str(item.get("url") or "").strip()
            if raw_url and _is_safe_http_url(raw_url):
                escaped_url = html.escape(raw_url, quote=True)
                label = f'<a href="{escaped_url}">{escaped_name}</a>'
            else:
                label = escaped_name

            price_try = _to_positive_float(item.get("price_try"))
            if price_try is not None:
                price_text = f"<b>{html.escape(_format_try(price_try), quote=True)}</b>"
            elif item.get("found_in_watchlist", True) is False:
                price_text = "<i>takip listesinde yok</i>"
            else:
                price_text = "<i>fiyat bekleniyor</i>"

            lines.append(f"{idx}. {label} — {price_text}")

    lines.append("")
    if priced_count > 0:
        lines.append(
            f"💰 <b>Toplam:</b> {html.escape(_format_try(total_try), quote=True)} "
            f"<i>({priced_count}/{total_count} ürün fiyatlı)</i>"
        )
    else:
        lines.append(f"💰 <b>Toplam:</b> <i>henüz fiyatlı ürün yok (0/{total_count})</i>")

    if missing_count > 0:
        lines.append(f"⚠️ <i>{missing_count} ürünün güncel fiyatı henüz hesaplanamadı.</i>")

    if previous_total_try is not None and delta_try is not None:
        prev_str = html.escape(_format_try(float(previous_total_try)), quote=True)
        delta_val = float(delta_try)
        pct_val = float(delta_pct) if delta_pct is not None else 0.0
        abs_delta_str = html.escape(_format_try(abs(delta_val)), quote=True)
        abs_pct_str = f"{abs(pct_val):.1f}".replace(".", ",")

        if delta_val < 0:
            lines.append(
                f"📉 <b>Ucuzladı:</b> -{abs_delta_str} (-%{abs_pct_str}) "
                f"<i>(önceki: {prev_str})</i>"
            )
        elif delta_val > 0:
            lines.append(
                f"📈 <b>Arttı:</b> +{abs_delta_str} (+%{abs_pct_str}) "
                f"<i>(önceki: {prev_str})</i>"
            )
        else:
            lines.append(f"➖ <b>Değişim yok</b> <i>(önceki: {prev_str})</i>")

    return "\n".join(lines)

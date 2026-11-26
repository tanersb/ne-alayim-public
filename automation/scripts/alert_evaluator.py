"""
Fiyat Düşüşü, Sahte İndirim & Cooldown Değerlendirici (2. Aşama)
1. Güncel fiyat target_price_try altına düştüyse,
2. Bir önceki last_checked_price_try değerine göre >= %5 gerçek düşüş varsa,
3. Veya 12 aylık fiyat geçmişinde (>= 7 gün veri) %20 'DÜŞÜK' dilimine girdiyse,
sahte indirim ve cooldown (tekrar bildirim kilidi) kontrollerinden geçirerek alarm üretir.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
WATCHLIST_PATH = BASE_DIR / "data" / "watchlist.json"


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _is_fake_discount(
    price_try: float,
    list_price_try: float | None,
    last_checked_price_try: float | None,
    last_list_price_try: float | None,
) -> bool:
    """
    Sahte İndirim Filtresi:
    Satış fiyatı (price_try) bir önceki kontrole göre düşmemişse (aynı veya daha yüksekse)
    ve liste fiyatı (list_price_try) yükseltilmişse sahte indirim sayılır.
    """
    if last_checked_price_try is None or price_try < last_checked_price_try:
        return False
    if list_price_try is None:
        return False
    if last_list_price_try is not None:
        return list_price_try > last_list_price_try
    return False


def _is_cooldown_active(
    item: dict[str, Any],
    price_try: float,
    cooldown_hours: int,
    now: datetime | None = None,
) -> bool:
    """Cooldown süresi dolmamışsa ve fiyat last_alert_price'ın en az %2 altına inmemişse True döner."""
    last_alert_dt = _parse_iso_datetime(item.get("last_alert_at"))
    if last_alert_dt is None:
        return False

    current_time = now or datetime.now(timezone.utc)
    elapsed = current_time - last_alert_dt
    if elapsed >= timedelta(hours=cooldown_hours):
        return False

    last_alert_price = _to_float(item.get("last_alert_price"))
    if last_alert_price is not None and price_try <= last_alert_price * 0.98:
        return False
    return True


def evaluate_health_alert(
    item: dict[str, Any],
    consecutive_failures: int,
) -> dict[str, Any] | None:
    """Üst üste 3 tarama hatasında tek seferlik sağlık uyarısı sözlüğü üretir."""
    try:
        failures = int(consecutive_failures)
    except (TypeError, ValueError):
        failures = 0

    if failures != 3:
        return None

    product = str(item.get("product") or item.get("title") or item.get("id") or "Ürün")
    url = str(item.get("trusted_url") or item.get("url") or "").strip()
    reason = f"{product} üst üste 3 taramada okunamadı; linki veya site erişimini kontrol edin."
    return {
        "should_alert": True,
        "trigger_type": "health_warning",
        "item_id": item.get("id"),
        "product": product,
        "url": url,
        "consecutive_failures": failures,
        "reason": reason,
        "message": reason,
    }


def evaluate_item(
    item: dict[str, Any],
    fetched: dict[str, Any],
    stats_12m: dict[str, Any] | None = None,
    cooldown_hours: int = 24,
    min_drop_pct: float = 5.0,
    price_try: float | None = None,
    shipping_try: float | None = None,
) -> dict[str, Any]:
    """Tek bir ürün için fiyat düşüşü, stok dönüşü, anomali kalkanı, sahte indirim ve cooldown değerlendirmesi yapar."""
    shipping_val = _to_float(shipping_try)
    if not fetched.get("ok"):
        return {
            "should_alert": False,
            "reason": f"Fiyat çekilemedi: {fetched.get('error', 'bilinmeyen hata')}",
            "trigger_type": None,
            "price_try": None,
            "list_price_try": None,
            "drop_pct": None,
            "shipping_try": shipping_val,
            "is_fake_discount": False,
            "cooldown_blocked": False,
        }

    is_out_of_stock = bool(fetched.get("out_of_stock")) or (fetched.get("in_stock") is False)
    is_in_stock = (
        not is_out_of_stock
        and (
            fetched.get("in_stock") is True
            or fetched.get("out_of_stock") is False
        )
    )

    effective_price = _to_float(price_try) if price_try is not None else _to_float(fetched.get("price_try"))
    if effective_price is None or effective_price <= 0:
        return {
            "should_alert": False,
            "reason": "Geçerli fiyat verisi yok",
            "trigger_type": None,
            "price_try": None,
            "list_price_try": None,
            "drop_pct": None,
            "shipping_try": shipping_val,
            "is_fake_discount": False,
            "cooldown_blocked": False,
        }

    list_price_try = _to_float(fetched.get("list_price_try"))
    target_price_try = _to_float(item.get("target_price_try"))
    last_checked_price_try = _to_float(item.get("last_checked_price_try"))
    last_list_price_try = _to_float(item.get("last_list_price_try"))

    drop_pct: float | None = None
    if last_checked_price_try is not None and last_checked_price_try > 0:
        drop_pct = round(((last_checked_price_try - effective_price) / last_checked_price_try) * 100, 2)

    # Fiyat Anomali Kalkanı: tek taramada >= %65 düşüş varsa ve liste fiyatı doğrulamıyorsa alarmı bastır
    has_list_confirmation = list_price_try is not None and list_price_try > effective_price
    if (
        last_checked_price_try is not None
        and last_checked_price_try > 0
        and drop_pct is not None
        and drop_pct >= 65.0
        and not has_list_confirmation
    ):
        return {
            "should_alert": False,
            "reason": "anomaly_suspected",
            "trigger_type": None,
            "price_try": effective_price,
            "list_price_try": list_price_try,
            "drop_pct": drop_pct,
            "shipping_try": shipping_val,
            "is_fake_discount": False,
            "cooldown_blocked": False,
            "anomaly_suspected": True,
        }

    if _is_fake_discount(effective_price, list_price_try, last_checked_price_try, last_list_price_try):
        return {
            "should_alert": False,
            "reason": "Sahte indirim filtresi: satış fiyatı düşmeden liste fiyatı yükselmiş",
            "trigger_type": None,
            "price_try": effective_price,
            "list_price_try": list_price_try,
            "drop_pct": drop_pct,
            "shipping_try": shipping_val,
            "is_fake_discount": True,
            "cooldown_blocked": False,
        }

    trigger_type: str | None = None
    reason = "Alarm koşulu sağlanmadı"

    if target_price_try is not None and effective_price <= target_price_try:
        trigger_type = "target_price"
        reason = f"Hedef fiyata düştü: {effective_price:.2f} TL <= {target_price_try:.2f} TL"
    elif drop_pct is not None and drop_pct >= min_drop_pct:
        trigger_type = "price_drop_5pct"
        reason = f"Son kontrole göre %{drop_pct:.1f} gerçek düşüş ({last_checked_price_try:.2f} TL -> {effective_price:.2f} TL)"
    elif stats_12m:
        raw_days = (
            stats_12m.get("days")
            or stats_12m.get("days_of_data")
            or stats_12m.get("data_days")
            or stats_12m.get("sample_days")
            or 0
        )
        try:
            days = int(raw_days)
        except (TypeError, ValueError):
            days = 0
        percentile = _to_float(stats_12m.get("percentile"))
        if days >= 7 and percentile is not None and percentile <= 20.0:
            trigger_type = "low_percentile_12m"
            reason = f"12 aylık DÜŞÜK dilimde (%{percentile:.0f}. yüzdelik, {days} günlük veri)"

    if trigger_type is None and item.get("last_in_stock") is False and is_in_stock:
        trigger_type = "restock"
        reason = f"Stok yeniden geldi: {effective_price:.2f} TL"

    if trigger_type is None:
        return {
            "should_alert": False,
            "reason": reason,
            "trigger_type": None,
            "price_try": effective_price,
            "list_price_try": list_price_try,
            "drop_pct": drop_pct,
            "shipping_try": shipping_val,
            "is_fake_discount": False,
            "cooldown_blocked": False,
        }

    if _is_cooldown_active(item, effective_price, cooldown_hours):
        return {
            "should_alert": False,
            "reason": f"Cooldown aktif ({cooldown_hours} saat içinde tekrar bildirim engellendi)",
            "trigger_type": trigger_type,
            "price_try": effective_price,
            "list_price_try": list_price_try,
            "drop_pct": drop_pct,
            "shipping_try": shipping_val,
            "is_fake_discount": False,
            "cooldown_blocked": True,
        }

    return {
        "should_alert": True,
        "reason": reason,
        "trigger_type": trigger_type,
        "price_try": effective_price,
        "list_price_try": list_price_try,
        "drop_pct": drop_pct,
        "shipping_try": shipping_val,
        "is_fake_discount": False,
        "cooldown_blocked": False,
    }


def evaluate_alerts() -> None:
    if not WATCHLIST_PATH.exists():
        return

    data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
    for item in data.get("watchlist", []):
        if not item.get("active"):
            continue
        current = item.get("last_checked_price_try")
        res = evaluate_item(
            item=item,
            fetched={"ok": current is not None, "price_try": current},
            stats_12m={},
        )
        prefix = "[ALERT]" if res["should_alert"] else "[OK]"
        print(f"{prefix} {item['product']} -> {res['reason']}")


if __name__ == "__main__":
    evaluate_alerts()

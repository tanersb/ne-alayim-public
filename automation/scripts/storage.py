"""Thread-safe persistence for watchlist.json and data/history.csv."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import errno
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import tempfile
import threading
from typing import Any
from urllib.parse import urlparse
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
WATCHLIST_PATH = DATA_DIR / "watchlist.json"
HISTORY_CSV_PATH = DATA_DIR / "history.csv"
_DEFAULT_HISTORY_CSV_PATH = HISTORY_CSV_PATH
EXTERNAL_HISTORY_CSV_PATH = DATA_DIR / "external_history.csv"
PENDING_ALERTS_PATH = DATA_DIR / "pending_alerts.json"
USER_KEYS_JSON_PATH = DATA_DIR / "user_keys.json"
_DEFAULT_USER_KEYS_JSON_PATH = USER_KEYS_JSON_PATH
USER_SEARCH_KEYS_JSON_PATH = DATA_DIR / "user_search_keys.json"
_DEFAULT_USER_SEARCH_KEYS_JSON_PATH = USER_SEARCH_KEYS_JSON_PATH
SEARCH_USAGE_JSON_PATH = DATA_DIR / "search_usage.json"
_DEFAULT_SEARCH_USAGE_JSON_PATH = SEARCH_USAGE_JSON_PATH

HISTORY_COLUMNS = [
    "date",
    "product",
    "store",
    "price_try",
    "list_price_try",
    "store_url",
    "source_type",
    "shipping_try",
]

EXTERNAL_HISTORY_COLUMNS = [
    "date",
    "product",
    "source",
    "price_try",
]

MIN_HISTORY_DAYS = 7

logger = logging.getLogger(__name__)

_watchlist_lock = threading.Lock()
_history_lock = threading.Lock()
_user_keys_lock = threading.Lock()
_user_search_keys_lock = threading.Lock()
_search_usage_lock = threading.Lock()

_VALID_SEARCH_PROVIDERS = ("serper", "google_cse")
_GOOGLE_CSE_DAILY_LIMIT = 100

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> str:
    """Prefix dangerous leading characters to neutralize CSV formula injection."""
    text = "" if value is None else str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _default_watchlist() -> dict[str, Any]:
    return {
        "updated_at": date.today().isoformat(),
        "settings": {
            "notify_scan_started": True,
            "ignore_fake_discounts": True,
            "low_percentile_threshold": 20,
        },
        "watchlist": [],
    }


def _slugify(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    normalized = text.translate(tr_map).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    return slug[:36] or "item"


def _derive_name_from_url(url: str) -> str:
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]
    if path_parts:
        raw = re.sub(r"(?:,\d+)?\.html?$", "", path_parts[-1].rstrip(",.;:)>]\"'"), flags=re.IGNORECASE)
        raw = re.sub(r"^en-ucuz-", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"-fiyati$", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"[-_]+", " ", raw).strip()
        if raw:
            return raw[:80]
    return parsed.netloc or url[:80]


def _make_unique_id(base_slug: str, existing_ids: set[str]) -> str:
    if base_slug not in existing_ids:
        return base_slug
    counter = 2
    while f"{base_slug}-{counter}" in existing_ids:
        counter += 1
    return f"{base_slug}-{counter}"


def _backup_corrupt_file(target_path: Path) -> Path | None:
    """Move or copy a corrupt JSON file to `<name>.corrupt.<YYYYMMDD_HHMMSS>`."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = target_path.with_name(f"{target_path.name}.corrupt.{stamp}")
    try:
        os.replace(target_path, backup_path)
        return backup_path
    except OSError as replace_exc:
        try:
            shutil.copy2(target_path, backup_path)
            return backup_path
        except OSError as copy_exc:
            logger.error(
                "Bozuk dosya yedeklenemedi (%s -> %s): replace=%s, copy=%s",
                target_path,
                backup_path,
                replace_exc,
                copy_exc,
            )
            return None


def _read_watchlist_unlocked() -> dict[str, Any]:
    if not WATCHLIST_PATH.exists():
        return _default_watchlist()
    raw = WATCHLIST_PATH.read_text(encoding="utf-8").strip()
    if not raw:
        return _default_watchlist()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        backup_path = _backup_corrupt_file(WATCHLIST_PATH)
        logger.error(
            "Bozuk watchlist.json tespit edildi (JSONDecodeError: %s). Yedek: %s",
            exc,
            backup_path,
        )
        raise RuntimeError(
            f"watchlist.json bozuk, yedeklendi: {backup_path}"
        ) from exc
    if not isinstance(data, dict):
        backup_path = _backup_corrupt_file(WATCHLIST_PATH)
        logger.error(
            "Bozuk watchlist.json tespit edildi (kök tip dict değil: %s). Yedek: %s",
            type(data).__name__,
            backup_path,
        )
        raise RuntimeError(
            f"watchlist.json bozuk (kök tip dict değil), yedeklendi: {backup_path}"
        )
    data.setdefault("settings", _default_watchlist()["settings"])
    data.setdefault("watchlist", [])
    return data


def _atomic_write_text(target_path: Path, content: str, prefix: str) -> None:
    """Write text to target_path atomically, falling back on EBUSY/EXDEV/EACCES."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=prefix,
        suffix=".tmp",
    )
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
        os.replace(tmp_path, target_path)
    except OSError as exc:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        if exc.errno in (errno.EBUSY, errno.EXDEV, errno.EACCES):
            target_path.write_text(content, encoding="utf-8")
        else:
            raise
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def _write_watchlist_unlocked(data: dict[str, Any]) -> None:
    payload = dict(data)
    payload["updated_at"] = date.today().isoformat()
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(WATCHLIST_PATH, serialized, prefix=".watchlist_")


def load_watchlist() -> dict[str, Any]:
    """Load watchlist.json safely with a thread lock."""
    with _watchlist_lock:
        return _read_watchlist_unlocked()


def save_watchlist(data: dict[str, Any]) -> None:
    """Persist watchlist.json atomically with a thread lock."""
    with _watchlist_lock:
        _write_watchlist_unlocked(data)


def update_watch_items_status(updates_by_id: dict[str, dict[str, Any]]) -> None:
    """Merge per-item scan status updates into watchlist.json without clobbering concurrent /ekle or /sil edits."""
    if not updates_by_id:
        return
    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        for entry in data.get("watchlist", []):
            item_id = entry.get("id")
            if item_id in updates_by_id:
                entry.update(updates_by_id[item_id])
        _write_watchlist_unlocked(data)


def add_watch_item(
    url: str,
    target_price: float | None = None,
    product_name: str = "",
    category: str = "genel",
) -> dict[str, Any]:
    """Add a new product to watchlist.json and return the created item."""
    clean_url = url.strip().rstrip(",.;:)>]\"'")
    if not clean_url:
        raise ValueError("URL boş olamaz.")
    if target_price is not None and target_price <= 0:
        raise ValueError("Hedef fiyat 0'dan büyük olmalıdır.")

    resolved_name = product_name.strip() or _derive_name_from_url(clean_url)

    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.setdefault("watchlist", [])
        existing_ids = {str(item.get("id", "")) for item in items}
        item_id = _make_unique_id(_slugify(resolved_name), existing_ids)

        new_item: dict[str, Any] = {
            "id": item_id,
            "category": category or "genel",
            "product": resolved_name,
            "target_price_try": round(float(target_price), 2) if target_price is not None else None,
            "last_checked_price_try": None,
            "trusted_url": clean_url,
            "status": "izleniyor",
            "active": True,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        items.append(new_item)
        _write_watchlist_unlocked(data)
        return dict(new_item)


def safe_chart_id(item_id: str | None) -> str:
    """Return a filesystem-safe chart identifier for an item ID."""
    cleaned = "".join(
        c if (c.isascii() and c.isalnum()) or c in ("-", "_") else "_"
        for c in str(item_id or "")
    )
    return cleaned or "chart"


def _cleanup_item_charts(item_id: str) -> None:
    """Remove cached chart PNGs for a deleted watchlist item if present."""
    if not item_id:
        return
    safe_id = safe_chart_id(item_id)
    charts_dir = DATA_DIR / "charts"
    for prefix in ("price_chart_", "ext_chart_"):
        chart_path = charts_dir / f"{prefix}{safe_id}.png"
        try:
            chart_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Grafik dosyası silinemedi (%s): %s", chart_path, exc)


def remove_watch_item(identifier: str) -> bool:
    """Remove an item from watchlist.json by its id or 1-based index (1..N)."""
    token = identifier.strip()
    if not token:
        return False

    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.get("watchlist", [])
        if not items:
            return False

        for idx, item in enumerate(items):
            if str(item.get("id", "")) == token:
                removed = items.pop(idx)
                _write_watchlist_unlocked(data)
                _cleanup_item_charts(str(removed.get("id", "")))
                return True

        if token.isdigit():
            one_based_idx = int(token)
            if 1 <= one_based_idx <= len(items):
                removed = items.pop(one_based_idx - 1)
                _write_watchlist_unlocked(data)
                _cleanup_item_charts(str(removed.get("id", "")))
                return True

        return False


def get_watch_item(identifier: str) -> dict[str, Any] | None:
    """Find a watchlist item by its id or 1-based index (1..N)."""
    token = identifier.strip()
    if not token:
        return None
    with _watchlist_lock:
        items = _read_watchlist_unlocked().get("watchlist", [])
        for item in items:
            if str(item.get("id", "")) == token:
                return dict(item)
        if token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                return dict(items[idx - 1])
    return None


def update_target_price(identifier: str, new_target: float) -> dict[str, Any] | None:
    """Update target_price_try for an item by id or 1-based index (1..N)."""
    if new_target <= 0:
        raise ValueError("Hedef fiyat 0'dan büyük olmalıdır.")
    token = identifier.strip()
    if not token:
        return None
    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.get("watchlist", [])
        target_item: dict[str, Any] | None = None
        for item in items:
            if str(item.get("id", "")) == token:
                target_item = item
                break
        if target_item is None and token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                target_item = items[idx - 1]
        if target_item is None:
            return None
        target_item["target_price_try"] = round(float(new_target), 2)
        target_item.pop("last_alert_at", None)
        target_item.pop("last_alert_price", None)
        _write_watchlist_unlocked(data)
        return dict(target_item)


def toggle_watch_item_active(identifier: str, active: bool | None = None) -> dict[str, Any] | None:
    """Pause or resume a watchlist item by id or 1-based index."""
    token = identifier.strip()
    if not token:
        return None
    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.get("watchlist", [])
        target_item: dict[str, Any] | None = None
        for item in items:
            if str(item.get("id", "")) == token:
                target_item = item
                break
        if target_item is None and token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                target_item = items[idx - 1]
        if target_item is None:
            return None
        new_state = (not bool(target_item.get("active", True))) if active is None else bool(active)
        target_item["active"] = new_state
        target_item["status"] = "izleniyor" if new_state else "duraklatıldı"
        _write_watchlist_unlocked(data)
        return dict(target_item)


def snooze_watch_item(identifier: str) -> dict[str, Any] | None:
    """Silence alerts for an item for the configured cooldown period."""
    token = identifier.strip()
    if not token:
        return None
    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.get("watchlist", [])
        target_item: dict[str, Any] | None = None
        for item in items:
            if str(item.get("id", "")) == token:
                target_item = item
                break
        if target_item is None and token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                target_item = items[idx - 1]
        if target_item is None:
            return None
        target_item["last_alert_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        target_item.pop("last_alert_price", None)
        _write_watchlist_unlocked(data)
        return dict(target_item)


def update_check_interval(identifier: str, minutes: int | None) -> dict[str, Any] | None:
    """Set per-item scan interval in minutes (e.g. 30, 60, or None/360 for default 6h)."""
    if isinstance(minutes, bool) or (minutes is not None and minutes <= 0):
        raise ValueError("Kontrol aralığı 0'dan büyük olmalıdır.")
    token = identifier.strip()
    if not token:
        return None
    with _watchlist_lock:
        data = _read_watchlist_unlocked()
        items: list[dict[str, Any]] = data.get("watchlist", [])
        target_item: dict[str, Any] | None = None
        for item in items:
            if str(item.get("id", "")) == token:
                target_item = item
                break
        if target_item is None and token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                target_item = items[idx - 1]
        if target_item is None:
            return None
        if minutes is None or minutes >= 360:
            target_item.pop("check_interval_minutes", None)
        else:
            target_item["check_interval_minutes"] = int(minutes)
        _write_watchlist_unlocked(data)
        return dict(target_item)


def load_pending_alerts() -> list[dict[str, Any]]:
    """Load queued alerts held during QUIET_HOURS."""
    with _watchlist_lock:
        if not PENDING_ALERTS_PATH.exists():
            return []
        try:
            raw = json.loads(PENDING_ALERTS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            backup_path = _backup_corrupt_file(PENDING_ALERTS_PATH)
            logger.error(
                "Bozuk pending_alerts.json okunamadı (%s). Yedek: %s",
                exc,
                backup_path,
            )
            return []
        if not isinstance(raw, list):
            backup_path = _backup_corrupt_file(PENDING_ALERTS_PATH)
            logger.error(
                "Bozuk pending_alerts.json tespit edildi (kök tip list değil: %s). Yedek: %s",
                type(raw).__name__,
                backup_path,
            )
            return []
        return raw


def save_pending_alerts(alerts: list[dict[str, Any]]) -> None:
    """Save or clear queued alerts held during QUIET_HOURS atomically."""
    with _watchlist_lock:
        serialized = json.dumps(alerts, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(PENDING_ALERTS_PATH, serialized, prefix=".pending_alerts_")


def _mirror_to_shared_db(
    product: str,
    store: str,
    price_try: float,
    list_price_try: float | None,
    store_url: str,
    source_type: str,
    shipping_try: float | None,
    tarih: str,
) -> None:
    """Best-effort mirror of bot price observations into shared data/satinalirken.db."""
    # Testlerde HISTORY_CSV_PATH gecici klasore monkeypatch edildiginde canli DB'yi kirletme
    if HISTORY_CSV_PATH != _DEFAULT_HISTORY_CSV_PATH and not os.environ.get("SATINALIRKEN_DB_PATH"):
        return
    try:
        tools_dir = BASE_DIR.parent / ".agents" / "tools"
        if not (tools_dir / "satinalirken_db.py").exists():
            return
        import sys as _sys

        if str(tools_dir) not in _sys.path:
            _sys.path.insert(0, str(tools_dir))
        import satinalirken_db  # type: ignore[import-not-found]

        satinalirken_db.bot_fiyat_kaydet(
            product=product,
            store=store,
            price_try=price_try,
            list_price_try=list_price_try,
            store_url=store_url,
            source_type=source_type,
            shipping_try=shipping_try,
            tarih=tarih,
        )
    except Exception as exc:  # pragma: no cover - best-effort sync
        logger.debug("Shared SQLite mirror skipped: %s", exc)


def append_history_row(
    product: str,
    store: str,
    price_try: float,
    list_price_try: float | None,
    store_url: str,
    source_type: str = "daily_bot",
    shipping_try: float | None = None,
) -> bool:
    """Append a daily price record to data/history.csv, or update same-day row on intraday price drops."""
    try:
        price_val = float(price_try)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(price_val) or price_val <= 0:
        return False

    list_price_val: float | None = None
    if list_price_try is not None:
        try:
            candidate = float(list_price_try)
            if math.isfinite(candidate) and candidate > 0:
                list_price_val = candidate
        except (TypeError, ValueError):
            list_price_val = None

    today_str = date.today().isoformat()
    clean_product = product.strip()
    if not clean_product:
        return False
    safe_product = _sanitize_csv_cell(clean_product)
    safe_store = _sanitize_csv_cell(store.strip())
    safe_store_url = _sanitize_csv_cell(store_url.strip())
    safe_source_type = _sanitize_csv_cell(source_type.strip() or "daily_bot")
    product_key = safe_product.casefold()
    store_key = safe_store.casefold()

    shipping_str = ""
    if shipping_try is not None and not isinstance(shipping_try, bool):
        try:
            shipping_val = float(shipping_try)
            if math.isfinite(shipping_val):
                shipping_str = f"{shipping_val:.2f}"
        except (TypeError, ValueError):
            shipping_str = ""

    new_price = round(price_val, 2)
    new_row: dict[str, Any] = {
        "date": today_str,
        "product": safe_product,
        "store": safe_store,
        "price_try": new_price,
        "list_price_try": (
            round(list_price_val, 2)
            if list_price_val is not None
            else ""
        ),
        "store_url": safe_store_url,
        "source_type": safe_source_type,
        "shipping_try": shipping_str,
    }

    with _history_lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        file_exists = HISTORY_CSV_PATH.exists() and HISTORY_CSV_PATH.stat().st_size > 0

        if file_exists:
            rows: list[dict[str, Any]] = []
            fieldnames: list[str] = list(HISTORY_COLUMNS)
            needs_header_migration = False
            matched_idx: int | None = None
            matched_existing_price: float | None = None
            try:
                with HISTORY_CSV_PATH.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                    reader = csv.DictReader(handle)
                    if reader.fieldnames:
                        existing_fieldnames = list(reader.fieldnames)
                        needs_header_migration = any(
                            col not in existing_fieldnames for col in HISTORY_COLUMNS
                        )
                        fieldnames = list(existing_fieldnames)
                        for col in HISTORY_COLUMNS:
                            if col not in fieldnames:
                                fieldnames.append(col)
                    for idx, row in enumerate(reader):
                        rows.append(row)
                        if (
                            matched_idx is None
                            and (row.get("date") or "").strip() == today_str
                            and (row.get("product") or "").strip().casefold() == product_key
                            and (row.get("store") or "").strip().casefold() == store_key
                        ):
                            matched_idx = idx
                            try:
                                matched_existing_price = float((row.get("price_try") or "").strip())
                            except (TypeError, ValueError):
                                matched_existing_price = None
            except (csv.Error, UnicodeDecodeError):
                rows = []
                matched_idx = None
                needs_header_migration = False

            if matched_idx is not None:
                if matched_existing_price is not None and new_price >= matched_existing_price:
                    return False
                rows[matched_idx].update(new_row)
            elif needs_header_migration:
                rows.append(new_row)

            if matched_idx is not None or needs_header_migration:
                buf = io.StringIO(newline="")
                writer = csv.DictWriter(
                    buf,
                    fieldnames=fieldnames,
                    lineterminator="\n",
                    extrasaction="ignore",
                )
                writer.writeheader()
                writer.writerows(rows)
                _atomic_write_text(HISTORY_CSV_PATH, buf.getvalue(), prefix=".history_")
                _mirror_to_shared_db(
                    clean_product, store, new_price, list_price_val, store_url, source_type, shipping_try, today_str
                )
                return True

        with HISTORY_CSV_PATH.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=HISTORY_COLUMNS)
            if not file_exists:
                writer.writeheader()
            writer.writerow(new_row)
        _mirror_to_shared_db(
            clean_product, store, new_price, list_price_val, store_url, source_type, shipping_try, today_str
        )
        return True


def get_12m_percentile(product: str, current_price: float) -> dict[str, Any]:
    """Compute 12-month median and percentile rank for a product from history.csv."""
    try:
        current_price_val = float(current_price)
    except (TypeError, ValueError):
        current_price_val = float("nan")

    if not math.isfinite(current_price_val) or current_price_val <= 0:
        return {
            "product": product,
            "current_price": None,
            "days_of_data": 0,
            "sufficient_data": False,
            "median_price": None,
            "percentile": None,
            "min_price": None,
            "max_price": None,
        }

    cutoff_date = date.today() - timedelta(days=365)
    stripped_product = product.strip()
    product_keys = {
        stripped_product.casefold(),
        _sanitize_csv_cell(stripped_product).casefold(),
    }

    daily_min: dict[date, float] = {}

    with _history_lock:
        if HISTORY_CSV_PATH.exists():
            try:
                with HISTORY_CSV_PATH.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                    reader = csv.DictReader(handle)
                    for row in reader:
                        if (row.get("product") or "").strip().casefold() not in product_keys:
                            continue
                        raw_date = (row.get("date") or "").strip()
                        raw_price = (row.get("price_try") or "").strip()
                        if not raw_date or not raw_price:
                            continue
                        try:
                            row_date = date.fromisoformat(raw_date)
                            row_price = float(raw_price)
                        except ValueError:
                            continue
                        if not math.isfinite(row_price) or row_price <= 0:
                            continue
                        if row_date < cutoff_date:
                            continue
                        if row_date not in daily_min or row_price < daily_min[row_date]:
                            daily_min[row_date] = row_price
            except (csv.Error, UnicodeDecodeError):
                pass

    prices = list(daily_min.values())
    days_of_data = len(daily_min)
    if days_of_data < MIN_HISTORY_DAYS or not prices:
        return {
            "product": product,
            "current_price": round(current_price_val, 2),
            "days_of_data": days_of_data,
            "sufficient_data": False,
            "median_price": None,
            "percentile": None,
            "min_price": None,
            "max_price": None,
        }

    median_price = round(float(statistics.median(prices)), 2)
    min_price = round(min(prices), 2)
    max_price = round(max(prices), 2)
    below_or_equal = sum(1 for p in prices if p <= current_price_val)
    percentile = round((below_or_equal / len(prices)) * 100.0, 1)

    return {
        "product": product,
        "current_price": round(current_price_val, 2),
        "days_of_data": days_of_data,
        "sufficient_data": True,
        "median_price": median_price,
        "percentile": percentile,
        "min_price": min_price,
        "max_price": max_price,
    }


def _parse_external_point(point: dict[str, Any]) -> tuple[str, float] | None:
    """Validate and normalize a single external history point to (YYYY-MM-DD, price_try)."""
    if not isinstance(point, dict):
        return None
    raw_date = point.get("date")
    if isinstance(raw_date, datetime):
        date_str = raw_date.date().isoformat()
    elif isinstance(raw_date, date):
        date_str = raw_date.isoformat()
    else:
        text_date = str(raw_date or "").strip()
        if not text_date:
            return None
        try:
            date_str = date.fromisoformat(text_date[:10]).isoformat()
        except ValueError:
            return None

    raw_price = point.get("price_try")
    if raw_price is None:
        raw_price = point.get("price")
    try:
        price_val = float(raw_price)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price_val) or price_val <= 0:
        return None

    return date_str, round(price_val, 2)


def save_external_history(
    product: str,
    source: str,
    points: list[dict[str, Any]],
) -> int:
    """Persist external price history points to data/external_history.csv, deduplicating by day."""
    clean_product = product.strip()
    if not clean_product or not points:
        return 0
    safe_product = _sanitize_csv_cell(clean_product)
    safe_source = _sanitize_csv_cell(source.strip() or "external")

    dedup_points: dict[str, float] = {}
    for point in points:
        parsed = _parse_external_point(point)
        if parsed is None:
            continue
        date_str, price_val = parsed
        if date_str not in dedup_points or price_val < dedup_points[date_str]:
            dedup_points[date_str] = price_val

    if not dedup_points:
        return 0

    product_key = safe_product.casefold()
    source_key = safe_source.casefold()

    with _history_lock:
        EXTERNAL_HISTORY_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        file_exists = (
            EXTERNAL_HISTORY_CSV_PATH.exists()
            and EXTERNAL_HISTORY_CSV_PATH.stat().st_size > 0
        )

        existing_dates: set[str] = set()
        if file_exists:
            try:
                with EXTERNAL_HISTORY_CSV_PATH.open(
                    "r", encoding="utf-8", errors="replace", newline=""
                ) as handle:
                    reader = csv.DictReader(handle)
                    for row in reader:
                        if (
                            (row.get("product") or "").strip().casefold() == product_key
                            and (row.get("source") or "").strip().casefold() == source_key
                        ):
                            row_date = (row.get("date") or "").strip()
                            if row_date:
                                existing_dates.add(row_date)
            except (csv.Error, UnicodeDecodeError):
                pass

        rows_to_write = [
            {
                "date": d,
                "product": safe_product,
                "source": safe_source,
                "price_try": price,
            }
            for d, price in sorted(dedup_points.items())
            if d not in existing_dates
        ]
        if not rows_to_write:
            return 0

        with EXTERNAL_HISTORY_CSV_PATH.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=EXTERNAL_HISTORY_COLUMNS)
            if not file_exists:
                writer.writeheader()
            writer.writerows(rows_to_write)

        return len(rows_to_write)


def load_external_history(product: str) -> list[dict[str, Any]]:
    """Load deduplicated external price history for a product, sorted chronologically."""
    stripped_product = product.strip()
    if not stripped_product:
        return []
    product_keys = {
        stripped_product.casefold(),
        _sanitize_csv_cell(stripped_product).casefold(),
    }

    by_date: dict[str, dict[str, Any]] = {}

    with _history_lock:
        if not EXTERNAL_HISTORY_CSV_PATH.exists():
            return []
        try:
            with EXTERNAL_HISTORY_CSV_PATH.open(
                "r", encoding="utf-8", errors="replace", newline=""
            ) as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    if (row.get("product") or "").strip().casefold() not in product_keys:
                        continue
                    raw_date = (row.get("date") or "").strip()
                    raw_price = (row.get("price_try") or "").strip()
                    if not raw_date or not raw_price:
                        continue
                    try:
                        date_str = date.fromisoformat(raw_date[:10]).isoformat()
                        price_val = float(raw_price)
                    except ValueError:
                        continue
                    if not math.isfinite(price_val) or price_val <= 0:
                        continue
                    price_rounded = round(price_val, 2)
                    if date_str not in by_date or price_rounded < by_date[date_str]["price_try"]:
                        by_date[date_str] = {
                            "date": date_str,
                            "product": (row.get("product") or "").strip(),
                            "source": (row.get("source") or "").strip() or "external",
                            "price_try": price_rounded,
                        }
        except (csv.Error, UnicodeDecodeError):
            return []

    return [by_date[d] for d in sorted(by_date)]


def _user_keys_path() -> Path:
    if USER_KEYS_JSON_PATH != _DEFAULT_USER_KEYS_JSON_PATH:
        return USER_KEYS_JSON_PATH
    return DATA_DIR / "user_keys.json"


def _read_user_keys_unlocked() -> dict[str, Any]:
    path = _user_keys_path()
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        backup_path = _backup_corrupt_file(path)
        logger.error(
            "Bozuk user_keys.json tespit edildi (JSONDecodeError: %s). Yedek: %s",
            exc,
            backup_path,
        )
        return {}
    if not isinstance(data, dict):
        backup_path = _backup_corrupt_file(path)
        logger.error(
            "Bozuk user_keys.json tespit edildi (kök tip dict değil: %s). Yedek: %s",
            type(data).__name__,
            backup_path,
        )
        return {}
    return data


def _write_user_keys_unlocked(data: dict[str, Any]) -> None:
    path = _user_keys_path()
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(path, serialized, prefix=".user_keys_")


def get_user_gemini_key(user_id: str | int) -> str | None:
    """Return the stored Gemini API key for user_id, or None if missing/corrupt."""
    with _user_keys_lock:
        data = _read_user_keys_unlocked()
    entry = data.get(str(user_id))
    if not isinstance(entry, dict):
        return None
    key = entry.get("gemini_api_key")
    if not isinstance(key, str):
        return None
    cleaned = key.strip()
    return cleaned or None


def set_user_gemini_key(user_id: str | int, api_key: str) -> None:
    """Validate and atomically persist a user's Gemini API key in user_keys.json."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("Gemini API anahtarı boş olamaz.")
    cleaned_key = api_key.strip()
    with _user_keys_lock:
        data = _read_user_keys_unlocked()
        data[str(user_id)] = {
            "gemini_api_key": cleaned_key,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _write_user_keys_unlocked(data)


def delete_user_gemini_key(user_id: str | int) -> bool:
    """Delete a user's Gemini API key if present; return True if deleted."""
    key = str(user_id)
    with _user_keys_lock:
        if not _user_keys_path().exists():
            return False
        data = _read_user_keys_unlocked()
        if key not in data:
            return False
        del data[key]
        _write_user_keys_unlocked(data)
        return True


def _resolve_data_json_path(
    configured_path: Path,
    default_path: Path,
    filename: str,
) -> Path:
    if configured_path != default_path:
        return configured_path
    return DATA_DIR / filename


def _read_json_dict_unlocked(path: Path, label: str) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        backup_path = _backup_corrupt_file(path)
        logger.error(
            "Bozuk %s tespit edildi (JSONDecodeError: %s). Yedek: %s",
            label,
            exc,
            backup_path,
        )
        return {}
    if not isinstance(data, dict):
        backup_path = _backup_corrupt_file(path)
        logger.error(
            "Bozuk %s tespit edildi (kök tip dict değil: %s). Yedek: %s",
            label,
            type(data).__name__,
            backup_path,
        )
        return {}
    return data


def _user_search_keys_path() -> Path:
    return _resolve_data_json_path(
        USER_SEARCH_KEYS_JSON_PATH,
        _DEFAULT_USER_SEARCH_KEYS_JSON_PATH,
        "user_search_keys.json",
    )


def _write_user_search_keys_unlocked(data: dict[str, Any]) -> None:
    path = _user_search_keys_path()
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(path, serialized, prefix=".user_search_keys_")


def get_user_search_config(user_id: str | int) -> dict[str, str] | None:
    """Return the stored search provider config for user_id, or None if missing/corrupt."""
    with _user_search_keys_lock:
        data = _read_json_dict_unlocked(_user_search_keys_path(), "user_search_keys.json")
    entry = data.get(str(user_id))
    if not isinstance(entry, dict):
        return None
    provider = entry.get("provider")
    api_key = entry.get("api_key")
    cx = entry.get("cx", "")
    if not isinstance(provider, str) or provider not in _VALID_SEARCH_PROVIDERS:
        return None
    if not isinstance(api_key, str) or not api_key.strip():
        return None
    cleaned_cx = cx.strip() if isinstance(cx, str) else ""
    if provider == "google_cse" and not cleaned_cx:
        return None
    return {
        "provider": provider,
        "api_key": api_key.strip(),
        "cx": cleaned_cx,
    }


def set_user_search_config(
    user_id: str | int,
    provider: str,
    api_key: str,
    cx: str = "",
) -> None:
    """Validate and atomically persist a user's search API config in user_search_keys.json."""
    cleaned_provider = provider.strip() if isinstance(provider, str) else ""
    if cleaned_provider not in _VALID_SEARCH_PROVIDERS:
        raise ValueError("Arama sağlayıcısı yalnızca 'serper' veya 'google_cse' olabilir.")
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("Arama API anahtarı boş olamaz.")
    cleaned_key = api_key.strip()
    cleaned_cx = cx.strip() if isinstance(cx, str) else ""
    if cleaned_provider == "google_cse" and not cleaned_cx:
        raise ValueError("Google CSE sağlayıcısı için 'cx' (Search Engine ID) boş olamaz.")

    with _user_search_keys_lock:
        data = _read_json_dict_unlocked(_user_search_keys_path(), "user_search_keys.json")
        data[str(user_id)] = {
            "provider": cleaned_provider,
            "api_key": cleaned_key,
            "cx": cleaned_cx,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _write_user_search_keys_unlocked(data)


def delete_user_search_config(user_id: str | int) -> bool:
    """Delete a user's search API config if present; return True if deleted."""
    key = str(user_id)
    with _user_search_keys_lock:
        if not _user_search_keys_path().exists():
            return False
        data = _read_json_dict_unlocked(_user_search_keys_path(), "user_search_keys.json")
        if key not in data:
            return False
        del data[key]
        _write_user_search_keys_unlocked(data)
        return True


def _search_usage_path() -> Path:
    return _resolve_data_json_path(
        SEARCH_USAGE_JSON_PATH,
        _DEFAULT_SEARCH_USAGE_JSON_PATH,
        "search_usage.json",
    )


def _today_istanbul_str() -> str:
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%Y-%m-%d")
        except ZoneInfoNotFoundError:
            pass
    return datetime.now(timezone(timedelta(hours=3))).strftime("%Y-%m-%d")


def _format_search_usage_result(
    provider: str,
    today: str,
    used_today: int,
    total_used: int,
) -> dict[str, Any]:
    daily_limit = _GOOGLE_CSE_DAILY_LIMIT if provider == "google_cse" else None
    remaining_today = max(0, daily_limit - used_today) if daily_limit is not None else None
    return {
        "provider": provider,
        "date": today,
        "used_today": used_today,
        "total_used": total_used,
        "daily_limit": daily_limit,
        "remaining_today": remaining_today,
    }


def record_search_usage(
    provider: str,
    queries_used: int = 1,
    scope: str = "global",
) -> dict[str, Any]:
    """Increment and persist daily and total search usage counters for a provider."""
    cleaned_provider = provider.strip() if isinstance(provider, str) else ""
    if not cleaned_provider:
        raise ValueError("provider boş olamaz.")
    cleaned_scope = scope.strip() if isinstance(scope, str) else ""
    if not cleaned_scope:
        raise ValueError("scope boş olamaz.")
    delta = int(queries_used)
    if delta < 0:
        raise ValueError("queries_used negatif olamaz.")

    today = _today_istanbul_str()
    with _search_usage_lock:
        path = _search_usage_path()
        data = _read_json_dict_unlocked(path, "search_usage.json")
        scope_bucket = data.get(cleaned_scope)
        if not isinstance(scope_bucket, dict):
            scope_bucket = {}
            data[cleaned_scope] = scope_bucket

        provider_bucket = scope_bucket.get(cleaned_provider)
        if not isinstance(provider_bucket, dict):
            provider_bucket = {}
            scope_bucket[cleaned_provider] = provider_bucket

        daily_bucket = provider_bucket.get("daily")
        if not isinstance(daily_bucket, dict):
            daily_bucket = {}
            provider_bucket["daily"] = daily_bucket

        prev_today = int(daily_bucket.get(today, 0) or 0)
        prev_total = int(provider_bucket.get("total_used", 0) or 0)
        new_today = prev_today + delta
        new_total = prev_total + delta
        daily_bucket[today] = new_today
        provider_bucket["total_used"] = new_total

        serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(path, serialized, prefix=".search_usage_")

    return _format_search_usage_result(cleaned_provider, today, new_today, new_total)


def get_search_usage_today(provider: str, scope: str = "global") -> dict[str, Any]:
    """Return today's and total search usage counters for a provider without mutating state."""
    cleaned_provider = provider.strip() if isinstance(provider, str) else ""
    if not cleaned_provider:
        raise ValueError("provider boş olamaz.")
    cleaned_scope = scope.strip() if isinstance(scope, str) else ""
    if not cleaned_scope:
        raise ValueError("scope boş olamaz.")

    today = _today_istanbul_str()
    with _search_usage_lock:
        data = _read_json_dict_unlocked(_search_usage_path(), "search_usage.json")

    scope_bucket = data.get(cleaned_scope)
    provider_bucket = scope_bucket.get(cleaned_provider) if isinstance(scope_bucket, dict) else None
    if not isinstance(provider_bucket, dict):
        return _format_search_usage_result(cleaned_provider, today, 0, 0)

    daily_bucket = provider_bucket.get("daily")
    used_today = int(daily_bucket.get(today, 0) or 0) if isinstance(daily_bucket, dict) else 0
    total_used = int(provider_bucket.get("total_used", 0) or 0)
    return _format_search_usage_result(cleaned_provider, today, used_today, total_used)


import csv
import json
import sys
from datetime import date
from pathlib import Path

FIELDNAMES = [
    "date",
    "product",
    "store",
    "price_try",
    "list_price_try",
    "store_url",
    "source_type",
    "confidence",
]


def load_existing_keys(csv_path: Path) -> set[tuple[str, str, str]]:
    if not csv_path.exists():
        return set()
    keys = set()
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            keys.add((row.get("date", ""), row.get("product", ""), row.get("store", "")))
    return keys


def append_snapshots(prices_json_path: Path, csv_path: Path) -> int:
    if not prices_json_path.exists():
        print(f"Uyarı: {prices_json_path} bulunamadı.")
        return 0

    records = json.loads(prices_json_path.read_text(encoding="utf-8"))
    existing_keys = load_existing_keys(csv_path)
    file_exists = csv_path.exists()
    added = 0
    today_str = date.today().isoformat()

    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()

        for item in records:
            product = item.get("product")
            val = item.get("value")
            if not product or not val:
                continue

            checked_at = item.get("checked_at") or today_str
            offers = val.get("offers", [])
            if not offers and val.get("lowest_total_try") is not None:
                offers = [
                    {
                        "store": val.get("lowest_retailer", "Bilinmeyen Mağaza"),
                        "price_try": val.get("lowest_total_try"),
                        "list_price_try": val.get("list_price_try", ""),
                        "store_url": item.get("source_url", ""),
                    }
                ]

            for offer in offers:
                store = offer.get("store", "")
                price_try = offer.get("price_try")
                if price_try is None:
                    continue
                key = (checked_at, product, store)
                if key in existing_keys:
                    continue
                writer.writerow(
                    {
                        "date": checked_at,
                        "product": product,
                        "store": store,
                        "price_try": price_try,
                        "list_price_try": offer.get("list_price_try", ""),
                        "store_url": offer.get("store_url") or item.get("source_url", ""),
                        "source_type": item.get("source_type", "retailer_daily_snapshot"),
                        "confidence": item.get("confidence", "high"),
                    }
                )
                existing_keys.add(key)
                added += 1

    return added


if __name__ == "__main__":
    prices_file = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("prices.json")
    history_file = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("history.csv")
    count = append_snapshots(prices_file, history_file)
    print(f"{count} yeni fiyat kaydı {history_file} dosyasına eklendi.")


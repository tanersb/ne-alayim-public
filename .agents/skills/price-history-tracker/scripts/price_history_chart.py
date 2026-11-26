import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

WINDOW_DAYS = 365
FAKE_DISCOUNT_WINDOW_DAYS = 90


def load_history(csv_path: Path) -> pd.DataFrame:
    if not csv_path.exists():
        return pd.DataFrame(columns=["date", "product", "store", "price_try"])
    df = pd.read_csv(csv_path, parse_dates=["date"])
    if df.empty:
        return df
    df = df.dropna(subset=["price_try"])
    if df.empty:
        return df
    cutoff = df["date"].max() - pd.Timedelta(days=WINDOW_DAYS)
    return df[df["date"] >= cutoff]


def daily_lowest(product_df: pd.DataFrame) -> pd.Series:
    series = product_df.groupby("date")["price_try"].min().sort_index()
    full_range = pd.date_range(series.index.min(), series.index.max(), freq="D")
    return series.reindex(full_range)


def check_fake_discount(product_df: pd.DataFrame) -> dict:
    """Son 90 günde üstü çizili liste fiyatı (list_price_try) gerçek satış fiyatıyla destekleniyor mu kontrol eder."""
    if "list_price_try" not in product_df.columns:
        return {"fake_discount_warning": False, "discount_note": "Liste fiyatı verisi yok"}

    latest_date = product_df["date"].max()
    latest_rows = product_df[product_df["date"] == latest_date].sort_values("price_try")
    if latest_rows.empty:
        return {"fake_discount_warning": False, "discount_note": ""}

    best_row = latest_rows.iloc[0]
    current_price = float(best_row["price_try"])
    list_price = best_row.get("list_price_try")

    if pd.isna(list_price) or float(list_price) <= current_price:
        return {"fake_discount_warning": False, "discount_note": "Aktif indirim iddiası yok"}

    list_price = float(list_price)
    cutoff_90d = latest_date - pd.Timedelta(days=FAKE_DISCOUNT_WINDOW_DAYS)
    recent_90d = product_df[product_df["date"] >= cutoff_90d]
    max_real_price_90d = float(recent_90d["price_try"].max())

    if list_price > max_real_price_90d * 1.05:
        return {
            "fake_discount_warning": True,
            "discount_note": (
                f"SAHTE İNDİRİM UYARISI: Üstü çizili fiyat {list_price:.0f} TL gösteriliyor "
                f"ancak son 90 gündeki en yüksek gerçek satış fiyatı {max_real_price_90d:.0f} TL."
            ),
        }
    return {
        "fake_discount_warning": False,
        "discount_note": f"Gerçek indirim (Son 90 gün zirvesi: {max_real_price_90d:.0f} TL -> Güncel: {current_price:.0f} TL)",
    }


def get_cheapest_links(product_df: pd.DataFrame) -> list:
    """En son tarihteki en uygun mağazaları ve doğrudan linklerini döndürür."""
    latest_date = product_df["date"].max()
    latest_rows = product_df[product_df["date"] == latest_date].sort_values("price_try")
    offers = []
    for _, row in latest_rows.head(3).iterrows():
        offers.append({
            "store": str(row.get("store", "")),
            "price_try": float(row["price_try"]),
            "store_url": str(row.get("store_url", "")) if pd.notna(row.get("store_url")) else "",
        })
    return offers


def compute_stats(series: pd.Series) -> dict:
    valid = series.dropna()
    current = float(valid.iloc[-1])
    median = float(valid.median())
    return {
        "days_of_data": int(valid.shape[0]),
        "current": current,
        "min_12m": float(valid.min()),
        "max_12m": float(valid.max()),
        "median_12m": median,
        "vs_median_pct": round((current / median - 1) * 100, 1),
        "percentile": round(float((valid <= current).mean() * 100)),
    }


def price_label(percentile: int, days_of_data: int = 14) -> str:
    if days_of_data <= 1:
        return "Bugün Başladı (1 Günlük)"
    if days_of_data < 14:
        return f"Yetersiz Veri ({days_of_data} Günlük)"
    if percentile <= 20:
        return "düşük"
    if percentile >= 80:
        return "yüksek"
    return "normal"


def plot_product(name: str, series: pd.Series, stats: dict, out_dir: Path) -> Path:
    fig, ax = plt.subplots(figsize=(10, 4.5))
    ax.plot(series.index, series.values, linewidth=1.8)
    ax.axhline(stats["median_12m"], linestyle="--", linewidth=1, label="Medyan")
    ax.scatter(series.dropna().index[-1], stats["current"], zorder=5, label="Güncel")
    title_suffix = "" if stats["days_of_data"] >= 330 else f" (yalnızca {stats['days_of_data']} günlük veri)"
    ax.set_title(f"{name}{title_suffix}")
    ax.set_ylabel("TL")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.autofmt_xdate()
    safe_name = "".join(c if c.isalnum() else "_" for c in name)
    out_path = out_dir / f"price_chart_{safe_name}.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out_path


def main(csv_path: str, out_dir: str = "out") -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    df = load_history(Path(csv_path))
    if df.empty:
        (out / "history_stats.json").write_text("[]", encoding="utf-8")
        return
    rows = []
    for product, group in df.groupby("product"):
        series = daily_lowest(group)
        stats = compute_stats(series)
        stats["label"] = price_label(stats["percentile"], stats["days_of_data"])
        stats["product"] = product
        discount_info = check_fake_discount(group)
        stats.update(discount_info)
        stats["cheapest_offers"] = get_cheapest_links(group)
        stats["chart"] = str(plot_product(product, series, stats, out))
        rows.append(stats)
    pd.DataFrame(rows).to_json(out / "history_stats.json", orient="records", force_ascii=False, indent=2)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Kullanım: python price_history_chart.py history.csv [çıktı_klasörü]")
    main(*sys.argv[1:3])


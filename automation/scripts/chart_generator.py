"""Telegram /grafik komutu için history.csv ve external_history.csv üzerinden fiyat grafiği üretir."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from scripts import storage

_chart_lock = threading.Lock()
_mpl_backend_set = False


def _get_charts_dir() -> Path:
    """Resolve charts directory dynamically from storage.DATA_DIR."""
    return storage.DATA_DIR / "charts"


def _safe_chart_id(item_id: str | None) -> str:
    return storage.safe_chart_id(item_id)


def _load_our_history(product_name: str, pd: Any, np: Any) -> tuple[Any, Any] | tuple[None, None]:
    """Load our daily min price_try and optional list_price_try series from history.csv."""
    if not storage.HISTORY_CSV_PATH.exists():
        return None, None

    with storage._history_lock:
        try:
            df = pd.read_csv(storage.HISTORY_CSV_PATH, on_bad_lines="skip")
        except Exception:
            return None, None

    required_cols = {"date", "price_try", "product"}
    if df.empty or not required_cols.issubset(df.columns):
        return None, None

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["price_try"] = pd.to_numeric(df["price_try"], errors="coerce")
    df = df.dropna(subset=["date", "price_try"])
    df = df[np.isfinite(df["price_try"]) & (df["price_try"] > 0)]

    stripped_product = product_name.strip()
    raw_key = stripped_product.casefold()
    safe_key = storage._sanitize_csv_cell(stripped_product).casefold()
    prod_df = df[df["product"].astype(str).str.strip().str.casefold().isin({raw_key, safe_key})]
    if prod_df.empty:
        return None, None

    cutoff = prod_df["date"].max() - pd.Timedelta(days=365)
    prod_df = prod_df[prod_df["date"] >= cutoff]
    if prod_df.empty:
        return None, None

    price_series = prod_df.groupby("date")["price_try"].min().sort_index()
    full_range = pd.date_range(price_series.index.min(), price_series.index.max(), freq="D")
    price_series = price_series.reindex(full_range)

    list_series = None
    if "list_price_try" in prod_df.columns:
        lp = pd.to_numeric(prod_df["list_price_try"], errors="coerce")
        lp_df = prod_df.assign(list_price_try=lp)
        lp_df = lp_df.dropna(subset=["list_price_try"])
        lp_df = lp_df[np.isfinite(lp_df["list_price_try"]) & (lp_df["list_price_try"] > 0)]
        if not lp_df.empty:
            list_series = lp_df.groupby("date")["list_price_try"].min().sort_index()

    return price_series, list_series


def _load_external_series(product_name: str, pd: Any, np: Any) -> Any:
    """Convert storage.load_external_history output into a sorted pandas Series indexed by date."""
    ext_rows = storage.load_external_history(product_name)
    if not ext_rows:
        return None
    ext_df = pd.DataFrame(ext_rows)
    if ext_df.empty or "date" not in ext_df.columns or "price_try" not in ext_df.columns:
        return None
    ext_df["date"] = pd.to_datetime(ext_df["date"], errors="coerce")
    ext_df["price_try"] = pd.to_numeric(ext_df["price_try"], errors="coerce")
    ext_df = ext_df.dropna(subset=["date", "price_try"])
    ext_df = ext_df[np.isfinite(ext_df["price_try"]) & (ext_df["price_try"] > 0)]
    if ext_df.empty:
        return None
    cutoff = ext_df["date"].max() - pd.Timedelta(days=365)
    ext_df = ext_df[ext_df["date"] >= cutoff]
    if ext_df.empty:
        return None
    return ext_df.groupby("date")["price_try"].min().sort_index()


def _compute_ext_diff_pct(our_valid: Any, ext_series: Any) -> float | None:
    """Compute percentage difference between our average and external average on overlapping days."""
    if our_valid is None or ext_series is None or our_valid.empty or ext_series.empty:
        return None
    common_dates = our_valid.index.intersection(ext_series.index)
    if len(common_dates) == 0:
        return None
    our_avg = float(our_valid.loc[common_dates].mean())
    ext_avg = float(ext_series.loc[common_dates].mean())
    if ext_avg <= 0:
        return None
    return round(((our_avg - ext_avg) / ext_avg) * 100.0, 1)


def _save_figure_atomic(fig: Any, out_path: Path, charts_dir: Path) -> None:
    """Save a Matplotlib figure atomically via a temporary PNG in charts_dir."""
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".png", dir=str(charts_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        fig.savefig(tmp_path, dpi=150, bbox_inches="tight")
        os.replace(tmp_path, out_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def generate_product_chart(product_name: str, item_id: str) -> dict[str, Any]:
    """
    history.csv ve external_history.csv içinden ilgili ürünün fiyat serisini okuyup PNG grafiği üretir.
    Dönüş: {"ok": True, "path": Path | None, "ext_snapshot_path": Path | None, "days": int, ...}
           veya {"ok": False, "error": str}
    """
    charts_dir = _get_charts_dir()
    safe_id = _safe_chart_id(item_id)
    ext_candidate = charts_dir / f"ext_chart_{safe_id}.png"
    ext_snapshot_path: Path | None = ext_candidate if ext_candidate.exists() else None

    try:
        import matplotlib
        with _chart_lock:
            global _mpl_backend_set
            if not _mpl_backend_set:
                matplotlib.use("Agg")
                _mpl_backend_set = True
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        import numpy as np
        import pandas as pd
    except ImportError as exc:
        if ext_snapshot_path is not None:
            return {
                "ok": True,
                "path": None,
                "ext_snapshot_path": ext_snapshot_path,
                "days": 0,
                "ext_days": 0,
                "current": None,
                "min": None,
                "max": None,
                "median": None,
                "ext_diff_pct": None,
                "has_external_history": False,
            }
        return {"ok": False, "ext_days": 0, "error": f"Grafik kütüphanesi eksik: {exc}"}

    price_series, list_series = _load_our_history(product_name, pd, np)
    ext_series = _load_external_series(product_name, pd, np)

    our_valid = price_series.dropna() if price_series is not None else None
    has_our = our_valid is not None and not our_valid.empty
    has_ext = ext_series is not None and not ext_series.empty
    ext_days_count = int(ext_series.shape[0]) if has_ext else 0

    if not has_our and not has_ext:
        if ext_snapshot_path is not None:
            return {
                "ok": True,
                "path": None,
                "ext_snapshot_path": ext_snapshot_path,
                "days": 0,
                "ext_days": ext_days_count,
                "current": None,
                "min": None,
                "max": None,
                "median": None,
                "ext_diff_pct": None,
                "has_external_history": False,
            }
        return {"ok": False, "ext_days": ext_days_count, "error": f"'{product_name}' için henüz kaydedilmiş fiyat geçmişi yok."}

    charts_dir.mkdir(parents=True, exist_ok=True)
    out_path = charts_dir / f"price_chart_{safe_id}.png"

    if has_our:
        days_count = int(our_valid.shape[0])
        current = float(our_valid.iloc[-1])
        median = float(our_valid.median())
        min_val = float(our_valid.min())
        max_val = float(our_valid.max())
        ext_diff_pct = _compute_ext_diff_pct(our_valid, ext_series) if has_ext else None
        has_list_price = list_series is not None and not list_series.empty

        with _chart_lock:
            fig = Figure(figsize=(9, 4.4))
            FigureCanvasAgg(fig)
            ax = fig.add_subplot(111)
            try:
                ax.plot(
                    our_valid.index,
                    our_valid.values,
                    linewidth=2.2,
                    marker="o",
                    markersize=4,
                    color="#1f77b4",
                    label=f"Bizim Ölçtüğümüz Fiyat ({current:,.0f} TL)",
                )
                if has_list_price:
                    ax.plot(
                        list_series.index,
                        list_series.values,
                        linestyle=":",
                        linewidth=1.3,
                        color="#d62728",
                        label="Satıcı Liste Fiyatı İddiası",
                    )
                if has_ext:
                    ax.plot(
                        ext_series.index,
                        ext_series.values,
                        linestyle="--",
                        linewidth=1.8,
                        marker="x",
                        markersize=3.5,
                        color="#ff7f0e",
                        label="Dış Site Hazır Geçmişi",
                    )

                ax.axhline(median, linestyle="-.", linewidth=1, alpha=0.6, label=f"Medyan ({median:,.0f} TL)")
                ax.scatter(our_valid.index[-1], current, color="#1f77b4", zorder=5)

                title_suffix = "" if days_count >= 330 else f" (yalnızca {days_count} günlük veri)"
                diff_suffix = f" | Dış fark: {ext_diff_pct:+.1f}%" if ext_diff_pct is not None else ""
                ax.set_title(f"{product_name}{title_suffix}{diff_suffix}")
                ax.set_ylabel("TL")
                ax.grid(alpha=0.25)
                ax.legend()
                fig.autofmt_xdate()
                _save_figure_atomic(fig, out_path, charts_dir)
            finally:
                fig.clear()

        return {
            "ok": True,
            "path": out_path,
            "ext_snapshot_path": ext_snapshot_path,
            "days": days_count,
            "ext_days": ext_days_count,
            "current": current,
            "min": min_val,
            "max": max_val,
            "median": median,
            "ext_diff_pct": ext_diff_pct,
            "has_external_history": has_ext,
            "has_list_price": bool(has_list_price),
            "list_price_try": round(float(list_series.iloc[-1]), 2) if has_list_price else None,
        }

    # Only external_history.csv is available
    ext_days = int(ext_series.shape[0])
    ext_current = float(ext_series.iloc[-1])
    ext_median = float(ext_series.median())
    ext_min = float(ext_series.min())
    ext_max = float(ext_series.max())

    with _chart_lock:
        fig = Figure(figsize=(9, 4.4))
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        try:
            ax.plot(
                ext_series.index,
                ext_series.values,
                linestyle="--",
                linewidth=2.0,
                marker="o",
                markersize=3.5,
                color="#ff7f0e",
                label=f"Dış Site Hazır Geçmişi ({ext_current:,.0f} TL)",
            )
            ax.axhline(ext_median, linestyle="-.", linewidth=1, alpha=0.6, label=f"Medyan ({ext_median:,.0f} TL)")
            ax.scatter(ext_series.index[-1], ext_current, color="#ff7f0e", zorder=5)
            ax.set_title(f"{product_name} (Dış Site Geçmişi - {ext_days} günlük veri)")
            ax.set_ylabel("TL")
            ax.grid(alpha=0.25)
            ax.legend()
            fig.autofmt_xdate()
            _save_figure_atomic(fig, out_path, charts_dir)
        finally:
            fig.clear()

    return {
        "ok": True,
        "path": out_path,
        "ext_snapshot_path": ext_snapshot_path,
        "days": ext_days,
        "ext_days": ext_days_count,
        "current": ext_current,
        "min": ext_min,
        "max": ext_max,
        "median": ext_median,
        "ext_diff_pct": None,
        "has_external_history": True,
        "external_only": True,
    }

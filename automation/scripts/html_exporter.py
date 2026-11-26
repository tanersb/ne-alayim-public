"""Standalone interactive HTML report generator for SatınAlırken AI analyst output."""

from __future__ import annotations

from datetime import datetime
import html
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

try:
    from . import storage
except ImportError:
    import storage

DATA_DIR = storage.DATA_DIR
SELLER_MIN_SCORE = 9.0


def _esc(value: Any, default: str = "") -> str:
    """Escape any value safely for HTML text or attribute contexts."""
    if value is None:
        return html.escape(default, quote=True)
    text = str(value).strip()
    if not text:
        return html.escape(default, quote=True)
    return html.escape(text, quote=True)


def _raw_http_url(url: Any) -> str:
    """Return stripped URL if it uses http/https, else empty string."""
    if not url or not isinstance(url, str):
        return ""
    cleaned = url.strip()
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return ""
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return cleaned
    return ""


def _safe_url(url: Any) -> str:
    """Return HTML-escaped http/https URL, or '#' if invalid."""
    raw = _raw_http_url(url)
    return html.escape(raw, quote=True) if raw else "#"


def _safe_json_for_script(value: Any) -> str:
    """Serialize data with json.dumps safely for inline <script> blocks."""
    dumped = json.dumps(value, ensure_ascii=False)
    return dumped.replace("</", "<\\/")


def _safe_slug(text: str) -> str:
    """Build an ASCII-safe filename slug."""
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    normalized = text.translate(tr_map).lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", normalized).strip("-_")
    return slug[:40] or "rapor"


def _to_float(value: Any) -> float | None:
    """Best-effort conversion to float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("TL", "").replace("₺", "").strip()
    if not text:
        return None
    # Handle Turkish thousand/decimal separators (e.g. 12.499,50)
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    elif text.count(".") == 1 and len(text.split(".")[1]) == 3:
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def _format_try(value: Any, default: str = "Veri yok") -> str:
    """Format a TRY numeric value cleanly."""
    num = _to_float(value)
    if num is None:
        if isinstance(value, str) and value.strip():
            return _esc(value.strip())
        return html.escape(default, quote=True)
    if abs(num - round(num)) < 0.01:
        formatted = f"{int(round(num)):,}".replace(",", ".")
    else:
        formatted = f"{num:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{formatted} TL"


def _format_score(value: Any) -> str:
    """Format a 0-100 score."""
    num = _to_float(value)
    if num is None:
        return "—"
    if abs(num - round(num)) < 0.05:
        return str(int(round(num)))
    return f"{num:.1f}"


def _as_list(value: Any) -> list[Any]:
    """Normalize None, scalar, or list into a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _pick(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """Return the first non-empty key from mapping."""
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def _normalize_models(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract candidate models list from data."""
    raw = _pick(data, "models", "all_models", "candidates", "items", default=[])
    if isinstance(raw, list):
        return [m for m in raw if isinstance(m, dict)]
    return []


def _normalize_top3(
    data: dict[str, Any], models: list[dict[str, Any]]
) -> tuple[list[tuple[str, str, str, dict[str, Any]]], dict[str, Any] | None]:
    """Return ordered (slot_key, badge_label, accent_class, item) list and optional avoid item."""
    top3_raw = _pick(data, "top3", "recommendations", "picks")
    avoid_raw = _pick(data, "avoid", "do_not_buy", "sakinalma")

    slots: list[tuple[str, str, str, dict[str, Any]]] = []
    avoid_item: dict[str, Any] | None = avoid_raw if isinstance(avoid_raw, dict) else None

    if isinstance(top3_raw, dict):
        slot_defs = [
            ("winner", "🏆 1. Seçim (Ana Kazanan)", "accent-success", ("winner", "primary", "first", "best", "1")),
            ("budget", "💰 Ekonomik Sağlam (Bütçe İçi F/P)", "accent-primary", ("budget", "economic", "fp", "value", "2")),
            ("stretch", "🚀 Bütçe Esnerse Seviye Atlatan", "accent-warning", ("stretch", "upgrade", "premium", "3")),
        ]
        for slot_key, label, accent, aliases in slot_defs:
            item = _pick(top3_raw, *aliases)
            if isinstance(item, dict):
                slots.append((slot_key, label, accent, item))
        if avoid_item is None:
            maybe_avoid = _pick(top3_raw, "avoid", "do_not_buy", "warning")
            if isinstance(maybe_avoid, dict):
                avoid_item = maybe_avoid
    elif isinstance(top3_raw, list):
        default_defs = [
            ("winner", "🏆 1. Seçim (Ana Kazanan)", "accent-success"),
            ("budget", "💰 Ekonomik Sağlam (Bütçe İçi F/P)", "accent-primary"),
            ("stretch", "🚀 Bütçe Esnerse Seviye Atlatan", "accent-warning"),
        ]
        for idx, item in enumerate(top3_raw):
            if not isinstance(item, dict):
                continue
            role = str(_pick(item, "role", "tier", "badge", default="")).lower()
            if "avoid" in role or "sakın" in role:
                if avoid_item is None:
                    avoid_item = item
                continue
            if len(slots) < 3:
                s_key, s_label, s_acc = default_defs[len(slots)]
                custom_label = _pick(item, "badge_label", "role_label")
                slots.append((s_key, str(custom_label or s_label), s_acc, item))

    # Fallback: derive top 3 from sorted models if top3 was not explicitly supplied
    if not slots and models:
        ranked = sorted(
            [m for m in models if not m.get("eliminated")],
            key=lambda m: _to_float(_pick(m, "score", "total_score", "total", default=0)) or 0.0,
            reverse=True,
        )
        fallback_defs = [
            ("winner", "🏆 1. Seçim (Ana Kazanan)", "accent-success"),
            ("budget", "💰 Ekonomik Sağlam (Bütçe İçi F/P)", "accent-primary"),
            ("stretch", "🚀 Bütçe Esnerse Seviye Atlatan", "accent-warning"),
        ]
        for idx, item in enumerate(ranked[:3]):
            s_key, s_label, s_acc = fallback_defs[idx]
            slots.append((s_key, s_label, s_acc, item))

    return slots, avoid_item


def _verification_badge_html(item: dict[str, Any]) -> str:
    """Render live verification status badge when available."""
    badge_text = _pick(item, "verification_badge")
    live_verified = item.get("live_verified")
    if not badge_text and live_verified is None:
        return ""
    if not badge_text:
        badge_text = "✅ Canlı Doğrulandı" if live_verified else "⚠️ Web Araması (Canlı Doğrulanamadı)"
    is_ok = bool(live_verified) or "✅" in str(badge_text)
    cls = "badge-success" if is_ok else "badge-warning"
    return f'<span class="badge {cls}">{_esc(badge_text)}</span>'


def _seller_badge_html(item: dict[str, Any]) -> str:
    """Render seller reliability badge honoring seller_min_score >= 9.0."""
    seller_name = _pick(item, "seller_name", "store", "seller", default="Belirsiz Satıcı")
    is_official = bool(_pick(item, "is_official_seller", "official_verified", default=False))
    seller_score = _to_float(_pick(item, "seller_score", "store_score"))
    seller_warning = _pick(item, "seller_warning")

    if is_official:
        return (
            f'<span class="badge badge-success">🛡️ Resmi / Yetkili Satıcı ({_esc(seller_name)})</span>'
        )
    if seller_warning:
        score_part = f"{seller_score:.1f}/10 · " if seller_score is not None else ""
        return (
            f'<span class="badge badge-warning">{_esc(seller_warning)} '
            f'({score_part}{_esc(seller_name)})</span>'
        )
    if seller_score is not None:
        if seller_score < SELLER_MIN_SCORE:
            return (
                f'<span class="badge badge-warning">⚠️ Satıcı Puanı Düşük '
                f'({seller_score:.1f}/10 · {_esc(seller_name)})</span>'
            )
        return (
            f'<span class="badge badge-success">🛡️ Güvenilir Satıcı '
            f'({seller_score:.1f}/10 · {_esc(seller_name)})</span>'
        )
    return f'<span class="badge badge-muted">🏪 {_esc(seller_name)}</span>'


def _shipping_badge_html(item: dict[str, Any]) -> str:
    """Render shipping status badge."""
    shipping_note = _pick(item, "shipping_note", "shipping_status")
    shipping_try = _to_float(_pick(item, "shipping_try"))
    threshold_note = _pick(item, "free_shipping_threshold_note")

    if shipping_note:
        text = str(shipping_note)
    elif shipping_try is not None:
        text = "Ücretsiz Kargo" if shipping_try == 0 else f"+{_format_try(shipping_try)} Kargo"
    else:
        text = "Kargo: Veri yok"

    if threshold_note:
        text = f"{text} ({threshold_note})"

    cls = "badge-success" if "ücretsiz" in text.lower() else "badge-muted"
    return f'<span class="badge {cls}">🚚 {_esc(text)}</span>'


def _copy_payload_for_item(item: dict[str, Any], role_label: str = "") -> str:
    """Build plain-text summary for the 3-layer Copy button."""
    name = str(_pick(item, "name", "model", "title", default="Model"))
    price = _format_try(_pick(item, "total_cart_try", "price_try", "cheapest_price_try", "price"))
    seller = str(_pick(item, "seller_name", "store", default="Belirsiz"))
    raw_url = _raw_http_url(_pick(item, "store_url", "url", "product_url")) or "Doğrulanmış link yok"
    score = _format_score(_pick(item, "score", "total_score", "total"))
    prefix = f"{role_label} — " if role_label else ""
    return f"{prefix}{name} | Puan: {score}/100 | Fiyat: {price} ({seller}) | Link: {raw_url}"


def _render_copy_button(copy_text: str, button_label: str = "📋 Kopyala") -> str:
    """Render a button that invokes copyTextSafe(json_payload, this)."""
    payload_attr = html.escape(json.dumps(copy_text, ensure_ascii=False), quote=True)
    return (
        f'<button type="button" class="btn-copy" '
        f'onclick="copyTextSafe({payload_attr}, this)">'
        f'{_esc(button_label)}</button>'
    )


def _render_link_button(url: Any, label: str = "🔗 Ürüne Git") -> str:
    """Render a safe http/https link button or disabled placeholder."""
    safe_href = _safe_url(url)
    if safe_href == "#":
        return '<span class="btn-link-disabled" title="Doğrulanmış ürün bağlantısı yok">🔗 Link Yok</span>'
    return (
        f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" class="btn-link">'
        f'{_esc(label)}</a>'
    )


def _render_installment_text(item: dict[str, Any]) -> str:
    """Render installment summary string."""
    summary = _pick(item, "installment_note", "installment_summary", "installments_summary")
    if summary:
        return _esc(summary)
    by_bank = _pick(item, "installments_by_bank")
    if isinstance(by_bank, dict) and by_bank:
        parts = [f"{k}: {v}" for k, v in list(by_bank.items())[:4]]
        return _esc(" | ".join(parts))
    if isinstance(by_bank, list) and by_bank:
        return _esc(" | ".join(str(x) for x in by_bank[:4]))
    return "Veri yok"


def _render_box_contents_text(item: dict[str, Any]) -> str:
    """Render box_contents safely if provided."""
    raw = _pick(item, "box_contents", "kutu_icerigi")
    if isinstance(raw, list):
        cleaned = [str(x).strip() for x in raw if str(x).strip()]
        return _esc(", ".join(cleaned)) if cleaned else ""
    if raw is not None and str(raw).strip():
        return _esc(str(raw).strip())
    return ""


def _render_history_text(item: dict[str, Any]) -> str:
    """Render price history status honestly."""
    note = _pick(item, "price_history_status", "price_history_note")
    if note:
        return _esc(note)
    pct = _to_float(_pick(item, "percentile", "price_percentile"))
    if pct is not None:
        return _esc(f"Son dönem %{int(round(pct))} diliminde")
    return "Geçmiş Veri: Bugün Başladı (1 Günlük)"


def _render_tab_top3(
    slots: list[tuple[str, str, str, dict[str, Any]]],
    avoid_item: dict[str, Any] | None,
    stretch_item: dict[str, Any] | None = None,
) -> str:
    """Render Tab 1: ⭐ 3'lü Net Öneri."""
    if not slots and not avoid_item and not stretch_item:
        return (
            '<div class="card empty-state">'
            '<p>Bu analiz için 3\'lü öneri verisi bulunamadı.</p>'
            '</div>'
        )

    cards_html: list[str] = ['<div class="grid-cards">']
    for _, role_label, accent_cls, item in slots:
        name = _pick(item, "name", "model", "title", default="Model")
        brand = _pick(item, "brand", default="")
        score = _format_score(_pick(item, "score", "total_score", "total"))
        cart_price = _format_try(_pick(item, "total_cart_try", "price_try", "cheapest_price_try", "price"))
        official_price = _pick(item, "official_price_try", "official_seller_price_try")
        official_seller = _pick(item, "official_seller", "official_seller_name")
        official_url = _pick(item, "official_url")
        store_url = _pick(item, "store_url", "url", "product_url")
        tco = _pick(item, "tco_note", "tco_2_3_years_try", "tco_try")
        tco_display = _format_try(tco) if _to_float(tco) is not None else _esc(tco, "Veri yok")
        hidden_cost = _pick(item, "hidden_cost_note", "extra_cost_warning", "hidden_cost_try")
        if _to_float(hidden_cost) is not None and _to_float(hidden_cost) == 0:
            hidden_display = "Ek masraf yok"
        elif _to_float(hidden_cost) is not None:
            hidden_display = f"⚠️ +{_format_try(hidden_cost)}"
        else:
            hidden_display = _esc(hidden_cost, "Ek masraf yok")
        box_html = _render_box_contents_text(item)
        box_row = (
            f'<div class="meta-row"><span class="meta-label">📦 Kutu İçeriği:</span> <span class="meta-val">{box_html}</span></div>'
            if box_html
            else ""
        )

        reason = _pick(item, "verdict", "reason", "summary", default="")
        pros = [str(p) for p in _as_list(_pick(item, "pros")) if str(p).strip()]
        cons = [str(c) for c in _as_list(_pick(item, "cons")) if str(c).strip()]
        copy_payload = _copy_payload_for_item(item, role_label)

        official_html = ""
        if official_price is not None or official_seller:
            off_link = _render_link_button(official_url, "Resmi Mağaza") if _raw_http_url(official_url) else ""
            official_html = (
                f'<div class="meta-row">'
                f'<span class="meta-label">🏢 Resmi / Yetkili Satıcı:</span> '
                f'<span class="meta-val">{_esc(official_seller, "Yetkili Satıcı")} · {_format_try(official_price)}</span> '
                f'{off_link}'
                f'</div>'
            )

        pros_html = ""
        if pros:
            items_li = "".join(f"<li>✅ {_esc(p)}</li>" for p in pros[:4])
            pros_html = f'<ul class="list-compact">{items_li}</ul>'

        cons_html = ""
        if cons:
            items_li = "".join(f"<li>⚠️ {_esc(c)}</li>" for c in cons[:3])
            cons_html = f'<ul class="list-compact list-cons">{items_li}</ul>'

        ver_badge = _verification_badge_html(item)
        badges_joined = " ".join(b for b in [ver_badge, _seller_badge_html(item), _shipping_badge_html(item)] if b)

        cards_html.append(
            f'<article class="card rec-card {accent_cls}">'
            f'  <div class="card-header">'
            f'    <span class="role-pill">{_esc(role_label)}</span>'
            f'    <span class="score-pill">{_esc(score)} / 100</span>'
            f'  </div>'
            f'  <h2 class="card-title">{_esc(f"{brand} {name}".strip() if brand and brand.lower() not in str(name).lower() else name)}</h2>'
            f'  <div class="price-hero">{cart_price}</div>'
            f'  <div class="badge-row">{badges_joined}</div>'
            f'  {f"<p class=card-reason>{_esc(reason)}</p>" if reason else ""}'
            f'  <div class="meta-box">'
            f'    {official_html}'
            f'    <div class="meta-row"><span class="meta-label">💳 Taksit:</span> <span class="meta-val">{_render_installment_text(item)}</span></div>'
            f'    <div class="meta-row"><span class="meta-label">📈 Fiyat Geçmişi:</span> <span class="meta-val">{_render_history_text(item)}</span></div>'
            f'    <div class="meta-row"><span class="meta-label">🔄 2-3 Yıllık TCO:</span> <span class="meta-val">{tco_display}</span></div>'
            f'    <div class="meta-row"><span class="meta-label">🏷️ Gizli Ek Masraf:</span> <span class="meta-val">{hidden_display}</span></div>'
            f'    {box_row}'
            f'  </div>'
            f'  {pros_html}'
            f'  {cons_html}'
            f'  <div class="card-actions">'
            f'    {_render_link_button(store_url, "🔗 Doğrudan Ürün Sayfası")}'
            f'    {_render_copy_button(copy_payload, "📋 Kopyala")}'
            f'  </div>'
            f'</article>'
        )
    cards_html.append("</div>")

    if isinstance(stretch_item, dict) and stretch_item:
        st_name = _pick(stretch_item, "name", "model", "title", default="Üst Model")
        st_score = _format_score(_pick(stretch_item, "score", "total_score", "total"))
        st_price = _format_try(_pick(stretch_item, "total_cart_try", "price_try", "price"))
        st_note = _pick(stretch_item, "note", "reason", "verdict", default="")
        st_over_try = _to_float(_pick(stretch_item, "over_budget_try"))
        st_over_pct = _to_float(_pick(stretch_item, "over_budget_pct"))
        st_url = _pick(stretch_item, "store_url", "url", "product_url")
        over_badge = ""
        if st_over_try is not None or st_over_pct is not None:
            pct_str = f"%{st_over_pct:.1f}" if st_over_pct is not None else ""
            try_str = _format_try(st_over_try) if st_over_try is not None else ""
            sep = " · " if pct_str and try_str else ""
            over_badge = f'<span class="badge badge-warning">+{pct_str}{sep}{try_str} Bütçe Üstü</span>'
        st_ver_badge = _verification_badge_html(stretch_item)
        st_badges = " ".join(b for b in [st_ver_badge, over_badge] if b)
        cards_html.append(
            f'<article class="card rec-card accent-warning">'
            f'  <div class="card-header">'
            f'    <span class="role-pill" style="color:var(--warning);">🚀 Ekstra Öneri — Seviye Atlatan Üst Model</span>'
            f'    <span class="score-pill">{_esc(st_score)} / 100</span>'
            f'  </div>'
            f'  <h3 class="card-title">{_esc(st_name)} · <span style="color:var(--warning);">{st_price}</span></h3>'
            f'  {f"<div class=badge-row>{st_badges}</div>" if st_badges else ""}'
            f'  {f"<p class=card-reason>{_esc(st_note)}</p>" if st_note else ""}'
            f'  <div class="card-actions">'
            f'    {_render_link_button(st_url, "🔗 Üst Modeli İncele")}'
            f'    {_render_copy_button(_copy_payload_for_item(stretch_item, "🚀 Ekstra Öneri"), "📋 Kopyala")}'
            f'  </div>'
            f'</article>'
        )

    if avoid_item:
        av_name = _pick(avoid_item, "name", "model", "title", default="Kaçınılması Gereken Model")
        av_reason = _pick(avoid_item, "reason", "verdict", "summary", "warning", default="Kritik risk veya fiyat/performans uyumsuzluğu tespit edildi.")
        av_price = _format_try(_pick(avoid_item, "price_try", "price"))
        cards_html.append(
            f'<div class="card avoid-card">'
            f'  <div class="card-header">'
            f'    <span class="role-pill pill-error">⛔ Sakın Alma (Kritik Tuzak Uyarısı)</span>'
            f'    <span class="meta-val">{av_price}</span>'
            f'  </div>'
            f'  <h3 class="card-title">{_esc(av_name)}</h3>'
            f'  <p class="card-reason">{_esc(av_reason)}</p>'
            f'</div>'
        )

    return "\n".join(cards_html)


def _render_tab_all_models(models: list[dict[str, Any]]) -> str:
    """Render Tab 2: 📋 Tüm Modeller."""
    if not models:
        return (
            '<div class="card empty-state">'
            '<p>İncelenen model listesi boş.</p>'
            '</div>'
        )

    sorted_models = sorted(
        models,
        key=lambda m: _to_float(_pick(m, "score", "total_score", "total", default=0)) or 0.0,
        reverse=True,
    )

    rows: list[str] = []
    for idx, item in enumerate(sorted_models, start=1):
        name = _pick(item, "name", "model", "title", default=f"Model {idx}")
        score_num = _to_float(_pick(item, "score", "total_score", "total"))
        score_pct = max(0.0, min(100.0, score_num or 0.0))
        score_str = _format_score(score_num)
        price_str = _format_try(_pick(item, "total_cart_try", "price_try", "cheapest_price_try", "price"))
        tco_raw = _pick(item, "tco_note", "tco_2_3_years_try", "tco_try")
        tco_str = _format_try(tco_raw) if _to_float(tco_raw) is not None else _esc(tco_raw, "Veri yok")
        hidden_raw = _pick(item, "hidden_cost_note", "extra_cost_warning", "hidden_cost_try")
        hidden_str = _format_try(hidden_raw) if _to_float(hidden_raw) is not None else _esc(hidden_raw, "Yok")
        compat = _pick(item, "compatibility", "compatibility_status", default="—")
        eliminated = bool(item.get("eliminated"))
        elim_reason = _pick(item, "elimination_reason", default="")
        store_url = _pick(item, "store_url", "url", "product_url")
        box_html = _render_box_contents_text(item)
        box_line = f'<div class="muted-small">📦 Kutu: {box_html}</div>' if box_html else ""

        sub_scores = _pick(item, "sub_scores", "criteria_scores", "scores")
        sub_html = ""
        if isinstance(sub_scores, dict) and sub_scores:
            pills = []
            for k, v in list(sub_scores.items())[:5]:
                val = v.get("score") if isinstance(v, dict) else v
                pills.append(f'<span class="sub-pill">{_esc(k)}: {_esc(_format_score(val))}</span>')
            sub_html = f'<div class="sub-pills">{"".join(pills)}</div>'

        status_badge = (
            f'<span class="badge badge-error">Elendi: {_esc(elim_reason or "Kriter dışı")}</span>'
            if eliminated
            else f'<span class="badge badge-muted">Uyumluluk: {_esc(compat)}</span>'
        )
        ver_badge = _verification_badge_html(item)
        row_badges = " ".join(b for b in [ver_badge, _seller_badge_html(item), _shipping_badge_html(item), status_badge] if b)

        rows.append(
            f'<tr class="{"row-eliminated" if eliminated else ""}">'
            f'  <td>'
            f'    <div class="model-name">{idx}. {_esc(name)}</div>'
            f'    <div class="badge-row">{row_badges}</div>'
            f'    {box_line}'
            f'    {sub_html}'
            f'  </td>'
            f'  <td>'
            f'    <div class="score-cell">{_esc(score_str)}</div>'
            f'    <div class="progress-track"><div class="progress-fill" style="width:{score_pct:.0f}%"></div></div>'
            f'  </td>'
            f'  <td class="nowrap">{price_str}<div class="muted-small">{_render_history_text(item)}</div></td>'
            f'  <td class="nowrap">{tco_str}<div class="muted-small">Ek: {hidden_str}</div></td>'
            f'  <td><div class="muted-small">{_render_installment_text(item)}</div></td>'
            f'  <td class="nowrap">'
            f'    <div class="table-actions">{_render_link_button(store_url, "🔗 Git")} {_render_copy_button(_copy_payload_for_item(item), "📋")}</div>'
            f'  </td>'
            f'</tr>'
        )

    return (
        '<div class="card table-wrap">'
        '  <table class="data-table">'
        '    <thead>'
        '      <tr>'
        '        <th>Model &amp; Güven / Kargo</th>'
        '        <th>Puan</th>'
        '        <th>Sepet Fiyatı &amp; Geçmiş</th>'
        '        <th>2-3 Yıl TCO &amp; Ek Masraf</th>'
        '        <th>Taksit Özeti</th>'
        '        <th>İşlem</th>'
        '      </tr>'
        '    </thead>'
        f'    <tbody>{"".join(rows)}</tbody>'
        '  </table>'
        '</div>'
    )


def _render_tab_risk_criteria(data: dict[str, Any], models: list[dict[str, Any]]) -> str:
    """Render Tab 3: 🛡️ Risk & Kriter Karnesi."""
    weights = _pick(data, "weights", "criteria_weights", "criteria")
    red_flags = _as_list(_pick(data, "red_flags", "risks", "warnings"))
    conflicts = _as_list(_pick(data, "conflicts", "verification_notes"))
    audit = _pick(data, "audit", default={})
    audit_status = _pick(data, "audit_status") or (audit.get("status") if isinstance(audit, dict) else None)
    audit_notes = _as_list(_pick(data, "audit_notes") or (audit.get("notes") if isinstance(audit, dict) else None))
    warranty_notes = _as_list(_pick(data, "warranty_notes", "warranty_summary"))

    sections: list[str] = ['<div class="grid-two">']

    # Card 1: Criteria & Weights
    criteria_items: list[str] = []
    if isinstance(weights, dict) and weights:
        for k, v in weights.items():
            criteria_items.append(
                f'<div class="kv-row"><span>{_esc(k)}</span><span class="kv-val">{_esc(v)}</span></div>'
            )
    elif isinstance(weights, list) and weights:
        for entry in weights:
            if isinstance(entry, dict):
                c_name = _pick(entry, "name", "criterion", "label", default="Kriter")
                c_val = _pick(entry, "weight", "value", "score", default="—")
                criteria_items.append(
                    f'<div class="kv-row"><span>{_esc(c_name)}</span><span class="kv-val">{_esc(c_val)}</span></div>'
                )
            else:
                criteria_items.append(f'<div class="kv-row"><span>{_esc(entry)}</span></div>')
    else:
        criteria_items.append('<p class="muted-small">Kategori ağırlık tablosu belirtilmedi; standart kategori profili uygulandı.</p>')

    sections.append(
        '<section class="card">'
        '  <h2 class="section-title">⚖️ Değerlendirme Kriterleri &amp; Ağırlıklar</h2>'
        f'  <div class="kv-list">{"".join(criteria_items)}</div>'
        '</section>'
    )

    # Card 2: Audit & Verification Status
    audit_badge = (
        f'<span class="badge badge-success">Onaylı ({_esc(audit_status)})</span>'
        if str(audit_status or "").lower() in {"approved", "onaylı", "pass", "ok"}
        else f'<span class="badge badge-warning">{_esc(audit_status or "Doğrulama Özeti")}</span>'
    )
    audit_list = "".join(f"<li>{_esc(n)}</li>" for n in audit_notes) if audit_notes else "<li>Kanıt ve kaynak tutarlılık kontrolü tamamlandı.</li>"
    sections.append(
        '<section class="card">'
        f'  <div class="card-header"><h2 class="section-title">🛡️ Kanıt &amp; Doğrulama Karnesi</h2>{audit_badge}</div>'
        f'  <ul class="list-compact">{audit_list}</ul>'
        '</section>'
    )
    sections.append("</div>")

    # Card 3: Red Flags & Conflicts
    risk_rows: list[str] = []
    for rf in red_flags:
        if isinstance(rf, dict):
            title = _pick(rf, "title", "model", "name", default="Risk")
            desc = _pick(rf, "detail", "reason", "description", "note", default="")
            risk_rows.append(f"<li>⚠️ <strong>{_esc(title)}:</strong> {_esc(desc)}</li>")
        else:
            risk_rows.append(f"<li>⚠️ {_esc(rf)}</li>")

    for cf in conflicts:
        if isinstance(cf, dict):
            field = _pick(cf, "field", "topic", "model", "type", default="Çelişki")
            note = _pick(cf, "note", "message", "resolution", "detail", default="")
            risk_rows.append(f"<li>🔍 <strong>{_esc(field)}:</strong> {_esc(note)}</li>")
        else:
            risk_rows.append(f"<li>🔍 {_esc(cf)}</li>")

    for wn in warranty_notes:
        risk_rows.append(f"<li>🛠️ {_esc(wn)}</li>")

    # Also collect low seller score or hidden cost alerts from models
    for m in models:
        m_name = _pick(m, "name", "model", "title", default="Model")
        s_score = _to_float(_pick(m, "seller_score", "store_score"))
        if s_score is not None and s_score < SELLER_MIN_SCORE:
            risk_rows.append(
                f"<li>⚠️ <strong>{_esc(m_name)}:</strong> En ucuz satıcı puanı {s_score:.1f}/10 (&lt; 9.0 eşiği).</li>"
            )
        if not _raw_http_url(_pick(m, "store_url", "url", "product_url")):
            risk_rows.append(
                f"<li>🔗 <strong>{_esc(m_name)}:</strong> Doğrulanmış doğrudan ürün URL'si bulunamadı.</li>"
            )

    if not risk_rows:
        risk_rows.append("<li>✅ Kritik kırmızı bayrak veya veri çelişkisi tespit edilmedi.</li>")

    sections.append(
        '<section class="card">'
        '  <h2 class="section-title">🚩 Kırmızı Bayraklar, Çelişkiler ve Garanti Riskleri</h2>'
        f'  <ul class="list-compact">{"".join(risk_rows)}</ul>'
        '</section>'
    )

    return "\n".join(sections)


def build_analysis_html_report(data: dict[str, Any], reports_dir: Path | None = None) -> Path:
    """Build a standalone interactive HTML report from ai_analyst data and return its Path."""
    if isinstance(data, dict) and isinstance(data.get("data"), dict) and "models" not in data and "top3" not in data:
        data = data["data"]

    target_dir = Path(reports_dir) if reports_dir is not None else (DATA_DIR / "reports")
    target_dir.mkdir(parents=True, exist_ok=True)

    query_text = str(_pick(data, "query", "title", "product_query", "topic", default="Ürün Analizi"))
    category_text = str(_pick(data, "category", "category_name", default="Genel Kategori"))
    generated_at = str(_pick(data, "generated_at", "timestamp", default=datetime.now().strftime("%Y-%m-%d %H:%M")))
    budget_raw = _pick(data, "budget_try", "budget")
    strict_budget = bool(_pick(data, "strict_budget", default=False))
    summary_text = str(_pick(data, "summary_text", "summary", "executive_summary", default=""))

    models = _normalize_models(data)
    slots, avoid_item = _normalize_top3(data, models)
    stretch_item = data.get("stretch_recommendation") if isinstance(data.get("stretch_recommendation"), dict) else None

    budget_badge = ""
    if budget_raw is not None:
        limit_note = "Kesin Limit" if strict_budget else "Esnek Bütçe"
        budget_badge = f'<span class="badge badge-primary">💰 Bütçe: {_format_try(budget_raw)} ({limit_note})</span>'

    # Build full report summary text for global Copy button
    summary_lines = [f"SatınAlırken Analiz Raporu — {query_text} ({category_text})"]
    for _, role_label, _, item in slots:
        summary_lines.append(_copy_payload_for_item(item, role_label))
    if stretch_item:
        summary_lines.append(_copy_payload_for_item(stretch_item, "🚀 Ekstra Öneri"))
    full_copy_text = "\n".join(summary_lines)

    tab1_html = _render_tab_top3(slots, avoid_item, stretch_item=stretch_item)
    tab2_html = _render_tab_all_models(models)
    tab3_html = _render_tab_risk_criteria(data, models)

    html_doc = f"""<!DOCTYPE html>
<html lang="tr" class="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(query_text)} — SatınAlırken Analiz Raporu</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <style>
    :root {{
      --background: #0f172a;
      --foreground: #f8fafc;
      --card: #1e293b;
      --card-border: #334155;
      --primary: #38bdf8;
      --primary-foreground: #0f172a;
      --muted-foreground: #94a3b8;
      --success: #22c55e;
      --link: #38bdf8;
      --warning: #f59e0b;
      --error: #ef4444;
    }}
    *, *::before, *::after {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background-color: var(--background);
      color: var(--foreground);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    .container-main {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 1rem;
      display: flex;
      flex-direction: column;
      gap: 1rem;
    }}
    @media (min-width: 640px) {{
      .container-main {{ padding: 1.5rem; gap: 1.25rem; }}
    }}
    .card {{
      background-color: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 1rem;
      padding: 1.125rem;
    }}
    .header-card {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 1rem;
    }}
    .report-title {{
      margin: 0 0 0.25rem 0;
      font-size: 1.25rem;
      font-weight: 700;
      color: var(--foreground);
    }}
    .report-sub {{
      margin: 0;
      font-size: 0.8125rem;
      color: var(--muted-foreground);
    }}
    .badge-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      margin-top: 0.5rem;
    }}
    .badge {{
      display: inline-flex;
      align-items: center;
      padding: 0.2rem 0.55rem;
      border-radius: 9999px;
      font-size: 0.75rem;
      font-weight: 600;
      border: 1px solid var(--card-border);
      background: rgba(15, 23, 42, 0.55);
      color: var(--foreground);
    }}
    .badge-primary {{ border-color: rgba(56, 189, 248, 0.45); color: var(--primary); }}
    .badge-success {{ border-color: rgba(34, 197, 94, 0.45); color: var(--success); }}
    .badge-warning {{ border-color: rgba(245, 158, 11, 0.5); color: var(--warning); }}
    .badge-error {{ border-color: rgba(239, 68, 68, 0.5); color: var(--error); }}
    .badge-muted {{ color: var(--muted-foreground); }}
    .tabs-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
    }}
    .tab-btn {{
      appearance: none;
      border: 1px solid var(--card-border);
      background: var(--card);
      color: var(--muted-foreground);
      padding: 0.55rem 0.95rem;
      border-radius: 0.75rem;
      font-size: 0.875rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .tab-btn.active {{
      background: var(--primary);
      color: var(--primary-foreground);
      border-color: var(--primary);
    }}
    .tab-panel {{ display: none; flex-direction: column; gap: 1rem; }}
    .tab-panel.active {{ display: flex; }}
    .grid-cards {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 1rem;
    }}
    @media (min-width: 900px) {{
      .grid-cards {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
    }}
    .grid-two {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 1rem;
    }}
    @media (min-width: 768px) {{
      .grid-two {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    .rec-card {{
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
      border-top-width: 3px;
    }}
    .accent-success {{ border-top-color: var(--success); }}
    .accent-primary {{ border-top-color: var(--primary); }}
    .accent-warning {{ border-top-color: var(--warning); }}
    .avoid-card {{
      border-color: rgba(239, 68, 68, 0.55);
      background: rgba(239, 68, 68, 0.08);
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
    }}
    .card-header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
      flex-wrap: wrap;
    }}
    .role-pill {{
      font-size: 0.75rem;
      font-weight: 700;
      color: var(--primary);
    }}
    .pill-error {{ color: var(--error); }}
    .score-pill {{
      font-size: 0.8125rem;
      font-weight: 700;
      padding: 0.15rem 0.55rem;
      border-radius: 9999px;
      background: rgba(56, 189, 248, 0.15);
      color: var(--primary);
    }}
    .card-title {{
      margin: 0;
      font-size: 1.05rem;
      font-weight: 700;
      color: var(--foreground);
    }}
    .price-hero {{
      font-size: 1.35rem;
      font-weight: 800;
      color: var(--success);
    }}
    .card-reason {{
      margin: 0;
      font-size: 0.85rem;
      color: var(--muted-foreground);
    }}
    .meta-box {{
      background: rgba(15, 23, 42, 0.55);
      border: 1px solid var(--card-border);
      border-radius: 0.75rem;
      padding: 0.7rem;
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
      font-size: 0.8rem;
    }}
    .meta-label {{ color: var(--muted-foreground); font-weight: 600; }}
    .meta-val {{ color: var(--foreground); }}
    .list-compact {{
      margin: 0;
      padding-left: 0;
      list-style: none;
      display: flex;
      flex-direction: column;
      gap: 0.3rem;
      font-size: 0.8125rem;
    }}
    .card-actions {{
      margin-top: auto;
      padding-top: 0.5rem;
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
    }}
    .btn-link, .btn-copy {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 0.35rem;
      padding: 0.45rem 0.8rem;
      border-radius: 0.6rem;
      font-size: 0.8rem;
      font-weight: 600;
      text-decoration: none;
      cursor: pointer;
    }}
    .btn-link {{
      background: var(--primary);
      color: var(--primary-foreground);
      border: 1px solid var(--primary);
    }}
    .btn-link-disabled {{
      display: inline-flex;
      align-items: center;
      padding: 0.45rem 0.8rem;
      border-radius: 0.6rem;
      font-size: 0.8rem;
      color: var(--muted-foreground);
      border: 1px dashed var(--card-border);
    }}
    .btn-copy {{
      background: transparent;
      color: var(--foreground);
      border: 1px solid var(--card-border);
    }}
    .btn-copy:hover {{ border-color: var(--primary); color: var(--primary); }}
    .table-wrap {{ overflow-x: auto; padding: 0; }}
    .data-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.825rem;
      text-align: left;
    }}
    .data-table th, .data-table td {{
      padding: 0.75rem 0.9rem;
      border-bottom: 1px solid var(--card-border);
      vertical-align: top;
    }}
    .data-table th {{
      color: var(--muted-foreground);
      font-weight: 600;
      background: rgba(15, 23, 42, 0.45);
      white-space: nowrap;
    }}
    .row-eliminated {{ opacity: 0.65; }}
    .model-name {{ font-weight: 700; color: var(--foreground); }}
    .score-cell {{ font-weight: 700; color: var(--primary); margin-bottom: 0.25rem; }}
    .progress-track {{
      width: 72px;
      height: 6px;
      border-radius: 9999px;
      background: rgba(148, 163, 184, 0.25);
      overflow: hidden;
    }}
    .progress-fill {{
      height: 100%;
      background: var(--success);
      border-radius: 9999px;
    }}
    .sub-pills {{ display: flex; flex-wrap: wrap; gap: 0.3rem; margin-top: 0.4rem; }}
    .sub-pill {{
      font-size: 0.7rem;
      padding: 0.1rem 0.45rem;
      border-radius: 0.4rem;
      background: rgba(15, 23, 42, 0.6);
      color: var(--muted-foreground);
      border: 1px solid var(--card-border);
    }}
    .nowrap {{ white-space: nowrap; }}
    .muted-small {{ font-size: 0.75rem; color: var(--muted-foreground); margin-top: 0.2rem; }}
    .table-actions {{ display: flex; gap: 0.35rem; }}
    .section-title {{ margin: 0 0 0.75rem 0; font-size: 1rem; font-weight: 700; }}
    .kv-list {{ display: flex; flex-direction: column; gap: 0.45rem; }}
    .kv-row {{
      display: flex;
      justify-content: space-between;
      gap: 1rem;
      padding-bottom: 0.35rem;
      border-bottom: 1px solid rgba(51, 65, 85, 0.55);
      font-size: 0.85rem;
    }}
    .kv-val {{ font-weight: 700; color: var(--primary); }}
    .empty-state {{ text-align: center; color: var(--muted-foreground); padding: 2rem; }}
  </style>
</head>
<body class="bg-[var(--background)] text-[var(--foreground)] min-h-screen antialiased">
  <main class="container-main">
    <header class="card header-card">
      <div>
        <h1 class="report-title">{_esc(query_text)}</h1>
        <p class="report-sub">Kategori: {_esc(category_text)} · Oluşturulma: {_esc(generated_at)}</p>
        {f'<p class="card-reason" style="margin-top:0.5rem;">{_esc(summary_text)}</p>' if summary_text else ''}
        <div class="badge-row">
          {budget_badge}
          <span class="badge badge-muted">📊 İncelenen Model: {len(models)}</span>
        </div>
      </div>
      <div>
        {_render_copy_button(full_copy_text, "📋 Özeti Kopyala")}
      </div>
    </header>

    <nav class="tabs-bar" role="tablist" aria-label="Rapor Sekmeleri">
      <button type="button" class="tab-btn active" role="tab" aria-selected="true" data-tab="top3" onclick="switchTab('top3', this)">⭐ 3'lü Net Öneri</button>
      <button type="button" class="tab-btn" role="tab" aria-selected="false" data-tab="models" onclick="switchTab('models', this)">📋 Tüm Modeller ({len(models)})</button>
      <button type="button" class="tab-btn" role="tab" aria-selected="false" data-tab="risk" onclick="switchTab('risk', this)">🛡️ Risk &amp; Kriter Karnesi</button>
    </nav>

    <section id="tab-top3" class="tab-panel active" role="tabpanel">
      {tab1_html}
    </section>
    <section id="tab-models" class="tab-panel" role="tabpanel">
      {tab2_html}
    </section>
    <section id="tab-risk" class="tab-panel" role="tabpanel">
      {tab3_html}
    </section>
  </main>

  <script>
    function switchTab(tabId, btn) {{
      var panels = document.querySelectorAll('.tab-panel');
      for (var i = 0; i < panels.length; i++) {{
        panels[i].classList.remove('active');
      }}
      var buttons = document.querySelectorAll('.tab-btn');
      for (var j = 0; j < buttons.length; j++) {{
        buttons[j].classList.remove('active');
        buttons[j].setAttribute('aria-selected', 'false');
      }}
      var target = document.getElementById('tab-' + tabId);
      if (target) target.classList.add('active');
      if (btn) {{
        btn.classList.add('active');
        btn.setAttribute('aria-selected', 'true');
      }}
    }}

    function markCopied(btn) {{
      if (!btn) return;
      var orig = btn.getAttribute('data-orig') || btn.textContent;
      btn.setAttribute('data-orig', orig);
      btn.textContent = '✅ Kopyalandı';
      setTimeout(function() {{
        btn.textContent = orig;
      }}, 1800);
    }}

    function fallbackExecCommandCopy(text, btn) {{
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-9999px';
      ta.style.left = '-9999px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      var copied = false;
      try {{
        copied = document.execCommand('copy');
      }} catch (err) {{
        copied = false;
      }}
      document.body.removeChild(ta);
      if (copied) {{
        markCopied(btn);
        return true;
      }}
      window.prompt('Otomatik kopyalama engellendi. Metni aşağıdan kopyalayabilirsiniz:', text);
      return false;
    }}

    function copyTextSafe(text, btn) {{
      var payload = String(text == null ? '' : text);
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {{
        navigator.clipboard.writeText(payload).then(function() {{
          markCopied(btn);
        }}).catch(function() {{
          fallbackExecCommandCopy(payload, btn);
        }});
      }} else {{
        fallbackExecCommandCopy(payload, btn);
      }}
    }}
  </script>
</body>
</html>
"""

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = _safe_slug(query_text)
    out_path = target_dir / f"analiz_{stamp}_{slug}.html"
    out_path.write_text(html_doc, encoding="utf-8")
    return out_path

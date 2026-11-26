"""
Telegram Bot Bildirim ve Mesaj Formatlama Modülü (3. Aşama)
- HTML formatlı fiyat düşüşü bildirimleri ve InlineKeyboardMarkup butonları üretir.
- /durum komutu için tüm izleme listesinin özetini formatlar.
- Async (python-telegram-bot) gönderim + geriye dönük uyumlu senkron urllib fallback sağlar.
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
except ImportError:  # pragma: no cover - test/minimal ortamlarda güvenli fallback
    InlineKeyboardButton = None  # type: ignore[assignment,misc]
    InlineKeyboardMarkup = None  # type: ignore[assignment,misc]


_TRIGGER_LABELS = {
    "target_price": "🎯 Hedef fiyata düştü",
    "price_drop_5pct": "📉 Son kontrole göre %5+ gerçek düşüş",
    "low_percentile_12m": "📊 12 aylık dip dilim (%20 altı)",
}


def _mask_bot_token(text: str) -> str:
    """Log/hata metinlerindeki Telegram bot token değerini maskeler."""
    return re.sub(r"bot[0-9]+:[A-Za-z0-9_-]+", "bot***", text)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_try(amount: float | None) -> str:
    if amount is None:
        return "veri yok"
    formatted = f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{formatted} TL"


def _truncate_callback_data(data: str, max_bytes: int = 64) -> str:
    encoded = data.encode("utf-8")
    if len(encoded) <= max_bytes:
        return data
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _build_store_buttons(url: str | None) -> list[list[Any]]:
    clean_url = (url or "").strip()
    if not clean_url:
        return []
    if InlineKeyboardButton is not None:
        return [[InlineKeyboardButton(text="🛒 Mağazaya Git", url=clean_url)]]
    return [[{"text": "🛒 Mağazaya Git", "url": clean_url}]]


def format_price_alert_message(
    item: dict[str, Any],
    fetched: dict[str, Any],
    eval_result: dict[str, Any],
) -> tuple[str, list[list[Any]]]:
    """
    Fiyat düşüşü alarmı için HTML formatlı Telegram mesajı ve InlineKeyboard buton listesi üretir.
    Dönüş: (html_text, keyboard_buttons)
    """
    product_name = html.escape(
        str(item.get("product") or fetched.get("title") or "Bilinmeyen Ürün")
    )
    store_url = str(fetched.get("url") or item.get("trusted_url") or item.get("url") or "").strip()

    new_price = _to_float(eval_result.get("price_try"))
    if new_price is None:
        new_price = _to_float(fetched.get("price_try"))

    old_price = _to_float(item.get("last_checked_price_try"))
    target_price = _to_float(item.get("target_price_try"))
    drop_pct = _to_float(eval_result.get("drop_pct"))

    trigger_type = eval_result.get("trigger_type")
    if trigger_type == "price_drop_5pct" and drop_pct is not None:
        trigger_label = f"📉 Son kontrole göre %{drop_pct:.1f} düştü"
    else:
        trigger_label = _TRIGGER_LABELS.get(
            str(trigger_type),
            html.escape(str(eval_result.get("reason") or "Fiyat fırsatı")),
        )

    lines: list[str] = [
        "🚨 <b>FİYAT DÜŞÜŞÜ ALARMI</b>",
        f"📦 <b>{product_name}</b>",
        "",
    ]

    if old_price is not None and new_price is not None and old_price != new_price:
        diff_try = old_price - new_price
        pct_text = f" (%{drop_pct:.1f})" if drop_pct is not None and drop_pct > 0 else ""
        lines.append(
            f"💰 <b>Fiyat:</b> <s>{_fmt_try(old_price)}</s> → <b>{_fmt_try(new_price)}</b>"
        )
        if diff_try > 0:
            lines.append(f"💸 <b>İndirim:</b> {_fmt_try(diff_try)}{pct_text}")
    else:
        lines.append(f"💰 <b>Güncel Fiyat:</b> <b>{_fmt_try(new_price)}</b>")

    if target_price is not None:
        lines.append(f"🎯 <b>Hedef Fiyat:</b> {_fmt_try(target_price)}")

    lines.append(f"⚡ <b>Sebep:</b> {trigger_label}")

    store_name = str(fetched.get("store") or "").strip()
    seller_score = _to_float(fetched.get("seller_score"))
    if store_name:
        safe_store = html.escape(store_name)
        if seller_score is not None:
            score_str = f"{seller_score:.1f}/10"
            if seller_score < 9.0:
                lines.append(
                    f"🏪 <b>Satıcı:</b> {safe_store} — ⚠️ Satıcı Puanı Düşük ({score_str})"
                )
            else:
                lines.append(f"🏪 <b>Satıcı:</b> {safe_store} ({score_str})")
        else:
            lines.append(f"🏪 <b>Satıcı:</b> {safe_store}")

    shipping_try = _to_float(eval_result.get("shipping_try"))
    if shipping_try is not None:
        if shipping_try > 0:
            lines.append(f"🚚 <b>Kargo:</b> {_fmt_try(shipping_try)} (fiyata dahil)")
        elif shipping_try == 0:
            lines.append("🚚 <b>Kargo:</b> Ücretsiz Kargo")
    else:
        shipping_note = str(fetched.get("shipping_note") or "").strip()
        if shipping_note:
            lines.append(f"🚚 <b>Kargo:</b> {html.escape(shipping_note)}")

    buttons: list[list[dict[str, str]]] = []
    if store_url:
        buttons.append([{"text": "🛒 Mağazaya Git", "url": store_url}])
    item_id = str(item.get("id") or "").strip()
    if item_id:
        buttons.append([
            {"text": "📈 Grafik", "callback_data": _truncate_callback_data(f"act:chart:{item_id}")},
            {"text": "✅ Aldım (Durdur)", "callback_data": _truncate_callback_data(f"act:bought:{item_id}")},
            {"text": "🔕 24s Sustur", "callback_data": _truncate_callback_data(f"act:snooze:{item_id}")},
        ])
    return "\n".join(lines), buttons


def format_status_summary(watchlist: list[dict[str, Any]]) -> str:
    """/durum komutu için takip edilen tüm ürünlerin fiyat/hedef özetini formatlar."""
    if not watchlist:
        return (
            "📭 <b>Takip listeniz şu an boş.</b>\n"
            "Ürün eklemek için:\n"
            "<code>/ekle &lt;link&gt; &lt;hedef_fiyat&gt; [ürün adı]</code>"
        )

    lines: list[str] = [f"📋 <b>Takip Listesi ({len(watchlist)} ürün)</b>", ""]
    for idx, item in enumerate(watchlist, start=1):
        item_id = html.escape(str(item.get("id") or idx))
        product = html.escape(str(item.get("product") or "İsimsiz Ürün"))
        current = _to_float(item.get("last_checked_price_try"))
        target = _to_float(item.get("target_price_try"))
        status = html.escape(str(item.get("status") or "izleniyor"))
        active = item.get("active", True)

        state_icon = "🟢" if active else "⏸️"
        if current is not None and target is not None:
            diff = current - target
            if diff <= 0:
                diff_str = f"✅ Hedefin {_fmt_try(abs(diff))} altında"
            else:
                pct = (diff / target) * 100 if target > 0 else 0.0
                diff_str = f"Kalan fark: +{_fmt_try(diff)} (%{pct:.1f})"
        elif target is not None:
            diff_str = "Henüz taranmadı"
        else:
            diff_str = "Hedef belirlenmedi"

        lines.append(
            f"{state_icon} <b>{idx}. {product}</b> (<code>{item_id}</code>)\n"
            f"   • Güncel: <b>{_fmt_try(current)}</b> | Hedef: {_fmt_try(target)}\n"
            f"   • {diff_str} | Durum: <i>{status}</i>"
        )

    return "\n".join(lines)


async def send_telegram_alert(
    bot: Any,
    chat_id: str,
    text: str,
    url: str | None = None,
    buttons: list[list[Any]] | None = None,
) -> bool:
    """Async olarak python-telegram-bot Bot nesnesi üzerinden InlineKeyboardMarkup ile mesaj gönderir."""
    reply_markup = None
    keyboard = buttons if buttons is not None else _build_store_buttons(url)
    if keyboard and InlineKeyboardMarkup is not None and InlineKeyboardButton is not None:
        normalized_rows = []
        for row in keyboard:
            norm_row = []
            for btn in row:
                if isinstance(btn, InlineKeyboardButton):
                    norm_row.append(btn)
                elif isinstance(btn, dict) and btn.get("url"):
                    norm_row.append(
                        InlineKeyboardButton(
                            text=str(btn.get("text") or "🛒 Mağazaya Git"),
                            url=str(btn["url"]),
                        )
                    )
                elif isinstance(btn, dict) and btn.get("callback_data"):
                    norm_row.append(
                        InlineKeyboardButton(
                            text=str(btn.get("text") or "İşlem"),
                            callback_data=_truncate_callback_data(str(btn["callback_data"])),
                        )
                    )
            if norm_row:
                normalized_rows.append(norm_row)
        if normalized_rows:
            reply_markup = InlineKeyboardMarkup(normalized_rows)

    await bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        reply_markup=reply_markup,
        disable_web_page_preview=False,
    )
    return True


def send_telegram_message(text: str) -> bool:
    """Senkron fallback: .env içindeki TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID ile mesaj gönderir."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print(
            "[telegram_notifier] .env içinde TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID tanımlı değil (taslak mod)."
        )
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "false",
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            return bool(res.get("ok"))
    except (urllib.error.URLError, json.JSONDecodeError, OSError, TimeoutError, ValueError) as exc:
        print(f"[telegram_notifier] Telegram mesajı gönderilemedi: {_mask_bot_token(str(exc))}")
        return False

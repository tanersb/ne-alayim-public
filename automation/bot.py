"""
SatınAlırken — 7/24 Telegram Fiyat Takip Botu (3. Aşama)
Sunucuda (Docker veya doğrudan Python) uzun ömürlü çalışır:
- Komutlar: /start, /yardim, /ekle, /sil, /durum, /tara
- Otomatik zamanlayıcı (JobQueue): CHECK_INTERVAL_HOURS saatte bir arka planda fiyat taraması yapar.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, time as dt_time, timedelta, timezone
import html
import ipaddress
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
from typing import Any
from urllib.parse import urlparse
import uuid
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BASE_DIR / "data" / "ms-playwright"))

from scripts import (
    ai_analyst,
    akakce_search,
    alert_evaluator,
    bundle_manager,
    chart_generator,
    html_exporter,
    intent_router,
    live_verifier,
    price_fetcher,
    profile_loader,
    quick_compare,
    shopping_finder,
    storage,
    telegram_notifier,
    vision_reader,
    web_search,
)

_LOG_DIR = BASE_DIR / "data"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_BOT_TOKEN_RE = re.compile(r"bot[0-9]+:[A-Za-z0-9_-]+")
_URL_CREDS_RE = re.compile(r"://[^/@\s]+@")
_GEMINI_KEY_RE = re.compile(r"(?:AIza[0-9A-Za-z_-]{20,}|AQ\.[0-9A-Za-z._-]{20,})")


def _mask_sensitive_text(text: str) -> str:
    if not text:
        return text
    masked = _BOT_TOKEN_RE.sub("bot***", text)
    masked = _URL_CREDS_RE.sub("://***@", masked)
    return _GEMINI_KEY_RE.sub(
        lambda m: "AQ.***" if m.group(0).startswith("AQ.") else "AIza***",
        masked,
    )


class _SecretMaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _mask_sensitive_text(record.getMessage())
        record.args = None
        if record.exc_text:
            record.exc_text = _mask_sensitive_text(record.exc_text)
        return True


_secret_filter = _SecretMaskingFilter()
_file_handler = RotatingFileHandler(
    _LOG_DIR / "bot.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=3,
    encoding="utf-8",
)
_file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
_file_handler.addFilter(_secret_filter)
_handlers: list[logging.Handler] = [_file_handler]
if sys.stdout is not None:
    _stream_handler = logging.StreamHandler(sys.stdout)
    _stream_handler.addFilter(_secret_filter)
    _handlers.append(_stream_handler)

logging.basicConfig(
    format=_LOG_FORMAT,
    level=logging.INFO,
    handlers=_handlers,
)
for _root_handler in logging.getLogger().handlers:
    if _secret_filter not in _root_handler.filters:
        _root_handler.addFilter(_secret_filter)
logger = logging.getLogger("satinalirken.bot")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_scan_lock = asyncio.Lock()

CORRUPT_WATCHLIST_MSG = (
    "⚠️ Takip listesi dosyası (watchlist.json) bozuk olduğu için işlem yapılamadı. "
    "Bozuk dosya otomatik yedeklendi; lütfen veri dosyasını kontrol edin."
)


def _to_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Loopback, private, CGNAT, link-local, multicast, reserved, global olmayan ve belirsiz IP'leri reddeder."""
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None and _is_disallowed_ip(mapped):
        return True
    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_http_url(url: str) -> tuple[bool, str]:
    """SSRF koruması: yalnızca genel internet üzerinden erişilebilen http/https URL'lerine izin verir."""
    raw = (url or "").strip()
    if not raw:
        return False, "URL boş olamaz."

    try:
        parsed = urlparse(raw)
    except Exception as exc:
        return False, f"URL ayrıştırılamadı: {exc}"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, "Yalnızca http:// veya https:// adresleri desteklenir."

    if "\\" in (parsed.netloc or "") or parsed.username is not None or parsed.password is not None:
        return False, "URL'de kullanıcı bilgisi veya geçersiz karakterler kullanılamaz."

    try:
        parsed_port = parsed.port
    except ValueError:
        return False, "Geçersiz port numarası."

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        return False, "Geçerli bir alan adı bulunamadı."

    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        return False, "Yerel ağ veya localhost adresleri güvenlik nedeniyle engellendi."

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_disallowed_ip(ip_obj):
            return False, "Özel veya yerel IP adresleri güvenlik nedeniyle engellendi."
        return True, ""

    port = parsed_port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return False, "Alan adı çözümlenemedi."

    if not addr_info:
        return False, "Alan adı için IP adresi bulunamadı."

    for entry in addr_info:
        ip_str = entry[4][0]
        try:
            resolved_ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "Çözümlenen IP adresi geçersiz."
        if _is_disallowed_ip(resolved_ip):
            return False, "Özel veya yerel IP adresine çözümlenen adresler güvenlik nedeniyle engellendi."

    return True, ""

BTN_LIST = "📋 Takip Listem"
BTN_SCAN = "🔄 Şimdi Tara"
BTN_ADD = "➕ Ürün Ekle"
BTN_SYS = "⚙️ Sistem Durumu"

ADD_WAIT_URL, ADD_WAIT_TARGET, TARGET_WAIT_VAL, ANALIZ_WAIT_KEY, ANALIZ_WAIT_QUERY, ANALIZ_WAIT_INTAKE = range(6)


def _main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            [BTN_LIST, BTN_SCAN],
            [BTN_ADD, BTN_SYS],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def _cb(action: str, item_id: str, extra: str = "") -> str:
    raw = f"{action}:{item_id}" + (f":{extra}" if extra else "")
    encoded = raw.encode("utf-8")
    if len(encoded) <= 64:
        return raw
    return encoded[:64].decode("utf-8", errors="ignore")


def _parse_bool_env(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "evet", "on")


def _parse_float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def _parse_int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val >= 0 else default
    except ValueError:
        return default


def _parse_id_set(raw: str) -> set[str]:
    return {x.strip() for x in str(raw or "").split(",") if x.strip()}


def _is_authorized(
    update: Update,
    allowed_chat_id: str,
    allowed_user_ids: str | None = None,
) -> bool:
    """TELEGRAM_CHAT_ID tanımlıysa sadece izinli sohbetlere (fail-closed) izin verir."""
    allowed_ids = _parse_id_set(allowed_chat_id)
    if not allowed_ids:
        return False
    chat = update.effective_chat
    if chat is None or str(chat.id) not in allowed_ids:
        return False

    if getattr(chat, "type", "private") != "private":
        raw_users = (
            allowed_user_ids
            if allowed_user_ids is not None
            else os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
        )
        user_ids = _parse_id_set(raw_users)
        user = update.effective_user
        if user is None:
            return False
        if user_ids:
            return str(user.id) in user_ids
        return str(user.id) in allowed_ids

    return True


def _get_actor_id(update: Update) -> str:
    user = getattr(update, "effective_user", None)
    if user is not None and getattr(user, "id", None) is not None:
        return str(user.id)
    chat = getattr(update, "effective_chat", None)
    if chat is not None and getattr(chat, "id", None) is not None:
        return str(chat.id)
    return ""


def _is_public_analiz_enabled(context: ContextTypes.DEFAULT_TYPE) -> bool:
    bot_data = getattr(context, "bot_data", None) or {}
    if "public_analiz" in bot_data and bot_data["public_analiz"] is not None:
        return bool(bot_data["public_analiz"])
    return _parse_bool_env("TELEGRAM_PUBLIC_ANALIZ", default=False)


def _is_analiz_authorized(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    allowed_chat_id = (getattr(context, "bot_data", None) or {}).get("allowed_chat_id", "")
    if _is_authorized(update, allowed_chat_id):
        return True
    if _is_public_analiz_enabled(context) and _get_actor_id(update):
        return True
    return False


async def _reject_unauthorized(update: Update) -> None:
    chat = update.effective_chat
    chat_id = str(chat.id) if chat else "bilinmiyor"
    logger.warning("Yetkisiz erişim denemesi reddedildi: chat_id=%s", chat_id)
    if update.effective_message:
        await update.effective_message.reply_text("⛔ Bu botu kullanma yetkiniz yok.")


async def cmd_start_or_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    is_admin = _is_authorized(update, allowed_chat_id)
    is_public = _is_public_analiz_enabled(context)
    if not is_admin and not is_public:
        await _reject_unauthorized(update)
        return

    if not is_admin:
        public_help = (
            "🤖 <b>SatınAlırken Akıllı Analiz Botu</b>\n\n"
            "<b>Kullanabileceğiniz Komutlar:</b>\n"
            "• <code>/analiz &lt;ürün / kategori / bütçe&gt;</code> — Kendi Gemini API anahtarınızla akıllı satın alma analizi ve HTML rapor oluşturur\n"
            "• <code>/apikey [anahtar]</code> — Kendi Gemini API anahtarınızı kaydeder (mesajınız güvenlik için silinir)\n"
            "• <code>/apikey_sil</code> — Kayıtlı Gemini API anahtarınızı siler\n"
            "• <code>/searchkey ...</code> — İsteğe bağlı web arama API anahtarı kaydeder (Serper / Google CSE)\n"
            "• <code>/searchkey_sil</code> — Kayıtlı web arama API anahtarını siler\n"
            "• <code>/iptal</code> — Devam eden adımı iptal eder\n"
            "• <code>/yardim</code> — Bu yardım mesajını gösterir\n\n"
            "<b>Örnek:</b>\n"
            "<code>/analiz 15000 TL bütçeyle robot süpürge önerisi</code>"
        )
        if update.effective_message:
            await update.effective_message.reply_text(public_help, parse_mode="HTML")
        return

    help_text = (
        "🤖 <b>SatınAlırken Fiyat Takip Botu</b>\n\n"
        "<b>Fiyat Takip Komutları (API Anahtarı Gerektirmez):</b>\n"
        "• <code>/ekle &lt;link&gt; &lt;hedef_fiyat&gt; [ürün adı]</code> — Yeni ürün ekle\n"
        "• <code>/hedef &lt;no_veya_id&gt; &lt;yeni_fiyat&gt;</code> — Hedef fiyatı güncelle (örn: <code>/hedef 1 2200</code>)\n"
        "• <code>/grafik &lt;no_veya_id&gt;</code> — Ürünün fiyat geçmişi grafiğini çizip gönder\n"
        "• <code>/sil &lt;id_veya_no&gt;</code> — Listeden ürün sil (örn: <code>/sil 1</code>)\n"
        "• <code>/durum</code> — Tüm ürünlerin güncel fiyat & hedef özeti\n"
        "• <code>/tara</code> — Anında fiyat taraması başlat\n\n"
        "<b>Akıllı Analiz Komutları (BYOK — Kendi Gemini Anahtarınızla):</b>\n"
        "• <code>/analiz [sorgu]</code> — Gemini ile satın alma analizi &amp; HTML rapor\n"
        "• <code>/apikey [anahtar]</code> — Gemini API anahtarı kaydet\n"
        "• <code>/apikey_sil</code> — Kayıtlı Gemini API anahtarını sil\n"
        "• <code>/searchkey ...</code> — Web arama API anahtarı kaydet (Serper / Google CSE)\n"
        "• <code>/searchkey_sil</code> — Kayıtlı web arama API anahtarını sil\n"
        "• <code>/yardim</code> — Bu yardım mesajını göster\n\n"
        "<b>Örnek:</b>\n"
        "<code>/ekle https://www.akakce.com/... 2350 BaByliss 6709DE</code>\n\n"
        "💡 Alttaki menü butonlarını kullanarak komut yazmadan da tüm takip işlemlerini yapabilirsiniz."
    )
    if update.effective_message:
        await update.effective_message.reply_text(
            help_text,
            parse_mode="HTML",
            reply_markup=_main_reply_keyboard(),
        )


def _parse_ekle_tokens(tokens: list[str]) -> tuple[str, float | None, str]:
    """Parse `/ekle` tokens into (url, optional target_price, optional product_name)."""
    url = tokens[0].strip().rstrip(",.;:)>]\"'")
    target_price: float | None = None
    name_start = 1
    if len(tokens) >= 2:
        parsed = price_fetcher.parse_turkish_price(tokens[1])
        if parsed is not None and parsed > 0:
            target_price = parsed
            name_start = 2
    product_name = " ".join(tokens[name_start:]).strip()
    return url, target_price, product_name


async def cmd_ekle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    raw_text = (getattr(msg, "text", None) or "").strip()
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    entries: list[list[str]] = []
    for ln in lines:
        parts = ln.split()
        if not parts:
            continue
        if parts[0].lower().startswith("/ekle"):
            parts = parts[1:]
        if parts:
            entries.append(parts)

    if not entries and context.args:
        entries.append(list(context.args))

    if not entries:
        await msg.reply_text(
            "⚠️ Kullanım: <code>/ekle &lt;link&gt; [hedef_fiyat] [opsiyonel ürün adı]</code>\n"
            "Örnek (fiyatsız): <code>/ekle https://www.akakce.com/...</code>\n"
            "Örnek (hedefli): <code>/ekle https://www.akakce.com/... 2350 BaByliss 6709DE</code>",
            parse_mode="HTML",
        )
        return

    added_lines: list[str] = []
    error_lines: list[str] = []
    for tokens in entries:
        url, target_price, product_name = _parse_ekle_tokens(tokens)
        ok_url, url_err = await asyncio.to_thread(validate_public_http_url, url)
        if not ok_url:
            error_lines.append(f"⚠️ Geçersiz URL (<code>{html.escape(url[:60])}</code>): {html.escape(str(url_err))}")
            continue
        try:
            created = await asyncio.to_thread(
                storage.add_watch_item,
                url=url,
                target_price=target_price,
                product_name=product_name,
            )
        except ValueError as exc:
            error_lines.append(f"⚠️ Ürün eklenemedi: {html.escape(str(exc))}")
            continue
        except RuntimeError as exc:
            logger.error("cmd_ekle watchlist hatası: %s", exc)
            await msg.reply_text(CORRUPT_WATCHLIST_MSG)
            return

        tgt_text = (
            f"{created['target_price_try']:,.2f} TL"
            if created.get("target_price_try") is not None
            else "Otomatik (%5+ düşüş / 12 ay dip)"
        )
        added_lines.append(
            f"• <b>{html.escape(str(created['product']))}</b> "
            f"(<code>{html.escape(str(created['id']))}</code>) — Hedef: {tgt_text}"
        )

    if len(added_lines) == 1 and not error_lines and len(entries) == 1:
        await msg.reply_text(
            "✅ <b>Ürün takip listesine eklendi</b>\n"
            + added_lines[0]
            + "\nHemen kontrol etmek için <code>/tara</code> yazabilirsiniz.",
            parse_mode="HTML",
        )
        return

    out_parts: list[str] = []
    if added_lines:
        out_parts.append(f"✅ <b>{len(added_lines)} ürün takip listesine eklendi:</b>\n" + "\n".join(added_lines))
    if error_lines:
        out_parts.append("\n".join(error_lines))
    if added_lines:
        out_parts.append("Hemen kontrol etmek için <code>/tara</code> yazabilirsiniz.")
    await msg.reply_text("\n\n".join(out_parts), parse_mode="HTML")


async def cmd_sil(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    args = context.args or []
    if not args:
        await msg.reply_text(
            "⚠️ Kullanım: <code>/sil &lt;id_veya_sıra_no&gt;</code>\n"
            "Listeyi görmek için <code>/durum</code> yazın.",
            parse_mode="HTML",
        )
        return

    identifier = args[0].strip()
    safe_id = html.escape(identifier)
    try:
        removed = await asyncio.to_thread(storage.remove_watch_item, identifier)
    except RuntimeError as exc:
        logger.error("cmd_sil watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    if removed:
        await msg.reply_text(f"🗑️ <code>{safe_id}</code> takip listesinden silindi.", parse_mode="HTML")
    else:
        await msg.reply_text(f"⚠️ <code>{safe_id}</code> bulunamadı. <code>/durum</code> ile kontrol edin.", parse_mode="HTML")


async def cmd_hedef(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    args = context.args or []
    if len(args) < 2:
        await msg.reply_text(
            "⚠️ Kullanım: <code>/hedef &lt;sıra_no_veya_id&gt; &lt;yeni_hedef_fiyat&gt;</code>\n"
            "Örnek: <code>/hedef 1 2200</code>",
            parse_mode="HTML",
        )
        return

    new_target = price_fetcher.parse_turkish_price(args[1])
    if new_target is None or new_target <= 0:
        await msg.reply_text("⚠️ Geçerli bir hedef fiyat girin (örn: <code>2200</code>).", parse_mode="HTML")
        return

    try:
        updated = await asyncio.to_thread(storage.update_target_price, args[0], new_target)
    except RuntimeError as exc:
        logger.error("cmd_hedef watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    if updated is None:
        await msg.reply_text(f"⚠️ <code>{html.escape(args[0])}</code> bulunamadı. <code>/durum</code> ile kontrol edin.", parse_mode="HTML")
        return

    await msg.reply_text(
        f"🎯 <b>Hedef fiyat güncellendi</b>\n"
        f"• <b>Ürün:</b> {html.escape(str(updated['product']))}\n"
        f"• <b>Yeni Hedef:</b> {updated['target_price_try']:,.2f} TL",
        parse_mode="HTML",
    )


async def cmd_grafik(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    args = context.args or []
    if not args:
        await msg.reply_text(
            "⚠️ Kullanım: <code>/grafik &lt;sıra_no_veya_id&gt;</code> (örn: <code>/grafik 1</code>)",
            parse_mode="HTML",
        )
        return

    try:
        item = await asyncio.to_thread(storage.get_watch_item, args[0])
    except RuntimeError as exc:
        logger.error("cmd_grafik watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    if item is None:
        await msg.reply_text(f"⚠️ <code>{html.escape(args[0])}</code> bulunamadı. <code>/durum</code> ile kontrol edin.", parse_mode="HTML")
        return

    err = await _send_chart_for_item(msg.chat_id, item, context.bot)
    if err:
        await msg.reply_text(err, parse_mode="HTML")


def _build_watchlist_markup(items: list[dict[str, Any]]) -> InlineKeyboardMarkup | None:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, item in enumerate(items, start=1):
        item_id = str(item.get("id") or "")
        if not item_id:
            continue
        icon = "▶️" if item.get("active", True) else "⏸️"
        name = str(item.get("product") or item_id)[:28]
        cur = item.get("last_checked_price_try")
        price_str = f"{float(cur):,.0f} TL" if cur is not None else "—"
        rows.append([
            InlineKeyboardButton(
                text=f"{icon} {idx}. {name} ({price_str})",
                callback_data=_cb("act:view", item_id),
            )
        ])
    if not rows:
        return None
    return InlineKeyboardMarkup(rows)


def _build_item_detail_view(item: dict[str, Any]) -> tuple[str, InlineKeyboardMarkup]:
    item_id = str(item.get("id") or "")
    name = html.escape(str(item.get("product") or item_id))
    active = bool(item.get("active", True))
    cur = item.get("last_checked_price_try")
    target = item.get("target_price_try")
    url = str(item.get("trusted_url") or item.get("url") or "").strip()
    status = html.escape(str(item.get("status") or "izleniyor"))
    cur_s = f"{float(cur):,.2f} TL" if cur is not None else "Henüz taranmadı"
    tgt_s = f"{float(target):,.2f} TL" if target is not None else "Belirtilmedi"
    freq_min = item.get("check_interval_minutes")
    if freq_min == 30:
        freq_s = "🔥 30 dk (Acil)"
    elif freq_min == 60:
        freq_s = "🕒 1 saat"
    else:
        freq_s = "🗓️ 6 saat (Normal)"
    text = (
        f"📦 <b>{name}</b>\n"
        f"• <b>Durum:</b> {'▶️ Aktif' if active else '⏸️ Duraklatıldı'} (<i>{status}</i>)\n"
        f"• <b>Tarama Sıklığı:</b> {freq_s}\n"
        f"• <b>Güncel Fiyat:</b> {cur_s}\n"
        f"• <b>Hedef Fiyat:</b> {tgt_s}\n"
        f"• <b>ID:</b> <code>{html.escape(item_id)}</code>"
    )
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("📈 Grafik", callback_data=_cb("act:chart", item_id)),
            InlineKeyboardButton("🎯 Hedef Değiştir", callback_data=_cb("act:tmenu", item_id)),
        ],
        [
            InlineKeyboardButton("⏱️ Tarama Sıklığı", callback_data=_cb("act:freq", item_id)),
            InlineKeyboardButton(
                "⏸️ Duraklat" if active else "▶️ Başlat",
                callback_data=_cb("act:toggle", item_id),
            ),
        ],
        [
            InlineKeyboardButton("🗑️ Sil", callback_data=_cb("act:dask", item_id)),
        ],
    ]
    if url:
        rows.append([InlineKeyboardButton("🛒 Mağazaya Git", url=url)])
    rows.append([InlineKeyboardButton("⬅️ Tüm Listeye Dön", callback_data="act:list")])
    return text, InlineKeyboardMarkup(rows)


async def cmd_durum(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    try:
        data = await asyncio.to_thread(storage.load_watchlist)
    except RuntimeError as exc:
        logger.error("cmd_durum watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    items = data.get("watchlist", [])
    summary = telegram_notifier.format_status_summary(items)
    if items:
        summary += "\n\n👇 <i>Yönetmek istediğiniz ürüne dokunun:</i>"
    await msg.reply_text(
        summary,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=_build_watchlist_markup(items),
    )


def _is_quiet_hours(quiet_spec: str, now_tr: datetime | None = None) -> bool:
    """QUIET_HOURS (örn: '23:00-08:00') içinde olup olmadığını Europe/Istanbul saatine göre kontrol eder."""
    spec = (quiet_spec or "").strip()
    if not spec or "-" not in spec:
        return False
    try:
        start_str, end_str = [p.strip() for p in spec.split("-", 1)]
        sh, sm = [int(x) for x in start_str.split(":")]
        eh, em = [int(x) for x in end_str.split(":")]
        start_t = dt_time(sh, sm)
        end_t = dt_time(eh, em)
    except Exception as exc:
        logger.warning("Geçersiz QUIET_HOURS formatı (%r): %s", quiet_spec, exc)
        return False

    cur = (now_tr or datetime.now(ZoneInfo("Europe/Istanbul"))).time()
    if start_t <= end_t:
        return start_t <= cur < end_t
    # Gece yarısını aşan aralık (örn: 23:00 - 08:00)
    return cur >= start_t or cur < end_t


async def flush_pending_alerts(bot: Any, chat_id: str) -> int:
    """Sessiz saatlerde biriken alarmları sabah toplu gönderir."""
    if not chat_id:
        return 0
    pending = await asyncio.to_thread(storage.load_pending_alerts)
    if not pending:
        return 0

    sent = 0
    failed: list[dict[str, Any]] = []
    for idx, alert in enumerate(pending):
        if not isinstance(alert, dict) or not isinstance(alert.get("text"), str) or not alert["text"].strip():
            logger.warning("Bozuk bekleyen alarm kaydı atlandı: %r", alert)
            await asyncio.to_thread(storage.save_pending_alerts, failed + pending[idx + 1 :])
            continue
        try:
            await telegram_notifier.send_telegram_alert(
                bot=bot,
                chat_id=chat_id,
                text=alert["text"],
                url=alert.get("url"),
                buttons=alert.get("buttons"),
            )
            sent += 1
            await asyncio.to_thread(storage.save_pending_alerts, failed + pending[idx + 1 :])
            await asyncio.sleep(0.35)
        except Exception as exc:
            logger.warning("Bekleyen alarm gönderilemedi (kuyrukta tutuluyor): %s", exc)
            failed.append(alert)
    return sent


def _is_urgent_due(item: dict[str, Any], now_utc: datetime) -> bool:
    freq_min = item.get("check_interval_minutes")
    if not isinstance(freq_min, (int, float)) or freq_min <= 0 or freq_min >= 360:
        return False
    last_raw = item.get("last_checked_at")
    if not last_raw:
        return True
    try:
        last_dt = datetime.fromisoformat(str(last_raw))
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        return (now_utc - last_dt) >= timedelta(minutes=max(1, int(freq_min) - 2))
    except Exception as exc:
        logger.warning("Acil tarama tarih ayrıştırma hatası (%r): %s", last_raw, exc)
        return True


async def run_scan_cycle(
    bot: Any,
    chat_id: str,
    cooldown_hours: int = 24,
    quiet_hours: str = "",
    respect_quiet_hours: bool = False,
    only_urgent: bool = False,
) -> dict[str, Any]:
    """
    watchlist.json içindeki aktif ürünleri (veya only_urgent=True ise vadesi gelen acil ürünleri) tarar.
    """
    if _scan_lock.locked():
        return {"skipped": True, "scanned": 0, "alerts_sent": 0, "alerts_queued": 0, "errors": 0, "elapsed_sec": 0.0}

    async with _scan_lock:
        data = await asyncio.to_thread(storage.load_watchlist)
        watchlist: list[dict[str, Any]] = data.get("watchlist", [])
        now_utc = datetime.now(timezone.utc)

        if only_urgent:
            target_list = [
                item for item in watchlist
                if item.get("active", True) and _is_urgent_due(item, now_utc)
            ]
            if not target_list:
                return {"scanned": 0, "alerts_sent": 0, "alerts_queued": 0, "errors": 0, "fake_filtered": 0}
        else:
            target_list = watchlist

        scanned = 0
        alerts_sent = 0
        alerts_queued = 0
        errors = 0
        fake_filtered = 0
        updates_by_id: dict[str, dict[str, Any]] = {}
        in_quiet = respect_quiet_hours and _is_quiet_hours(quiet_hours)

        if not in_quiet and chat_id:
            await flush_pending_alerts(bot, chat_id)

        try:
            fetched_results = await price_fetcher.fetch_all_active(target_list)
        except Exception as exc:
            logger.exception("Toplu fiyat çekimi sırasında beklenmeyen hata: %s", exc)
            fetched_results = []
        fetched_by_id = {str(r.get("id") or ""): r for r in fetched_results if r.get("id")}

        for item in target_list:
            if not item.get("active", True):
                continue

            item_id = str(item.get("id") or "")
            product_label = str(item.get("product") or item.get("id") or "Ürün")
            scanned += 1
            url = str(item.get("trusted_url") or item.get("url") or "").strip()
            if not url:
                errors += 1
                if item_id:
                    updates_by_id[item_id] = {"status": "hata: link eksik"}
                continue

            fetched = fetched_by_id.get(item_id) or {"ok": False, "error": "tarama sonucu bulunamadı"}
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

            if not fetched.get("ok"):
                errors += 1
                err_msg = str(fetched.get("error") or "bilinmeyen hata")[:60]
                prev_errs = int(item.get("consecutive_errors") or 0)
                new_errs = prev_errs + 1
                if item_id:
                    updates_by_id[item_id] = {
                        "status": f"hata ({new_errs}x): {err_msg}",
                        "last_checked_at": now_iso,
                        "consecutive_errors": new_errs,
                    }
                logger.warning("Fiyat çekilemedi [%s] (%dx): %s", item.get("id"), new_errs, err_msg)

                # Üst üste 3 taramada okunamazsa kullanıcıya uyarı gönder (her 3 hatada bir)
                if chat_id and new_errs >= 3 and new_errs % 3 == 0 and not in_quiet:
                    try:
                        await bot.send_message(
                            chat_id=chat_id,
                            text=(
                                f"⚠️ <b>{html.escape(product_label)}</b> {new_errs} taramadır okunamıyor, "
                                f"linki veya site erişimini kontrol edin.\n"
                                f"• <b>Son Hata:</b> <code>{html.escape(err_msg)}</code>"
                            ),
                            parse_mode="HTML",
                        )
                    except Exception as exc:
                        logger.warning("Hata uyarısı gönderilemedi: %s", exc)
                continue

            if fetched.get("out_of_stock") or fetched.get("in_stock") is False or fetched.get("price_try") is None:
                if item_id:
                    updates_by_id[item_id] = {
                        "status": "stok dışı",
                        "last_checked_at": now_iso,
                        "consecutive_errors": 0,
                    }
                continue

            price_try = float(fetched["price_try"])
            shipping_try = _to_float_or_none(fetched.get("shipping_try"))
            if shipping_try is not None and shipping_try > 0:
                effective_price_try = round(price_try + shipping_try, 2)
            else:
                effective_price_try = price_try
            list_price_try = _to_float_or_none(fetched.get("list_price_try"))
            if list_price_try is not None and list_price_try <= effective_price_try:
                list_price_try = None
            fetched_for_eval = dict(fetched)
            fetched_for_eval["list_price_try"] = list_price_try
            store = str(fetched.get("store") or "Bilinmiyor").strip()
            product_name = str(item.get("product") or fetched.get("title") or item.get("id") or "Ürün")

            try:
                await asyncio.to_thread(
                    storage.append_history_row,
                    product=product_name,
                    store=store,
                    price_try=effective_price_try,
                    list_price_try=list_price_try,
                    store_url=url,
                    source_type="daily_bot",
                    shipping_try=shipping_try,
                )

                ext_history = fetched.get("external_history")
                if isinstance(ext_history, list) and ext_history:
                    try:
                        await asyncio.to_thread(
                            storage.save_external_history,
                            product=product_name,
                            source=store,
                            points=ext_history,
                        )
                    except Exception as exc:
                        logger.warning("Dış site fiyat geçmişi kaydedilemedi [%s]: %s", product_name, exc)

                stats_12m = await asyncio.to_thread(storage.get_12m_percentile, product_name, effective_price_try)
                stats_12m["days"] = stats_12m.get("days_of_data", 0)

                eval_item = item
                if item_id:
                    latest_item = await asyncio.to_thread(storage.get_watch_item, item_id)
                    if latest_item is None or not latest_item.get("active", True):
                        continue
                    eval_item = latest_item

                eval_result = alert_evaluator.evaluate_item(
                    item=eval_item,
                    fetched=fetched_for_eval,
                    stats_12m=stats_12m,
                    cooldown_hours=cooldown_hours,
                    price_try=effective_price_try,
                    shipping_try=shipping_try,
                )

                item_update: dict[str, Any] = {
                    "last_checked_price_try": effective_price_try,
                    "last_shipping_try": shipping_try,
                    "last_checked_at": now_iso,
                    "consecutive_errors": 0,
                }
                if list_price_try is not None:
                    item_update["last_list_price_try"] = list_price_try

                def _upsert_pending_alert(target_item_id: str, entry: dict[str, Any]) -> None:
                    pending = storage.load_pending_alerts()
                    if target_item_id:
                        pending = [
                            p for p in pending
                            if not (isinstance(p, dict) and p.get("item_id") == target_item_id)
                        ]
                    pending.append(entry)
                    storage.save_pending_alerts(pending)

                if eval_result.get("should_alert"):
                    text, buttons = telegram_notifier.format_price_alert_message(
                        item=eval_item,
                        fetched=fetched,
                        eval_result=eval_result,
                    )
                    if in_quiet:
                        if chat_id:
                            await asyncio.to_thread(
                                _upsert_pending_alert,
                                item_id,
                                {"item_id": item_id, "text": text, "url": url, "buttons": buttons},
                            )
                            alerts_queued += 1
                        item_update["status"] = "alarm bekliyor (sessiz saat)"
                        item_update["last_alert_at"] = now_iso
                        item_update["last_alert_price"] = effective_price_try
                    else:
                        if chat_id:
                            try:
                                await telegram_notifier.send_telegram_alert(
                                    bot=bot,
                                    chat_id=chat_id,
                                    text=text,
                                    url=url,
                                    buttons=buttons,
                                )
                                alerts_sent += 1
                                item_update["status"] = f"alarm ({eval_result.get('trigger_type')})"
                                item_update["last_alert_at"] = now_iso
                                item_update["last_alert_price"] = effective_price_try
                            except Exception as exc:
                                logger.warning("Alarm gönderilemedi (kuyruğa alındı): %s", exc)
                                await asyncio.to_thread(
                                    _upsert_pending_alert,
                                    item_id,
                                    {"item_id": item_id, "text": text, "url": url, "buttons": buttons},
                                )
                                alerts_queued += 1
                                item_update["status"] = "alarm bekliyor (gönderim hatası)"
                                item_update["last_alert_at"] = now_iso
                                item_update["last_alert_price"] = effective_price_try
                        else:
                            item_update["status"] = f"alarm ({eval_result.get('trigger_type')})"
                elif eval_result.get("is_fake_discount"):
                    fake_filtered += 1
                    item_update["status"] = "sahte indirim elendi"
                elif eval_result.get("cooldown_blocked"):
                    item_update["status"] = "izleniyor (cooldown)"
                else:
                    item_update["status"] = "izleniyor"

                if item_id:
                    updates_by_id[item_id] = item_update
            except RuntimeError:
                raise
            except Exception as item_exc:
                logger.warning("Ürün tarama/kayıt hatası (%s): %s", item_id, item_exc)
                errors += 1
                continue

            await asyncio.sleep(0.5)

        await asyncio.to_thread(storage.update_watch_items_status, updates_by_id)

        # Sepet / Sistem Toplama toplam tutar düşüş alarmları
        try:
            refreshed = await asyncio.to_thread(storage.load_watchlist)
            refreshed_items = refreshed.get("watchlist", [])
            bundle_alerts = await asyncio.to_thread(
                bundle_manager.evaluate_bundle_drop_alerts,
                refreshed_items,
            )
            quiet_now = bool(respect_quiet_hours and _is_quiet_hours(os.getenv("QUIET_HOURS", "")))
            if bundle_alerts and bot is not None and chat_id and not quiet_now:
                for b_alert in bundle_alerts:
                    b_html = "🎉 <b>Sepet Toplam Fiyat Düşüşü!</b>\n\n" + bundle_manager.format_bundle_summary_html(
                        b_alert
                    )
                    try:
                        await bot.send_message(
                            chat_id=chat_id,
                            text=b_html,
                            parse_mode="HTML",
                            disable_web_page_preview=True,
                        )
                        alerts_sent += 1
                    except Exception as b_exc:
                        logger.warning("Sepet alarmı gönderilemedi: %s", b_exc)
        except Exception as b_eval_exc:
            logger.warning("Sepet düşüş değerlendirmesi atlandı: %s", b_eval_exc)

        return {
            "scanned": scanned,
            "alerts_sent": alerts_sent,
            "alerts_queued": alerts_queued,
            "errors": errors,
            "fake_filtered": fake_filtered,
        }


async def cmd_tara(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    if _scan_lock.locked():
        await msg.reply_text("⏳ Halihazırda devam eden bir tarama var, lütfen bitmesini bekleyin.")
        return

    try:
        data = await asyncio.to_thread(storage.load_watchlist)
    except RuntimeError as exc:
        logger.error("cmd_tara watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    active_count = sum(1 for item in data.get("watchlist", []) if item.get("active", True))
    if active_count == 0:
        await msg.reply_text("📭 Tarama yapılacak aktif ürün yok. Önce <code>/ekle</code> ile ürün ekleyin.", parse_mode="HTML")
        return

    await msg.reply_text(f"🔎 Şu an {active_count} ürün inceleniyor...")

    target_chat_id = str(update.effective_chat.id) if update.effective_chat else allowed_chat_id
    cooldown_hours = int(context.bot_data.get("cooldown_hours", 24))

    try:
        summary = await run_scan_cycle(
            bot=context.bot,
            chat_id=target_chat_id,
            cooldown_hours=cooldown_hours,
        )
    except RuntimeError as exc:
        logger.error("cmd_tara tarama watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    if summary.get("skipped"):
        await msg.reply_text("⏳ Halihazırda devam eden bir tarama var, lütfen bitmesini bekleyin.")
        return
    context.bot_data["last_scan_at"] = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%d.%m.%Y %H:%M")
    context.bot_data["last_scan_summary"] = summary

    alerts_sent = summary["alerts_sent"]
    alerts_queued = summary.get("alerts_queued", 0)
    if alerts_sent == 0 and alerts_queued == 0:
        await msg.reply_text(
            f"✅ Tarama tamamlandı ({summary['scanned']} ürün).\n"
            f"• Yeni fiyat düşüşü bulunmadı.\n"
            f"• Sahte indirim elenen: {summary['fake_filtered']} | Hata: {summary['errors']}"
        )
    elif alerts_sent == 0 and alerts_queued > 0:
        await msg.reply_text(
            f"✅ Tarama tamamlandı ({summary['scanned']} ürün).\n"
            f"• {alerts_queued} fırsat bildirimi kuyruğa alındı (gönderim hatası/sessiz saat).\n"
            f"• Sahte indirim elenen: {summary['fake_filtered']} | Hata: {summary['errors']}"
        )
    else:
        queued_note = f", {alerts_queued} bildirim kuyruğa alındı" if alerts_queued > 0 else ""
        await msg.reply_text(
            f"✅ Tarama tamamlandı: {alerts_sent} fırsat bildirimi gönderildi{queued_note} "
            f"({summary['scanned']} ürün tarandı, {summary['errors']} hata)."
        )


async def scheduled_scan_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    """JobQueue tarafından periyodik olarak çağrılan arka plan tarama görevi."""
    chat_id = str(context.bot_data.get("allowed_chat_id", "")).strip()
    if not chat_id:
        logger.warning("TELEGRAM_CHAT_ID tanımlı değil; otomatik tarama bildirimi gönderilemiyor.")
        return

    if _scan_lock.locked():
        logger.info("Önceki tarama sürdüğü için zamanlanmış tarama atlandı.")
        return

    cooldown_hours = int(context.bot_data.get("cooldown_hours", 24))
    notify_summary = bool(context.bot_data.get("notify_scan_summary", True))
    quiet_hours = str(context.bot_data.get("quiet_hours", ""))

    logger.info("Zamanlanmış fiyat taraması başlatılıyor...")
    try:
        summary = await run_scan_cycle(
            bot=context.bot,
            chat_id=chat_id,
            cooldown_hours=cooldown_hours,
            quiet_hours=quiet_hours,
            respect_quiet_hours=True,
        )
    except RuntimeError as exc:
        logger.error("Zamanlanmış tarama watchlist hatası: %s", exc)
        if chat_id:
            try:
                await context.bot.send_message(chat_id=chat_id, text=CORRUPT_WATCHLIST_MSG)
            except Exception as send_exc:
                logger.warning("Bozuk watchlist uyarısı gönderilemedi: %s", send_exc)
        return
    if summary.get("skipped"):
        logger.info("Önceki tarama sürdüğü için zamanlanmış tarama atlandı.")
        return
    context.bot_data["last_scan_at"] = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%d.%m.%Y %H:%M")
    context.bot_data["last_scan_summary"] = summary
    logger.info("Zamanlanmış tarama bitti: %s", summary)

    alerts_queued = summary.get("alerts_queued", 0)
    if notify_summary and summary["alerts_sent"] == 0 and summary["scanned"] > 0 and not _is_quiet_hours(quiet_hours):
        opportunity_text = (
            f"{alerts_queued} fırsat kuyruğa alındı"
            if alerts_queued > 0
            else "Yok"
        )
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"🕒 <b>Otomatik Tarama Özeti</b>\n"
                f"• İncelenen: {summary['scanned']} ürün\n"
                f"• Fırsat: {opportunity_text} | Hata: {summary['errors']}"
            ),
            parse_mode="HTML",
        )


async def urgent_scan_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    """30 dk / 1 saat öncelikli ürünleri kontrol eder."""
    chat_id = str(context.bot_data.get("allowed_chat_id", "")).strip()
    if not chat_id or _scan_lock.locked():
        return
    cooldown_hours = int(context.bot_data.get("cooldown_hours", 24))
    quiet_hours = str(context.bot_data.get("quiet_hours", ""))
    try:
        summary = await run_scan_cycle(
            bot=context.bot,
            chat_id=chat_id,
            cooldown_hours=cooldown_hours,
            quiet_hours=quiet_hours,
            respect_quiet_hours=True,
            only_urgent=True,
        )
    except RuntimeError as exc:
        logger.error("Acil tarama watchlist hatası: %s", exc)
        if chat_id:
            try:
                await context.bot.send_message(chat_id=chat_id, text=CORRUPT_WATCHLIST_MSG)
            except Exception as send_exc:
                logger.warning("Bozuk watchlist uyarısı gönderilemedi: %s", send_exc)
        return
    if summary.get("skipped"):
        return
    if summary.get("scanned", 0) > 0:
        context.bot_data["last_scan_at"] = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%d.%m.%Y %H:%M (Acil)")
        context.bot_data["last_scan_summary"] = summary
        logger.info("Acil (30dk/1s) tarama bitti: %s", summary)


async def flush_quiet_queue_callback(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sessiz saatler bittiğinde biriken alarmları sabah topluca gönderir."""
    chat_id = str(context.bot_data.get("allowed_chat_id", "")).strip()
    quiet_hours = str(context.bot_data.get("quiet_hours", ""))
    if not chat_id or _is_quiet_hours(quiet_hours) or _scan_lock.locked():
        return
    async with _scan_lock:
        await flush_pending_alerts(context.bot, chat_id)


async def cmd_sistem_durumu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return
    msg = update.effective_message
    if msg is None:
        return

    try:
        items = (await asyncio.to_thread(storage.load_watchlist)).get("watchlist", [])
    except RuntimeError as exc:
        logger.error("cmd_sistem_durumu watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    active_cnt = sum(1 for x in items if x.get("active", True))
    paused_cnt = len(items) - active_cnt
    err_items = [x for x in items if int(x.get("consecutive_errors") or 0) > 0]

    last_scan = context.bot_data.get("last_scan_at") or "Henüz yapılmadı"
    last_sum = context.bot_data.get("last_scan_summary")
    sum_line = (
        f"{last_sum.get('scanned', 0)} ürün, {last_sum.get('alerts_sent', 0)} alarm, {last_sum.get('errors', 0)} hata"
        if isinstance(last_sum, dict)
        else "—"
    )

    next_run_str = "Bilinmiyor"
    if context.job_queue is not None:
        jobs = context.job_queue.get_jobs_by_name("periodic_price_scan")
        if jobs and jobs[0].next_t is not None:
            tr_next = jobs[0].next_t.astimezone(ZoneInfo("Europe/Istanbul"))
            diff = tr_next - datetime.now(ZoneInfo("Europe/Istanbul"))
            mins = max(0, int(diff.total_seconds() // 60))
            next_run_str = f"{tr_next.strftime('%H:%M')} (~{mins // 60}s {mins % 60}dk)"

    quiet = html.escape(str(context.bot_data.get("quiet_hours") or "Kapalı"))
    proxy = "Açık" if os.getenv("PROXY_URL", "").strip() else "Kapalı"
    lock_note = (
        "Kapalı (TELEGRAM_CHAT_ID boş — tüm mesajlar reddediliyor)"
        if not allowed_chat_id
        else f"Aktif (<code>{html.escape(str(allowed_chat_id))}</code>)"
    )

    lines = [
        "⚙️ <b>Sistem & Çalışma Durumu</b>",
        f"• <b>Güvenlik Kilidi:</b> {lock_note}",
        f"• <b>Ürünler:</b> {active_cnt} aktif, {paused_cnt} duraklatılmış",
        f"• <b>Son Tarama:</b> {last_scan} ({sum_line})",
        f"• <b>Sıradaki Tarama:</b> {next_run_str}",
        f"• <b>Sessiz Saatler:</b> {quiet} | <b>Proxy:</b> {proxy}",
    ]
    if err_items:
        lines.append("\n⚠️ <b>Hata Veren Ürünler:</b>")
        for x in err_items:
            lines.append(f"• {html.escape(str(x.get('product') or x.get('id')))} ({x.get('consecutive_errors')}x)")

    await msg.reply_text("\n".join(lines), parse_mode="HTML", reply_markup=_main_reply_keyboard())


async def _send_chart_for_item(chat_id: int | str, item: dict[str, Any], bot: Any) -> str | None:
    item_id = str(item.get("id") or "")
    product_title = html.escape(str(item.get("product") or item_id))
    res = await asyncio.to_thread(
        chart_generator.generate_product_chart,
        str(item.get("product") or item_id),
        item_id,
    )
    if not res.get("ok"):
        return f"📉 {html.escape(str(res.get('error')))} Önce 🔄 Şimdi Tara yapabilirsiniz."

    chart_path = res.get("path")
    has_chart = bool(chart_path and os.path.exists(str(chart_path)))
    has_metrics = all(res.get(k) is not None for k in ("current", "median", "min", "max"))

    if has_chart:
        if has_metrics:
            caption_lines = [
                f"📊 <b>{product_title}</b>",
                f"• Güncel: <b>{float(res['current']):,.0f} TL</b> | Medyan: {float(res['median']):,.0f} TL",
                f"• En Düşük: {float(res['min']):,.0f} TL | En Yüksek: {float(res['max']):,.0f} TL",
                f"• Veri Sayısı: {int(res.get('days') or 0)} gün",
            ]
            ext_days = int(res.get("ext_days") or 0)
            ext_diff_pct = res.get("ext_diff_pct")
            if ext_days > 0 and ext_diff_pct is not None:
                try:
                    diff_val = float(ext_diff_pct)
                    sign = "+" if diff_val > 0 else ""
                    caption_lines.append(f"• Dış Site Kıyaslaması: %{sign}{diff_val:.1f} ({ext_days} günlük veri)")
                except (TypeError, ValueError):
                    pass

            list_price = res.get("list_price_try")
            if list_price is not None:
                try:
                    caption_lines.append(f"• Liste Fiyatı Çizgisi: {float(list_price):,.0f} TL")
                except (TypeError, ValueError):
                    caption_lines.append("• Liste Fiyatı Çizgisi: Grafikte gösterildi")
            elif res.get("has_list_price"):
                caption_lines.append("• Liste Fiyatı Çizgisi: Grafikte gösterildi")
            chart_caption = "\n".join(caption_lines)
        else:
            chart_caption = f"📊 <b>{product_title}</b>"

        with open(chart_path, "rb") as photo_file:
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo_file,
                caption=chart_caption,
                parse_mode="HTML",
            )

    ext_snapshot_path = res.get("ext_snapshot_path")
    if ext_snapshot_path and os.path.exists(str(ext_snapshot_path)):
        snap_caption = (
            "🌐 Dış Sitenin Kendi Hazır Grafiği (Karşılaştırma)"
            if has_chart
            else f"🌐 <b>{product_title}</b>\nDış Sitenin Kendi Hazır Grafiği"
        )
        with open(ext_snapshot_path, "rb") as snap_file:
            await bot.send_photo(
                chat_id=chat_id,
                photo=snap_file,
                caption=snap_caption,
                parse_mode="HTML",
            )
    return None


async def wizard_add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None:
        return ConversationHandler.END
    if context.args:
        await cmd_ekle(update, context)
        return ConversationHandler.END
    await msg.reply_text(
        "➕ <b>Akıllı Ürün Ekleme Sihirbazı</b>\n"
        "Takip etmek istediğiniz ürünün <b>Akakçe veya mağaza linkini</b> yapıştırın.\n"
        "<i>(İptal için /iptal yazabilirsiniz)</i>",
        parse_mode="HTML",
    )
    return ADD_WAIT_URL


async def wizard_add_receive_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return ADD_WAIT_URL
    url = msg.text.strip()
    ok_url, url_err = await asyncio.to_thread(validate_public_http_url, url)
    if not ok_url:
        await msg.reply_text(
            f"⚠️ Geçersiz URL: {html.escape(url_err)} (veya /iptal)",
            parse_mode="HTML",
        )
        return ADD_WAIT_URL

    wait_msg = await msg.reply_text("🔎 Ürün adı ve güncel canlı fiyat kontrol ediliyor...")
    try:
        fetched = await price_fetcher.fetch_product_price(url)
    except Exception as exc:
        logger.warning("wizard_add_receive_url fiyat çekme hatası [%s]: %s", url, exc)
        fetched = {"ok": False}

    title = str(fetched.get("title") or "").strip() if fetched.get("ok") else ""
    cur_price = _to_float_or_none(fetched.get("price_try")) if fetched.get("ok") else None
    ship_price = _to_float_or_none(fetched.get("shipping_try")) if fetched.get("ok") else None
    raw_shipping_note = str(fetched.get("shipping_note") or "").strip() if fetched.get("ok") else ""
    ship_note = ""
    if cur_price is not None and cur_price > 0:
        if ship_price is not None and ship_price > 0:
            cur_price = round(cur_price + ship_price, 2)
            ship_note = f" (+{ship_price:,.2f} TL kargo dahil)"
        elif ship_price == 0:
            ship_note = " (Ücretsiz Kargo)"
        elif raw_shipping_note:
            ship_note = f" ({html.escape(raw_shipping_note)})"

    context.user_data["add_url"] = url
    context.user_data["add_title"] = title
    context.user_data["add_cur_price"] = cur_price

    if cur_price is not None and cur_price > 0:
        p5 = max(1, round(cur_price * 0.95))
        p10 = max(1, round(cur_price * 0.90))
        p15 = max(1, round(cur_price * 0.85))
        kb: InlineKeyboardMarkup | None = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"-%5 ({p5:,} TL)".replace(",", "."), callback_data=f"wiz:pct:{p5}"),
                InlineKeyboardButton(f"-%10 ({p10:,} TL)".replace(",", "."), callback_data=f"wiz:pct:{p10}"),
                InlineKeyboardButton(f"-%15 ({p15:,} TL)".replace(",", "."), callback_data=f"wiz:pct:{p15}"),
            ],
            [InlineKeyboardButton("❌ İptal", callback_data="wiz:cancel")],
        ])
        reply_text = (
            f"✅ <b>Ürün Bulundu</b>\n"
            f"• <b>Ad:</b> {html.escape(title or 'Ürün')}\n"
            f"• <b>Güncel Fiyat:</b> {cur_price:,.2f} TL{ship_note}\n\n"
            "🎯 Hedef fiyatı aşağıdan seçin <b>veya doğrudan sayı olarak yazın</b> (örn: <code>19500</code>):"
        )
    else:
        kb = None
        reply_text = (
            "⚠️ Güncel fiyat otomatik okunamadı ama link kaydedilebilir.\n"
            "🎯 Lütfen <b>hedef fiyatı sayı olarak yazın</b> (örn: <code>19500</code>, iptal için /iptal):"
        )

    try:
        await wait_msg.edit_text(reply_text, parse_mode="HTML", reply_markup=kb)
    except Exception as exc:
        logger.debug("wizard_add_receive_url wait_msg.edit_text başarısız (%s), reply_text fallback kullanılıyor.", exc)
        await msg.reply_text(reply_text, parse_mode="HTML", reply_markup=kb)
    return ADD_WAIT_TARGET


async def wizard_add_receive_target(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return ADD_WAIT_TARGET
    target_price = price_fetcher.parse_turkish_price(msg.text)
    if target_price is None or target_price <= 0:
        await msg.reply_text("⚠️ Geçerli bir fiyat yazın (örn: <code>19500</code>) veya /iptal deyin.", parse_mode="HTML")
        return ADD_WAIT_TARGET
    url = str(context.user_data.pop("add_url", ""))
    title = str(context.user_data.pop("add_title", ""))
    context.user_data.pop("add_cur_price", None)
    try:
        created = await asyncio.to_thread(
            storage.add_watch_item,
            url=url,
            target_price=target_price,
            product_name=title,
        )
    except ValueError as exc:
        await msg.reply_text(
            f"⚠️ Ürün eklenemedi: {html.escape(str(exc))}",
            parse_mode="HTML",
            reply_markup=_main_reply_keyboard(),
        )
        return ConversationHandler.END
    except RuntimeError as exc:
        logger.error("wizard_add_receive_target watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG, reply_markup=_main_reply_keyboard())
        return ConversationHandler.END
    await msg.reply_text(
        f"✅ <b>Takip Listesine Eklendi</b>\n"
        f"• <b>Ürün:</b> {html.escape(str(created['product']))}\n"
        f"• <b>Hedef:</b> {created['target_price_try']:,.2f} TL",
        parse_mode="HTML",
        reply_markup=_main_reply_keyboard(),
    )
    return ConversationHandler.END


async def wizard_target_receive_val(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return TARGET_WAIT_VAL
    new_target = price_fetcher.parse_turkish_price(msg.text)
    if new_target is None or new_target <= 0:
        await msg.reply_text("⚠️ Geçerli bir sayı yazın (örn: <code>19500</code>) veya /iptal deyin.", parse_mode="HTML")
        return TARGET_WAIT_VAL
    item_id = str(context.user_data.pop("edit_target_id", ""))
    try:
        updated = await asyncio.to_thread(storage.update_target_price, item_id, new_target)
    except RuntimeError as exc:
        logger.error("wizard_target_receive_val watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG, reply_markup=_main_reply_keyboard())
        return ConversationHandler.END
    if updated is None:
        await msg.reply_text("⚠️ Ürün bulunamadı.", reply_markup=_main_reply_keyboard())
        return ConversationHandler.END
    text, markup = _build_item_detail_view(updated)
    await msg.reply_text(f"🎯 Hedef güncellendi!\n\n{text}", parse_mode="HTML", reply_markup=markup)
    return ConversationHandler.END


async def wizard_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    context.user_data.clear()
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    markup = _main_reply_keyboard() if _is_authorized(update, allowed_chat_id) else None
    if update.effective_message:
        await update.effective_message.reply_text("❌ İşlem iptal edildi.", reply_markup=markup)
    return ConversationHandler.END


def _is_valid_gemini_key_format(raw_key: str) -> bool:
    key = (raw_key or "").strip()
    return len(key) >= 20 and not any(ch.isspace() for ch in key)


async def _try_delete_message(update: Update) -> None:
    msg = getattr(update, "message", None)
    if msg is None:
        return
    try:
        await msg.delete()
    except Exception:
        pass


def _resolve_search_config(actor_id: str) -> tuple[dict[str, str] | None, str]:
    """Kullanıcıya özel veya global .env web arama API yapılandırmasını çözer."""
    clean_actor = (actor_id or "").strip()
    if clean_actor:
        user_cfg = storage.get_user_search_config(clean_actor)
        if user_cfg:
            return user_cfg, f"user:{clean_actor}"

    serper_key = os.environ.get("SERPER_API_KEY", "").strip()
    if serper_key:
        return {"provider": "serper", "api_key": serper_key, "cx": ""}, "global"

    gcse_key = os.environ.get("GOOGLE_SEARCH_API_KEY", "").strip()
    gcse_cx = os.environ.get("GOOGLE_SEARCH_CX", "").strip()
    if gcse_key and gcse_cx:
        return {"provider": "google_cse", "api_key": gcse_key, "cx": gcse_cx}, "global"

    return None, "global"


def _format_search_quota_line(
    search_config: dict[str, str] | None,
    search_res: dict[str, Any] | None,
    usage_info: dict[str, Any] | None,
) -> str:
    """Analiz özeti sonunda gösterilecek kalan ücretsiz arama hakkı satırını üretir."""
    if not search_config:
        return "Arama API: Bağlı değil (isteğe bağlı /searchkey ile eklenebilir)"

    provider = search_config.get("provider", "")
    if provider == "serper":
        remaining_credits = search_res.get("remaining_credits") if isinstance(search_res, dict) else None
        if remaining_credits is not None:
            return f"Serper.dev Kalan Kredi: {remaining_credits}"
        if isinstance(usage_info, dict) and usage_info.get("used_today") is not None:
            return f"Serper.dev Bugün Kullanılan Sorgu: {usage_info['used_today']}"
        return "Serper.dev Arama API aktif"

    if provider == "google_cse":
        used_today = int((usage_info or {}).get("used_today") or 0)
        daily_limit = int((usage_info or {}).get("daily_limit") or 100)
        remaining_today = (
            int(usage_info["remaining_today"])
            if isinstance(usage_info, dict) and usage_info.get("remaining_today") is not None
            else max(0, daily_limit - used_today)
        )
        return f"Google Search Günlük Kalan: ~{remaining_today}/{daily_limit} (Bugün kullanılan: {used_today})"

    return "Arama API: Bağlı değil (isteğe bağlı /searchkey ile eklenebilir)"


def _format_analiz_summary(query: str, result: dict[str, Any], quota_line: str = "") -> str:
    payload = result.get("data") if isinstance(result.get("data"), dict) else result
    lines = [f"✅ <b>Analiz Tamamlandı</b>", f"• <b>Sorgu:</b> {html.escape(query[:200])}"]
    summary_text = str(
        payload.get("summary_text") or payload.get("summary") or payload.get("overview") or ""
    ).strip()
    if summary_text:
        lines.append(f"\n{html.escape(summary_text[:900])}")
    recommendations = payload.get("top3") or payload.get("recommendations") or payload.get("products")
    if isinstance(recommendations, list) and recommendations:
        lines.append("\n<b>Öne Çıkanlar:</b>")
        for idx, item in enumerate(recommendations[:3], start=1):
            if isinstance(item, dict):
                name = html.escape(str(item.get("name") or item.get("model") or item.get("title") or f"Öneri {idx}"))
                price = item.get("price_text") or item.get("price_try") or item.get("price")
                price_str = f" — {price} TL" if isinstance(price, (int, float)) else (f" — {price}" if price is not None and str(price).strip() else "")
                lines.append(f"{idx}. <b>{name}</b>{html.escape(price_str)}")
    lines.append("\n📄 Detaylı karşılaştırma ve skorlar ekteki HTML raporundadır.")
    if quota_line:
        lines.append(f"\n📊 <b>Kalan Ücretsiz Hak:</b> {html.escape(quota_line)}")
    return "\n".join(lines)


def _collect_candidate_urls(analysis_data: dict[str, Any], already_checked: dict[str, Any]) -> list[str]:
    """Extract unique direct product URLs from top3 and models excluding search/already-checked URLs."""
    urls: list[str] = []
    seen: set[str] = set(already_checked.keys())
    for section_key in ("top3", "models"):
        section = analysis_data.get(section_key)
        if not isinstance(section, list):
            continue
        for entry in section:
            if not isinstance(entry, dict):
                continue
            raw_url = str(
                entry.get("store_url")
                or entry.get("url")
                or entry.get("product_url")
                or entry.get("link")
                or ""
            ).strip()
            if not raw_url or raw_url in seen:
                continue
            if live_verifier.is_search_url(raw_url):
                continue
            seen.add(raw_url)
            urls.append(raw_url)
    return urls


async def _run_analiz_flow(
    msg: Any,
    query: str,
    api_key: str,
    profile: dict[str, Any] | None = None,
    user_answers: str | None = None,
    budget_info: dict[str, Any] | None = None,
    actor_id: str = "",
) -> None:
    # Aşama 1: Profil, bütçe, web arama API'si ve tohum URL'lerin canlı taranması
    await msg.reply_text(
        f"⏳ <b>[1/3] Kategori profili, arama API ve varsa ürün linkleri canlı taranıyor...</b>\n"
        f"<i>Sorgu:</i> {html.escape(query[:200])}",
        parse_mode="HTML",
    )
    if profile is None:
        profile = await asyncio.to_thread(profile_loader.select_profile_for_query, query)
    if budget_info is None:
        budget_info = profile_loader.extract_budget_from_query(query)

    search_config, usage_scope = await asyncio.to_thread(_resolve_search_config, actor_id)
    search_res: dict[str, Any] | None = None
    usage_info: dict[str, Any] | None = None
    try:
        if search_config:
            search_res = await web_search.search_with_free_fallback(
                query,
                provider=search_config["provider"],
                api_key=search_config["api_key"],
                cx=search_config.get("cx", ""),
            )
            if (
                isinstance(search_res, dict)
                and search_res.get("provider") == search_config["provider"]
                and int(search_res.get("queries_used") or 0) > 0
            ):
                usage_info = await asyncio.to_thread(
                    storage.record_search_usage,
                    search_config["provider"],
                    int(search_res["queries_used"]),
                    usage_scope,
                )
        else:
            search_res = await web_search.search_with_free_fallback(query)
    except Exception as exc:
        logger.warning("Web arama API çağrısı hatası (yoksayıldı): %s", exc)

    seed_urls = live_verifier.extract_urls_from_text(query)
    search_urls = (
        [str(u).strip() for u in (search_res.get("candidate_urls") or []) if str(u).strip()]
        if isinstance(search_res, dict)
        else []
    )
    combined_seed_urls = list(dict.fromkeys([*seed_urls, *search_urls]))[:5]
    live_seed_results: dict[str, dict[str, Any]] = {}
    if combined_seed_urls:
        try:
            live_seed_results = await live_verifier.verify_candidates_live(combined_seed_urls)
        except Exception as exc:
            logger.warning("Tohum URL canlı doğrulama hatası (yoksayıldı): %s", exc)

    # Aşama 2: Gemini + Google Search ile araştırma
    await msg.reply_text(
        "🤖 <b>[2/3] Gemini + Google Search ile modeller, şikayetler ve TCO araştırılıyor...</b>",
        parse_mode="HTML",
    )
    model = os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview").strip() or "gemini-3-flash-preview"
    try:
        result = await ai_analyst.analyze_product_with_gemini(
            query,
            api_key,
            model=model,
            profile=profile,
            user_answers=user_answers,
            budget_info=budget_info,
            live_seed_results=live_seed_results or None,
            search_results=search_res,
        )
    except Exception as exc:
        logger.exception("Gemini analiz çağrısı beklenmeyen hata: %s", exc)
        await msg.reply_text("⚠️ Analiz sırasında beklenmeyen bir hata oluştu. Lütfen tekrar deneyin.")
        return

    if not isinstance(result, dict) or not result.get("ok"):
        if isinstance(result, dict) and result.get("invalid_key"):
            await msg.reply_text(
                "🔑 <b>Gemini API anahtarınız geçersiz veya yetkisiz.</b>\n"
                "Lütfen anahtarınızı kontrol edip <code>/apikey &lt;yeni_anahtar&gt;</code> ile güncelleyin "
                "veya <code>/apikey_sil</code> ile silin.",
                parse_mode="HTML",
            )
            return
        err_msg = html.escape(str((result or {}).get("error") or "Bilinmeyen hata"))[:300]
        await msg.reply_text(
            f"⚠️ Analiz tamamlanamadı: <code>{err_msg}</code>",
            parse_mode="HTML",
        )
        return

    analysis_data = result.get("data") if isinstance(result.get("data"), dict) else result

    # Aşama 3: Aday ürün linklerinin canlı doğrulanması, puanlama ve bütçe/stretch denetimi
    await msg.reply_text(
        "🛡️ <b>[3/3] Aday ürün linkleri canlı doğrulanıyor, puanlanıyor ve denetleniyor...</b>",
        parse_mode="HTML",
    )
    all_live_results: dict[str, dict[str, Any]] = dict(live_seed_results)
    candidate_urls = _collect_candidate_urls(analysis_data, all_live_results)
    if candidate_urls:
        try:
            verified = await live_verifier.verify_candidates_live(candidate_urls)
            if isinstance(verified, dict):
                all_live_results.update(verified)
        except Exception as exc:
            logger.warning("Aday URL canlı doğrulama hatası (yoksayıldı): %s", exc)

    reconciled = live_verifier.reconcile_analysis_with_live_data(analysis_data, all_live_results)

    weights = profile.get("weights") if isinstance(profile, dict) else None
    if isinstance(reconciled.get("models"), list) and reconciled["models"]:
        reconciled["models"] = ai_analyst.compute_weighted_scores(reconciled["models"], weights or {})

    stretch_pct = float((profile or {}).get("stretch_budget_pct") or 20.0)
    final_data = ai_analyst.apply_budget_and_stretch(
        reconciled,
        budget_try=(budget_info or {}).get("budget_try"),
        strict_budget=bool((budget_info or {}).get("strict_budget")),
        stretch_budget_pct=stretch_pct,
    )
    if isinstance(final_data, dict):
        final_data.setdefault("query", query)
        if isinstance(profile, dict) and profile.get("category"):
            final_data.setdefault("category", profile["category"])
        if isinstance(profile, dict) and weights:
            final_data.setdefault("weights", weights)
        if isinstance(budget_info, dict) and budget_info.get("budget_try") is not None:
            final_data.setdefault("budget_try", budget_info["budget_try"])
            final_data.setdefault("strict_budget", bool(budget_info.get("strict_budget")))

    # Aşama 4: HTML Raporu oluştur ve Telegram'a gönder
    try:
        html_path = await asyncio.to_thread(html_exporter.build_analysis_html_report, final_data)
    except Exception as exc:
        logger.exception("HTML analiz raporu oluşturulamadı: %s", exc)
        await msg.reply_text("⚠️ Analiz tamamlandı ancak HTML raporu oluşturulurken hata oluştu.")
        return

    quota_line = _format_search_quota_line(search_config, search_res, usage_info)
    summary_html = _format_analiz_summary(query, final_data, quota_line=quota_line)
    await msg.reply_text(summary_html, parse_mode="HTML")

    try:
        with open(html_path, "rb") as doc_file:
            await msg.reply_document(
                document=doc_file,
                filename=html_path.name,
                caption=f"📊 SatınAlırken Analiz Raporu: {query[:120]}",
            )
    except Exception as exc:
        logger.exception("HTML analiz raporu gönderilemedi: %s", exc)
        await msg.reply_text("⚠️ HTML raporu oluşturuldu ancak Telegram üzerinden gönderilemedi.")


async def _prompt_intake_or_run(
    msg: Any,
    context: ContextTypes.DEFAULT_TYPE,
    query: str,
    api_key: str,
    actor_id: str = "",
) -> int:
    """Kategori profilini seçer; intake_questions varsa sorar, yoksa doğrudan analizi başlatır."""
    profile = await asyncio.to_thread(profile_loader.select_profile_for_query, query)
    budget_info = profile_loader.extract_budget_from_query(query)

    context.user_data["analiz_query"] = query
    context.user_data["analiz_profile"] = profile
    context.user_data["analiz_budget_info"] = budget_info

    questions = [
        str(q).strip()
        for q in (profile.get("intake_questions") or [])
        if str(q).strip()
    ][:3]

    if not questions:
        context.user_data.pop("analiz_query", None)
        context.user_data.pop("analiz_profile", None)
        context.user_data.pop("analiz_budget_info", None)
        await _run_analiz_flow(
            msg,
            query,
            api_key,
            profile=profile,
            user_answers=None,
            budget_info=budget_info,
            actor_id=actor_id,
        )
        return ConversationHandler.END

    category_label = html.escape(str(profile.get("category") or "Genel"))
    q_lines = [f"{idx}. {html.escape(q)}" for idx, q in enumerate(questions, start=1)]
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("⚡ Genel Değerlendir (Soruları Atla)", callback_data="analiz:skip_intake")]]
    )
    await msg.reply_text(
        f"🧭 <b>Kategori Profili:</b> <code>{category_label}</code>\n"
        f"Daha isabetli puanlama için şu soruları tek mesajda yanıtlayabilir veya atlayabilirsiniz:\n\n"
        + "\n".join(q_lines)
        + "\n\n<i>(İptal için /iptal)</i>",
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    return ANALIZ_WAIT_INTAKE


async def cmd_apikey(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None:
        return ConversationHandler.END

    actor_id = _get_actor_id(update)
    args = context.args or []
    if args:
        await _try_delete_message(update)
        raw_key = " ".join(args).strip()
        if len(args) != 1 or not _is_valid_gemini_key_format(raw_key):
            await msg.reply_text(
                "⚠️ Geçersiz API anahtarı formatı. Boşluksuz, en az 20 karakterli Gemini API anahtarınızı "
                "<code>/apikey AIza...</code> şeklinde girin.",
                parse_mode="HTML",
            )
            return ConversationHandler.END
        await asyncio.to_thread(storage.set_user_gemini_key, actor_id, raw_key)
        await msg.reply_text(
            "✅ Gemini API anahtarınız size özel olarak kaydedildi.\n"
            "<i>Güvenliğiniz için gönderdiğiniz mesaj silinmeye çalışıldı.</i>\n"
            "Artık <code>/analiz &lt;ürün/kategori&gt;</code> komutunu kullanabilirsiniz.",
            parse_mode="HTML",
        )
        return ConversationHandler.END

    context.user_data["analiz_flow_after_key"] = False
    await msg.reply_text(
        "🔑 <b>Gemini API Anahtarı Kaydetme</b>\n"
        "Lütfen kendi Gemini API anahtarınızı (örn: <code>AIza...</code>) mesaj olarak gönderin.\n"
        "• Güvenliğiniz için mesajınız otomatik olarak silinmeye çalışılacak ve anahtar yalnızca sizin hesabınıza özel saklanacaktır.\n"
        "• <i>Not: Fiyat takip komutları (/ekle, /durum vb.) API anahtarı gerektirmez.</i>\n"
        "<i>(İptal için /iptal)</i>",
        parse_mode="HTML",
    )
    return ANALIZ_WAIT_KEY


async def cmd_apikey_sil(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return
    msg = update.effective_message
    if msg is None:
        return

    actor_id = _get_actor_id(update)
    deleted = await asyncio.to_thread(storage.delete_user_gemini_key, actor_id)
    if deleted:
        await msg.reply_text("🗑️ Kayıtlı Gemini API anahtarınız silindi.")
    else:
        await msg.reply_text("ℹ️ Kayıtlı bir Gemini API anahtarınız bulunamadı.")


async def cmd_searchkey(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return
    msg = update.effective_message
    if msg is None:
        return

    actor_id = _get_actor_id(update)
    args = context.args or []
    if len(args) == 1:
        await _try_delete_message(update)
        raw_key = args[0].strip()
        if not raw_key:
            await msg.reply_text("⚠️ Serper.dev API anahtarı boş olamaz.")
            return
        try:
            await asyncio.to_thread(storage.set_user_search_config, actor_id, "serper", raw_key, "")
        except ValueError as exc:
            await msg.reply_text(f"⚠️ {html.escape(str(exc))}", parse_mode="HTML")
            return
        await msg.reply_text(
            "✅ <b>Serper.dev</b> web arama API anahtarınız size özel olarak kaydedildi.\n"
            "<i>Güvenliğiniz için gönderdiğiniz mesaj silinmeye çalışıldı.</i>",
            parse_mode="HTML",
        )
        return

    if len(args) == 2:
        await _try_delete_message(update)
        raw_key = args[0].strip()
        raw_cx = args[1].strip()
        try:
            await asyncio.to_thread(storage.set_user_search_config, actor_id, "google_cse", raw_key, raw_cx)
        except ValueError as exc:
            await msg.reply_text(f"⚠️ {html.escape(str(exc))}", parse_mode="HTML")
            return
        await msg.reply_text(
            "✅ <b>Google Custom Search</b> API anahtarınız ve CX kimliğiniz size özel olarak kaydedildi.\n"
            "<i>Güvenliğiniz için gönderdiğiniz mesaj silinmeye çalışıldı.</i>",
            parse_mode="HTML",
        )
        return

    await msg.reply_text(
        "🔎 <b>Web Arama API Anahtarı Kaydetme</b>\n\n"
        "• <b>Serper.dev</b> (2.500 ücretsiz sorgu):\n"
        "<code>/searchkey &lt;serper_api_key&gt;</code>\n\n"
        "• <b>Google Custom Search</b> (günde 100 ücretsiz sorgu):\n"
        "<code>/searchkey &lt;google_api_key&gt; &lt;cx_id&gt;</code>\n\n"
        "<i>Güvenliğiniz için gönderdiğiniz mesaj otomatik silinmeye çalışılır. Silmek için: /searchkey_sil</i>",
        parse_mode="HTML",
    )


async def cmd_searchkey_sil(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return
    msg = update.effective_message
    if msg is None:
        return

    actor_id = _get_actor_id(update)
    deleted = await asyncio.to_thread(storage.delete_user_search_config, actor_id)
    if deleted:
        await msg.reply_text("🗑️ Kayıtlı web arama API yapılandırmanız silindi.")
    else:
        await msg.reply_text("ℹ️ Kayıtlı bir web arama API yapılandırmanız bulunamadı.")


async def cmd_analiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None:
        return ConversationHandler.END

    actor_id = _get_actor_id(update)
    query = " ".join(context.args or []).strip()
    api_key = await asyncio.to_thread(storage.get_user_gemini_key, actor_id)

    if not api_key:
        if query:
            context.user_data["pending_analiz_query"] = query
        else:
            context.user_data.pop("pending_analiz_query", None)
        context.user_data["analiz_flow_after_key"] = True
        await msg.reply_text(
            "🔑 <b>Kendi Gemini API Anahtarınız Gerekli</b>\n"
            "• <code>/analiz</code> işlemi doğrudan kendi Gemini API anahtarınızla çalışır.\n"
            "• Diğer fiyat takip komutları (<code>/ekle</code>, <code>/durum</code> vb.) API anahtarı gerektirmez.\n\n"
            "Lütfen Gemini API anahtarınızı (örn: <code>AIza...</code>) mesaj olarak gönderin.\n"
            "<i>Güvenliğiniz için gönderdiğiniz mesaj silinmeye çalışılacaktır. (İptal: /iptal)</i>",
            parse_mode="HTML",
        )
        return ANALIZ_WAIT_KEY

    if not query:
        await msg.reply_text(
            "🔍 <b>Akıllı Satın Alma Analizi</b>\n"
            "Analiz edilmesini istediğiniz ürün, kategori ve bütçeyi yazın.\n"
            "Örnek: <code>15000 TL bütçeyle robot süpürge önerisi</code>\n"
            "<i>(İptal için /iptal)</i>",
            parse_mode="HTML",
        )
        return ANALIZ_WAIT_QUERY

    return await _prompt_intake_or_run(msg, context, query, api_key, actor_id=actor_id)


async def wizard_analiz_receive_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return ANALIZ_WAIT_KEY

    raw_key = msg.text.strip()
    await _try_delete_message(update)

    if not _is_valid_gemini_key_format(raw_key):
        await msg.reply_text(
            "⚠️ Geçersiz API anahtarı. Lütfen boşluksuz, en az 20 karakterli Gemini API anahtarınızı "
            "gönderin (veya /iptal yazın)."
        )
        return ANALIZ_WAIT_KEY

    actor_id = _get_actor_id(update)
    await asyncio.to_thread(storage.set_user_gemini_key, actor_id, raw_key)

    pending_query = str(context.user_data.pop("pending_analiz_query", "") or "").strip()
    continue_to_query = bool(context.user_data.pop("analiz_flow_after_key", False))

    if pending_query:
        await msg.reply_text("✅ Gemini API anahtarınız kaydedildi. Bekleyen sorgunuz için profil kontrol ediliyor...")
        return await _prompt_intake_or_run(msg, context, pending_query, raw_key, actor_id=actor_id)

    if continue_to_query:
        await msg.reply_text(
            "✅ Gemini API anahtarınız kaydedildi.\n"
            "🔍 Şimdi analiz etmek istediğiniz <b>ürün, kategori ve bütçeyi</b> yazın (iptal: /iptal):",
            parse_mode="HTML",
        )
        return ANALIZ_WAIT_QUERY

    await msg.reply_text(
        "✅ Gemini API anahtarınız güvenle kaydedildi. Artık <code>/analiz &lt;sorgu&gt;</code> kullanabilirsiniz.",
        parse_mode="HTML",
    )
    return ConversationHandler.END


async def wizard_analiz_receive_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return ANALIZ_WAIT_QUERY

    query = msg.text.strip()
    if not query:
        await msg.reply_text("⚠️ Lütfen analiz edilecek ürün/kategori/bütçeyi yazın (veya /iptal).")
        return ANALIZ_WAIT_QUERY

    actor_id = _get_actor_id(update)
    api_key = await asyncio.to_thread(storage.get_user_gemini_key, actor_id)
    if not api_key:
        context.user_data["pending_analiz_query"] = query
        context.user_data["analiz_flow_after_key"] = True
        await msg.reply_text(
            "🔑 Kayıtlı Gemini API anahtarınız bulunamadı. Lütfen anahtarınızı mesaj olarak gönderin (iptal: /iptal):"
        )
        return ANALIZ_WAIT_KEY

    return await _prompt_intake_or_run(msg, context, query, api_key, actor_id=actor_id)


async def wizard_analiz_receive_intake(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_analiz_authorized(update, context):
        await _reject_unauthorized(update)
        return ConversationHandler.END
    msg = update.effective_message
    if msg is None or not msg.text:
        return ANALIZ_WAIT_INTAKE

    user_answers = msg.text.strip()
    query = str(context.user_data.pop("analiz_query", "") or "").strip()
    profile = context.user_data.pop("analiz_profile", None)
    budget_info = context.user_data.pop("analiz_budget_info", None)
    if not query:
        await msg.reply_text("⚠️ Bekleyen analiz sorgusu bulunamadı. Lütfen /analiz ile yeniden başlatın.")
        return ConversationHandler.END

    actor_id = _get_actor_id(update)
    api_key = await asyncio.to_thread(storage.get_user_gemini_key, actor_id)
    if not api_key:
        await msg.reply_text("⚠️ Kayıtlı Gemini API anahtarı bulunamadı. Lütfen /apikey ile kaydedin.")
        return ConversationHandler.END

    await _run_analiz_flow(
        msg,
        query,
        api_key,
        profile=profile,
        user_answers=user_answers,
        budget_info=budget_info,
        actor_id=actor_id,
    )
    return ConversationHandler.END


async def wizard_analiz_skip_intake(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cb_query = update.callback_query
    if cb_query is None:
        return ConversationHandler.END
    if not _is_analiz_authorized(update, context):
        await cb_query.answer("Bu işlemi kullanma yetkiniz yok.", show_alert=True)
        return ConversationHandler.END

    await cb_query.answer()
    msg = cb_query.message
    query = str(context.user_data.pop("analiz_query", "") or "").strip()
    profile = context.user_data.pop("analiz_profile", None)
    budget_info = context.user_data.pop("analiz_budget_info", None)
    if msg is None or not query:
        return ConversationHandler.END

    actor_id = _get_actor_id(update)
    api_key = await asyncio.to_thread(storage.get_user_gemini_key, actor_id)
    if not api_key:
        await msg.reply_text("⚠️ Kayıtlı Gemini API anahtarı bulunamadı. Lütfen /apikey ile kaydedin.")
        return ConversationHandler.END

    await _run_analiz_flow(
        msg,
        query,
        api_key,
        profile=profile,
        user_answers=None,
        budget_info=budget_info,
        actor_id=actor_id,
    )
    return ConversationHandler.END


async def _safe_edit_message_text(query: Any, text: str, **kwargs: Any) -> bool:
    try:
        await query.edit_message_text(text, **kwargs)
        return True
    except BadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        logger.warning("_safe_edit_message_text BadRequest (%s), reply_text fallback deneniyor.", exc)
        if getattr(query, "message", None) is not None:
            try:
                await query.message.reply_text(text, **kwargs)
                return True
            except Exception as reply_exc:
                logger.warning("_safe_edit_message_text reply_text fallback başarısız: %s", reply_exc)
        return False


async def _reply_query(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    query: Any,
    text: str,
    **kwargs: Any,
) -> None:
    if query.message is not None:
        await query.message.reply_text(text, **kwargs)
    elif update.effective_chat is not None:
        await context.bot.send_message(chat_id=update.effective_chat.id, text=text, **kwargs)


def _resolve_gemini_key(actor_id: str) -> str:
    """Kullanıcıya özel (/apikey) veya global .env GEMINI_API_KEY değerini çözer."""
    clean_actor = (actor_id or "").strip()
    if clean_actor:
        user_key = storage.get_user_gemini_key(clean_actor)
        if user_key:
            return user_key.strip()
    return os.environ.get("GEMINI_API_KEY", "").strip()


def _store_quick_offer(context: ContextTypes.DEFAULT_TYPE, payload: dict[str, Any]) -> str:
    """Inline buton callback_data sınırı (64 byte) için kısa ömürlü teklif kaydı oluşturur."""
    store = context.bot_data.setdefault("quick_offers", {})
    if not isinstance(store, dict):
        store = {}
        context.bot_data["quick_offers"] = store
    token = uuid.uuid4().hex[:8]
    store[token] = payload
    while len(store) > 50:
        oldest_key = next(iter(store))
        store.pop(oldest_key, None)
    return token


def _build_quick_offer_keyboard(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    query_text: str,
    product_name: str,
    best_url: str = "",
) -> InlineKeyboardMarkup | None:
    token = _store_quick_offer(
        context,
        {
            "query": query_text,
            "product_name": product_name,
            "url": best_url,
        },
    )
    row: list[InlineKeyboardButton] = []
    if best_url:
        row.append(InlineKeyboardButton("🔔 En Ucuzu Takibe Al", callback_data=f"qadd:{token}"))
    if query_text:
        row.append(InlineKeyboardButton("🧠 Detaylı Analiz", callback_data=f"qanaliz:{token}"))
    if not row:
        return None
    return InlineKeyboardMarkup([row])


async def _find_offers_smart(
    query: str,
    serper_api_key: str = "",
    max_results: int = 5,
    reference_price_try: float | None = None,
) -> dict[str, Any]:
    """Serper varsa önce Google Shopping, yoksa veya boşsa API'siz doğrudan Akakçe araması yapar."""
    result: dict[str, Any] | None = None
    if serper_api_key:
        result = await shopping_finder.find_cheapest_offers(
            query=query,
            serper_api_key=serper_api_key,
            max_results=max_results,
            reference_price_try=reference_price_try,
        )
        if result.get("ok") and (result.get("offers") or result.get("fallback_links")):
            return result

    free_res = await akakce_search.search_akakce_free(query=query, max_results=max_results)
    if reference_price_try is not None and reference_price_try > 0:
        free_res["reference_price_try"] = round(float(reference_price_try), 2)
        cheapest = free_res.get("cheapest_offer")
        if isinstance(cheapest, dict) and isinstance(cheapest.get("price_try"), (int, float)):
            savings = round(float(reference_price_try) - float(cheapest["price_try"]), 2)
            free_res["savings_try"] = savings
            free_res["savings_pct"] = round((savings / float(reference_price_try)) * 100.0, 1)
    if free_res.get("ok") and free_res.get("offers"):
        return free_res
    return result if result is not None else free_res


async def handle_product_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Chate gönderilen ürün fotoğrafı/ekran görüntüsünden ürün tanır ve en ucuz fiyatları bulur."""
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None or not msg.photo:
        return

    actor_id = _get_actor_id(update)
    gemini_key = await asyncio.to_thread(_resolve_gemini_key, actor_id)
    if not gemini_key:
        await msg.reply_text(
            "🔑 Fotoğraftan ürün tanımak için Gemini API anahtarı gerekli.\n"
            "<code>/apikey &lt;GEMINI_API_KEY&gt;</code> yazarak anahtarınızı ekleyebilirsiniz.",
            parse_mode="HTML",
        )
        return

    status_msg = await msg.reply_text("🔍 <b>Fotoğraf inceleniyor...</b>", parse_mode="HTML")

    try:
        largest_photo = msg.photo[-1]
        tg_file = await largest_photo.get_file()
        raw_bytes = bytes(await tg_file.download_as_bytearray())
    except Exception as exc:
        logger.warning("Fotoğraf indirilemedi: %s", exc)
        await status_msg.edit_text("⚠️ Fotoğraf indirilemedi, lütfen tekrar deneyin.")
        return

    caption = (msg.caption or "").strip()
    vision_res = await vision_reader.analyze_product_image(
        image_bytes=raw_bytes,
        mime_type="image/jpeg",
        api_key=gemini_key,
        caption=caption,
    )

    if not vision_res.get("ok"):
        if vision_res.get("invalid_key"):
            await status_msg.edit_text(
                "🔑 <b>Gemini API anahtarı geçersiz veya yetkisiz.</b>\n"
                "Lütfen <code>/apikey &lt;yeni_anahtar&gt;</code> ile güncelleyin.",
                parse_mode="HTML",
            )
            return
        err_text = html.escape(str(vision_res.get("error") or "Ürün tanınamadı."))
        await status_msg.edit_text(f"⚠️ Fotoğraf analiz edilemedi: {err_text}", parse_mode="HTML")
        return

    product_name = str(vision_res.get("product_name") or vision_res.get("search_query") or "").strip()
    search_query = str(vision_res.get("search_query") or product_name).strip()
    detected_price = vision_res.get("detected_price_try")

    if not search_query:
        await status_msg.edit_text(
            "⚠️ Fotoğrafta net bir ürün modeli tespit edilemedi. Daha yakın veya net bir fotoğraf deneyin."
        )
        return

    try:
        await status_msg.edit_text(
            f"🛒 <b>{html.escape(product_name)}</b> tespit edildi.\nEn ucuz fiyatlar aranıyor...",
            parse_mode="HTML",
        )
    except Exception:
        pass

    search_cfg, _ = await asyncio.to_thread(_resolve_search_config, actor_id)
    serper_key = ""
    if isinstance(search_cfg, dict) and search_cfg.get("provider") == "serper":
        serper_key = str(search_cfg.get("api_key") or "").strip()

    shopping_res = await _find_offers_smart(
        query=search_query,
        serper_api_key=serper_key,
        max_results=5,
        reference_price_try=detected_price if isinstance(detected_price, (int, float)) else None,
    )

    result_html = shopping_finder.format_shopping_result_html(shopping_res, product_info=vision_res)
    cheapest = shopping_res.get("cheapest_offer")
    fallback_links = shopping_res.get("fallback_links") or []
    best_url = ""
    if isinstance(cheapest, dict) and cheapest.get("url"):
        best_url = str(cheapest["url"])
    elif fallback_links and isinstance(fallback_links[0], dict) and fallback_links[0].get("url"):
        best_url = str(fallback_links[0]["url"])

    kb = _build_quick_offer_keyboard(
        context,
        query_text=search_query,
        product_name=product_name,
        best_url=best_url,
    )
    await status_msg.edit_text(
        result_html,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=kb,
    )


def _resolve_watchlist_ids_from_tokens(
    tokens: list[str],
    watchlist_items: list[dict[str, Any]],
) -> list[str]:
    """1-based sıra numaralarını veya ID'leri gerçek watchlist item_id listesine çevirir."""
    resolved: list[str] = []
    id_set = {str(it.get("id", "")) for it in watchlist_items}
    for tok in tokens:
        clean = tok.strip().strip(",")
        if not clean:
            continue
        if clean.isdigit():
            idx = int(clean) - 1
            if 0 <= idx < len(watchlist_items):
                item_id = str(watchlist_items[idx].get("id") or "")
                if item_id and item_id not in resolved:
                    resolved.append(item_id)
        elif clean in id_set and clean not in resolved:
            resolved.append(clean)
    return resolved


async def cmd_sepet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """İsimli sepet / sistem toplama gruplarını yönetir (/sepet, /sepet ekle <ad> <no...>, /sepet sil <ad>)."""
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None:
        return

    try:
        wl_data = await asyncio.to_thread(storage.load_watchlist)
    except RuntimeError as exc:
        logger.error("cmd_sepet watchlist hatası: %s", exc)
        await msg.reply_text(CORRUPT_WATCHLIST_MSG)
        return
    watchlist_items = wl_data.get("watchlist", [])
    args = list(context.args or [])

    if not args:
        bundles = await asyncio.to_thread(bundle_manager.list_bundles)
        if not bundles:
            await msg.reply_text(
                "🛒 Henüz kayıtlı bir sepet grubun yok.\n\n"
                "Örnek kullanım (listedeki 1, 2, 3 numaralı ürünleri <b>PC</b> sepetine eklemek için):\n"
                "<code>/sepet ekle PC 1 2 3</code>\n"
                "Veya tüm listenin toplamını görmek için sadece <b>sepet toplam</b> yazabilirsin.",
                parse_mode="HTML",
            )
            return
        blocks: list[str] = []
        for b in bundles:
            summary = bundle_manager.calculate_bundle_summary(b, watchlist_items)
            blocks.append(bundle_manager.format_bundle_summary_html(summary))
        await msg.reply_text(
            "\n\n".join(blocks),
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=_main_reply_keyboard(),
        )
        return

    sub = args[0].lower()
    if sub == "sil" and len(args) >= 2:
        b_name = " ".join(args[1:]).strip()
        deleted = await asyncio.to_thread(bundle_manager.delete_bundle, b_name)
        if deleted:
            await msg.reply_text(f"🗑️ <b>{html.escape(b_name)}</b> sepeti silindi.", parse_mode="HTML")
        else:
            await msg.reply_text(f"⚠️ <b>{html.escape(b_name)}</b> adında bir sepet bulunamadı.", parse_mode="HTML")
        return

    if sub == "ekle":
        if len(args) < 3:
            await msg.reply_text(
                "⚠️ Kullanım: <code>/sepet ekle &lt;sepet_adı&gt; &lt;ürün_no...&gt;</code>\n"
                "Örnek: <code>/sepet ekle PC 1 2 3</code>",
                parse_mode="HTML",
            )
            return
        b_name = args[1].strip()
        item_tokens = args[2:]
    elif len(args) >= 2:
        b_name = args[0].strip()
        item_tokens = args[1:]
    else:
        b = await asyncio.to_thread(bundle_manager.get_bundle, args[0].strip())
        if b is None:
            await msg.reply_text(
                "⚠️ Kullanım: <code>/sepet ekle PC 1 2 3</code> veya <code>/sepet sil PC</code>",
                parse_mode="HTML",
            )
            return
        summary = bundle_manager.calculate_bundle_summary(b, watchlist_items)
        await msg.reply_text(
            bundle_manager.format_bundle_summary_html(summary),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return

    resolved_ids = _resolve_watchlist_ids_from_tokens(item_tokens, watchlist_items)
    if not resolved_ids:
        await msg.reply_text(
            "⚠️ Belirtilen ürün numarası/ID takip listende bulunamadı. Önce <b>listem</b> yazıp numaralara bakabilirsin.",
            parse_mode="HTML",
        )
        return

    updated_bundle = await asyncio.to_thread(bundle_manager.add_items_to_bundle, b_name, resolved_ids)
    summary = bundle_manager.calculate_bundle_summary(updated_bundle, watchlist_items)
    await msg.reply_text(
        "✅ <b>Sepet Güncellendi!</b>\n\n" + bundle_manager.format_bundle_summary_html(summary),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def _resolve_watch_target_by_name_or_index(target: str) -> str:
    """Sayısal sıra veya birebir ID değilse ürün adında kısmi arama yaparak watchlist ID'sini döndürür."""
    clean = (target or "").strip()
    if not clean or clean.isdigit():
        return clean
    try:
        items = storage.load_watchlist().get("watchlist", [])
    except Exception:
        return clean
    needle = clean.lower()
    for it in items:
        if str(it.get("id") or "").lower() == needle:
            return str(it["id"])
    for it in items:
        prod = str(it.get("product") or "").lower()
        if needle in prod:
            return str(it.get("id") or clean)
    return clean


async def handle_natural_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Komut yazmadan doğal Türkçe mesajları, direkt linkleri ve ürün adlarını yönetir."""
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        await _reject_unauthorized(update)
        return

    msg = update.effective_message
    if msg is None or not getattr(msg, "text", None):
        return

    parsed = intent_router.classify_message(msg.text)
    intent = parsed.get("intent", "unknown")

    # Hızlı Karşılaştırma: "RTX 5060 mı 4060 Ti mı?" / "A vs B"
    if intent == "search":
        cmp_pair = quick_compare.parse_comparison_query(msg.text)
        if cmp_pair is not None:
            item_a, item_b = cmp_pair
            status_msg = await msg.reply_text(
                f"⚖️ <b>{html.escape(item_a)}</b> vs <b>{html.escape(item_b)}</b> karşılaştırılıyor...",
                parse_mode="HTML",
            )
            actor_id = _get_actor_id(update)
            search_cfg, _ = await asyncio.to_thread(_resolve_search_config, actor_id)
            serper_key = ""
            if isinstance(search_cfg, dict) and search_cfg.get("provider") == "serper":
                serper_key = str(search_cfg.get("api_key") or "").strip()
            gemini_key = await asyncio.to_thread(_resolve_gemini_key, actor_id)
            cmp_res = await quick_compare.run_quick_compare(
                item_a=item_a,
                item_b=item_b,
                serper_api_key=serper_key,
                gemini_api_key=gemini_key,
            )
            cmp_html = quick_compare.format_compare_result_html(cmp_res)
            await status_msg.edit_text(
                cmp_html,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            return

    if intent == "list":
        await cmd_durum(update, context)
        return

    if intent == "scan":
        await cmd_tara(update, context)
        return

    if intent == "total":
        try:
            data = await asyncio.to_thread(storage.load_watchlist)
        except RuntimeError as exc:
            logger.error("handle_natural_chat total watchlist hatası: %s", exc)
            await msg.reply_text(CORRUPT_WATCHLIST_MSG)
            return
        items = [it for it in data.get("watchlist", []) if it.get("active", True)]
        if not items:
            await msg.reply_text("🛒 Sepet/takip listeniz şu an boş. Bir link veya ürün adı gönderebilirsiniz.")
            return
        total_try = 0.0
        priced_count = 0
        lines = ["🛒 <b>Takip Listesi / Sepet Toplamı</b>\n"]
        for idx, it in enumerate(items, 1):
            name = html.escape(str(it.get("product") or it.get("id") or f"Ürün {idx}"))
            cur = it.get("last_checked_price_try")
            if isinstance(cur, (int, float)) and cur > 0:
                total_try += float(cur)
                priced_count += 1
                lines.append(f"{idx}. <b>{name}</b> — {float(cur):,.2f} TL")
            else:
                lines.append(f"{idx}. <b>{name}</b> — <i>henüz taranmadı</i>")
        lines.append(f"\n💰 <b>Bilinen Toplam ({priced_count}/{len(items)} ürün):</b> <b>{total_try:,.2f} TL</b>")
        if priced_count < len(items):
            lines.append("💡 Eksik fiyatları çekmek için <b>tara</b> yazabilirsiniz.")
        await msg.reply_text("\n".join(lines), parse_mode="HTML", reply_markup=_main_reply_keyboard())
        return

    if intent == "chart":
        target = str(parsed.get("target") or "").strip()
        if not target:
            await cmd_durum(update, context)
            return
        resolved_target = await asyncio.to_thread(_resolve_watch_target_by_name_or_index, target)
        context.args = [resolved_target]
        await cmd_grafik(update, context)
        return

    if intent == "delete":
        target = str(parsed.get("target") or "").strip()
        if not target:
            await msg.reply_text("🗑️ Silmek için ürün numarasını veya adını yazın (örn: <code>sil 1</code>).", parse_mode="HTML")
            return
        resolved_target = await asyncio.to_thread(_resolve_watch_target_by_name_or_index, target)
        context.args = [resolved_target]
        await cmd_sil(update, context)
        return

    if intent == "chat_help":
        await msg.reply_text(
            "👋 <b>Merhaba! Ben SatınAlırken Asistanın.</b>\n"
            "Komut ezberlemene gerek yok, benimle normal konuşabilirsin:\n\n"
            "• 📸 <b>Fotoğraf at:</b> Ürünü tanıyıp en ucuz fiyatları bulayım\n"
            "• 🔗 <b>Link yapıştır:</b> Anlık fiyatını çekeyim, tek tıkla takibe al\n"
            "• 🔎 <b>Ürün adı yaz</b> (örn. <code>Ryzen 5 7500F</code>): En ucuz satıcıları getireyim\n"
            "• 📋 <b>listem</b> / <b>sepet toplam</b> / <b>tara</b> / <b>grafik 1</b> / <b>sil 1</b>",
            parse_mode="HTML",
            reply_markup=_main_reply_keyboard(),
        )
        return

    if intent == "links":
        urls = parsed.get("urls") or []
        if len(urls) > 1:
            added_lines: list[str] = []
            error_lines: list[str] = []
            for url in urls:
                ok_url, url_err = await asyncio.to_thread(validate_public_http_url, url)
                if not ok_url:
                    error_lines.append(f"⚠️ Geçersiz URL: {html.escape(url[:60])} ({html.escape(str(url_err))})")
                    continue
                try:
                    created = await asyncio.to_thread(
                        storage.add_watch_item,
                        url=url,
                        target_price=None,
                        product_name="",
                    )
                    added_lines.append(
                        f"• <b>{html.escape(str(created['product']))}</b> "
                        f"(<code>{html.escape(str(created['id']))}</code>)"
                    )
                except (ValueError, RuntimeError) as exc:
                    error_lines.append(f"⚠️ Eklenemedi: {html.escape(str(exc))}")
            out_parts: list[str] = []
            if added_lines:
                out_parts.append(
                    f"✅ <b>{len(added_lines)} ürün takip listesine eklendi (Otomatik takip):</b>\n"
                    + "\n".join(added_lines)
                )
            if error_lines:
                out_parts.append("\n".join(error_lines))
            if added_lines:
                out_parts.append("Fiyatlarını hemen çekmek için <b>tara</b> yazabilirsiniz.")
            await msg.reply_text("\n\n".join(out_parts), parse_mode="HTML", reply_markup=_main_reply_keyboard())
            return

        if len(urls) == 1:
            url = urls[0]
            ok_url, url_err = await asyncio.to_thread(validate_public_http_url, url)
            if not ok_url:
                await msg.reply_text(f"⚠️ Geçersiz URL: {url_err}")
                return
            status_msg = await msg.reply_text("🔍 <b>Link inceleniyor, güncel fiyat çekiliyor...</b>", parse_mode="HTML")
            try:
                fetched = await price_fetcher.fetch_product_price(url)
            except Exception as exc:
                logger.warning("Tekli link fiyat çekme hatası (%s): %s", url, exc)
                fetched = {"error": str(exc)}
            title = str(fetched.get("title") or "").strip() or storage._derive_name_from_url(url)
            cur_price = fetched.get("price_try")
            seller = str(fetched.get("store") or fetched.get("seller") or "").strip()
            lines = [f"🔗 <b>{html.escape(title)}</b>"]
            if isinstance(cur_price, (int, float)) and cur_price > 0:
                lines.append(f"• <b>Güncel Fiyat:</b> <b>{float(cur_price):,.2f} TL</b>")
            else:
                err = str(fetched.get("error") or "Fiyat şu an okunamadı")
                lines.append(f"• <b>Güncel Fiyat:</b> Okunamadı (<i>{html.escape(err[:120])}</i>)")
            if seller:
                lines.append(f"• <b>Satıcı:</b> {html.escape(seller)}")
            lines.append(f'• <a href="{html.escape(url, quote=True)}">Mağaza Sayfasına Git</a>')
            kb = _build_quick_offer_keyboard(
                context,
                query_text=title,
                product_name=title,
                best_url=url,
            )
            await status_msg.edit_text(
                "\n".join(lines),
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=kb,
            )
            return

    if intent == "search":
        query_text = str(parsed.get("query") or "").strip()
        if not query_text:
            return
        status_msg = await msg.reply_text(
            f"🔎 <b>{html.escape(query_text)}</b> için en ucuz fiyatlar aranıyor...",
            parse_mode="HTML",
        )
        actor_id = _get_actor_id(update)
        search_cfg, _ = await asyncio.to_thread(_resolve_search_config, actor_id)
        serper_key = ""
        if isinstance(search_cfg, dict) and search_cfg.get("provider") == "serper":
            serper_key = str(search_cfg.get("api_key") or "").strip()

        shopping_res = await _find_offers_smart(
            query=query_text,
            serper_api_key=serper_key,
            max_results=5,
        )
        result_html = shopping_finder.format_shopping_result_html(
            shopping_res,
            product_info={"product_name": query_text},
        )
        cheapest = shopping_res.get("cheapest_offer")
        fallback_links = shopping_res.get("fallback_links") or []
        best_url = ""
        if isinstance(cheapest, dict) and cheapest.get("url"):
            best_url = str(cheapest["url"])
        elif fallback_links and isinstance(fallback_links[0], dict) and fallback_links[0].get("url"):
            best_url = str(fallback_links[0]["url"])

        kb = _build_quick_offer_keyboard(
            context,
            query_text=query_text,
            product_name=query_text,
            best_url=best_url,
        )
        await status_msg.edit_text(
            result_html,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=kb,
        )
        return


async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int | None:
    allowed_chat_id = context.bot_data.get("allowed_chat_id", "")
    if not _is_authorized(update, allowed_chat_id):
        if update.callback_query:
            await update.callback_query.answer("⛔ Yetkisiz erişim.", show_alert=True)
        return None

    query = update.callback_query
    if query is None or not query.data:
        return None
    await query.answer()
    parts = query.data.split(":", 2)

    # Sihirbaz hedef yüzde butonları
    if parts[0] == "wiz":
        if len(parts) < 2:
            return None
        if parts[1] == "cancel":
            context.user_data.clear()
            await _safe_edit_message_text(query, "❌ Ürün ekleme iptal edildi.")
            return ConversationHandler.END
        if parts[1] == "pct" and len(parts) == 3:
            try:
                target_price = float(parts[2])
            except ValueError:
                await _safe_edit_message_text(query, "⚠️ Geçersiz hedef fiyat.")
                return ConversationHandler.END
            url = str(context.user_data.pop("add_url", ""))
            title = str(context.user_data.pop("add_title", ""))
            context.user_data.pop("add_cur_price", None)
            if not url:
                await _safe_edit_message_text(query, "⚠️ Oturum zaman aşımına uğradı, lütfen tekrar deneyin.")
                return ConversationHandler.END
            try:
                created = await asyncio.to_thread(
                    storage.add_watch_item,
                    url=url,
                    target_price=target_price,
                    product_name=title,
                )
            except ValueError as exc:
                await _safe_edit_message_text(
                    query,
                    f"⚠️ Ürün eklenemedi: {html.escape(str(exc))}",
                    parse_mode="HTML",
                )
                return ConversationHandler.END
            except RuntimeError as exc:
                logger.error("callback_router wiz:pct watchlist hatası: %s", exc)
                await _reply_query(update, context, query, CORRUPT_WATCHLIST_MSG)
                return ConversationHandler.END
            await _safe_edit_message_text(
                query,
                f"✅ <b>Takip Listesine Eklendi</b>\n"
                f"• <b>Ürün:</b> {html.escape(str(created['product']))}\n"
                f"• <b>Hedef:</b> {created['target_price_try']:,.2f} TL",
                parse_mode="HTML",
            )
            return ConversationHandler.END

    # Hızlı teklif aksiyonları (fotoğraf / komutsuz arama kartından)
    if parts[0] in ("qadd", "qanaliz") and len(parts) >= 2:
        token = parts[1]
        store = context.bot_data.get("quick_offers")
        offer_data = store.get(token) if isinstance(store, dict) else None
        if not isinstance(offer_data, dict):
            await _reply_query(
                update,
                context,
                query,
                "⚠️ Bu teklif kartının süresi doldu; lütfen fotoğrafı veya ürün adını tekrar gönderin.",
            )
            return None

        if parts[0] == "qadd":
            url = str(offer_data.get("url") or "").strip()
            product_name = str(offer_data.get("product_name") or offer_data.get("query") or "").strip()
            ok_url, url_err = await asyncio.to_thread(validate_public_http_url, url)
            if not ok_url:
                await _reply_query(update, context, query, f"⚠️ Geçersiz ürün linki: {url_err}")
                return None
            try:
                created = await asyncio.to_thread(
                    storage.add_watch_item,
                    url=url,
                    target_price=None,
                    product_name=product_name,
                )
            except (ValueError, RuntimeError) as exc:
                await _reply_query(update, context, query, f"⚠️ Takibe alınamadı: {exc}")
                return None
            await _reply_query(
                update,
                context,
                query,
                f"✅ <b>Takip Listesine Eklendi</b>\n"
                f"• <b>Ürün:</b> {html.escape(str(created['product']))}\n"
                f"• <b>ID:</b> <code>{html.escape(str(created['id']))}</code>\n"
                f"• <b>Hedef:</b> Otomatik (%5+ düşüş / 12 ay dip)",
                parse_mode="HTML",
            )
            return None

        if parts[0] == "qanaliz":
            q_text = str(offer_data.get("query") or offer_data.get("product_name") or "").strip()
            if not q_text:
                await _reply_query(update, context, query, "⚠️ Analiz edilecek ürün sorgusu bulunamadı.")
                return None
            actor_id = _get_actor_id(update)
            gemini_key = await asyncio.to_thread(_resolve_gemini_key, actor_id)
            if not gemini_key:
                await _reply_query(
                    update,
                    context,
                    query,
                    "🔑 Detaylı analiz için Gemini API anahtarı gerekli.\n"
                    "<code>/apikey &lt;GEMINI_API_KEY&gt;</code> yazarak ekleyebilirsiniz.",
                    parse_mode="HTML",
                )
                return None
            target_msg = query.message or update.effective_message
            if target_msg is None:
                return None
            await _run_analiz_flow(
                msg=target_msg,
                query=q_text,
                api_key=gemini_key,
                actor_id=actor_id,
            )
            return None

    if parts[0] != "act":
        return None

    action = parts[1] if len(parts) > 1 else ""
    item_id = parts[2] if len(parts) > 2 else ""

    try:
        if action == "list":
            items = (await asyncio.to_thread(storage.load_watchlist)).get("watchlist", [])
            summary = telegram_notifier.format_status_summary(items)
            if items:
                summary += "\n\n👇 <i>Yönetmek istediğiniz ürüne dokunun:</i>"
            await _safe_edit_message_text(
                query,
                summary,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=_build_watchlist_markup(items),
            )
            return None

        item = await asyncio.to_thread(storage.get_watch_item, item_id) if item_id else None
        if item is None:
            await _safe_edit_message_text(query, "⚠️ Ürün artık takip listesinde değil.")
            return None

        if action == "view":
            text, markup = _build_item_detail_view(item)
            await _safe_edit_message_text(query, text, parse_mode="HTML", reply_markup=markup)
        elif action == "chart":
            chat_id = (
                query.message.chat_id
                if query.message is not None
                else (update.effective_chat.id if update.effective_chat is not None else None)
            )
            if chat_id is not None:
                err = await _send_chart_for_item(chat_id, item, context.bot)
                if err:
                    await _reply_query(update, context, query, err, parse_mode="HTML")
        elif action == "toggle":
            updated = await asyncio.to_thread(storage.toggle_watch_item_active, item_id)
            if updated:
                text, markup = _build_item_detail_view(updated)
                await _safe_edit_message_text(query, text, parse_mode="HTML", reply_markup=markup)
        elif action == "bought":
            updated = await asyncio.to_thread(storage.toggle_watch_item_active, item_id, active=False)
            if updated:
                await _reply_query(
                    update,
                    context,
                    query,
                    f"✅ <b>{html.escape(str(updated['product']))}</b> alındı olarak işaretlendi ve takibi duraklatıldı.",
                    parse_mode="HTML",
                )
        elif action == "snooze":
            updated = await asyncio.to_thread(storage.snooze_watch_item, item_id)
            if updated:
                cooldown_h = int(context.bot_data.get("cooldown_hours", 24))
                await _reply_query(
                    update,
                    context,
                    query,
                    f"🔕 <b>{html.escape(str(updated['product']))}</b> {cooldown_h} saatliğine susturuldu.",
                    parse_mode="HTML",
                )
        elif action == "tmenu":
            cur = item.get("last_checked_price_try") or item.get("target_price_try") or 1000
            p5, p10, p15 = round(float(cur) * 0.95), round(float(cur) * 0.90), round(float(cur) * 0.85)
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(f"-%5 ({p5:,} TL)".replace(",", "."), callback_data=_cb("act:tp95", item_id)),
                    InlineKeyboardButton(f"-%10 ({p10:,} TL)".replace(",", "."), callback_data=_cb("act:tp90", item_id)),
                    InlineKeyboardButton(f"-%15 ({p15:,} TL)".replace(",", "."), callback_data=_cb("act:tp85", item_id)),
                ],
                [
                    InlineKeyboardButton("✏️ Manuel Fiyat Yaz", callback_data=_cb("act:tmanual", item_id)),
                    InlineKeyboardButton("⬅️ Geri", callback_data=_cb("act:view", item_id)),
                ],
            ])
            await _safe_edit_message_text(
                query,
                f"🎯 <b>{html.escape(str(item.get('product') or item_id))}</b> için yeni hedef seçin:",
                parse_mode="HTML",
                reply_markup=kb,
            )
        elif action in ("tp95", "tp90", "tp85"):
            cur = item.get("last_checked_price_try") or item.get("target_price_try") or 1000
            mult = {"tp95": 0.95, "tp90": 0.90, "tp85": 0.85}[action]
            new_val = round(float(cur) * mult)
            updated = await asyncio.to_thread(storage.update_target_price, item_id, new_val)
            if updated:
                text, markup = _build_item_detail_view(updated)
                await _safe_edit_message_text(
                    query, f"🎯 Hedef güncellendi!\n\n{text}", parse_mode="HTML", reply_markup=markup
                )
        elif action == "tmanual":
            context.user_data["edit_target_id"] = item_id
            await _reply_query(
                update,
                context,
                query,
                f"✏️ <b>{html.escape(str(item.get('product') or item_id))}</b> için yeni hedef fiyatı sayı olarak yazın (iptal: /iptal):",
                parse_mode="HTML",
            )
            return TARGET_WAIT_VAL
        elif action == "freq":
            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🔥 30 dk (Acil)", callback_data=_cb("act:fq30", item_id)),
                    InlineKeyboardButton("🕒 1 saat", callback_data=_cb("act:fq60", item_id)),
                    InlineKeyboardButton("🗓️ 6 saat (Normal)", callback_data=_cb("act:fq360", item_id)),
                ],
                [InlineKeyboardButton("⬅️ Geri", callback_data=_cb("act:view", item_id))],
            ])
            await _safe_edit_message_text(
                query,
                f"⏱️ <b>{html.escape(str(item.get('product') or item_id))}</b> için tarama sıklığını seçin:",
                parse_mode="HTML",
                reply_markup=kb,
            )
        elif action in ("fq30", "fq60", "fq360"):
            mins_val = {"fq30": 30, "fq60": 60, "fq360": None}[action]
            updated = await asyncio.to_thread(storage.update_check_interval, item_id, mins_val)
            if updated:
                text, markup = _build_item_detail_view(updated)
                await _safe_edit_message_text(
                    query, f"⏱️ Tarama sıklığı güncellendi!\n\n{text}", parse_mode="HTML", reply_markup=markup
                )
        elif action == "dask":
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Evet, Sil", callback_data=_cb("act:dyes", item_id)),
                InlineKeyboardButton("❌ İptal", callback_data=_cb("act:view", item_id)),
            ]])
            await _safe_edit_message_text(
                query,
                f"🗑️ <b>{html.escape(str(item.get('product') or item_id))}</b> silinsin mi?",
                parse_mode="HTML",
                reply_markup=kb,
            )
        elif action == "dyes":
            await asyncio.to_thread(storage.remove_watch_item, item_id)
            items = (await asyncio.to_thread(storage.load_watchlist)).get("watchlist", [])
            summary = telegram_notifier.format_status_summary(items)
            await _safe_edit_message_text(
                query,
                f"🗑️ Ürün silindi.\n\n{summary}",
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=_build_watchlist_markup(items),
            )
    except RuntimeError as exc:
        logger.error("callback_router watchlist hatası (%s): %s", query.data, exc)
        await _reply_query(update, context, query, CORRUPT_WATCHLIST_MSG)
        return None
    return None


async def _post_init(application: Application) -> None:
    try:
        await application.bot.set_my_commands([
            BotCommand("start", "Ana menü ve yardım"),
            BotCommand("durum", "Takip listesi ve ürün butonları"),
            BotCommand("tara", "Anında fiyat taraması başlat"),
            BotCommand("ekle", "Yeni ürün ekle (Akıllı sihirbaz)"),
            BotCommand("hedef", "Hedef fiyat güncelle"),
            BotCommand("grafik", "Fiyat geçmişi grafiği gönder"),
            BotCommand("sil", "Listeden ürün sil"),
            BotCommand("analiz", "Gemini ile akıllı satın alma analizi"),
            BotCommand("apikey", "Gemini API anahtarı kaydet"),
            BotCommand("apikey_sil", "Kayıtlı Gemini API anahtarını sil"),
            BotCommand("searchkey", "Web arama API anahtarı kaydet (Serper / Google CSE)"),
            BotCommand("searchkey_sil", "Kayıtlı web arama API anahtarını sil"),
            BotCommand("yardim", "Komut listesini göster"),
        ])
    except Exception as exc:
        logger.warning("Bot komut menüsü güncellenemedi (set_my_commands): %s", exc)


async def _fallback_route_menu(target_fn: Any, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await target_fn(update, context)
    return ConversationHandler.END


async def _fallback_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _fallback_route_menu(cmd_durum, update, context)


async def _fallback_scan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _fallback_route_menu(cmd_tara, update, context)


async def _fallback_sys(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _fallback_route_menu(cmd_sistem_durumu, update, context)


def _make_cmd_fallback(target_fn: Any) -> Any:
    async def _handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        return await _fallback_route_menu(target_fn, update, context)
    return _handler


async def _global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ağ kopması veya Telegram zaman aşımı gibi geçici hatalarda botun çökmesini önler."""
    err = context.error
    if isinstance(err, RetryAfter):
        logger.warning("Telegram hız sınırı (RetryAfter): %s sn bekleniyor.", err.retry_after)
    elif isinstance(err, (NetworkError, TimedOut)):
        logger.warning("Geçici ağ/bağlantı hatası (yeniden denenecek): %s", err)
    else:
        logger.exception("Beklenmeyen bot hatası yakalandı:", exc_info=err)


def _build_application(
    token: str,
    chat_id: str,
    interval_hours: float,
    cooldown_hours: int,
    notify_summary: bool,
    quiet_hours: str,
    public_analiz: bool = False,
) -> Application:
    application = (
        Application.builder()
        .token(token)
        .connect_timeout(20.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .get_updates_read_timeout(35.0)
        .post_init(_post_init)
        .build()
    )
    application.bot_data["allowed_chat_id"] = chat_id
    application.bot_data["cooldown_hours"] = cooldown_hours
    application.bot_data["notify_scan_summary"] = notify_summary
    application.bot_data["quiet_hours"] = quiet_hours
    application.bot_data["public_analiz"] = public_analiz

    menu_filter = filters.Regex(f"^({BTN_LIST}|{BTN_SCAN}|{BTN_ADD}|{BTN_SYS})$")
    text_input_filter = filters.TEXT & ~filters.COMMAND & ~menu_filter

    analiz_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("analiz", cmd_analiz),
            CommandHandler("apikey", cmd_apikey),
        ],
        states={
            ANALIZ_WAIT_KEY: [MessageHandler(text_input_filter, wizard_analiz_receive_key)],
            ANALIZ_WAIT_QUERY: [MessageHandler(text_input_filter, wizard_analiz_receive_query)],
            ANALIZ_WAIT_INTAKE: [
                CallbackQueryHandler(wizard_analiz_skip_intake, pattern=r"^analiz:skip_intake$"),
                MessageHandler(text_input_filter, wizard_analiz_receive_intake),
            ],
        },
        fallbacks=[
            CommandHandler("iptal", wizard_cancel),
            CommandHandler(["start", "yardim"], _make_cmd_fallback(cmd_start_or_help)),
            CommandHandler("durum", _fallback_list),
            CommandHandler("tara", _fallback_scan),
            CommandHandler("sil", _make_cmd_fallback(cmd_sil)),
            CommandHandler("hedef", _make_cmd_fallback(cmd_hedef)),
            CommandHandler("grafik", _make_cmd_fallback(cmd_grafik)),
            CommandHandler("sepet", _make_cmd_fallback(cmd_sepet)),
            CommandHandler("ekle", _make_cmd_fallback(cmd_ekle)),
            CommandHandler("apikey_sil", _make_cmd_fallback(cmd_apikey_sil)),
            CommandHandler("searchkey", _make_cmd_fallback(cmd_searchkey)),
            CommandHandler("searchkey_sil", _make_cmd_fallback(cmd_searchkey_sil)),
            MessageHandler(filters.Regex(f"^{BTN_LIST}$"), _fallback_list),
            MessageHandler(filters.Regex(f"^{BTN_SCAN}$"), _fallback_scan),
            MessageHandler(filters.Regex(f"^{BTN_SYS}$"), _fallback_sys),
        ],
        allow_reentry=True,
        per_message=False,
    )

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("ekle", wizard_add_start),
            MessageHandler(filters.Regex(f"^{BTN_ADD}$"), wizard_add_start),
            CallbackQueryHandler(callback_router, pattern=r"^act:tmanual:"),
        ],
        states={
            ADD_WAIT_URL: [MessageHandler(text_input_filter, wizard_add_receive_url)],
            ADD_WAIT_TARGET: [
                CallbackQueryHandler(callback_router, pattern=r"^wiz:"),
                MessageHandler(text_input_filter, wizard_add_receive_target),
            ],
            TARGET_WAIT_VAL: [MessageHandler(text_input_filter, wizard_target_receive_val)],
        },
        fallbacks=[
            CallbackQueryHandler(callback_router, pattern=r"^wiz:"),
            CommandHandler("iptal", wizard_cancel),
            CommandHandler(["start", "yardim"], _make_cmd_fallback(cmd_start_or_help)),
            CommandHandler("durum", _fallback_list),
            CommandHandler("tara", _fallback_scan),
            CommandHandler("sil", _make_cmd_fallback(cmd_sil)),
            CommandHandler("hedef", _make_cmd_fallback(cmd_hedef)),
            CommandHandler("grafik", _make_cmd_fallback(cmd_grafik)),
            CommandHandler("sepet", _make_cmd_fallback(cmd_sepet)),
            CommandHandler("analiz", _make_cmd_fallback(cmd_analiz)),
            CommandHandler("apikey", _make_cmd_fallback(cmd_apikey)),
            MessageHandler(filters.Regex(f"^{BTN_LIST}$"), _fallback_list),
            MessageHandler(filters.Regex(f"^{BTN_SCAN}$"), _fallback_scan),
            MessageHandler(filters.Regex(f"^{BTN_SYS}$"), _fallback_sys),
        ],
        allow_reentry=True,
        per_message=False,
    )

    application.add_handler(analiz_conv_handler)
    application.add_handler(conv_handler)
    application.add_handler(CommandHandler(["start", "yardim"], cmd_start_or_help))
    application.add_handler(CommandHandler("apikey_sil", cmd_apikey_sil))
    application.add_handler(CommandHandler("searchkey", cmd_searchkey))
    application.add_handler(CommandHandler("searchkey_sil", cmd_searchkey_sil))
    application.add_handler(CommandHandler("iptal", wizard_cancel))
    application.add_handler(CommandHandler("hedef", cmd_hedef))
    application.add_handler(CommandHandler("grafik", cmd_grafik))
    application.add_handler(CommandHandler("sil", cmd_sil))
    application.add_handler(CommandHandler("durum", cmd_durum))
    application.add_handler(CommandHandler("tara", cmd_tara))
    application.add_handler(CommandHandler("sepet", cmd_sepet))
    application.add_handler(MessageHandler(filters.Regex(f"^{BTN_LIST}$"), cmd_durum))
    application.add_handler(MessageHandler(filters.Regex(f"^{BTN_SCAN}$"), cmd_tara))
    application.add_handler(MessageHandler(filters.Regex(f"^{BTN_SYS}$"), cmd_sistem_durumu))
    application.add_handler(MessageHandler(filters.PHOTO, handle_product_photo))
    application.add_handler(MessageHandler(text_input_filter, handle_natural_chat))
    application.add_handler(CallbackQueryHandler(callback_router))
    application.add_error_handler(_global_error_handler)

    if application.job_queue is not None:
        application.job_queue.run_repeating(
            scheduled_scan_callback,
            interval=timedelta(hours=interval_hours),
            first=60,
            name="periodic_price_scan",
        )
        application.job_queue.run_repeating(
            urgent_scan_callback,
            interval=timedelta(minutes=30),
            first=120,
            name="urgent_price_scan",
        )
        if quiet_hours:
            application.job_queue.run_repeating(
                flush_quiet_queue_callback,
                interval=timedelta(minutes=15),
                first=30,
                name="flush_quiet_alerts",
            )
        logger.info(
            "Otomatik tarama zamanlayıcısı aktif: her %.1f saatte bir + 30dk acil kontrol (Sessiz Saatler: %s).",
            interval_hours,
            quiet_hours or "Kapalı",
        )
    else:
        logger.warning(
            "JobQueue bulunamadı! 'python-telegram-bot[job-queue]' kurulu olduğundan emin olun."
        )
    return application


def main() -> None:
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN tanımlı değil; bot başlatılamadı.")
        print(
            "[SatınAlırken Bot] HATA: TELEGRAM_BOT_TOKEN tanımlı değil.\n"
            "Lütfen '.env.example' dosyasını '.env' olarak kopyalayıp token bilginizi girin."
        )
        return

    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not chat_id:
        logger.warning("TELEGRAM_CHAT_ID tanimli degil; tum mesajlar guvenlik nedeniyle reddedilecek.")
    interval_hours = _parse_float_env("CHECK_INTERVAL_HOURS", 6.0)
    cooldown_hours = _parse_int_env("COOLDOWN_HOURS", 24)
    notify_summary = _parse_bool_env("NOTIFY_SCAN_SUMMARY", True)
    quiet_hours = os.getenv("QUIET_HOURS", "").strip()
    public_analiz = _parse_bool_env("TELEGRAM_PUBLIC_ANALIZ", False)

    backoff = 5
    while True:
        started_at = time.monotonic()
        try:
            application = _build_application(
                token=token,
                chat_id=chat_id,
                interval_hours=interval_hours,
                cooldown_hours=cooldown_hours,
                notify_summary=notify_summary,
                quiet_hours=quiet_hours,
                public_analiz=public_analiz,
            )
            logger.info("SatınAlırken Telegram Botu başlatılıyor...")
            application.run_polling(
                allowed_updates=Update.ALL_TYPES,
                bootstrap_retries=-1,
                drop_pending_updates=False,
            )
            break
        except KeyboardInterrupt:
            logger.info("Kullanıcı tarafından durduruldu.")
            break
        except (NetworkError, TimedOut, OSError) as exc:
            if time.monotonic() - started_at > 60:
                backoff = 5
            logger.warning(
                "İnternet/bağlantı kesintisi (%s). %d sn sonra otomatik yeniden bağlanılacak...",
                exc,
                backoff,
            )
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        except Exception as exc:
            if time.monotonic() - started_at > 60:
                backoff = 5
            logger.exception(
                "Beklenmeyen çökme (%s). %d sn sonra bot otomatik yeniden başlatılacak...",
                exc,
                backoff,
            )
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


if __name__ == "__main__":
    main()

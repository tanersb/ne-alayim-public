#!/usr/bin/env python3
"""
SatınAlırken — Tek Ortak HTML Karşılaştırma Paneli Motoru.

Her kategori klasöründeki `panel_config.json` + ortak şemalı `<kategori>_urunler.json`
+ `fiyat_gozlemleri.jsonl` dosyalarını okuyup tek dosya taşınabilir HTML üretir.

Kullanım:
    python .agents/tools/panel_builder.py data/masa-karsilastirma
    python .agents/tools/panel_builder.py data/koltuk-karsilastirma
"""

from __future__ import annotations

import base64
import html
import io
import ipaddress
import json
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
    ImageOps = None

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import fiyat_gozlem as fg  # noqa: E402
import urun_dogrula as ud  # noqa: E402
import durum_yonet as dy  # noqa: E402
import sepet_kampanya as sk  # noqa: E402

ICONS = {
    "tag": '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
    "copy": '<rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
    "link": '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    "chev": '<path d="m6 9 6 6 6-6"/>',
    "ruler": '<path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z"/><path d="m14.5 12.5 2-2"/><path d="m11.5 9.5 2-2"/><path d="m8.5 6.5 2-2"/><path d="m17.5 15.5 2-2"/>',
    "shield": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
    "palette": '<circle cx="13.5" cy="6.5" r=".5"/><circle cx="17.5" cy="10.5" r=".5"/><circle cx="8.5" cy="7.5" r=".5"/><circle cx="6.5" cy="12.5" r=".5"/><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z"/>',
    "spark": '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>',
    "chart": '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="m19 9-5 5-4-4-3 3"/>',
}

KANIT_ETIKET = {
    "browser": "Canlı sayfa",
    "api": "Site API",
    "akakce": "Akakçe",
    "katalog": "Katalog sayfası (canlı doğrulanmadı)",
    "kullanici_foto": "Mağaza etiketi (fotoğraf)",
}


MAX_IMAGE_BYTES = 10 * 1024 * 1024
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
HTTP_URL_RE = re.compile(r"^https?://", re.I)


def ico(name: str, cls: str = "ico") -> str:
    return (
        f'<svg class="{cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[name]}</svg>'
    )


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def safe_color(c: str | None) -> str:
    s = str(c or "").strip()
    return s if HEX_COLOR_RE.match(s) else "#1d5c49"


def safe_http_url(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    s = url.strip()
    return s if HTTP_URL_RE.match(s) else None


def js_str(val: object) -> str:
    return json.dumps(str(val if val is not None else ""), ensure_ascii=False).replace("</", "<\\/")


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def is_public_http_url(url: str | None) -> tuple[bool, str]:
    """URL'nin yalnızca kamuya açık HTTP(S) hedeflerine yöneldiğini doğrular (SSRF koruması)."""
    if not isinstance(url, str) or not url.strip():
        return False, "Boş veya geçersiz URL"
    raw = url.strip()
    if "\\" in raw:
        return False, "URL içinde ters eğik çizgi yasaktır"
    try:
        parsed = urllib.parse.urlparse(raw)
        port = parsed.port
    except ValueError as exc:
        return False, f"Geçersiz URL/port: {exc}"
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"İzin verilmeyen protokol: {scheme or 'yok'}"
    if parsed.username is not None or parsed.password is not None:
        return False, "URL içinde kimlik bilgisi yasaktır"
    host = parsed.hostname
    if not host:
        return False, "Geçerli hostname yok"
    host_clean = host.strip("[]")
    try:
        ip_obj = ipaddress.ip_address(host_clean)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_disallowed_ip(ip_obj):
            return False, f"Yasaklı IP: {ip_obj}"
        return True, ""
    host_lower = host.lower().rstrip(".")
    if host_lower == "localhost" or host_lower.endswith(".localhost") or host_lower.endswith(".local"):
        return False, "Yerel adres yasaktır"
    target_port = port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return False, f"DNS hatası: {exc}"
    if not addr_info:
        return False, "DNS kaydı yok"
    for _, _, _, _, sockaddr in addr_info:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"Geçersiz IP: {ip_str}"
        if _is_disallowed_ip(resolved):
            return False, f"Yasaklı hedef IP: {resolved}"
    return True, ""


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, reason = is_public_http_url(newurl)
        if not ok:
            raise urllib.error.URLError(f"SSRF redirect blocked: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def tl(val) -> str | None:
    if val is None:
        return None
    return f"{int(round(val)):,}".replace(",", ".") + " TL"


def cm(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:g}".replace(".", ",")
    return str(v)


def na(val) -> str:
    if val is None or str(val).strip() == "" or str(val).lower().startswith("veri yok"):
        return '<span class="na">veri yok</span>'
    return esc(val)


def dl(pairs: list[tuple[str, str]]) -> str:
    rows = "".join(f"<div><dt>{esc(k)}</dt><dd>{v}</dd></div>" for k, v in pairs)
    return f"<dl>{rows}</dl>"


def ensure_image(img_dir: Path, model_id: str, image_url: str | None) -> Path | None:
    img_dir.mkdir(parents=True, exist_ok=True)
    p = img_dir / f"{model_id}.jpg"
    if p.exists() and p.stat().st_size > 1000:
        return p
    if not image_url:
        return None
    ok, _ = is_public_http_url(image_url)
    if not ok:
        return None
    try:
        opener = urllib.request.build_opener(_SafeRedirectHandler())
        req = urllib.request.Request(image_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with opener.open(req, timeout=8) as resp:
            data = resp.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES or len(data) < 1000:
            return None
        if Image is not None:
            im = Image.open(io.BytesIO(data))
            if ImageOps is not None:
                im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                bg = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[3])
                im = bg
            else:
                im = im.convert("RGB")
            im.save(p, "JPEG", quality=85, optimize=True)
        else:
            p.write_bytes(data)
        return p
    except Exception:
        return None


def img_uri(img_dir: Path, model_id: str, image_url: str | None, width: int) -> str | None:
    p = ensure_image(img_dir, model_id, image_url)
    if not p or not p.exists():
        return None
    if Image is None:
        raw = p.read_bytes()
    else:
        im = Image.open(p).convert("RGB")
        if im.width > width:
            im = im.resize((width, int(im.height * width / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=78, optimize=True)
        raw = buf.getvalue()
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode()


def photo(img_dir: Path, model_id: str, image_url: str | None, width: int, cls: str, alt: str, embed: bool = False, hide_if_missing: bool = False) -> str:
    p = ensure_image(img_dir, model_id, image_url)
    if not p or not p.exists():
        if hide_if_missing:
            return ""
        return f'<span class="{cls} ph" role="img" aria-label="Görsel yok"></span>'
    if embed:
        uri = img_uri(img_dir, model_id, image_url, width)
        return f'<img class="{cls}" src="{uri}" alt="{esc(alt)}" loading="lazy">'
    # Normal kullanımda göreli yol: dosya 3 MB yerine ~100 KB kalır
    return f'<img class="{cls}" src="images/{esc(model_id)}.jpg" alt="{esc(alt)}" loading="lazy">'


def fiyat_grafik(noktalar: list[tuple[str, float]]) -> str:
    w, h, pad = 560, 120, 28
    vals = [v for _, v in noktalar]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    n = len(noktalar)
    pts = [
        (pad + (w - 2 * pad) * (i / (n - 1)), pad + (h - 2 * pad) * (1 - (v - lo) / span))
        for i, (_, v) in enumerate(noktalar)
    ]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="var(--accent)"/>' for x, y in pts)
    return (
        f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="Günlük en düşük fiyat: {tl(lo)} ile {tl(hi)} arası">'
        f'<polyline points="{line}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round"/>{dots}'
        f'<text x="{pad}" y="12" class="chart-t">{esc(tl(hi))}</text>'
        f'<text x="{pad}" y="{h - 4}" class="chart-t">{esc(tl(lo))}</text>'
        f'<text x="{w - pad}" y="{h - 4}" text-anchor="end" class="chart-t">{esc(noktalar[-1][0])}</text>'
        f'<text x="{w - pad}" y="12" text-anchor="end" class="chart-t">{esc(noktalar[0][0])}</text>'
        "</svg>"
    )


def obs_block(oz: dict | None) -> str:
    if not oz:
        return f'<div class="obs"><h4>{ico("tag")} Fiyat gözlemleri</h4><p class="muted">Bu ürün için fiyat gözlemi yok.</p></div>'
    seri, sahte = oz["seri"], oz["sahte_indirim"]
    chips = [f'<span class="chip">{esc(seri["durum"])}</span>']
    if sahte["indirim_orani"] is not None:
        chips.append(
            f'<span class="chip">Liste fiyatı: %{str(sahte["indirim_orani"]).replace(".", ",")} indirim · {esc(sahte["durum"])}</span>'
        )
    if oz["en_ucuz"]["bayat"]:
        chips.append(f'<span class="chip warn">{oz["en_ucuz"]["yas_gun"]} gün önceki fiyat (bayat)</span>')
    elif oz["en_ucuz"]["yas_gun"] > 0:
        chips.append(f'<span class="chip">{oz["en_ucuz"]["yas_gun"]} gün önceki fiyat</span>')
    else:
        chips.append('<span class="chip good">Bugün doğrulandı</span>')
    if oz["en_ucuz"]["satici_uyari"]:
        chips.append(f'<span class="chip warn">Satıcı puanı düşük ({oz["en_ucuz"]["satici_puani"]}/10)</span>')
    rows = "".join(
        f"<tr><td class='tnum'>{esc(g['tarih'][:10])}</td><td>{esc(g['satici'])}</td>"
        f"<td class='tnum'>{tl(g['fiyat']) or 'veri yok'}</td><td>{esc(KANIT_ETIKET.get(g['kanit_turu'], g['kanit_turu']))}</td></tr>"
        for g in reversed(oz["gozlemler"])
    )
    chart = f'<div class="chart-wrap">{fiyat_grafik(seri["noktalar"])}</div>' if seri["gun_sayisi"] >= 2 else ""
    return (
        f'<div class="obs"><h4>{ico("tag")} Fiyat gözlemleri</h4>'
        f'<div class="obs-meta">{"".join(chips)}</div>{chart}'
        f'<div class="table-scroll"><table><thead><tr><th>Tarih</th><th>Satıcı</th><th>Fiyat</th><th>Kanıt</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div></div>"
    )


def price_hist_btn(u: dict, oz: dict | None) -> str:
    """Fiyatın yanına basılınca fiyat geçmişi grafiğini açan küçük ikon butonu döndürür."""
    if not oz:
        return ""
    seri = oz["seri"]
    payload = {
        "title": f"{u['marka']} {u['model']}",
        "seri": [[d, v] for d, v in seri["noktalar"]],
        "gun": seri["gun_sayisi"],
        "min": seri["min"],
        "max": seri["max"],
        "ort": seri["ort"],
        "durum": seri["durum"],
        "sahte": oz["sahte_indirim"]["durum"],
        "oran": oz["sahte_indirim"]["indirim_orani"],
        "son": oz["son_tarih"],
        "obs": [
            {"t": g["tarih"][:10], "s": g["satici"], "f": g["fiyat"], "k": g.get("kargo"), "u": g.get("kaynak_url")}
            for g in oz["gozlemler"]
        ],
    }
    return (
        f'<button type="button" class="hist-btn" data-price-hist="{esc(json.dumps(payload, ensure_ascii=False))}" '
        f'aria-label="{esc(u["marka"])} {esc(u["model"])} fiyat geçmişi grafiğini aç" title="Fiyat geçmişi">{ico("chart")}</button>'
    )


def kampanya_block(marka: str, price: float | None, kampanyalar: dict) -> str:
    k = kampanyalar.get(marka.casefold())
    if not k or not price:
        return ""
    h_normal = sk.sepet_hesapla(k, price, havale=False)
    h_havale = sk.sepet_hesapla(k, price, havale=True) if k.get("havale_indirim_pct") else None
    chips = [f'<span class="chip good">Sepet net: {esc(tl(h_normal["net_try"]))} ({esc(h_normal["aktif_kademe"])})</span>']
    if h_havale:
        chips.append(f'<span class="chip good">Havale %{k["havale_indirim_pct"]}: {esc(tl(h_havale["net_try"]))}</span>')
    if k.get("pesin_taksit"):
        chips.append(f'<span class="chip">Peşin {k["pesin_taksit"]} taksit</span>')
    if k.get("bitis_tarihi"):
        chips.append(f'<span class="chip">Son: {esc(k["bitis_tarihi"])}</span>')

    next_note = ""
    if h_normal.get("sonraki_kademe"):
        sn = h_normal["sonraki_kademe"]
        next_note = (
            f'<p class="note"><b>Toplu alım fırsatı:</b> Aynı markadan başka kategori ekleyip '
            f'{esc(tl(sn["esik_try"]))} eşiğine ulaşırsanız ({esc(tl(sn["eksik_try"]))} fark), '
            f'indirim {esc(tl(sn["yeni_indirim_try"]))} olur (+{esc(tl(sn["ek_indirim_kazanci_try"]))} ek kazanç).</p>'
        )
    kademeler_str = " · ".join(esc(kd["etiket"]) for kd in k["kademeler"])
    return (
        f'<div class="obs"><h4>{ico("spark")} Aktif marka / toplu sepet kampanyası: {esc(k["baslik"])}</h4>'
        f'<div class="obs-meta">{"".join(chips)}</div>'
        f'<p class="muted">Kademeler: {kademeler_str}</p>{next_note}</div>'
    )


def score_ring_svg(kirilim: list[dict], total: int | float, size: int = 48, stroke_w: int = 5, big: bool = False) -> str:
    """100 üzerinden çok renkli segmentli SVG puan halkası üretir."""
    import math

    cx = cy = size / 2
    r = cx - stroke_w
    circ = 2 * math.pi * r
    segs = []
    offset = 0.0
    gap = 1.6 if len(kirilim) > 1 else 0.0
    for k in kirilim:
        raw_len = (float(k["puan"]) / 100.0) * circ
        draw_len = max(0.0, raw_len - gap) if raw_len > gap else raw_len
        segs.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.2f}" fill="none" '
            f'stroke="{esc(safe_color(k.get("renk")))}" stroke-width="{stroke_w}" stroke-linecap="butt" '
            f'stroke-dasharray="{draw_len:.2f} {circ:.2f}" stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {cx:.1f} {cy:.1f})"/>'
        )
        offset += raw_len
    txt_cls = "ring-num-big tnum" if big else "ring-num tnum"
    sub = f'<text x="{cx:.1f}" y="{cy + 18:.1f}" text-anchor="middle" class="ring-sub">/ 100</text>' if big else ""
    ty = cy + (2 if big else 4.5)
    return (
        f'<svg class="ring-svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" aria-hidden="true">'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.2f}" fill="none" stroke="var(--sunk)" stroke-width="{stroke_w}"/>'
        f'{"".join(segs)}'
        f'<text x="{cx:.1f}" y="{ty:.1f}" text-anchor="middle" class="{txt_cls}">{int(round(total))}</text>{sub}'
        f"</svg>"
    )


def score_cell_html(u: dict) -> str:
    """Satır veya kart için çok renkli puan halkası butonu (veya klasik bar) döndürür."""
    puan = u.get("puan") or 0
    kirilim = u.get("puan_kirilimi")
    if not kirilim:
        return (
            f'<span class="score"><span class="score-n tnum">{puan}</span>'
            f'<span class="bar"><i style="width:{puan}%"></i></span></span>'
        )
    payload = esc(json.dumps({"title": f"{u['marka']} {u['model']}", "puan": puan, "items": kirilim}, ensure_ascii=False))
    dots = "".join(
        f'<i style="background:{esc(safe_color(k.get("renk")))}" title="{esc(k["kriter"])}: {k["puan"]}/{k["maks"]}"></i>'
        for k in kirilim
    )
    return (
        f'<button type="button" class="ring-btn" data-score-detail="{payload}" '
        f'aria-label="Puan detayı: {puan}/100. Kriter dağılımını aç">'
        f'{score_ring_svg(kirilim, puan, size=50, stroke_w=5)}'
        f'<span class="ring-meta"><span class="ring-dots">{dots}</span><small>Kırılım</small></span>'
        f"</button>"
    )


def render_links(u: dict) -> str:
    """Çoklu parça linki varsa açılır buton, tekil URL varsa doğrudan buton döndürür."""
    linkler = [lk for lk in (u.get("linkler") or []) if isinstance(lk, dict) and safe_http_url(lk.get("url"))]
    if linkler:
        items = "".join(
            f'<a href="{esc(safe_http_url(lk["url"]))}" target="_blank" rel="noopener noreferrer">{esc(lk["etiket"])} {ico("link")}</a>'
            for lk in linkler
        )
        return (
            f'<details class="link-dd"><summary class="btn">Parça linkleri ({len(linkler)}) {ico("chev")}</summary>'
            f'<div class="link-menu">{items}</div></details>'
        )
    u_url = safe_http_url(u.get("url"))
    if u_url:
        return f'<a class="btn" href="{esc(u_url)}" target="_blank" rel="noopener noreferrer">Resmi sayfa {ico("link")}</a>'
    return '<span class="btn is-off">Resmi link yok</span>'


def seller_badges(oz: dict | None) -> tuple[list[tuple[str, str]], bool]:
    """Satıcı ve kargo durumuna göre rozet listesi ve kargo-belirsiz bayrağı döndürür."""
    if not oz:
        return [], False
    en_ucuz = oz.get("en_ucuz") or {}
    resmi = oz.get("en_ucuz_resmi")
    badges: list[tuple[str, str]] = []
    if resmi:
        if en_ucuz.get("satici_turu") in ("resmi", "yetkili"):
            badges.append(("Resmi", "good"))
        else:
            r_price = tl(resmi.get("toplam"))
            badges.append((f"Resmi: {r_price}" if r_price else "Resmi", "good"))
    if en_ucuz.get("satici_uyari") and en_ucuz.get("satici_puani") is not None:
        badges.append((f"⚠️ {en_ucuz['satici_puani']:.1f}/10", "warn"))
    taksit = en_ucuz.get("taksit") or (resmi.get("taksit") if resmi else None)
    if taksit:
        badges.append((str(taksit), ""))
    kargo_belirsiz = en_ucuz.get("kargo") is None
    return badges, kargo_belirsiz


def sv(u: dict, key: str):
    cell = u["specs"].get(key)
    return None if not cell else cell.get("value")


def format_expr(u: dict, expr: str) -> str | None:
    """'kapali_genislik_cm/acik_genislik_cm × derinlik_cm × yukseklik_cm cm' gibi şablonları veya tekil spec'i biçimler."""
    if expr.startswith("tmpl:"):
        tmpl = expr[5:]
        parts = []
        # Özel birleşik boyut formatı: {a}/{b} × {c} × {d}
        def repl(m):
            val = sv(u, m.group(1))
            return cm(val) if val is not None else "?"

        rendered = re.sub(r"\{([a-z0-9_]+)\}", repl, tmpl)
        return rendered
    val = sv(u, expr)
    if val is None:
        return None
    if isinstance(val, bool):
        return "Evet" if val else "Hayır"
    if isinstance(val, (int, float)):
        return f"{cm(val)} cm" if expr.endswith("_cm") else str(cm(val))
    return str(val)


def dim_summary(u: dict, cfg: dict) -> str:
    return format_expr(u, cfg["dim_summary_expr"]) or "veri yok"


def pricing_of(oz: dict | None) -> dict:
    if not oz:
        return {}
    web = [x for x in oz["guncel"] if x["satici_turu"] != "magaza"]
    mag = [x for x in oz["guncel"] if x["satici_turu"] == "magaza"]
    notes = [x["not"] for x in sorted(oz["guncel"], key=lambda x: x["satici_turu"] == "magaza") if x.get("not")]
    return {
        "web_try": web[0]["toplam"] if web else None,
        "store_try": mag[0]["toplam"] if mag else None,
        "list_try": next((x["liste_fiyat"] for x in web if x.get("liste_fiyat")), None),
        "price_note": " ".join(notes),
    }


def best_price(pricing: dict) -> tuple[float | None, str]:
    opts = [(pricing.get("web_try"), "Web"), (pricing.get("store_try"), "Mağaza")]
    opts = [o for o in opts if o[0]]
    return min(opts) if opts else (None, "")


def eval_rule(u: dict, rule: dict) -> bool:
    """Yapılandırmadaki basit filtre/chip kurallarını değerlendirir."""
    kind = rule.get("type", "spec_contains")
    val = sv(u, rule["spec"])
    text = "" if val is None else str(val).lower()
    if kind == "spec_contains":
        return any(kw.lower() in text for kw in rule.get("any", []))
    if kind == "spec_not_equals":
        cw, ow = sv(u, rule["spec"]), sv(u, rule["other_spec"])
        mech = str(sv(u, rule.get("mech_spec", "")) or "").lower()
        return ow != cw and ("sabit" not in mech)
    if kind == "spec_gte":
        return isinstance(val, (int, float)) and val >= rule["value"]
    if kind == "spec_true":
        return bool(val) is True
    return False


def preflight_check(folder: Path, raw: dict, gozlemler: list[dict], img_dir: Path, strict: bool = False) -> dict[str, list[str]]:
    """Panel üretmeden önce eksik fiyat, eksik/arama URL ve eksik görselleri yakalar."""
    no_price, bad_url, no_img = [], [], []
    obs_ids = {g["urun_id"] for g in gozlemler}
    for u in raw["urunler"]:
        uid = u["id"]
        if uid not in obs_ids:
            no_price.append(uid)
        url = u.get("url")
        linkler = u.get("linkler") or []
        urls_to_check = ([url] if url else []) + [
            lk.get("url") for lk in linkler if isinstance(lk, dict) and lk.get("url")
        ]
        if not urls_to_check or any(ud.SEARCH_LINK.search(x) or not safe_http_url(x) for x in urls_to_check):
            bad_url.append(uid)
        img_url = (u.get("gorsel") or {}).get("url")
        if not ensure_image(img_dir, uid, img_url):
            no_img.append(uid)
    report = {"fiyatsiz": no_price, "gecersiz_veya_eksik_url": bad_url, "gorselsiz": no_img}
    if any(report.values()):
        print(
            f"[ÖN KONTROL UYARISI] {folder.name}: "
            f"fiyatsız={len(no_price)}, url_eksik={len(bad_url)}, görselsiz={len(no_img)}"
        )
        for k, v in report.items():
            if v:
                print(f"   ! {k}: {', '.join(v)}")
        if strict:
            raise SystemExit("Ön kontrol katı modda (--strict) başarısız oldu; eksikler giderilmeden HTML üretilmedi.")
    else:
        print(f"[ÖN KONTROL TAMAM] {folder.name}: tüm ürünlerde fiyat, URL ve görsel mevcut.")
    return report


def build_panel(folder: Path, embed: bool = False, strict: bool = False) -> Path:
    cfg = json.loads((folder / "panel_config.json").read_text(encoding="utf-8"))
    urunler_path = folder / cfg["urunler_file"]
    obs_path = folder / cfg.get("gozlemler_file", "fiyat_gozlemleri.jsonl")
    img_dir = folder / "images"
    out_name = cfg["out_html"]
    if embed:
        out_name = out_name.replace(".html", "_paylasilabilir.html")
    out_html = folder / out_name

    # Doğrulama kapısı (AGENTS.md Kural 15)
    errs, _ = ud.validate_file(urunler_path)
    if errs:
        raise SystemExit(f"Doğrulama hatası ({urunler_path}):\n" + "\n".join(errs))

    raw = json.loads(urunler_path.read_text(encoding="utf-8"))
    gozlemler = fg.oku(obs_path)
    k_errs, k_warns = sk.dogrula_kampanyalar()
    if k_errs:
        raise SystemExit("Kampanya doğrulama hatası (data/kampanyalar.json):\n" + "\n".join(k_errs))
    for kw in k_warns:
        print(f"[KAMPANYA UYARISI] {kw}")
    kampanyalar = sk.yukle_kampanyalar()
    preflight_check(folder, raw, gozlemler, img_dir, strict=strict)

    enriched = []
    for u in raw["urunler"]:
        oz = fg.ozet(gozlemler, u["id"])
        p = pricing_of(oz)
        bp, src = best_price(p)
        enriched.append((u, oz, p, bp, src))

    enriched.sort(key=lambda t: (-(t[0].get("puan") or 0), t[3] or 999999999))
    total = len(enriched)
    by_id = {u["id"]: (u, oz, p, bp, src) for u, oz, p, bp, src in enriched}
    user_count = sum(1 for u, *_ in enriched if u.get("ekleyen", "Kullanıcı") != "AI")
    ai_count = total - user_count

    # ---------- Üst 3 öneri (her zaman tam 3 kart) ----------
    pick_html = []
    for pk in cfg["picks"][:3]:
        u, oz, p, price, src = by_id[pk["id"]]
        ev = u.get("degerlendirme", {})
        dims_str = dim_summary(u, cfg)
        copy_txt = f"{u['marka']} {u['model']} | {src or 'Fiyat'}: {tl(price) or 'veri yok'} | {dims_str}"
        link = render_links(u)
        s_badges, kargo_belirsiz = seller_badges(oz)
        pick_badges_html = (
            f'<div class="chips pick-badges">{"".join(f"<span class=\"chip {esc(k)}\">{esc(t)}</span>" for t, k in s_badges)}</div>'
            if s_badges
            else ""
        )
        facts = []
        for f in pk["facts"]:
            if f["kind"] == "price":
                kargo_note = ' <span class="kargo-unk">(+kargo belirsiz)</span>' if kargo_belirsiz else ""
                facts.append(
                    f"<div><dt>{esc(f['label'].format(src=(src or 'fiyat').lower()))}</dt>"
                    f"<dd class='tnum price-dd'><span>{tl(price) or 'veri yok'}{kargo_note}</span>{price_hist_btn(u, oz)}</dd></div>"
                )
            elif f["kind"] == "dim":
                facts.append(f"<div><dt>{esc(f['label'])}</dt><dd class='tnum'>{esc(dims_str)}</dd></div>")
            else:
                facts.append(f"<div><dt>{esc(f['label'])}</dt><dd>{na(format_expr(u, f['spec']))}</dd></div>")
        cls = "pick-main" if pk.get("main") else "pick-side"
        img_url = (u.get("gorsel") or {}).get("url")
        pick_html.append(
            f"""
        <article class="pick {cls}">
          {photo(img_dir, u["id"], img_url, 760, "pick-img", u["marka"] + " " + u["model"], embed=embed, hide_if_missing=True)}
          <div class="pick-top"><span class="tag">{esc(pk['role'])}</span>{score_cell_html(u) if u.get('puan_kirilimi') else f'<span class="pick-score tnum">{u.get("puan") or 0}<small>/100</small></span>'}</div>
          <h3>{esc(u['marka'])} {esc(u['model'])}</h3>
          {pick_badges_html}
          <div class="bar"><i style="width:{u.get('puan') or 0}%"></i></div>
          <p class="pick-why">{esc(ev.get('dayaniklilik_notu', ''))}</p>
          <dl class="pick-facts">{''.join(facts)}</dl>
          <div class="actions"><button class="btn" data-copy="{esc(copy_txt)}">{ico('copy')} Kopyala</button>{link}</div>
        </article>"""
        )

    # ---------- Filtre Kontrolleri & Veri Öznitelikleri ----------
    custom_filter_html = []
    for flt in cfg.get("custom_filters", []):
        opts = "".join(f'<option value="{esc(o["value"])}">{esc(o["label"])}</option>' for o in flt["options"])
        custom_filter_html.append(f'<label>{esc(flt["label"])}<select class="c-flt" data-key="{esc(flt["key"])}">{opts}</select></label>')

    num_filter_html = []
    for nf in cfg.get("num_filters", []):
        num_filter_html.append(
            f'<label>{esc(nf["label"])}<input class="n-flt" data-key="{esc(nf["key"])}" type="number" inputmode="numeric" placeholder="{esc(nf["placeholder"])}"></label>'
        )

    # ---------- Satırlar ----------
    has_any_img = any(ensure_image(img_dir, u["id"], (u.get("gorsel") or {}).get("url")) for u, *_ in enriched)
    rows = []
    cmp_map = {}
    brand_colors = cfg.get("brand_colors", {})
    row_bars = cfg["row_bars"]
    has_bars = bool(row_bars)
    for i, (u, oz, p, price, src) in enumerate(enriched, 1):
        ev = u.get("degerlendirme", {})
        other = None
        if price:
            if src == "Web" and p.get("store_try"):
                other = f"Mağaza {tl(p['store_try'])}"
            elif src == "Mağaza" and p.get("web_try"):
                other = f"Web {tl(p['web_try'])}"

        chips = []
        if u.get("ekleyen") == "AI":
            chips.append(("AI Ekledi", "ai"))
        for ch in cfg.get("chips", []):
            if eval_rule(u, ch):
                chips.append((ch["true_label"], ch.get("true_cls", "good")))
            elif ch.get("false_label"):
                chips.append((ch["false_label"], ch.get("false_cls", "")))
        for sf in cfg.get("spec_chips", []):
            val = sv(u, sf["spec"])
            if val is not None:
                lbl = sf["template"].format(val=cm(val))
                ok = sf.get("good_gte") is not None and isinstance(val, (int, float)) and val >= sf["good_gte"]
                chips.append((lbl, "good" if ok else ""))
        s_badges, kargo_belirsiz = seller_badges(oz)
        chips.extend(s_badges)
        chip_html = "".join(f'<span class="chip {esc(k)}">{ico("spark") if k == "ai" else ""}{esc(t)}</span>' for t, k in chips)

        data_attrs = [
            f'data-brand="{esc(u["marka"])}"',
            f'data-source="{esc(u.get("ekleyen", "Kullanıcı"))}"',
            f'data-score="{u.get("puan") or 0}"',
            f'data-price="{int(round(price)) if price else ""}"',
        ]
        for flt in cfg.get("custom_filters", []):
            matched_val = flt.get("default_val", "other")
            for o in flt["options"]:
                if o["value"] != "all" and "rule" in o and eval_rule(u, o["rule"]):
                    matched_val = o["value"]
                    break
            data_attrs.append(f'data-{esc(flt["key"])}="{esc(matched_val)}"')
        for nf in cfg.get("num_filters", []):
            v = sv(u, nf["spec"])
            data_attrs.append(f'data-{esc(nf["key"])}="{v if isinstance(v, (int, float)) else 999}"')

        bar_lines = []
        for rb in row_bars:
            v = sv(u, rb["spec"])
            pct = 0 if not isinstance(v, (int, float)) else max(6, min(100, (v - rb["min"]) / rb["span"] * 100))
            bar_lines.append(
                f'<span class="size-line"><em>{esc(rb["abbr"])}</em><span class="bar thin"><i style="width:{pct:.1f}%"></i></span><span class="tnum">{cm(v) or "—"}</span></span>'
            )

        cols_html = []
        cmp_specs = []
        for sec in cfg["detail_sections"]:
            pairs = []
            for item in sec["fields"]:
                if item.get("expr"):
                    txt = format_expr(u, item["expr"])
                    pairs.append((item["label"], f"<span class='tnum'>{esc(txt)}</span>" if txt else na(None)))
                    cmp_specs.append([item["label"], txt or "veri yok"])
                else:
                    val_txt = format_expr(u, item["spec"])
                    pairs.append((item["label"], na(val_txt)))
                    cmp_specs.append([item["label"], val_txt or "veri yok"])
            note_html = f'<p class="note">{esc(ev.get("dayaniklilik_notu", ""))}</p>' if sec.get("show_durability_note") else ""
            cols_html.append(f'<section><h4>{ico(sec["icon"])} {esc(sec["title"])}</h4>{dl(pairs)}{note_html}</section>')

        cols_cls = "cols3" if len(cols_html) == 3 else "cols2-top"
        pros_list = ev.get("artilar", []) + ev.get("olumlu_yorum", [])
        cons_list = ev.get("eksiler", []) + ev.get("olumsuz_yorum", [])
        pros = "".join(f"<li>{esc(x)}</li>" for x in pros_list)
        cons = "".join(f"<li>{esc(x)}</li>" for x in cons_list)
        copy_txt = f"{u['marka']} {u['model']} | Mağaza {tl(p.get('store_try')) or 'veri yok'} | Web {tl(p.get('web_try')) or 'veri yok'} | {dim_summary(u, cfg)}"
        link = render_links(u)
        img_url = (u.get("gorsel") or {}).get("url")
        kaynak_not = (
            "Görsel: kendi mağaza fotoğrafınız (resmi katalogda bu model yok)"
            if (u.get("gorsel") or {}).get("kaynak") == "kullanici_foto"
            else "Görsel: resmi marka sayfası. Renk ve kombinasyon mağaza seçimine göre değişebilir."
        )
        hero_img = photo(img_dir, u["id"], img_url, 760, "detail-img", u["marka"] + " " + u["model"], embed=embed, hide_if_missing=True)
        hero_fig = f'<figure class="hero-img">{hero_img}<figcaption>{esc(kaynak_not)}</figcaption></figure>' if hero_img else ""
        dot_color = brand_colors.get(u["marka"], "#777")

        spec_dates = [c.get("cekilme_tarihi") for c in u["specs"].values() if isinstance(c, dict) and c.get("cekilme_tarihi")]
        spec_proofs = sorted({c.get("dogrulama") for c in u["specs"].values() if isinstance(c, dict) and c.get("dogrulama") and c.get("dogrulama") != "tahmin-yok"})
        proof_line = ""
        if spec_proofs or spec_dates:
            p_str = ", ".join(spec_proofs) if spec_proofs else "katalog"
            d_str = max(spec_dates) if spec_dates else "veri yok"
            proof_line = f" · Teknik veri kanıtı: {p_str} ({d_str})"

        en_ucuz = oz.get("en_ucuz") if oz else None
        resmi_obs = oz.get("en_ucuz_resmi") if oz else None
        kargo_val = en_ucuz.get("kargo") if en_ucuz else None
        kargo_str = "Ücretsiz" if kargo_val == 0 else (tl(kargo_val) if kargo_val is not None else "Belirsiz")
        cmp_map[u["id"]] = {
            "id": u["id"],
            "title": f"{u['marka']} {u['model']}",
            "puan": u.get("puan") or 0,
            "price": tl(price) or "veri yok",
            "src": src or "—",
            "kargo": kargo_str,
            "satici": en_ucuz.get("satici") if en_ucuz else "veri yok",
            "satici_puani": en_ucuz.get("satici_puani") if en_ucuz else None,
            "resmi": tl(resmi_obs["toplam"]) if resmi_obs else None,
            "taksit": (en_ucuz.get("taksit") if en_ucuz else None) or (resmi_obs.get("taksit") if resmi_obs else None),
            "specs": cmp_specs,
            "artilar": pros_list,
            "eksiler": cons_list,
        }

        size_cell = f'<span class="size">{"".join(bar_lines)}</span>' if has_bars else ""
        kargo_small = ' <span class="kargo-unk">(+kargo belirsiz)</span>' if kargo_belirsiz else ""
        uid_esc = esc(u["id"])
        cmp_cell = (
            f'<span class="cmp-wrap"><input type="checkbox" class="cmp-cb" id="cmp-{uid_esc}" '
            f'data-cmp-id="{uid_esc}" aria-label="{esc(u["marka"])} {esc(u["model"])} kıyasla">'
            f'<label class="cmp-lbl" for="cmp-{uid_esc}">Kıyasla</label></span>'
        )

        rows.append(
            f"""
      <details class="row" {' '.join(data_attrs)}>
        <summary>
          <span class="rank tnum">{i}</span>
          {photo(img_dir, u["id"], img_url, 200, "thumb", u["marka"] + " " + u["model"], embed=embed, hide_if_missing=not has_any_img)}
          <span class="who">
            <span class="name"><i class="dot" style="background:{esc(dot_color)}"></i>{esc(u['marka'])} <b>{esc(u['model'])}</b></span>
            <span class="chips">{chip_html}</span>
          </span>
          {score_cell_html(u)}
          <span class="price"><span class="price-line"><b class="tnum">{tl(price) or 'veri yok'}</b>{price_hist_btn(u, oz)}</span><small>{esc(src or 'Fiyat')}{' · ' + esc(other) if other else ''}{kargo_small}</small></span>
          {size_cell}
          {cmp_cell}
          <span class="chev">{ico('chev')}</span>
        </summary>
        <div class="detail">
          {hero_fig}
          <div class="{cols_cls}">{''.join(cols_html)}</div>
          <div class="cols2">
            <section><h4 class="h-good">{ico('check')} Artılar ve beğeniler</h4><ul class="ul-good">{pros}</ul></section>
            <section><h4 class="h-bad">{ico('alert')} Eksiler ve şikayet kayıtları</h4><ul class="ul-bad">{cons}</ul></section>
          </div>
          {obs_block(oz)}
          {kampanya_block(u["marka"], price, kampanyalar)}
          <div class="detail-foot">
            <p class="muted">{esc(p.get('price_note', ''))}<br>Kaynaklar: {esc(', '.join(ev.get('kaynaklar', [])))}{esc(proof_line)}</p>
            <div class="actions"><button class="btn" data-copy="{esc(copy_txt)}">{ico('copy')} Kopyala</button>{link}</div>
          </div>
        </div>
      </details>"""
        )

    # ---------- Rehber Sekmesi ----------
    rehber = raw.get("rehber") or {}
    bkey = cfg["guide"]["brand_rules_key"]
    tkey = cfg["guide"]["table_key"]
    raw_brands = rehber.get(bkey) if bkey in rehber else raw.get(bkey, {})
    if isinstance(raw_brands, dict):
        brand_cols = "".join(
            f"<section><h3>{esc(b)}</h3><p>{esc(t)}</p></section>" for b, t in raw_brands.items()
        )
    elif isinstance(raw_brands, list):
        brand_cols = "".join(
            f"<section><h3>{esc(item.get('marka', ''))}</h3><p>{esc(item.get('not', ''))}</p></section>"
            for item in raw_brands
            if isinstance(item, dict)
        )
    else:
        brand_cols = ""

    raw_table = rehber.get(tkey) if tkey in rehber else raw.get(tkey, [])
    table_rows_list = []
    for r in raw_table:
        if isinstance(r, dict):
            table_rows_list.append(
                f"<tr><th scope='row'>{esc(r.get('type', ''))}</th><td>{esc(r.get('pros', ''))}</td>"
                f"<td>{esc(r.get('cons', ''))}</td><td>{esc(r.get('best_for', ''))}</td></tr>"
            )
        elif isinstance(r, (list, tuple)) and len(r) >= 3:
            c0, c1, c2 = r[0], r[1], r[2]
            c3 = r[3] if len(r) >= 4 else ""
            table_rows_list.append(
                f"<tr><th scope='row'>{esc(c0)}</th><td>{esc(c1)}</td><td>{esc(c2)}</td><td>{esc(c3)}</td></tr>"
            )
    table_rows = "".join(table_rows_list)
    watch_li = "".join(f"<li>{esc(w)}</li>" for w in cfg["watch_notes"])
    room_li = "".join(f"<li>{esc(r)}</li>" for r in cfg["guide"]["room_rules"])
    check_li = "".join(f'<li><label><input type="checkbox"><span>{esc(c)}</span></label></li>' for c in cfg["guide"]["checklist"])
    brand_opts = "".join(f"<option>{esc(b)}</option>" for b in sorted({u["marka"] for u, *_ in enriched}))
    sort_opts = "".join(f'<option value="{esc(s["value"])}">{esc(s["label"])}</option>' for s in cfg["sort_options"])

    grid_cls = ("" if has_any_img else " no-thumb") + ("" if has_bars else " no-bars")
    page = TEMPLATE
    replacements = {
        "%%TITLE%%": esc(cfg["title"]),
        "%%SUBTITLE%%": esc(f"{total} model · {cfg['subtitle_unit']} · güncelleme {raw['updated_at']}"),
        "%%LEAD%%": esc(cfg["lead"]),
        "%%PICKS%%": "".join(pick_html),
        "%%WATCH%%": watch_li,
        "%%SCORING_NOTE%%": esc(raw.get("puanlama_notu", "")),
        "%%SORT_OPTS%%": sort_opts,
        "%%BRAND_OPTS%%": brand_opts,
        "%%TOTAL%%": str(total),
        "%%USER_COUNT%%": str(user_count),
        "%%AI_COUNT%%": str(ai_count),
        "%%CUSTOM_FILTERS%%": "".join(custom_filter_html),
        "%%NUM_FILTERS%%": "".join(num_filter_html),
        "%%PRICE_COL%%": esc(cfg["price_col_label"]),
        "%%SIZE_HDR%%": f"<span>{esc(cfg['size_col_label'])}</span>" if has_bars else "",
        "%%ROWS%%": "".join(rows),
        "%%GRID_CLS%%": grid_cls,
        "%%THUMB_HDR%%": "<span></span>" if has_any_img else "",
        "%%CMP_DATA%%": json.dumps(cmp_map, ensure_ascii=False).replace("</", "<\\/"),
        "%%GUIDE_TITLE%%": esc(cfg["guide"]["title"]),
        "%%GUIDE_LEAD%%": esc(cfg["guide"]["lead"]),
        "%%BRANDCOLS%%": brand_cols,
        "%%TABLE_TITLE%%": esc(cfg["guide"]["table_title"]),
        "%%TABLE_TH%%": esc(cfg["guide"]["table_first_col"]),
        "%%TABLE_ROWS%%": table_rows,
        "%%ROOM_TITLE%%": esc(cfg["guide"]["room_title"]),
        "%%ROOM_RULES%%": room_li,
        "%%CHECK_TITLE%%": esc(cfg["guide"]["checklist_title"]),
        "%%CHECKLIST%%": check_li,
        "%%CHECKLIST_KEY%%": js_str(cfg["guide"]["checklist_key"]),
        "%%WIDTH_SORT_KEY%%": js_str(cfg.get("width_sort_key", "width")),
    }
    for k, v in replacements.items():
        page = page.replace(k, v)

    out_html.write_text(page, encoding="utf-8")
    mod_str = "paylaşılabilir (base64)" if embed else "hafif (göreli görsel)"
    print(f"HTML üretildi [{mod_str}]: {out_html} ({total} model, {out_html.stat().st_size // 1024} KB)")
    dy.guncelle(
        folder,
        durum="tamam",
        tamamlanan_ekle=f"{out_html.name} üretildi ({total} model)",
        son_cikti=out_html.name,
    )
    return out_html


TEMPLATE = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%%TITLE%%</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700&family=Hanken+Grotesk:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#edf1ef; --surface:#fbfcfb; --sunk:#e3e9e6; --ink:#17201c; --muted:#58645e; --line:#d3dbd7;
  --accent:#1d5c49; --accent-soft:#dcebe4; --warn:#8d3a14; --warn-soft:#f6e3d8;
  --r:14px; --r-s:8px;
  --display:'Bricolage Grotesque','Segoe UI',system-ui,sans-serif;
  --body:'Hanken Grotesk','Segoe UI',system-ui,sans-serif;
  --ease:cubic-bezier(.16,1,.3,1);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scrollbar-color:#b7c3bd var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:400 15px/1.55 var(--body);-webkit-font-smoothing:antialiased}
::selection{background:var(--accent);color:#fff}
::-webkit-scrollbar{width:11px}::-webkit-scrollbar-thumb{background:#b7c3bd;border-radius:8px;border:3px solid var(--bg)}
.tnum{font-variant-numeric:tabular-nums}
.ico{width:1.05em;height:1.05em;flex:none}
a{color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}
.wrap{max-width:1180px;margin:0 auto;padding:0 20px}

.top{position:sticky;top:0;z-index:5;background:color-mix(in srgb,var(--bg) 92%,transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.top .wrap{display:flex;align-items:center;gap:20px;flex-wrap:wrap;padding-top:12px;padding-bottom:12px}
.top h1{font:700 1.3rem/1.1 var(--display);margin:0;letter-spacing:-.01em;margin-right:auto}
.top h1 small{display:block;font:400 .78rem/1.4 var(--body);color:var(--muted);letter-spacing:0;margin-top:3px}
.tabs{display:flex;gap:4px;background:var(--sunk);padding:4px;border-radius:12px;max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}
.tab{border:0;background:transparent;font:500 .88rem var(--body);color:var(--muted);padding:10px 14px;min-height:42px;border-radius:9px;cursor:pointer;white-space:nowrap;touch-action:manipulation;-webkit-tap-highlight-color:transparent;transition:background .2s,color .2s}
.tab:hover{color:var(--ink)}
.tab[aria-selected=true]{background:var(--surface);color:var(--ink);box-shadow:0 1px 2px rgba(20,50,40,.12),0 4px 12px -6px rgba(20,50,40,.18)}
main{padding:28px 0 88px}
.has-js .panel[hidden]{display:none}
.noscript-note{margin:0 0 18px;padding:12px 14px;border-radius:12px;background:var(--warn-soft);color:var(--warn);font-size:.84rem;border:1px solid color-mix(in srgb,var(--warn) 25%,transparent)}

.bar{display:block;height:7px;background:var(--sunk);border-radius:99px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--accent);border-radius:99px;transform-origin:left;animation:grow .9s var(--ease) both}
.bar.thin{height:5px}.bar.thin i{background:#7e8f86}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
.tag{display:inline-block;font:600 .74rem var(--body);padding:3px 9px;border-radius:99px;background:var(--accent-soft);color:var(--accent)}
.btn{display:inline-flex;align-items:center;gap:7px;font:500 .84rem var(--body);padding:8px 13px;border-radius:10px;border:1px solid var(--line);background:var(--surface);color:var(--ink);text-decoration:none;cursor:pointer;transition:border-color .2s,background .2s,transform .2s}
.btn:hover{border-color:var(--accent);background:#fff}
.btn:active{transform:translateY(1px)}
.btn.is-off{color:var(--muted);border-style:dashed;cursor:default}
.btn.is-ok{background:var(--accent);color:#fff;border-color:var(--accent)}
.btn.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.btn.primary:hover:not(:disabled){background:#164a3a;border-color:#164a3a;color:#fff}
.btn:disabled{opacity:.48;cursor:not-allowed}
.actions{display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start}
.link-dd{position:relative}
.link-dd>summary{list-style:none;white-space:nowrap;width:max-content}
.link-dd>summary::-webkit-details-marker{display:none}
.link-dd[open]>summary{border-color:var(--accent);background:#fff}
.link-menu{position:absolute;left:0;bottom:calc(100% + 6px);z-index:12;min-width:290px;max-width:360px;background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:6px;display:grid;gap:2px;box-shadow:0 12px 28px -10px rgba(0,0,0,.14)}
.link-menu a{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:8px 10px;border-radius:8px;text-decoration:none;font-size:.83rem;color:var(--ink);transition:background .15s}
.link-menu a:hover{background:var(--accent-soft);color:var(--accent)}
.na{color:#55625b;font-style:italic}
.kargo-unk{color:var(--warn);font-weight:600;font-size:.74rem}
.pick-badges{margin-top:-2px}
.muted{color:var(--muted);font-size:.83rem;margin:0}
h2{font:700 1.5rem/1.2 var(--display);letter-spacing:-.01em;margin:0 0 6px}
.lead{color:var(--muted);margin:0 0 20px;max-width:68ch}

.picks{display:grid;grid-template-columns:1.35fr 1fr 1fr;gap:16px;align-items:stretch}
.pick{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);padding:20px;display:flex;flex-direction:column;gap:12px;box-shadow:0 1px 2px rgba(20,50,40,.05),0 12px 28px -18px rgba(20,50,40,.25)}
.pick-main{border-color:var(--accent);background:linear-gradient(180deg,#fff,var(--surface))}
.pick-img{width:100%;aspect-ratio:4/3;object-fit:contain;border-radius:10px;background:#fff;padding:6px;border:1px solid var(--line)}
.thumb{width:96px;height:72px;object-fit:contain;border-radius:8px;background:#fff;padding:3px;border:1px solid var(--line)}
.ph{display:block}
.hero-img{margin:16px 0 0;display:grid;gap:6px}
.detail-img{width:100%;max-height:340px;object-fit:contain;border-radius:12px;background:#fff;padding:8px;border:1px solid var(--line)}
.hero-img figcaption{font-size:.76rem;color:var(--muted)}
.pick-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.pick-score{font:700 1.7rem/1 var(--display);color:var(--accent)}
.pick-score small{font:500 .8rem var(--body);color:var(--muted)}
.pick h3{font:700 1.2rem/1.25 var(--display);margin:0;letter-spacing:-.01em}
.pick-main h3{font-size:1.45rem}
.pick-why{margin:0;color:var(--muted);font-size:.9rem}
.pick-facts{margin:0;display:grid;gap:8px;font-size:.88rem}
.pick-facts div{display:flex;justify-content:space-between;gap:12px;border-top:1px solid var(--line);padding-top:8px}
.pick-facts dt{color:var(--muted);white-space:nowrap}.pick-facts dd{margin:0;text-align:right;font-weight:500}
.pick .actions{margin-top:auto;padding-top:4px}
.watch{margin-top:24px;background:var(--warn-soft);border-radius:var(--r);padding:18px 20px}
.watch h3{font:700 1rem var(--display);margin:0 0 8px;color:var(--warn);display:flex;gap:8px;align-items:center}
.watch ul{margin:0;padding-left:18px;display:grid;gap:5px;font-size:.9rem}
.watch .btn{margin-top:12px}
.how{margin-top:16px;font-size:.82rem;color:var(--muted)}

.tools{display:flex;flex-wrap:wrap;gap:12px 18px;align-items:end;background:var(--surface);border:1px solid var(--line);border-radius:var(--r);padding:14px 16px;margin-bottom:14px}
.tools label{display:grid;gap:4px;font:500 .76rem var(--body);color:var(--muted)}
.tools select,.tools input{font:400 .9rem var(--body);color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:var(--r-s);padding:7px 9px;min-height:36px}
.tools input{width:116px}
.count{margin-left:auto;font:600 .88rem var(--body);color:var(--accent);align-self:center}
.legend{display:grid;grid-template-columns:44px 96px minmax(0,2.3fr) 146px 146px 146px 78px 28px;gap:14px;padding:0 16px 8px;font:500 .74rem var(--body);color:var(--muted)}

.list{display:grid;gap:10px}
.row{background:var(--surface);border:1px solid var(--line);border-radius:var(--r);transition:border-color .2s,box-shadow .25s}
.row:hover{border-color:#aebdb5}
.row[open]{border-color:var(--accent);box-shadow:0 14px 34px -22px rgba(30,60,45,.5)}
.row>summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:44px 96px minmax(0,2.3fr) 146px 146px 146px 78px 28px;gap:14px;align-items:center;padding:14px 16px}
.legend.no-thumb,.no-thumb .row>summary{grid-template-columns:44px minmax(0,2.3fr) 146px 146px 146px 78px 28px}
.legend.no-bars,.no-bars .row>summary{grid-template-columns:44px 96px minmax(0,2.3fr) 150px 160px 78px 28px}
.legend.no-thumb.no-bars,.no-thumb.no-bars .row>summary{grid-template-columns:44px minmax(0,2.3fr) 150px 160px 78px 28px}
.row>summary::-webkit-details-marker{display:none}
.rank{font:700 1.35rem/1 var(--display);color:#5b6861;text-align:center}
.row:first-child .rank,.row.top3 .rank{color:var(--accent)}
.who{display:grid;gap:7px;min-width:0}
.name{font-size:.95rem;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.name b{font:700 1.08rem var(--display)}
.dot{width:9px;height:9px;border-radius:50%;background:#999;flex:none}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{font:500 .72rem var(--body);padding:2px 8px;border-radius:99px;background:var(--sunk);color:#3f4a44;display:inline-flex;align-items:center;gap:4px}
.chip.good{background:var(--accent-soft);color:var(--accent)}
.chip.ai{background:#26395e;color:#f4f7fb;font-weight:600}
.chip.warn{background:var(--warn-soft);color:var(--warn)}
.score{display:grid;grid-template-columns:34px 1fr;gap:8px;align-items:center}
.score-n{font:700 1.2rem var(--display)}
.ring-btn{display:inline-flex;align-items:center;gap:9px;border:1px solid transparent;background:transparent;padding:6px 10px;min-height:44px;border-radius:12px;cursor:pointer;font-family:var(--body);color:var(--ink);touch-action:manipulation;-webkit-tap-highlight-color:transparent;position:relative;z-index:2;transition:background .18s,border-color .18s,transform .18s}
.ring-btn>*{pointer-events:none}
.ring-btn:hover{background:var(--sunk);border-color:var(--line);transform:scale(1.03)}
.ring-svg{flex:none;display:block}
.ring-num{font:700 14px var(--display);fill:var(--ink)}
.ring-num-big{font:700 32px var(--display);fill:var(--ink)}
.ring-sub{font:500 12px var(--body);fill:var(--muted)}
.ring-meta{display:grid;gap:3px;text-align:left}
.ring-meta small{font:500 .72rem var(--body);color:var(--muted)}
.ring-dots{display:flex;gap:3px}
.ring-dots i{width:7px;height:7px;border-radius:50%;display:block}
.score-modal{border:1px solid var(--line);border-radius:18px;padding:0;max-width:680px;width:calc(100% - 32px);background:var(--surface);color:var(--ink);box-shadow:0 24px 60px -18px rgba(0,0,0,.28)}
.score-modal::backdrop{background:rgba(15,24,20,.45);backdrop-filter:blur(4px)}
.score-modal[open]{animation:modalIn .22s var(--ease)}
@keyframes modalIn{from{opacity:0;transform:scale(.95)}to{opacity:1;transform:scale(1)}}
.sm-head{display:flex;justify-content:space-between;align-items:start;gap:14px;padding:20px 24px 14px;border-bottom:1px solid var(--line)}
.sm-head h3{font:700 1.2rem/1.25 var(--display);margin:0}
.sm-close{border:1px solid var(--line);background:var(--bg);color:var(--ink);width:32px;height:32px;border-radius:9px;cursor:pointer;font:600 1rem var(--body);display:grid;place-items:center}
.sm-close:hover{border-color:var(--accent)}
.sm-body{display:grid;grid-template-columns:168px 1fr;gap:24px;padding:22px 24px 24px;align-items:center}
.sm-ring{display:grid;place-items:center}
.sm-list{display:grid;gap:14px}
.sm-item{display:grid;gap:5px}
.sm-top{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:.9rem}
.sm-name{display:flex;align-items:center;gap:8px;font-weight:600}
.sm-dot{width:10px;height:10px;border-radius:50%;flex:none}
.sm-pts{font:700 .92rem var(--display)}
.sm-bar{height:7px;background:var(--sunk);border-radius:99px;overflow:hidden}
.sm-bar i{display:block;height:100%;border-radius:99px}
.sm-why{margin:0;font-size:.82rem;color:var(--muted)}
@media (max-width:640px){.sm-body{grid-template-columns:1fr}}
.price{display:grid;line-height:1.25}
.price b{font:700 1.02rem var(--display)}
.price small{color:var(--muted);font-size:.74rem}
.price-line{display:inline-flex;align-items:center;gap:6px}
.hist-btn{display:inline-grid;place-items:center;width:32px;height:32px;flex:none;padding:0;border-radius:9px;border:1px solid var(--line);background:var(--surface);color:var(--accent);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent;position:relative;z-index:2;transition:background .18s,border-color .18s}
.hist-btn>*{pointer-events:none}
.hist-btn::after{content:"";position:absolute;inset:-6px}
.hist-btn:hover{background:var(--accent-soft);border-color:var(--accent)}
.hist-btn .ico{width:16px;height:16px}
.pick-facts dd.price-dd{display:inline-flex;align-items:center;justify-content:flex-end;gap:8px}
.ph-modal{max-width:780px}
.ph-sub{margin:4px 0 0;font-size:.8rem;color:var(--muted)}
.ph-body{padding:18px 24px 24px;display:grid;gap:14px}
.ph-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:10px;margin:0}
.ph-stats>div{display:flex;flex-direction:column;gap:4px;min-width:0;background:var(--sunk);border-radius:var(--r-s);padding:10px 12px;border-bottom:0}
.ph-stats dt{font:500 .74rem var(--body);color:var(--muted)}
.ph-stats dd{margin:0;font:700 1rem/1.25 var(--display);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.ph-chart{position:relative;border:1px solid var(--line);border-radius:var(--r-s);padding:8px;background:var(--surface)}
.ph-svg{display:block;width:100%;height:auto;touch-action:pan-y}
.ph-grid{stroke:var(--line);stroke-width:1}
.ph-ax{font:500 11px var(--body);fill:var(--muted);font-variant-numeric:tabular-nums}
.ph-area{fill:var(--accent);fill-opacity:.08}
.ph-line{fill:none;stroke:var(--accent);stroke-width:2.2;stroke-linejoin:round;stroke-linecap:round}
.ph-obs{fill:var(--surface);stroke:#6f8079;stroke-width:1.6}
.ph-obs.on{stroke:var(--ink);stroke-width:2.6}
.ph-min{fill:var(--accent);pointer-events:none}
.ph-guide{stroke:var(--muted);stroke-dasharray:3 3}
.ph-tip{position:absolute;left:0;top:0;pointer-events:none;transform:translate(-50%,calc(-100% - 12px));background:var(--ink);color:#fff;font:500 .78rem/1.35 var(--body);padding:6px 9px;border-radius:8px;white-space:nowrap;font-variant-numeric:tabular-nums;opacity:0;transition:opacity .12s}
.ph-tip.on{opacity:1}
.ph-legend{display:flex;gap:8px 16px;flex-wrap:wrap;align-items:center;font-size:.78rem;color:var(--muted);margin:0}
.ph-legend>span{display:inline-flex;align-items:center;gap:6px}
.ph-dot{display:block;flex:0 0 10px;width:10px;height:10px;box-sizing:border-box;border-radius:50%;margin:0}
.ph-dot.min{background:var(--accent)}
.ph-dot.obs{background:var(--surface);border:1.6px solid #6f8079}
.ph-note{margin:0;font-size:.82rem;color:var(--warn);background:var(--warn-soft);padding:9px 12px;border-radius:var(--r-s)}
.ph-body table{min-width:520px;font-size:.83rem}
.ph-body td a{color:var(--accent)}
.size{display:grid;gap:5px}
.size-line{display:grid;grid-template-columns:12px 1fr 34px;gap:6px;align-items:center;font-size:.76rem}
.size-line em{font-style:normal;color:var(--muted)}
.chev{color:var(--muted);transition:transform .3s var(--ease);display:grid;place-items:center}
.row[open] .chev{transform:rotate(180deg)}
.cmp-wrap{display:inline-flex;align-items:center;justify-content:center;gap:6px;font:500 .76rem var(--body);color:var(--muted);cursor:pointer;padding:6px 8px;min-height:36px;border-radius:8px;border:1px solid var(--line);background:var(--bg);user-select:none;transition:border-color .15s,background .15s,color .15s}
.cmp-wrap:hover{border-color:var(--accent);color:var(--ink)}
.cmp-wrap:has(input:checked){background:var(--accent-soft);border-color:var(--accent);color:var(--accent);font-weight:600}
.cmp-wrap:has(input:disabled){opacity:.48;cursor:not-allowed}
.cmp-cb{margin:0;accent-color:var(--accent);width:15px;height:15px;cursor:pointer}
.cmp-lbl{cursor:pointer}
.cmp-wrap:has(input:disabled) .cmp-cb,.cmp-wrap:has(input:disabled) .cmp-lbl{cursor:not-allowed}
.cmp-bar{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);z-index:20;display:flex;align-items:center;gap:12px;flex-wrap:wrap;background:var(--surface);border:1px solid var(--accent);border-radius:14px;padding:10px 14px;box-shadow:0 14px 36px -10px rgba(0,0,0,.18);max-width:calc(100% - 24px)}
.cmp-bar[hidden]{display:none}
.cmp-count{font:600 .85rem var(--body);color:var(--ink)}
.cmp-hint{font:400 .78rem var(--body);color:var(--muted)}
.cmp-modal{max-width:960px}
.cmp-body{padding:18px 24px 24px}
.cmp-table{min-width:560px;font-size:.84rem}
.cmp-table thead th{font:700 .92rem var(--display);color:var(--ink);vertical-align:bottom}
.cmp-table thead th small{display:block;font:500 .76rem var(--body);color:var(--muted);margin-top:2px}
.cmp-table tbody th{width:170px;white-space:normal;font:600 .8rem var(--body);color:var(--muted);background:color-mix(in srgb,var(--sunk) 55%,transparent)}
.cmp-table ul{margin:0;padding-left:16px;display:grid;gap:4px}

.detail{padding:4px 16px 18px;border-top:1px solid var(--line);margin:0 16px;padding-left:0;padding-right:0}
.cols2-top{display:grid;grid-template-columns:1fr 1.2fr;gap:28px;padding:18px 0}
.cols3{display:grid;grid-template-columns:repeat(3,1fr);gap:28px;padding:18px 0}
.cols2{display:grid;grid-template-columns:repeat(2,1fr);gap:28px;padding:16px 0;border-top:1px solid var(--line)}
.detail h4{font:700 .92rem var(--display);margin:0 0 10px;display:flex;align-items:center;gap:7px}
.h-good{color:var(--accent)}.h-bad{color:var(--warn)}
dl{margin:0;display:grid;gap:0}
dl>div{display:grid;grid-template-columns:minmax(96px,.85fr) 1.5fr;gap:10px;padding:6px 0;border-bottom:1px dashed var(--line);font-size:.85rem}
dl>div:last-child{border-bottom:0}
dt{color:var(--muted)}dd{margin:0}
.note{font-size:.83rem;color:var(--muted);margin:10px 0 0}
.detail ul{margin:0;padding-left:18px;display:grid;gap:6px;font-size:.88rem}
.ul-good li::marker{color:var(--accent)}.ul-bad li::marker{color:var(--warn)}
.obs{padding:16px 0;border-top:1px solid var(--line)}
.obs-meta{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 12px}
.obs table{min-width:0;font-size:.82rem}
.chart-wrap{margin:0 0 12px;padding:10px 12px;border:1px solid var(--line);border-radius:var(--r-s);background:var(--surface)}
.chart{display:block;width:100%;height:auto;max-height:150px}
.chart-t{font:500 10px var(--body);fill:var(--muted);font-variant-numeric:tabular-nums}
.detail-foot{display:flex;justify-content:space-between;align-items:end;gap:16px;flex-wrap:wrap;border-top:1px solid var(--line);padding-top:14px}
.empty{display:none;text-align:center;padding:36px;color:var(--muted);background:var(--surface);border:1px dashed var(--line);border-radius:var(--r)}

.guide{display:grid;gap:34px}
.cols-brand{display:grid;grid-template-columns:repeat(3,1fr);gap:24px}
.cols-brand section{border-top:2px solid var(--ink);padding-top:12px}
.cols-brand h3{font:700 1.05rem var(--display);margin:0 0 6px}
.cols-brand p{margin:0;font-size:.9rem;color:#2b3530}
.twocol{display:grid;grid-template-columns:1fr 1fr;gap:34px}
.table-scroll{overflow-x:auto;padding:6px;border:1px solid var(--line);border-radius:var(--r);background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:.86rem;min-width:640px}
th,td{text-align:left;vertical-align:top;padding:11px 14px;border-bottom:1px solid var(--line)}
thead th{font:600 .76rem var(--body);color:var(--muted);background:var(--sunk)}
tbody th{font:700 .9rem var(--display);white-space:nowrap}
tr:last-child>*{border-bottom:0}
.rules{margin:0;padding-left:18px;display:grid;gap:7px;font-size:.92rem}
.check{list-style:none;margin:0;padding:0;display:grid;gap:4px}
.check label{display:flex;gap:10px;align-items:flex-start;padding:9px 12px;border-radius:10px;cursor:pointer;font-size:.9rem;transition:background .2s}
.check label:hover{background:var(--sunk)}
.check input{margin-top:3px;accent-color:var(--accent);width:16px;height:16px}
.check input:checked+span{color:var(--muted);text-decoration:line-through}
h3.sec{font:700 1.15rem var(--display);margin:0 0 12px}

@media (max-width:980px){
  .top .wrap{gap:10px}
  .tabs{width:100%}
  .tab{flex:1;text-align:center;padding:10px 8px;font-size:.82rem}
  .picks{grid-template-columns:1fr}
  .legend{display:none}
  .row>summary{grid-template-columns:34px 72px 1fr 28px;grid-template-areas:"rank thumb who chev" ". score score score" ". price price cmp" ". size size size"}.thumb{grid-area:thumb;width:72px;height:56px}
  .no-thumb .row>summary{grid-template-columns:34px 1fr 28px;grid-template-areas:"rank who chev" ". score score" ". price cmp" ". size size"}
  .rank{grid-area:rank}.who{grid-area:who}.chev{grid-area:chev}.score{grid-area:score}.price{grid-area:price}.size{grid-area:size}.cmp-wrap{grid-area:cmp;justify-self:end}
  .cols3,.cols2-top,.cols2,.twocol,.cols-brand{grid-template-columns:1fr;gap:20px}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
@media print{
  body{background:#fff;color:#111}
  .top{position:static;backdrop-filter:none;background:#fff;border-bottom:1px solid #ccc}
  .tabs,.tools,.actions,.hist-btn,.cmp-bar,.cmp-wrap,.chev,dialog,.watch .btn{display:none!important}
  .panel[hidden]{display:block!important}
  .row,.pick,.table-scroll{break-inside:avoid;box-shadow:none}
  .legend,.row>summary{grid-template-columns:36px 76px minmax(0,2fr) 120px 130px 120px}
  .legend.no-thumb,.no-thumb .row>summary{grid-template-columns:36px minmax(0,2fr) 120px 130px 120px}
  .legend.no-bars,.no-bars .row>summary{grid-template-columns:36px 76px minmax(0,2fr) 120px 140px}
  .legend.no-thumb.no-bars,.no-thumb.no-bars .row>summary{grid-template-columns:36px minmax(0,2fr) 120px 140px}
}
</style>
</head>
<body>
<header class="top">
  <div class="wrap">
    <h1>%%TITLE%%<small>%%SUBTITLE%%</small></h1>
    <div class="tabs" role="tablist">
      <button class="tab" role="tab" aria-selected="true" data-tab="p1">Net öneri</button>
      <button class="tab" role="tab" aria-selected="false" data-tab="p2">Tüm modeller</button>
      <button class="tab" role="tab" aria-selected="false" data-tab="p3">Rehber ve kontrol listesi</button>
    </div>
  </div>
</header>

<main class="wrap">
  <noscript><p class="noscript-note">Bu dosya telefonun kısıtlı önizleyicisinde (JavaScript kapalı) açıldıysa filtre ve puan penceresi çalışmaz; tam etkileşim için dosyayı Safari veya Chrome ile açın. Tüm bölümler aşağıda listelenmiştir.</p></noscript>
  <section class="panel" id="p1">
    <h2>Önerilen üç model</h2>
    <p class="lead">%%LEAD%%</p>
    <div class="picks">%%PICKS%%</div>
    <div class="watch">
      <h3>Alırken dikkat</h3>
      <ul>%%WATCH%%</ul>
      <button class="btn" data-go="p2">Tüm modelleri karşılaştır</button>
    </div>
    <p class="how">%%SCORING_NOTE%% Bulunamayan bilgi "veri yok" olarak bırakıldı.</p>
  </section>

  <section class="panel" id="p2">
    <div class="tools">
      <label>Sıralama<select id="fSort">%%SORT_OPTS%%</select></label>
      <label>Marka<select id="fBrand"><option value="all">Tümü</option>%%BRAND_OPTS%%</select></label>
      <label>Kaynak
        <select id="fSource"><option value="all">Tümü (%%TOTAL%%)</option><option value="Kullanıcı">Sizin Seçtikleriniz (%%USER_COUNT%%)</option><option value="AI">AI Ekledi (%%AI_COUNT%%)</option></select>
      </label>
      %%CUSTOM_FILTERS%%
      %%NUM_FILTERS%%
      <span class="count" id="count"></span>
    </div>
    <div class="legend%%GRID_CLS%%" aria-hidden="true"><span>#</span>%%THUMB_HDR%%<span>Model</span><span>Puan</span><span>%%PRICE_COL%%</span>%%SIZE_HDR%%<span>Kıyasla</span><span></span></div>
    <div class="list%%GRID_CLS%%" id="list">%%ROWS%%</div>
    <div class="empty" id="empty">Bu filtrelere uyan model yok. Ölçü veya marka filtresini gevşetin.</div>
  </section>

  <section class="panel guide" id="p3">
    <div>
      <h2>%%GUIDE_TITLE%%</h2>
      <p class="lead">%%GUIDE_LEAD%%</p>
      <div class="cols-brand">%%BRANDCOLS%%</div>
    </div>
    <div>
      <h3 class="sec">%%TABLE_TITLE%%</h3>
      <div class="table-scroll"><table>
        <thead><tr><th>%%TABLE_TH%%</th><th>Artıları</th><th>Riskleri</th><th>Kime uygun</th></tr></thead>
        <tbody>%%TABLE_ROWS%%</tbody>
      </table></div>
    </div>
    <div class="twocol">
      <div><h3 class="sec">%%ROOM_TITLE%%</h3><ul class="rules">%%ROOM_RULES%%</ul></div>
      <div><h3 class="sec">%%CHECK_TITLE%%</h3><ul class="check" id="checklist">%%CHECKLIST%%</ul></div>
    </div>
  </section>
</main>
<dialog class="score-modal" id="scoreModal" aria-labelledby="smTitle">
  <div class="sm-head">
    <h3 id="smTitle">Puan dağılımı</h3>
    <button type="button" class="sm-close" id="smClose" aria-label="Kapat">×</button>
  </div>
  <div class="sm-body">
    <div class="sm-ring" id="smRing"></div>
    <div class="sm-list" id="smList"></div>
  </div>
</dialog>
<dialog class="score-modal ph-modal" id="priceModal" aria-labelledby="phTitle">
  <div class="sm-head">
    <div><h3 id="phTitle">Fiyat geçmişi</h3><p class="ph-sub" id="phSub"></p></div>
    <button type="button" class="sm-close" id="phClose" aria-label="Kapat">×</button>
  </div>
  <div class="ph-body">
    <dl class="ph-stats" id="phStats"></dl>
    <p class="ph-note" id="phNote" hidden></p>
    <div class="ph-chart" id="phChart"></div>
    <p class="ph-legend"><span><i class="ph-dot min"></i>Günün en düşük fiyatı</span><span><i class="ph-dot obs"></i>Satıcı gözlemi (dokun / üzerine gel)</span></p>
    <div class="table-scroll"><table><thead><tr><th>Tarih</th><th>Satıcı</th><th>Fiyat</th><th>Kargo</th><th>Kaynak</th></tr></thead><tbody id="phRows"></tbody></table></div>
  </div>
</dialog>
<div class="cmp-bar" id="cmpBar" hidden>
  <span class="cmp-count" id="cmpCount"></span>
  <span class="cmp-hint" id="cmpHint"></span>
  <button type="button" class="btn primary" id="cmpOpen" disabled>Seçilenleri Kıyasla (0)</button>
  <button type="button" class="btn" id="cmpClear">Temizle</button>
</div>
<dialog class="score-modal cmp-modal" id="cmpModal" aria-labelledby="cmpTitle">
  <div class="sm-head">
    <div><h3 id="cmpTitle">Yan yana model kıyaslaması</h3><p class="ph-sub" id="cmpSub"></p></div>
    <button type="button" class="sm-close" id="cmpClose" aria-label="Kapat">×</button>
  </div>
  <div class="cmp-body">
    <div class="table-scroll" id="cmpTableWrap"></div>
  </div>
</dialog>
<script type="application/json" id="cmpData">%%CMP_DATA%%</script>

<script>
(function(){
  document.documentElement.classList.add('has-js');
  var $=function(s,r){return (r||document).querySelector(s)}, $$=function(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))};
  function hx(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;')}
  function safeColor(c){return /^#[0-9a-fA-F]{6}$/.test(String(c||''))?String(c):'#1d5c49'}
  function safeUrl(u){return /^https?:\/\//i.test(String(u||'').trim())?String(u).trim():''}

  function openTab(id){
    $$('.panel').forEach(function(p){p.hidden = p.id!==id});
    $$('.tab').forEach(function(t){t.setAttribute('aria-selected', t.dataset.tab===id)});
    window.scrollTo({top:0});
    if(id==='p2') refresh();
    updateCmpBar();
  }
  $$('.tab').forEach(function(t){t.addEventListener('click',function(){openTab(t.dataset.tab)})});
  $$('[data-go]').forEach(function(b){b.addEventListener('click',function(){openTab(b.dataset.go)})});

  document.addEventListener('click',function(e){
    var b=e.target.closest('[data-copy]'); if(!b) return;
    e.preventDefault(); e.stopPropagation();
    if(b.dataset.copying) return;
    var txt=b.dataset.copy, done=function(){b.dataset.copying='1';var o=b.innerHTML; b.classList.add('is-ok'); b.textContent='Kopyalandı'; setTimeout(function(){b.classList.remove('is-ok'); b.innerHTML=o; delete b.dataset.copying},1400)};
    function fallbackCopy(t){var ta=document.createElement('textarea');ta.value=t;ta.style.position='fixed';ta.style.opacity='0';document.body.appendChild(ta);ta.select();try{document.execCommand('copy');done()}catch(err){}finally{ta.remove()}}
    if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(txt).then(done).catch(function(){fallbackCopy(txt)})}else{fallbackCopy(txt)}
  });
  document.addEventListener('click',function(e){
    $$('.link-dd[open]').forEach(function(d){if(!d.contains(e.target)) d.removeAttribute('open')});
    var rb=e.target.closest('[data-score-detail]');
    if(rb){
      e.preventDefault(); e.stopPropagation();
      var d=JSON.parse(rb.dataset.scoreDetail), dlg=$('#scoreModal');
      $('#smTitle').textContent=d.title;
      var sz=156, sw=13, cx=sz/2, r=cx-sw, circ=2*Math.PI*r, off=0, segs='';
      d.items.forEach(function(it){
        var col=safeColor(it.renk), len=(it.puan/100)*circ, dl=len>2.5?len-2.2:len;
        segs+='<circle cx="'+cx+'" cy="'+cx+'" r="'+r.toFixed(2)+'" fill="none" stroke="'+col+'" stroke-width="'+sw+'" stroke-dasharray="'+dl.toFixed(2)+' '+circ.toFixed(2)+'" stroke-dashoffset="'+(-off).toFixed(2)+'" transform="rotate(-90 '+cx+' '+cx+')"/>';
        off+=len;
      });
      $('#smRing').innerHTML='<svg width="'+sz+'" height="'+sz+'" viewBox="0 0 '+sz+' '+sz+'"><circle cx="'+cx+'" cy="'+cx+'" r="'+r.toFixed(2)+'" fill="none" stroke="var(--sunk)" stroke-width="'+sw+'"/>'+segs+'<text x="'+cx+'" y="'+(cx+4)+'" text-anchor="middle" class="ring-num-big tnum">'+Math.round(d.puan)+'</text><text x="'+cx+'" y="'+(cx+22)+'" text-anchor="middle" class="ring-sub">/ 100</text></svg>';
      $('#smList').innerHTML=d.items.map(function(it){
        var col=safeColor(it.renk), pct=Math.min(100,Math.round(it.puan/it.maks*100));
        return '<div class="sm-item"><div class="sm-top"><span class="sm-name"><i class="sm-dot" style="background:'+col+'"></i>'+hx(it.kriter)+'</span><span class="sm-pts tnum">'+it.puan+' / '+it.maks+' puan</span></div><div class="sm-bar"><i style="width:'+pct+'%;background:'+col+'"></i></div><p class="sm-why">'+hx(it.neden)+'</p></div>';
      }).join('');
      if(dlg.showModal){try{dlg.showModal()}catch(err){dlg.setAttribute('open','')}} else dlg.setAttribute('open','');
    }
  }, true);
  var smDlg=$('#scoreModal');
  function closeScoreModal(){if(!smDlg)return; if(smDlg.close){try{smDlg.close()}catch(e){smDlg.removeAttribute('open')}} else smDlg.removeAttribute('open')}
  if(smDlg){
    $('#smClose').addEventListener('click',closeScoreModal);
    smDlg.addEventListener('click',function(e){if(e.target===smDlg) closeScoreModal()});
  }

  var phDlg=$('#priceModal');
  var AY=['Oca','Şub','Mar','Nis','May','Haz','Tem','Ağu','Eyl','Eki','Kas','Ara'];
  function fmtTL(v){return v==null?'veri yok':Math.round(v).toLocaleString('tr-TR')+' TL'}
  function fmtD(s){var p=s.split('-');return parseInt(p[2],10)+' '+AY[parseInt(p[1],10)-1]+' '+p[0]}
  function dnum(s){var p=s.split('-');return Date.UTC(+p[0],+p[1]-1,+p[2])/86400000}
  function drawHist(d){
    var W=640,H=240,L=78,R=20,T=20,B=34,pts=d.seri,obs=d.obs;
    var all=obs.map(function(o){return o.f}).concat(pts.map(function(p){return p[1]}));
    var lo=Math.min.apply(null,all),hi=Math.max.apply(null,all);
    if(hi===lo){lo=lo*0.96;hi=hi*1.04}else{var pd=(hi-lo)*0.14;lo-=pd;hi+=pd}
    var days=obs.map(function(o){return dnum(o.t)}).concat(pts.map(function(p){return dnum(p[0])}));
    var x0=Math.min.apply(null,days),x1=Math.max.apply(null,days),single=(x1===x0);
    function X(t){return single?(L+(W-L-R)/2):L+(W-L-R)*(t-x0)/(x1-x0)}
    function Y(v){return T+(H-T-B)*(1-(v-lo)/(hi-lo))}
    var g='';
    for(var i=0;i<=3;i++){var v=lo+(hi-lo)*i/3,y=Y(v);g+='<line class="ph-grid" x1="'+L+'" x2="'+(W-R)+'" y1="'+y.toFixed(1)+'" y2="'+y.toFixed(1)+'"/><text class="ph-ax" x="'+(L-8)+'" y="'+(y+4).toFixed(1)+'" text-anchor="end">'+hx(fmtTL(v))+'</text>'}
    var first=new Date(x0*86400000).toISOString().slice(0,10),last=new Date(x1*86400000).toISOString().slice(0,10);
    if(single){g+='<text class="ph-ax" x="'+X(x0).toFixed(1)+'" y="'+(H-10)+'" text-anchor="middle">'+hx(fmtD(first))+'</text>'}
    else{g+='<text class="ph-ax" x="'+L+'" y="'+(H-10)+'">'+hx(fmtD(first))+'</text><text class="ph-ax" x="'+(W-R)+'" y="'+(H-10)+'" text-anchor="end">'+hx(fmtD(last))+'</text>'}
    var shape='';
    if(pts.length>1){
      var ln=pts.map(function(p){return X(dnum(p[0])).toFixed(1)+','+Y(p[1]).toFixed(1)}).join(' ');
      shape='<polygon class="ph-area" points="'+X(dnum(pts[0][0])).toFixed(1)+','+(H-B)+' '+ln+' '+X(dnum(pts[pts.length-1][0])).toFixed(1)+','+(H-B)+'"/><polyline class="ph-line" points="'+ln+'"/>';
    }
    var od=obs.map(function(o,j){return '<circle class="ph-obs" data-i="'+j+'" cx="'+X(dnum(o.t)).toFixed(1)+'" cy="'+Y(o.f).toFixed(1)+'" r="4.5"/>'}).join('');
    var md=pts.map(function(p){return '<circle class="ph-min" cx="'+X(dnum(p[0])).toFixed(1)+'" cy="'+Y(p[1]).toFixed(1)+'" r="5"/>'}).join('');
    return '<svg class="ph-svg" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Fiyat geçmişi grafiği: '+hx(fmtTL(d.min))+' ile '+hx(fmtTL(d.max))+' arası">'+g+shape+'<line class="ph-guide" x1="0" x2="0" y1="'+T+'" y2="'+(H-B)+'" opacity="0"/>'+od+md+'</svg><div class="ph-tip" role="status" aria-live="polite"></div>';
  }
  function bindTip(d){
    var box=$('#phChart'),svg=$('svg',box),tip=$('.ph-tip',box),guide=$('.ph-guide',box),dots=$$('.ph-obs',box);
    if(!svg||!dots.length) return;
    function show(e){
      var r=svg.getBoundingClientRect(),vb=svg.viewBox.baseVal,sx=(e.clientX-r.left)*vb.width/r.width,sy=(e.clientY-r.top)*vb.height/r.height,best=null,bd=1e9;
      dots.forEach(function(c){var dx=+c.getAttribute('cx')-sx,dy=+c.getAttribute('cy')-sy,dd=dx*dx+dy*dy*0.35;if(dd<bd){bd=dd;best=c}});
      dots.forEach(function(c){c.classList.toggle('on',c===best)});
      var o=d.obs[+best.dataset.i],cx=+best.getAttribute('cx'),cy=+best.getAttribute('cy');
      guide.setAttribute('x1',cx);guide.setAttribute('x2',cx);guide.setAttribute('opacity','1');
      tip.textContent=fmtD(o.t)+' · '+o.s+' · '+fmtTL(o.f)+(o.k?' (+'+fmtTL(o.k)+' kargo)':'');
      var br=box.getBoundingClientRect();
      tip.style.left=((cx/vb.width)*r.width+(r.left-br.left))+'px';
      tip.style.top=((cy/vb.height)*r.height+(r.top-br.top))+'px';
      tip.classList.add('on');
    }
    function hide(){tip.classList.remove('on');guide.setAttribute('opacity','0');dots.forEach(function(c){c.classList.remove('on')})}
    svg.addEventListener('pointermove',show);
    svg.addEventListener('pointerdown',show);
    svg.addEventListener('pointerleave',hide);
  }
  function closePriceModal(){if(!phDlg)return; if(phDlg.close){try{phDlg.close()}catch(e){phDlg.removeAttribute('open')}} else phDlg.removeAttribute('open')}
  document.addEventListener('click',function(e){
    var hb=e.target.closest('[data-price-hist]'); if(!hb||!phDlg) return;
    e.preventDefault(); e.stopPropagation();
    var d=JSON.parse(hb.dataset.priceHist);
    $('#phTitle').textContent=d.title;
    $('#phSub').textContent='Son gözlem: '+fmtD(d.son)+' · '+d.obs.length+' fiyat kaydı · '+d.gun+' farklı gün';
    var oranTxt=d.oran==null?'':' (%'+String(d.oran).replace('.',',')+')';
    $('#phStats').innerHTML=[['En düşük',fmtTL(d.min)],['En yüksek',fmtTL(d.max)],['Ortalama',fmtTL(d.ort)],['Seri durumu',d.durum],['Liste fiyatı kontrolü',d.sahte+oranTxt]].map(function(s){return '<div><dt>'+hx(s[0])+'</dt><dd>'+hx(s[1])+'</dd></div>'}).join('');
    var note=$('#phNote');
    if(d.gun<14){note.hidden=false;note.textContent='Seri henüz '+d.gun+' günlük. "Fiyat düşük / yüksek" yorumu en az 14 günlük gözlemle yapılır; bot taramaları ve yeni kontroller eklendikçe grafik uzar.'}else{note.hidden=true}
    $('#phChart').innerHTML=drawHist(d);
    bindTip(d);
    $('#phRows').innerHTML=d.obs.slice().reverse().map(function(o){var su=safeUrl(o.u);return '<tr><td class="tnum">'+hx(fmtD(o.t))+'</td><td>'+hx(o.s)+'</td><td class="tnum">'+hx(fmtTL(o.f))+'</td><td class="tnum">'+(o.k==null?'<span class="na">veri yok</span>':(o.k?hx(fmtTL(o.k)):'Ücretsiz'))+'</td><td>'+(su?'<a href="'+hx(su)+'" target="_blank" rel="noopener noreferrer">Aç ↗</a>':'<span class="na">veri yok</span>')+'</td></tr>'}).join('');
    if(phDlg.showModal){try{phDlg.showModal()}catch(err){phDlg.setAttribute('open','')}} else phDlg.setAttribute('open','');
  }, true);
  if(phDlg){
    $('#phClose').addEventListener('click',closePriceModal);
    phDlg.addEventListener('click',function(e){if(e.target===phDlg) closePriceModal()});
  }

  var cmpMap={};
  try{cmpMap=JSON.parse($('#cmpData').textContent||'{}')}catch(e){}
  var cmpSel=[], cmpBar=$('#cmpBar'), cmpDlg=$('#cmpModal');
  function updateCmpBar(){
    if(!cmpBar) return;
    var p2Active=$('#p2') && !$('#p2').hidden;
    cmpBar.hidden=!p2Active || cmpSel.length===0;
    $('#cmpCount').textContent=cmpSel.length+' / 3 seçildi';
    $('#cmpHint').textContent=cmpSel.length<2?'Kıyaslama için en az 2 model seçin':(cmpSel.length===3?'En fazla 3 model seçilebilir':'');
    var openBtn=$('#cmpOpen');
    openBtn.textContent='Seçilenleri Kıyasla ('+cmpSel.length+')';
    openBtn.disabled=cmpSel.length<2;
    $$('.cmp-cb').forEach(function(cb){cb.disabled=cmpSel.length>=3 && !cb.checked});
  }
  $$('.cmp-wrap').forEach(function(w){w.addEventListener('click',function(e){e.stopPropagation()})});
  $$('.cmp-cb').forEach(function(cb){
    cb.addEventListener('change',function(){
      var id=cb.dataset.cmpId;
      if(cb.checked){
        if(cmpSel.length>=3){cb.checked=false;return}
        if(cmpSel.indexOf(id)===-1) cmpSel.push(id);
      }else{
        cmpSel=cmpSel.filter(function(x){return x!==id});
      }
      updateCmpBar();
    });
  });
  if($('#cmpClear')){
    $('#cmpClear').addEventListener('click',function(){
      cmpSel=[];
      $$('.cmp-cb').forEach(function(cb){cb.checked=false;cb.disabled=false});
      updateCmpBar();
    });
  }
  function closeCmpModal(){if(!cmpDlg)return; if(cmpDlg.close){try{cmpDlg.close()}catch(e){cmpDlg.removeAttribute('open')}} else cmpDlg.removeAttribute('open')}
  if($('#cmpOpen') && cmpDlg){
    $('#cmpOpen').addEventListener('click',function(){
      var items=cmpSel.map(function(id){return cmpMap[id]}).filter(Boolean);
      if(items.length<2) return;
      $('#cmpSub').textContent=items.length+' model yan yana karşılaştırılıyor';
      var head='<thead><tr><th>Kriter</th>'+items.map(function(it){return '<th>'+hx(it.title)+'<small class="tnum">'+hx(it.price)+' · '+hx(it.puan)+'/100</small></th>'}).join('')+'</tr></thead>';
      var rowsHtml=[];
      rowsHtml.push('<tr><th scope="row">Fiyat</th>'+items.map(function(it){return '<td class="tnum"><b>'+hx(it.price)+'</b>'+(it.resmi?'<br><small class="muted">Resmi: '+hx(it.resmi)+'</small>':'')+'</td>'}).join('')+'</tr>');
      rowsHtml.push('<tr><th scope="row">Puan</th>'+items.map(function(it){return '<td class="tnum"><b>'+hx(it.puan)+'</b> / 100</td>'}).join('')+'</tr>');
      rowsHtml.push('<tr><th scope="row">Satıcı / Kargo</th>'+items.map(function(it){var sp=it.satici_puani!=null?(it.satici_puani<9?' · ⚠️ '+it.satici_puani.toFixed(1)+'/10':' · '+it.satici_puani.toFixed(1)+'/10'):'';return '<td>'+hx(it.satici)+hx(sp)+'<br><small class="muted">Kargo: '+hx(it.kargo)+(it.taksit?' · '+hx(it.taksit):'')+'</small></td>'}).join('')+'</tr>');
      var specCount=items[0].specs?items[0].specs.length:0;
      for(var i=0;i<specCount;i++){
        var lbl=items[0].specs[i][0];
        rowsHtml.push('<tr><th scope="row">'+hx(lbl)+'</th>'+items.map(function(it){var v=it.specs[i]?it.specs[i][1]:'veri yok';return '<td>'+(v==='veri yok'?'<span class="na">veri yok</span>':hx(v))+'</td>'}).join('')+'</tr>');
      }
      rowsHtml.push('<tr><th scope="row">Artılar</th>'+items.map(function(it){return '<td><ul class="ul-good">'+(it.artilar||[]).map(function(a){return '<li>'+hx(a)+'</li>'}).join('')+'</ul></td>'}).join('')+'</tr>');
      rowsHtml.push('<tr><th scope="row">Eksiler</th>'+items.map(function(it){return '<td><ul class="ul-bad">'+(it.eksiler||[]).map(function(a){return '<li>'+hx(a)+'</li>'}).join('')+'</ul></td>'}).join('')+'</tr>');
      $('#cmpTableWrap').innerHTML='<table class="cmp-table">'+head+'<tbody>'+rowsHtml.join('')+'</tbody></table>';
      if(cmpDlg.showModal){try{cmpDlg.showModal()}catch(err){cmpDlg.setAttribute('open','')}} else cmpDlg.setAttribute('open','');
    });
    $('#cmpClose').addEventListener('click',closeCmpModal);
    cmpDlg.addEventListener('click',function(e){if(e.target===cmpDlg) closeCmpModal()});
  }

  var list=$('#list'), rows=$$('.row',list), N=rows.length, wKey=%%WIDTH_SORT_KEY%%;
  function num(v){var n=parseFloat(v);return isNaN(n)?null:n}
  function refresh(){
    var mode=$('#fSort').value, brand=$('#fBrand').value, src=$('#fSource').value;
    var cFlts=$$('.c-flt').map(function(s){return [s.dataset.key, s.value]});
    var nFlts=$$('.n-flt').map(function(i){return [i.dataset.key, num(i.value)]});
    var sorted=rows.slice().sort(function(a,b){
      var A=a.dataset,B=b.dataset;
      var pa=num(A.price), pb=num(B.price);
      if(mode==='price-asc') return (pa===null?Infinity:pa)-(pb===null?Infinity:pb);
      if(mode==='price-desc') return (pb===null?-Infinity:pb)-(pa===null?-Infinity:pa);
      if(mode==='width') return (A[wKey]||999)-(B[wKey]||999);
      return (B.score-A.score)||((pa===null?Infinity:pa)-(pb===null?Infinity:pb));
    });
    var shown=0;
    sorted.forEach(function(r){
      var d=r.dataset, ok=true;
      if(brand!=='all'&&d.brand!==brand) ok=false;
      if(src!=='all'&&d.source!==src) ok=false;
      cFlts.forEach(function(f){if(f[1]!=='all'&&d[f[0]]!==f[1]) ok=false});
      nFlts.forEach(function(f){if(f[1]!==null&&+d[f[0]]>f[1]) ok=false});
      r.style.display=ok?'':'none';
      list.appendChild(r);
      if(ok){shown++; $('.rank',r).textContent=shown; r.classList.toggle('top3',shown<=3)}
    });
    $('#count').textContent=shown+' / '+N+' model';
    $('#empty').style.display=shown?'none':'block';
  }
  ['fSort','fBrand','fSource'].forEach(function(id){$('#'+id).addEventListener('change',refresh)});
  $$('.c-flt').forEach(function(s){s.addEventListener('change',refresh)});
  $$('.n-flt').forEach(function(i){i.addEventListener('input',refresh)});
  openTab('p1');
  refresh();

  var key=%%CHECKLIST_KEY%%;
  var boxes=$$('#checklist input'), saved=[];
  try{saved=JSON.parse(localStorage.getItem(key)||'[]')}catch(e){}
  boxes.forEach(function(b,i){b.checked=!!saved[i]; b.addEventListener('change',function(){try{localStorage.setItem(key,JSON.stringify(boxes.map(function(x){return x.checked})))}catch(e){}})});
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("klasor", help="Kategori klasörü (örn. data/masa-karsilastirma)")
    ap.add_argument("--paylasilabilir", action="store_true", help="Görselleri base64 gömerek tek dosya paylaşılabilir HTML üretir")
    ap.add_argument("--strict", action="store_true", help="Eksik fiyat/URL/görsel varsa HTML üretimini durdurur")
    args = ap.parse_args()
    build_panel(Path(args.klasor), embed=args.paylasilabilir, strict=args.strict)

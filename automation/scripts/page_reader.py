"""Temiz Markdown forum/inceleme okuyucu (adbar/trafilatura, Apache-2.0) + prompt-injection kalkanı.

Kullanım (CLI):
    python automation/scripts/page_reader.py <url> [max_chars]
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_INJECTION_LINE_RE = re.compile(
    r"(?i)(ignore\s+(all\s+)?(previous|prior|above)\s+instructions?"
    r"|disregard\s+(all\s+)?(previous|prior)\s+instructions?"
    r"|reveal\s+(your\s+)?system\s+prompt"
    r"|you\s+are\s+now\s+in\s+developer\s+mode)"
)


MAX_RESPONSE_BYTES = 5 * 1024 * 1024


def validate_public_url(url: str) -> tuple[bool, str]:
    """Temel SSRF koruması: yalnızca kamuya açık http/https adreslerine izin verir."""
    try:
        from price_fetcher import is_public_http_url  # type: ignore[import-not-found]

        res = is_public_http_url(url)
        if isinstance(res, tuple):
            return bool(res[0]), str(res[1] or "")
        if not res:
            return False, f"Yerel/yasaklı veya geçersiz URL: {url}"
        return True, ""
    except Exception:
        pass

    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False, "Geçersiz URL biçimi."

    if parsed.scheme not in ("http", "https"):
        return False, "Yalnızca http/https desteklenir."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return False, f"Yerel/yasaklı ana bilgisayar: {host}"

    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        if not ip.is_global:
            return False, f"Kamuya açık olmayan IP: {host}"
    except ValueError:
        try:
            for info in socket.getaddrinfo(host, None):
                resolved = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
                if not resolved.is_global:
                    return False, f"Yerel ağa çözümlenen alan adı: {host}"
        except (OSError, ValueError):
            return False, f"Alan adı çözümlenemedi: {host}"

    return True, ""


def sanitize_untrusted_text(text: str) -> tuple[str, int]:
    """Görünmez karakterleri, HTML yorumlarını ve bilinen prompt-injection kalıplarını temizler."""
    cleaned = _HTML_COMMENT_RE.sub(" ", text or "")
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)

    flagged = 0
    out_lines: list[str] = []
    for line in cleaned.splitlines():
        if _INJECTION_LINE_RE.search(line):
            flagged += 1
            out_lines.append("[filtrelenen-supheli-yonerge]")
        else:
            out_lines.append(line)

    normalized = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return normalized, flagged


def extract_markdown_from_html(html_text: str, *, include_comments: bool = True, url: str = "") -> str:
    """Ham HTML'yi trafilatura ile temiz Markdown'a çevirir; yoksa BS4 fallback kullanır."""
    if not html_text or not html_text.strip():
        return ""

    try:
        import trafilatura  # type: ignore[import-not-found]

        extracted = trafilatura.extract(
            html_text,
            url=url or None,
            output_format="markdown",
            include_comments=include_comments,
            include_tables=True,
            include_links=False,
            favor_recall=True,
        )
        if extracted and extracted.strip():
            return extracted.strip()
    except ImportError:
        pass
    except Exception:
        pass

    # Fallback: BeautifulSoup ile sade metin
    try:
        from bs4 import BeautifulSoup  # type: ignore[import-not-found]

        soup = BeautifulSoup(html_text, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside"]):
            tag.decompose()
        return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
    except Exception:
        return re.sub(r"<[^>]+>", " ", html_text).strip()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Her yönlendirme adımını takip etmeden önce SSRF doğrulamasından geçirir."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        target_url = urllib.parse.urljoin(req.full_url, str(newurl or "").strip())
        ok, err = validate_public_url(target_url)
        if not ok:
            raise ValueError(f"Yönlendirme SSRF engeline takıldı: {err}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_http_text(url: str, timeout: int = 15) -> tuple[str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.7,en;q=0.6",
        },
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        ok_final, err_final = validate_public_url(final_url)
        if not ok_final:
            raise ValueError(f"Yönlendirme SSRF engeline takıldı: {err_final}")
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read(MAX_RESPONSE_BYTES)
        return raw.decode(charset, errors="replace"), final_url


def fetch_clean_markdown(
    url: str,
    *,
    max_chars: int = 8000,
    include_comments: bool = True,
    wrap_untrusted: bool = True,
    timeout: int = 15,
) -> dict[str, Any]:
    """URL'yi SSRF kontrolünden geçirip temiz Markdown + yorum metnine dönüştürür."""
    ok, err = validate_public_url(url)
    if not ok:
        return {"ok": False, "url": url, "error": err, "content": "", "injection_flags": 0}

    try:
        html_text, final_url = _fetch_http_text(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "url": url, "error": f"HTTP {exc.code}: {exc.reason}", "content": "", "injection_flags": 0}
    except Exception as exc:
        return {"ok": False, "url": url, "error": str(exc), "content": "", "injection_flags": 0}

    md = extract_markdown_from_html(html_text, include_comments=include_comments, url=final_url)
    sanitized, flagged = sanitize_untrusted_text(md)

    truncated = False
    if max_chars > 0 and len(sanitized) > max_chars:
        sanitized = sanitized[:max_chars].rstrip() + "\n...[kırpıldı]"
        truncated = True

    safe_src = final_url.replace('"', "%22")
    safe_body = re.sub(r"</untrusted_web_content>", "[/untrusted_web_content]", sanitized, flags=re.I)
    content = (
        f'<untrusted_web_content source="{safe_src}">\n{safe_body}\n</untrusted_web_content>'
        if wrap_untrusted and safe_body
        else safe_body
    )

    return {
        "ok": bool(sanitized),
        "url": final_url,
        "chars": len(sanitized),
        "truncated": truncated,
        "injection_flags": flagged,
        "content": content,
        "error": "" if sanitized else "Sayfadan okunabilir metin çıkarılamadı.",
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Kullanım: python automation/scripts/page_reader.py <url> [max_chars]")
    target = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) >= 3 else 6000
    res = fetch_clean_markdown(target, max_chars=limit)
    print(json.dumps(res, ensure_ascii=False, indent=2))

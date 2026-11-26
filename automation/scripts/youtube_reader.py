"""YouTube uzun kullanım inceleme altyazı okuyucu (jdepoix/youtube-transcript-api, MIT).

Özellikler:
- API anahtarsız Türkçe/İngilizce altyazı çekme (v1.x `YouTubeTranscriptApi().fetch`).
- SQLite `sayfa_onbellegi` (.agents/tools/satinalirken_db.py) ile 7 gün (168 saat) önbellekleme.
- `page_reader.sanitize_untrusted_text` ile prompt-injection ve görünmez karakter temizliği.

Kullanım (CLI):
    python automation/scripts/youtube_reader.py <youtube_url_veya_id> [max_chars]
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parents[1]
TOOLS_DIR = REPO_ROOT / ".agents" / "tools"

for _p in (str(SCRIPTS_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import page_reader  # noqa: E402

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video_id(url_or_id: str) -> str | None:
    """YouTube watch, youtu.be, shorts, embed URL'lerinden veya ham ID'den 11 karakterlik video ID'yi çıkarır."""
    raw = (url_or_id or "").strip()
    if not raw:
        return None
    if _VIDEO_ID_RE.match(raw):
        return raw

    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return None

    host = (parsed.hostname or "").lower()
    if host in ("youtu.be", "www.youtu.be"):
        cand = parsed.path.strip("/").split("/")[0]
        return cand if _VIDEO_ID_RE.match(cand) else None

    if host in ("youtube.com", "youtube-nocookie.com") or host.endswith(".youtube.com") or host.endswith(".youtube-nocookie.com"):
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            cand = qs["v"][0].strip()
            return cand if _VIDEO_ID_RE.match(cand) else None
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
            cand = parts[1].strip()
            return cand if _VIDEO_ID_RE.match(cand) else None

    return None


def _snippets_to_text(fetched_transcript: Any) -> str:
    """v1.x FetchedTranscript veya dict/obje listesini temiz düz metne çevirir."""
    lines: list[str] = []
    for item in fetched_transcript:
        if isinstance(item, dict):
            txt = str(item.get("text") or "").strip()
        else:
            txt = str(getattr(item, "text", "") or "").strip()
        if txt:
            lines.append(txt.replace("\n", " "))
    return re.sub(r"\s{2,}", " ", "\n".join(lines)).strip()


def _get_db_module():
    try:
        import satinalirken_db  # type: ignore[import-not-found]

        return satinalirken_db
    except Exception:
        return None


def fetch_youtube_transcript(
    url_or_id: str,
    *,
    languages: tuple[str, ...] = ("tr", "en"),
    max_chars: int = 8000,
    use_cache: bool = True,
    ttl_saat: int = 168,
    wrap_untrusted: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """YouTube video altyazısını çeker, önbellekler ve injection kalkanından geçirir."""
    video_id = extract_video_id(url_or_id)
    if not video_id:
        return {
            "ok": False,
            "video_id": None,
            "url": url_or_id,
            "cached": False,
            "injection_flags": 0,
            "content": "",
            "error": "Geçersiz YouTube URL'si veya video ID.",
        }

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    cache_key = f"yt:{video_id}:{','.join(languages)}"
    db = _get_db_module() if use_cache else None

    if db is not None:
        try:
            cached = db.onbellek_getir(cache_key, db_path=db_path)
        except Exception:
            cached = None
        if cached and cached.get("icerik_md"):
            text = cached["icerik_md"]
            truncated = False
            if max_chars > 0 and len(text) > max_chars:
                text = text[:max_chars].rstrip() + "\n...[kırpıldı]"
                truncated = True
            safe_body = re.sub(r"</untrusted_web_content>", "[/untrusted_web_content]", text, flags=re.I)
            content = (
                f'<untrusted_web_content source="{canonical_url}">\n{safe_body}\n</untrusted_web_content>'
                if wrap_untrusted
                else safe_body
            )
            return {
                "ok": True,
                "video_id": video_id,
                "url": canonical_url,
                "cached": True,
                "chars": len(text),
                "truncated": truncated,
                "injection_flags": 0,
                "content": content,
                "error": "",
            }

    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore[import-not-found]
    except ImportError:
        return {
            "ok": False,
            "video_id": video_id,
            "url": canonical_url,
            "cached": False,
            "injection_flags": 0,
            "content": "",
            "error": "youtube-transcript-api kurulu değil (pip install youtube-transcript-api).",
        }

    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            fetched = api.fetch(video_id, languages=list(languages))
        else:
            fetched = YouTubeTranscriptApi.get_transcript(video_id, languages=list(languages))
        raw_text = _snippets_to_text(fetched)
    except Exception as exc:
        return {
            "ok": False,
            "video_id": video_id,
            "url": canonical_url,
            "cached": False,
            "injection_flags": 0,
            "content": "",
            "error": f"Altyazı çekilemedi: {exc}",
        }

    sanitized, flagged = page_reader.sanitize_untrusted_text(raw_text)
    if not sanitized:
        return {
            "ok": False,
            "video_id": video_id,
            "url": canonical_url,
            "cached": False,
            "injection_flags": flagged,
            "content": "",
            "error": "Video altyazısı boş döndü.",
        }

    if db is not None:
        try:
            db.onbellek_kaydet(
                cache_key,
                sanitized,
                kaynak="youtube_transcript",
                ttl_saat=ttl_saat,
                db_path=db_path,
            )
        except Exception:
            pass

    truncated = False
    out_text = sanitized
    if max_chars > 0 and len(out_text) > max_chars:
        out_text = out_text[:max_chars].rstrip() + "\n...[kırpıldı]"
        truncated = True

    safe_body = re.sub(r"</untrusted_web_content>", "[/untrusted_web_content]", out_text, flags=re.I)
    content = (
        f'<untrusted_web_content source="{canonical_url}">\n{safe_body}\n</untrusted_web_content>'
        if wrap_untrusted
        else safe_body
    )
    return {
        "ok": True,
        "video_id": video_id,
        "url": canonical_url,
        "cached": False,
        "chars": len(out_text),
        "truncated": truncated,
        "injection_flags": flagged,
        "content": content,
        "error": "",
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Kullanım: python automation/scripts/youtube_reader.py <youtube_url_veya_id> [max_chars]")
    target = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) >= 3 else 6000
    res = fetch_youtube_transcript(target, max_chars=limit)
    print(json.dumps(res, ensure_ascii=False, indent=2))

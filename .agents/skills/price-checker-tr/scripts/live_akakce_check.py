"""Akakçe ürün sayfalarından canlı JSON-LD fiyat ve teklif özetini çeken yardımcı betik."""
import json
import re
import sys
import urllib.request


def check_akakce_url(url: str) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    blocks = re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S | re.I)
    for raw in blocks:
        try:
            data = json.loads(raw.strip())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            offers = data.get("offers", {})
            return {
                "ok": True,
                "name": data.get("name"),
                "lowPrice": offers.get("lowPrice"),
                "highPrice": offers.get("highPrice"),
                "offerCount": offers.get("offerCount"),
                "url": url,
            }
    return {"ok": False, "error": "JSON-LD Product bloğu bulunamadı", "url": url}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Kullanım: python live_akakce_check.py <url1> [url2 ...]")
    results = []
    for target in sys.argv[1:]:
        try:
            results.append(check_akakce_url(target))
        except Exception as exc:
            results.append({"ok": False, "error": str(exc), "url": target})
    print(json.dumps(results, ensure_ascii=False, indent=2))

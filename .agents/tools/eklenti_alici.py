#!/usr/bin/env python3
"""
SatınAlırken — Chrome Eklentisi Yerel Alıcısı (127.0.0.1:18765).

Yalnızca localhost (127.0.0.1) üzerinde çalışır ve chrome-extension://*
kökenlerinden gelen istekleri kabul eder.

Uç noktalar:
  GET  /kategoriler  -> data/ altında *_urunler.json veya fiyat_gozlemleri.jsonl içeren klasörler
  POST /gozlem       -> doğrulayıp data/<kategori>/fiyat_gozlemleri.jsonl dosyasına ekler
  POST /takip        -> automation/data/watchlist.json listesine ekler
"""

from __future__ import annotations

import argparse
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import sys
import threading
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / ".agents" / "tools"
AUTOMATION_SCRIPTS_DIR = ROOT / "automation" / "scripts"

for _p in (str(TOOLS_DIR), str(AUTOMATION_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fiyat_gozlem  # noqa: E402
import storage  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18765
MAX_BODY_BYTES = 1_048_576  # 1 MiB
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}

SEARCH_URL_RE = re.compile(
    r"(?:[?&]q=|/ara\?|/sr\?|/search\?|/s\?(?:[^#]*&)?k=)",
    re.IGNORECASE,
)
CATEGORY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
CHROME_EXT_ORIGIN_RE = re.compile(r"^chrome-extension://[a-zA-Z0-9_-]+$")


def is_allowed_host(host: str | None) -> bool:
    """Return True only for 127.0.0.1 or localhost Host headers (DNS rebinding guard)."""
    if not host:
        return False
    cleaned = host.strip().lower()
    if ":" in cleaned:
        hostname, _, port_str = cleaned.partition(":")
        if not port_str.isdigit():
            return False
    else:
        hostname = cleaned
    return hostname in ALLOWED_HOSTS


def is_allowed_origin(origin: str | None) -> bool:
    """Return True only for chrome-extension://<id> origins."""
    if not origin:
        return False
    return bool(CHROME_EXT_ORIGIN_RE.fullmatch(origin.strip()))


def is_search_url(url: str) -> bool:
    """Return True if URL looks like a search/listing query URL."""
    return bool(SEARCH_URL_RE.search(url))


def list_categories(data_dir: Path) -> list[str]:
    """List data/* category folders containing *_urunler.json or fiyat_gozlemleri.jsonl."""
    if not data_dir.exists() or not data_dir.is_dir():
        return []
    categories: list[str] = []
    for entry in sorted(data_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        has_products = any(entry.glob("*_urunler.json"))
        has_obs = (entry / "fiyat_gozlemleri.jsonl").exists()
        if has_products or has_obs:
            categories.append(entry.name)
    return categories


def validate_category(kategori: Any, data_dir: Path) -> Path:
    """Validate category name against path traversal and resolve target directory."""
    if not isinstance(kategori, str):
        raise ValueError("Geçersiz kategori tipi.")
    cleaned = kategori.strip()
    if not cleaned or not CATEGORY_RE.fullmatch(cleaned):
        raise ValueError(
            "Geçersiz kategori adı (yalnızca küçük harf, rakam, '-' ve '_' kullanılabilir)."
        )
    base_resolved = data_dir.resolve()
    target = (base_resolved / cleaned).resolve()
    if target.parent != base_resolved or target == base_resolved:
        raise ValueError("Kategori yolu geçersiz (path traversal reddedildi).")
    return target


def _validate_http_url(url: Any, field_name: str = "kaynak_url") -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{field_name} zorunludur.")
    cleaned = url.strip()
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        raise ValueError(f"{field_name} http:// veya https:// ile başlamalıdır.")
    if is_search_url(cleaned):
        raise ValueError(
            f"{field_name} arama linki olamaz (?q=, /ara?, /sr?, /search?, /s?k= yasak)."
        )
    return cleaned


def validate_and_save_observation(
    payload: dict[str, Any],
    data_dir: Path,
    write_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """Validate observation payload and append to data/<kategori>/fiyat_gozlemleri.jsonl."""
    if not isinstance(payload, dict):
        raise ValueError("İstek gövdesi JSON nesnesi olmalıdır.")

    kategori_raw = payload.get("kategori")
    cat_dir = validate_category(kategori_raw, data_dir)
    kategori = cat_dir.name

    raw_obs = payload.get("gozlem") if "gozlem" in payload else payload
    if not isinstance(raw_obs, dict):
        raise ValueError("gozlem alanı geçerli bir JSON nesnesi olmalıdır.")

    fiyat_raw = raw_obs.get("fiyat")
    if isinstance(fiyat_raw, bool) or not isinstance(fiyat_raw, (int, float)):
        raise ValueError("fiyat sayısal bir değer olmalıdır.")
    fiyat_val = float(fiyat_raw)
    if not math.isfinite(fiyat_val) or fiyat_val <= 0:
        raise ValueError("fiyat 0'dan büyük olmalıdır.")

    kaynak_url = _validate_http_url(raw_obs.get("kaynak_url"), "kaynak_url")

    liste_fiyat = raw_obs.get("liste_fiyat")
    if liste_fiyat is not None:
        if isinstance(liste_fiyat, bool) or not isinstance(liste_fiyat, (int, float)):
            raise ValueError("liste_fiyat sayısal veya null olmalıdır.")
        if not math.isfinite(float(liste_fiyat)) or float(liste_fiyat) <= 0:
            raise ValueError("liste_fiyat 0'dan büyük olmalıdır.")

    kargo = raw_obs.get("kargo")
    if kargo is not None:
        if isinstance(kargo, bool) or not isinstance(kargo, (int, float)):
            raise ValueError("kargo sayısal veya null olmalıdır.")
        if not math.isfinite(float(kargo)) or float(kargo) < 0:
            raise ValueError("kargo negatif olamaz.")

    satici_puani = raw_obs.get("satici_puani")
    if satici_puani is not None:
        if isinstance(satici_puani, bool) or not isinstance(satici_puani, (int, float)):
            raise ValueError("satici_puani sayısal veya null olmalıdır.")
        sp = float(satici_puani)
        if not math.isfinite(sp) or sp < 0 or sp > 10:
            raise ValueError("satici_puani 0 ile 10 arasında olmalıdır.")

    gozlem: dict[str, Any] = {
        "urun_id": raw_obs.get("urun_id"),
        "tarih": raw_obs.get("tarih") or date.today().isoformat(),
        "satici": raw_obs.get("satici"),
        "satici_turu": raw_obs.get("satici_turu") or "pazaryeri",
        "satici_puani": satici_puani,
        "fiyat": round(fiyat_val, 2),
        "liste_fiyat": round(float(liste_fiyat), 2) if liste_fiyat is not None else None,
        "kargo": round(float(kargo), 2) if kargo is not None else None,
        "taksit": raw_obs.get("taksit"),
        "kaynak_url": kaynak_url,
        "kanit_turu": raw_obs.get("kanit_turu") or "browser",
    }
    if "ucretsiz_kargo_esigi_try" in raw_obs:
        gozlem["ucretsiz_kargo_esigi_try"] = raw_obs["ucretsiz_kargo_esigi_try"]
    if isinstance(raw_obs.get("not"), str) and raw_obs["not"].strip():
        gozlem["not"] = raw_obs["not"].strip()

    # Validate schema & rules before creating directories
    errors, _ = fiyat_gozlem.dogrula([gozlem])
    if errors:
        raise ValueError("; ".join(errors))

    cat_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = cat_dir / "fiyat_gozlemleri.jsonl"

    if write_lock is not None:
        with write_lock:
            fiyat_gozlem.ekle(jsonl_path, gozlem)
    else:
        fiyat_gozlem.ekle(jsonl_path, gozlem)

    return {
        "ok": True,
        "kategori": kategori,
        "path": str(jsonl_path),
        "gozlem": gozlem,
    }


def validate_and_add_watch(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate watch payload and add item to automation/data/watchlist.json."""
    if not isinstance(payload, dict):
        raise ValueError("İstek gövdesi JSON nesnesi olmalıdır.")

    url = _validate_http_url(payload.get("url"), "url")
    product_name = str(payload.get("product_name") or payload.get("baslik") or "").strip()

    raw_cat = payload.get("category")
    if raw_cat is None:
        raw_cat = payload.get("kategori")
    if raw_cat is None:
        category = "genel"
    else:
        if not isinstance(raw_cat, str):
            raise ValueError("Geçersiz kategori tipi.")
        cleaned_cat = raw_cat.strip()
        if not cleaned_cat:
            category = "genel"
        elif not CATEGORY_RE.fullmatch(cleaned_cat):
            raise ValueError(
                "Geçersiz kategori adı (yalnızca küçük harf, rakam, '-' ve '_' kullanılabilir)."
            )
        else:
            category = cleaned_cat

    raw_target = payload.get("target_price")
    if raw_target is None:
        raw_target = payload.get("hedef_fiyat")
    target_price: float | None = None
    if raw_target is not None:
        if isinstance(raw_target, bool) or not isinstance(raw_target, (int, float)):
            raise ValueError("target_price sayısal olmalıdır.")
        target_price = float(raw_target)
        if not math.isfinite(target_price) or target_price <= 0:
            raise ValueError("target_price 0'dan büyük olmalıdır.")

    item = storage.add_watch_item(
        url=url,
        target_price=target_price,
        product_name=product_name,
        category=category,
    )
    return {"ok": True, "item": item}


class ReceiverHTTPServer(ThreadingHTTPServer):
    """Threading HTTP server storing repository data_dir and write lock."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        data_dir: Path,
    ) -> None:
        self.data_dir = data_dir
        self.write_lock = threading.Lock()
        super().__init__(server_address, handler_class)


class ReceiverHandler(BaseHTTPRequestHandler):
    """HTTP request handler for SatınAlırken Chrome Extension."""

    server: ReceiverHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Quiet concise logs on stderr
        sys.stderr.write(f"[eklenti_alici] {self.address_string()} - {format % args}\n")

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin.strip())
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ValueError("Content-Length başlığı gerekli.")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Geçersiz Content-Length.") from exc
        if length <= 0 or length > MAX_BODY_BYTES:
            raise ValueError("İstek gövdesi boyutu geçersiz.")
        raw_bytes = self.rfile.read(length)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Geçersiz JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("JSON gövdesi nesne olmalıdır.")
        return parsed

    def _host_ok(self) -> bool:
        host = self.headers.get("Host")
        if not is_allowed_host(host):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Host izni yok."})
            return False
        return True

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and not is_allowed_origin(origin):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Origin izni yok."})
            return False
        return True

    def do_OPTIONS(self) -> None:  # noqa: N802
        if not self._host_ok() or not self._origin_ok():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok() or not self._origin_ok():
            return
        path = self.path.split("?", 1)[0]
        if path == "/kategoriler":
            cats = list_categories(self.server.data_dir)
            self._send_json(HTTPStatus.OK, {"ok": True, "kategoriler": cats})
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Bilinmeyen uç nokta."})

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok() or not self._origin_ok():
            return
        path = self.path.split("?", 1)[0]
        try:
            payload = self._read_json_body()
            if path == "/gozlem":
                result = validate_and_save_observation(
                    payload,
                    self.server.data_dir,
                    self.server.write_lock,
                )
                self._send_json(HTTPStatus.OK, result)
                return
            if path == "/takip":
                result = validate_and_add_watch(payload)
                self._send_json(HTTPStatus.OK, result)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Bilinmeyen uç nokta."})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"Sunucu hatası: {exc}"},
            )


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    data_dir: Path | None = None,
) -> ReceiverHTTPServer:
    """Create receiver HTTP server strictly bound to 127.0.0.1."""
    if host != DEFAULT_HOST:
        raise ValueError("Güvenlik kuralı: Alıcı yalnızca 127.0.0.1 adresine bağlanabilir.")
    resolved_data_dir = data_dir if data_dir is not None else (ROOT / "data")
    return ReceiverHTTPServer((host, port), ReceiverHandler, resolved_data_dir)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="SatınAlırken Chrome eklentisi yerel alıcısı")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="Dinlenecek port (varsayılan: 18765)")
    args = ap.parse_args(argv)

    server = create_server(host=DEFAULT_HOST, port=args.port)
    print(f"SatınAlırken eklenti alıcısı dinliyor: http://{DEFAULT_HOST}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nKapatılıyor...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

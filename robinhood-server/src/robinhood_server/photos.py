"""국회 공식 프로필 사진 캐시·프록시.

열린국회정보 ALLNAMEMBER의 NAAS_PIC URL만 허용 호스트로 제한해 가져온 뒤
로컬 캐시 디렉터리에 보관하고 이미지 바이트를 반환한다.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import Settings

ALLOWED_PHOTO_HOSTS = frozenset(
    {"www.assembly.go.kr", "assembly.go.kr", "open.assembly.go.kr"}
)
MAX_PHOTO_BYTES = 5 * 1024 * 1024
NEGATIVE_CACHE_SECONDS = 300
USER_AGENT = "Mozilla/5.0 (compatible; robinhood-api)"


def normalize_photo_url(raw: str | None) -> str | None:
    """국회 공식 도메인의 프로필 사진 HTTPS URL만 허용한다."""
    url = (raw or "").strip()
    if not url:
        return None
    if url.startswith("/"):
        url = "https://www.assembly.go.kr" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    if (parsed.hostname or "").lower() not in ALLOWED_PHOTO_HOSTS:
        return None
    if not parsed.path or parsed.path == "/":
        return None
    if parsed.scheme == "http":
        url = "https://" + url[len("http://") :]
    return url


def detect_image_type(data: bytes, header_type: str | None = None) -> str | None:
    """응답 본문의 매직 바이트로 실제 이미지 형식인지 판별한다."""
    if not data or len(data) > MAX_PHOTO_BYTES:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    media = (header_type or "").split(";", 1)[0].strip().lower()
    if media in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        return media
    return None


class _AllowlistedRedirectHandler(HTTPRedirectHandler):
    """리다이렉트 대상도 국회 공식 도메인인지 다시 검증한다."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if normalize_photo_url(newurl) is None:
            raise URLError("허용되지 않은 사진 리다이렉트 대상입니다.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_photo_fetcher(url: str, timeout: float) -> tuple[bytes, str | None] | None:
    opener = build_opener(_AllowlistedRedirectHandler())
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
            "Referer": "https://www.assembly.go.kr/",
        },
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(MAX_PHOTO_BYTES + 1)
            if len(data) > MAX_PHOTO_BYTES:
                return None
            return data, response.headers.get("Content-Type")
    except (HTTPError, URLError, TimeoutError, OSError):
        return None


class PhotoCache:
    """프로필 사진 디스크 캐시와 짧은 실패 캐시를 관리한다."""

    def __init__(
        self,
        config: Settings,
        *,
        fetcher: Callable[[str, float], tuple[bytes, str | None] | None] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.cache_dir = config.photo_cache_dir
        self.ttl = config.photo_cache_ttl_seconds
        self.timeout = config.external_fetch_timeout
        self.fetcher = fetcher or default_photo_fetcher
        self.clock = clock
        self._lock = threading.Lock()
        self._negative: dict[str, float] = {}

    def _paths(self, url: str):
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.bin", self.cache_dir / f"{digest}.json"

    def _read_cache(self, url: str, now: float) -> tuple[bytes, str] | None:
        bin_path, meta_path = self._paths(url)
        if not bin_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if self.ttl > 0 and now - float(meta.get("fetched_at", 0)) > self.ttl:
                return None
            content_type = meta.get("content_type")
            if not content_type:
                return None
            return bin_path.read_bytes(), content_type
        except (OSError, ValueError, TypeError):
            return None

    def _write_cache(self, url: str, data: bytes, content_type: str, now: float) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            bin_path, meta_path = self._paths(url)
            tmp_bin = bin_path.with_suffix(".bin.tmp")
            tmp_meta = meta_path.with_suffix(".json.tmp")
            tmp_bin.write_bytes(data)
            tmp_bin.replace(bin_path)
            tmp_meta.write_text(
                json.dumps({"content_type": content_type, "fetched_at": now}),
                encoding="utf-8",
            )
            tmp_meta.replace(meta_path)
        except OSError:
            # 캐시 기록이 실패해도 이미 내려받은 이미지는 정상 반환한다.
            pass

    def get(self, raw_url: str | None) -> tuple[bytes, str] | None:
        url = normalize_photo_url(raw_url)
        if not url:
            return None
        now = self.clock()
        cached = self._read_cache(url, now)
        if cached is not None:
            return cached
        with self._lock:
            failed_at = self._negative.get(url)
            if failed_at is not None and now - failed_at < NEGATIVE_CACHE_SECONDS:
                return None
        fetched = self.fetcher(url, self.timeout)
        if fetched is None:
            with self._lock:
                self._negative[url] = now
            return None
        raw_bytes, header_type = fetched
        content_type = detect_image_type(raw_bytes, header_type)
        if not content_type:
            with self._lock:
                self._negative[url] = now
            return None
        self._write_cache(url, raw_bytes, content_type, now)
        with self._lock:
            self._negative.pop(url, None)
        return raw_bytes, content_type

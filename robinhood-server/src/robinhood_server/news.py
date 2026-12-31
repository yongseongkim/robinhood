"""국회의원 관련 최신 외부 뉴스 조회.

- 네이버 뉴스 검색 API 인증 정보(NAVER_SEARCH_CLIENT_ID/SECRET)가 있으면 네이버를 우선 호출한다.
- 키가 없거나 네이버 호출이 실패하면 Google 뉴스 RSS로 자동 폴백한다.
- 네이버 검색 API 약관과 언론사 저작권을 지키기 위해 DB에 영구 축적하지 않고
  짧은 메모리 캐시만 유지하며 제목·언론사·발행일·원문 링크만 반환한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import json
import re
import threading
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from .config import Settings

KST = timezone(timedelta(hours=9))
USER_AGENT = "Mozilla/5.0 (compatible; robinhood-api)"
MAX_CACHE_ENTRIES = 512
TAG_RE = re.compile(r"<[^>]+>")
PAREN_RE = re.compile(r"\s*\([^)]*\)\s*$")
DISCLAIMER = (
    "외부 뉴스 검색 결과이며 본 사이트의 공식 검증·편집 자료가 아닙니다. "
    "동명이인이나 무관한 기사가 포함될 수 있습니다."
)


def clean_person_name(name: str) -> str:
    return PAREN_RE.sub("", (name or "").strip()).strip()


def clean_text(raw: str | None) -> str:
    text = html.unescape(TAG_RE.sub("", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_rfc2822_kst(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw.strip())
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST).isoformat(timespec="seconds")


def safe_http_url(raw: str | None) -> str | None:
    url = (raw or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return url


def host_label(url: str | None) -> str | None:
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()
    for prefix in ("www.", "m.", "news."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    return host or None


def build_news_query(name: str, *, is_current: bool | None = True) -> str:
    person = clean_person_name(name)
    if not person:
        return ""
    # 한국어 기사에서는 정식 당명 대신 약칭을 쓰는 경우가 많아 당명을 쿼리에 고정하지 않는다.
    if is_current is False:
        return f'"{person}" 의원'
    return f'"{person}" 국회의원'


def default_http_get(
    url: str, headers: dict[str, str], timeout: float
) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT, **headers})
    with urlopen(request, timeout=timeout) as response:
        return response.read(2 * 1024 * 1024)


def parse_naver_items(payload: bytes, person: str, limit: int) -> list[dict]:
    data = json.loads(payload.decode("utf-8"))
    items = []
    seen: set[str] = set()
    for row in data.get("items") or []:
        title = clean_text(row.get("title"))
        summary = clean_text(row.get("description"))
        if not title:
            continue
        if person and person not in title and person not in summary:
            continue
        original = safe_http_url(row.get("originallink"))
        link = original or safe_http_url(row.get("link"))
        if not link or link in seen:
            continue
        seen.add(link)
        items.append(
            {
                "title": title,
                "link": link,
                "publisher": host_label(original) or host_label(link),
                "publishedAt": parse_rfc2822_kst(row.get("pubDate")),
                "summary": summary or None,
            }
        )
        if len(items) >= limit:
            break
    return items


def parse_google_rss_items(payload: bytes, person: str, limit: int) -> list[dict]:
    root = ET.fromstring(payload)
    parsed = []
    seen: set[str] = set()
    for item in root.findall("./channel/item"):
        raw_title = clean_text(item.findtext("title"))
        publisher = clean_text(item.findtext("source")) or None
        title = raw_title
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(f" - {publisher}")].strip()
        if not title:
            continue
        if person and person not in title:
            continue
        link = safe_http_url(item.findtext("link"))
        if not link or link in seen:
            continue
        seen.add(link)
        published = parse_rfc2822_kst(item.findtext("pubDate"))
        parsed.append(
            {
                "title": title,
                "link": link,
                "publisher": publisher or host_label(link),
                "publishedAt": published,
                "summary": None,
            }
        )
    parsed.sort(key=lambda row: row["publishedAt"] or "", reverse=True)
    return parsed[:limit]


class NewsService:
    """의원별 최신 뉴스 검색 결과를 짧은 메모리 캐시로 제공한다."""

    def __init__(
        self,
        config: Settings,
        *,
        http_get: Callable[[str, dict[str, str], float], bytes] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.naver_id = config.naver_search_client_id.strip()
        self.naver_secret = config.naver_search_client_secret.strip()
        self.ttl = config.news_cache_ttl_seconds
        self.timeout = config.external_fetch_timeout
        self.http_get = http_get or default_http_get
        self.clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict]] = {}

    @property
    def naver_enabled(self) -> bool:
        return bool(self.naver_id and self.naver_secret)

    def _fetch_naver(self, query: str, person: str, limit: int) -> list[dict]:
        params = urlencode(
            {
                "query": query,
                "display": min(max(limit * 2, 10), 40),
                "start": 1,
                "sort": "date",
            }
        )
        url = f"https://openapi.naver.com/v1/search/news.json?{params}"
        headers = {
            "X-Naver-Client-Id": self.naver_id,
            "X-Naver-Client-Secret": self.naver_secret,
        }
        payload = self.http_get(url, headers, self.timeout)
        return parse_naver_items(payload, person, limit)

    def _fetch_google_rss(self, query: str, person: str, limit: int) -> list[dict]:
        url = (
            "https://news.google.com/rss/search?"
            f"q={quote(query)}&hl=ko&gl=KR&ceid=KR:ko"
        )
        payload = self.http_get(url, {}, self.timeout)
        return parse_google_rss_items(payload, person, limit)

    def fetch(
        self,
        *,
        sid: str,
        name: str,
        is_current: bool | None = True,
        limit: int = 10,
    ) -> dict:
        person = clean_person_name(name)
        query = build_news_query(person, is_current=is_current)
        if not query:
            return {
                "subjectId": sid,
                "status": "unsupported",
                "query": "",
                "source": None,
                "sourceLabel": "조회 불가",
                "fetchedAt": datetime.fromtimestamp(self.clock(), KST).isoformat(
                    timespec="seconds"
                ),
                "disclaimer": DISCLAIMER,
                "items": [],
            }

        cache_key = f"{sid}:{query}:{limit}"
        now = self.clock()
        if self.ttl > 0:
            with self._lock:
                entry = self._cache.get(cache_key)
                if entry and now - entry[0] < self.ttl:
                    return entry[1]

        status = "unavailable"
        source: str | None = None
        source_label = "조회 불가"
        items: list[dict] = []

        if self.naver_enabled:
            try:
                items = self._fetch_naver(query, person, limit)
                status = "ok"
                source = "naver"
                source_label = "네이버 뉴스 검색"
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                pass

        if status != "ok":
            try:
                items = self._fetch_google_rss(query, person, limit)
                status = "ok"
                source = "google_rss"
                source_label = "Google 뉴스 RSS"
            except (
                HTTPError,
                URLError,
                TimeoutError,
                OSError,
                ET.ParseError,
                ValueError,
            ):
                pass

        result = {
            "subjectId": sid,
            "status": status,
            "query": query,
            "source": source,
            "sourceLabel": source_label,
            "fetchedAt": datetime.fromtimestamp(now, KST).isoformat(timespec="seconds"),
            "disclaimer": DISCLAIMER,
            "items": items,
        }

        if status == "ok" and self.ttl > 0:
            with self._lock:
                if len(self._cache) >= MAX_CACHE_ENTRIES:
                    oldest_key = min(self._cache, key=lambda k: self._cache[k][0])
                    self._cache.pop(oldest_key, None)
                self._cache[cache_key] = (now, result)

        return result

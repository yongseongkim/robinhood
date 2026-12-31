from dataclasses import replace
import json
import sqlite3
from urllib.error import URLError

from fastapi.testclient import TestClient

from robinhood_server.app import create_app
from robinhood_server.index import build_index
from robinhood_server.news import NewsService, build_news_query
from robinhood_server.photos import PhotoCache, normalize_photo_url


JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>정청래 의원 법사위 현안 질의 - 연합뉴스</title>
      <link>https://news.google.com/rss/articles/old-item</link>
      <pubDate>Tue, 29 Dec 2026 09:00:00 GMT</pubDate>
      <source url="https://www.yna.co.kr">연합뉴스</source>
    </item>
    <item>
      <title>정청래 의원 새 법안 대표발의 - 한겨레</title>
      <link>https://news.google.com/rss/articles/new-item</link>
      <pubDate>Wed, 30 Dec 2026 05:30:00 GMT</pubDate>
      <source url="https://www.hani.co.kr">한겨레</source>
    </item>
    <item>
      <title>무관한 기사 제목 - 매체</title>
      <link>https://news.google.com/rss/articles/unrelated</link>
      <pubDate>Wed, 30 Dec 2026 06:00:00 GMT</pubDate>
      <source>매체</source>
    </item>
  </channel>
</rss>
""".encode("utf-8")

SAMPLE_NAVER = json.dumps(
    {
        "items": [
            {
                "title": "<b>정청래</b> 의원, 예산안 심사 발언 &amp; 질의",
                "originallink": "https://www.hani.co.kr/arti/politics/12345.html",
                "link": "https://n.news.naver.com/mnews/article/028/00012345",
                "description": "<b>정청래</b> 국회의원이 본회의에서 입장을 밝혔다.",
                "pubDate": "Wed, 30 Dec 2026 15:10:00 +0900",
            },
            {
                "title": "<b>정청래</b> 의원, 예산안 심사 발언 &amp; 질의",
                "originallink": "https://www.hani.co.kr/arti/politics/12345.html",
                "link": "https://n.news.naver.com/mnews/article/028/00012345",
                "description": "중복 링크는 제외한다.",
                "pubDate": "Wed, 30 Dec 2026 15:10:00 +0900",
            },
            {
                "title": "다른 인물 소식",
                "originallink": "https://www.yna.co.kr/view/999",
                "link": "https://www.yna.co.kr/view/999",
                "description": "대상 의원 이름이 없는 기사",
                "pubDate": "Wed, 30 Dec 2026 16:00:00 +0900",
            },
        ]
    },
    ensure_ascii=False,
).encode("utf-8")


def _with_assembly_profile(config, tmp_path):
    (config.data / "assembly.json").write_text(
        json.dumps(
            {
                "summary": {"fetched_at": "2026-12-30T10:00:00+09:00"},
                "subjects": {
                    "na-279": {
                        "profile": {
                            "mona_code": "ABCD1234",
                            "name": "정청래",
                            "hanja_name": "鄭淸來",
                            "party": "더불어민주당",
                            "district": "서울 마포구을",
                            "election_type": "지역구",
                            "main_committee": "법제사법위원회",
                            "committees": "법제사법위원회",
                            "reelection": "4선",
                            "units": "제17대, 제19대, 제21대, 제22대",
                            "job_role": "위원장",
                            "homepage": "https://example.org/jung",
                            "sns": {
                                "youtube": "https://youtube.com/@jung",
                                "facebook": "https://facebook.com/jung",
                                "twitter": "https://x.com/jung",
                            },
                            "photo_url": "https://www.assembly.go.kr/static/portal/img/openassm/new/test.jpg",
                            "is_current": True,
                            "as_of": "2026-12-30T10:00:00+09:00",
                        },
                        "bills": {
                            "22": {
                                "lead": 1,
                                "co": 3,
                                "results": {"심사 중": 1},
                                "list": [
                                    [
                                        "2200001",
                                        "테스트 법률안",
                                        "법제사법위원회",
                                        "2026-11-01",
                                        None,
                                        "https://likms.assembly.go.kr/bill/2200001",
                                    ]
                                ],
                            }
                        },
                        "votes": {},
                    },
                    # 정치자금 보고서에 없는 보궐 신임 현직 의원
                    "mona-new9999": {
                        "profile": {
                            "mona_code": "NEW9999",
                            "name": "김보궐",
                            "hanja_name": "金補闕",
                            "party": "조국혁신당",
                            "district": "부산 금정구",
                            "election_type": "지역구",
                            "main_committee": "행정안전위원회",
                            "committees": "행정안전위원회",
                            "reelection": "초선",
                            "units": "제22대",
                            "job_role": "위원",
                            "homepage": None,
                            "photo_url": "https://www.assembly.go.kr/static/portal/img/openassm/new/by.jpg",
                            "is_current": True,
                            "as_of": "2026-12-30T10:00:00+09:00",
                        },
                        "bills": {},
                        "votes": {},
                    },
                },
            },
            ensure_ascii=False,
        )
    )
    updated = replace(config, photo_cache_dir=tmp_path / "photo-cache")
    build_index(updated)
    return updated


def test_normalize_photo_url_allowlist():
    assert (
        normalize_photo_url("/static/portal/img/openassm/new/a.jpg")
        == "https://www.assembly.go.kr/static/portal/img/openassm/new/a.jpg"
    )
    assert (
        normalize_photo_url("http://www.assembly.go.kr/static/a.jpg")
        == "https://www.assembly.go.kr/static/a.jpg"
    )
    assert normalize_photo_url("https://evil.example.com/a.jpg") is None
    assert normalize_photo_url("file:///etc/passwd") is None
    assert normalize_photo_url("https://www.assembly.go.kr/") is None


def test_photo_cache_hits_disk_and_rejects_html(config, tmp_path):
    now = [1000.0]
    calls = []

    def fetcher(url, timeout):
        calls.append(url)
        if "broken" in url:
            return b"<html>404</html>", "text/html"
        return JPEG_BYTES, "image/jpeg"

    cfg = replace(
        config,
        photo_cache_dir=tmp_path / "photos",
        photo_cache_ttl_seconds=60,
    )
    cache = PhotoCache(cfg, fetcher=fetcher, clock=lambda: now[0])

    first = cache.get("https://www.assembly.go.kr/static/portal/img/openassm/new/a.jpg")
    second = cache.get("https://www.assembly.go.kr/static/portal/img/openassm/new/a.jpg")
    assert first == (JPEG_BYTES, "image/jpeg")
    assert second == (JPEG_BYTES, "image/jpeg")
    assert len(calls) == 1

    now[0] += 61.0
    cache.get("https://www.assembly.go.kr/static/portal/img/openassm/new/a.jpg")
    assert len(calls) == 2

    # HTML 오류 응답은 이미지로 캐시하지 않고 짧은 실패 캐시로 재호출을 막는다.
    assert cache.get("https://www.assembly.go.kr/static/broken.jpg") is None
    assert cache.get("https://www.assembly.go.kr/static/broken.jpg") is None
    assert calls.count("https://www.assembly.go.kr/static/broken.jpg") == 1


def test_news_service_naver_priority_and_rss_fallback(config):
    calls = []

    def ok_naver(url, headers, timeout):
        calls.append((url, headers))
        assert "openapi.naver.com" in url
        assert headers["X-Naver-Client-Id"] == "cid"
        return SAMPLE_NAVER

    naver_cfg = replace(
        config,
        naver_search_client_id="cid",
        naver_search_client_secret="csec",
    )
    service = NewsService(naver_cfg, http_get=ok_naver, clock=lambda: 1700000000.0)
    res = service.fetch(sid="na-279", name="정청래", limit=5)
    assert res["status"] == "ok"
    assert res["source"] == "naver"
    assert len(res["items"]) == 1
    assert res["items"][0]["title"] == "정청래 의원, 예산안 심사 발언 & 질의"
    assert res["items"][0]["publisher"] == "hani.co.kr"
    assert res["items"][0]["publishedAt"] == "2026-12-30T15:10:00+09:00"
    # TTL 내 재조회는 메모리 캐시를 사용한다.
    service.fetch(sid="na-279", name="정청래", limit=5)
    assert len(calls) == 1

    # 네이버 호출이 실패하면 Google 뉴스 RSS로 자동 폴백한다.
    fallback_urls = []

    def naver_fails_rss_ok(url, headers, timeout):
        fallback_urls.append(url)
        if "openapi.naver.com" in url:
            raise URLError("naver down")
        return SAMPLE_RSS

    fallback_service = NewsService(
        naver_cfg, http_get=naver_fails_rss_ok, clock=lambda: 1700000000.0
    )
    res2 = fallback_service.fetch(sid="na-279", name="정청래", limit=5)
    assert res2["status"] == "ok"
    assert res2["source"] == "google_rss"
    assert [item["title"] for item in res2["items"]] == [
        "정청래 의원 새 법안 대표발의",
        "정청래 의원 법사위 현안 질의",
    ]
    assert res2["items"][0]["publisher"] == "한겨레"
    assert len(fallback_urls) == 2

    # 키가 없으면 바로 Google 뉴스 RSS를 호출한다.
    rss_only_urls = []

    def rss_only(url, headers, timeout):
        rss_only_urls.append(url)
        return SAMPLE_RSS

    rss_service = NewsService(config, http_get=rss_only, clock=lambda: 1700000000.0)
    res3 = rss_service.fetch(sid="na-279", name="정청래", limit=5)
    assert res3["status"] == "ok"
    assert res3["source"] == "google_rss"
    assert len(rss_only_urls) == 1
    assert "news.google.com/rss/search" in rss_only_urls[0]

    # 둘 다 실패하면 status="unavailable", source=None으로 구분된다.
    def always_fail(url, headers, timeout):
        raise URLError("network down")

    down_service = NewsService(naver_cfg, http_get=always_fail, clock=lambda: 1700000000.0)
    res4 = down_service.fetch(sid="na-279", name="정청래", limit=5)
    assert res4["status"] == "unavailable"
    assert res4["source"] is None
    assert res4["items"] == []


def test_build_news_query_strips_disambiguator():
    assert build_news_query("박지원(해남)", is_current=True) == '"박지원" 국회의원'
    assert build_news_query("홍길동", is_current=False) == '"홍길동" 의원'


def test_pipeline_assembly_allnamember_helpers(config):
    import sys

    sys.path.insert(0, str(config.root / "pipeline"))
    import assembly

    assert (
        assembly.normalize_pic_url("/static/portal/img/openassm/new/x.jpg")
        == "https://www.assembly.go.kr/static/portal/img/openassm/new/x.jpg"
    )
    assert (
        assembly.normalize_pic_url("http://www.assembly.go.kr/static/x.jpg")
        == "https://www.assembly.go.kr/static/x.jpg"
    )
    assert assembly.latest_slash_value("더불어민주당/조국혁신당") == "조국혁신당"
    profile = assembly.profile_from_all(
        {
            "NAAS_CD": "CODE1",
            "NAAS_NM": "홍길동",
            "NAAS_CH_NM": "洪吉童",
            "PLPT_NM": "국민의힘/더불어민주당",
            "ELECD_NM": "서울 종로구/서울 마포구을",
            "ELECD_DIV_NM": "지역구/지역구",
            "BLNG_CMIT_NM": "기획재정위원회",
            "RLCT_DIV_NM": "재선",
            "GTELT_ERACO": "제21대, 제22대",
            "NAAS_HP_URL": "https://example.org",
            "NAAS_PIC": "/static/portal/img/openassm/new/x.jpg",
        },
        as_of="2026-12-30T10:00:00+09:00",
    )
    assert profile["party"] == "더불어민주당"
    assert profile["district"] == "서울 마포구을"
    assert (
        profile["photo_url"]
        == "https://www.assembly.go.kr/static/portal/img/openassm/new/x.jpg"
    )
    assert profile["is_current"] is False
    assert profile["as_of"] == "2026-12-30T10:00:00+09:00"


def test_entity_separation_profile_photo_news_and_synthetic_sitting_member(config, tmp_path):
    updated = _with_assembly_profile(config, tmp_path)

    # DB 검증: 경량 프로필은 legislator_profiles에 단독 저장되고 extras.activity에는 의정활동만 남는다.
    with sqlite3.connect(updated.database) as conn:
        lp = conn.execute(
            "SELECT mona_code, name, photo_url, is_current FROM legislator_profiles WHERE subject_id='na-279'"
        ).fetchone()
        assert lp == (
            "ABCD1234",
            "정청래",
            "https://www.assembly.go.kr/static/portal/img/openassm/new/test.jpg",
            1,
        )
        activity_raw = json.loads(
            conn.execute(
                "SELECT activity FROM extras WHERE subject_id='na-279'"
            ).fetchone()[0]
        )
        assert "profile" not in activity_raw and "member" not in activity_raw
        assert "22" in activity_raw["bills"]
        # 보궐 신임 의원은 법안·표결·재산이 비어 있으므로 extras 행을 만들지 않는다.
        assert (
            conn.execute(
                "SELECT 1 FROM extras WHERE subject_id='mona-new9999'"
            ).fetchone()
            is None
        )

    photo_cache = PhotoCache(
        updated, fetcher=lambda url, timeout: (JPEG_BYTES, "image/jpeg")
    )
    news_service = NewsService(
        updated, http_get=lambda url, headers, timeout: SAMPLE_RSS
    )

    with TestClient(
        create_app(updated, photo_cache=photo_cache, news_service=news_service)
    ) as client:
        profile = client.get("/api/v1/subjects/na-279").json()
        legislator = profile["legislator"]
        assert legislator["hanjaName"] == "鄭淸來"
        assert legislator["party"] == "더불어민주당"
        assert legislator["district"] == "서울 마포구을"
        assert legislator["electionType"] == "지역구"
        assert legislator["jobRole"] == "위원장"
        assert legislator["units"] == "제17대, 제19대, 제21대, 제22대"
        assert legislator["homepage"] == "https://example.org/jung"
        assert legislator["hasPhoto"] is True
        assert legislator["photoUrl"] == "/api/v1/subjects/na-279/photo"
        assert legislator["asOf"] == "2026-12-30T10:00:00+09:00"
        assert "member" not in profile["activity"]
        assert profile["activity"]["bills"]["22"]["lead"] == 1

        # 정치자금 보고서가 없는 보궐 신임 의원도 프로필·사진·뉴스 조회가 정상 동작하며, 지출 집계에는 섞이지 않는다.
        newcomer = client.get("/api/v1/subjects/mona-new9999").json()
        assert newcomer["legislator"]["name"] == "김보궐"
        assert newcomer["legislator"]["party"] == "조국혁신당"
        assert newcomer["legislator"]["photoUrl"] == "/api/v1/subjects/mona-new9999/photo"
        assert newcomer["summary"]["count"] == 0
        assert newcomer["activity"]["bills"] == {}
        assert newcomer["activity"]["votes"] == {}
        assert client.get("/api/v1/subjects/mona-new9999/photo").status_code == 200
        assert client.get("/api/v1/members").json()["total"] == 1

        photo = client.get("/api/v1/subjects/na-279/photo")
        assert photo.status_code == 200
        assert photo.headers["content-type"] == "image/jpeg"
        assert photo.headers["x-content-type-options"] == "nosniff"
        assert photo.content == JPEG_BYTES

        assert client.get("/api/v1/subjects/mapo-role/photo").status_code == 404
        assert client.get("/api/v1/subjects/missing/photo").status_code == 404

        news = client.get("/api/v1/subjects/na-279/news?limit=5").json()
        assert news["status"] == "ok"
        assert news["source"] == "google_rss"
        assert len(news["items"]) == 2

        council_news = client.get("/api/v1/subjects/mapo-role/news").json()
        assert council_news["status"] == "unsupported"
        assert council_news["source"] is None
        assert council_news["items"] == []
        assert client.get("/api/v1/subjects/missing/news").status_code == 404


def test_sns_occasional_assets_and_public_records_pipeline_to_api(config, tmp_path):
    import sys

    sys.path.insert(0, str(config.root / "pipeline"))
    import collect_assets
    import normalize_public_records as npr

    # 1) 국회공보 정기/수시 분류 검증
    assert collect_assets.classify_issue("국회공보 제2026-54호 정기재산공개") == "regular"
    assert collect_assets.classify_issue("국회공보 제2026-90호 수시재산공개") == "occasional"
    assert collect_assets.classify_issue("국회공보 제2026-10호 일반공고") is None

    # 2) 공개기록 스냅샷 정규화 + 동명이인·복수참가자·정당보도자료 차단 검증
    pr_dir = tmp_path / "public-records"
    for source_key, filename, manifest_extra, rows in [
        (
            "side-jobs",
            "side-jobs-22.json",
            {"source": "side-jobs", "term": 22, "source_url": "https://open.assembly.go.kr/sj"},
            [
                {
                    "id": "sj-1",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "ORD_NUM": "22대",
                        "YR": "2026",
                        "OPB_DAY": "20260715",
                        "PN": "정청래",
                        "CCOF_INST_NM": "공익재단",
                        "PSIT_NM": "이사",
                        "CCOF_PSB_YN_CD": "가능",
                    },
                },
                {
                    "id": "sj-homonym",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "ORD_NUM": "22대",
                        "YR": "2026",
                        "OPB_DAY": "20260715",
                        "PN": "박지원",
                        "CCOF_INST_NM": "기관",
                        "PSIT_NM": "위원",
                        "CCOF_PSB_YN_CD": "가능",
                    },
                },
            ],
        ),
        (
            "trips",
            "trips-22.json",
            {"source": "trips", "term": 22, "source_url": "https://open.assembly.go.kr/tr"},
            [
                {
                    "id": "tr-single",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "UNIT_CD": "100022",
                        "PN": "정청래",
                        "DSTN_NM": "미국",
                        "PURP_RSON": "의회 교류",
                        "SCH_DYS": "2026-08-01 ~ 2026-08-05",
                        "EXPNS_SUPPT_INST_NM": "국회사무처",
                        "REPORT_YN": "Y",
                    },
                },
                {
                    "id": "tr-group",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "UNIT_CD": "100022",
                        "PN": "정청래 외 3인",
                        "DSTN_NM": "일본",
                        "PURP_RSON": "공동 방문",
                        "SCH_DYS": "2026-08-10",
                        "EXPNS_SUPPT_INST_NM": "국회사무처",
                        "REPORT_YN": "Y",
                    },
                },
            ],
        ),
        (
            "press-releases",
            "press-releases-all.json",
            {"source": "press-releases", "term": None, "source_url": "https://lnp.nanet.go.kr/list"},
            [
                {
                    "id": "pr-member",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "control_no": "1001",
                        "title": "법안 통과 환영 입장문",
                        "published_at": "2026-12-20",
                        "publisher": "정청래 의원실",
                        "publisher_type": "국회의원",
                        "url": "https://lnp.nanet.go.kr/policy/assemblyBodo/detail.do?controlNo=1001",
                        "claim_type": "publisher_statement",
                    },
                },
                {
                    "id": "pr-party",
                    "identity_status": "unlinked",
                    "member_id": None,
                    "fields": {
                        "control_no": "1002",
                        "title": "정당 논평",
                        "published_at": "2026-12-21",
                        "publisher": "더불어민주당",
                        "publisher_type": "정당",
                        "url": "https://lnp.nanet.go.kr/policy/assemblyBodo/detail.do?controlNo=1002",
                        "claim_type": "publisher_statement",
                    },
                },
            ],
        ),
    ]:
        snap = pr_dir / "snapshots" / source_key / "run1"
        snap.mkdir(parents=True)
        (snap / "rows.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )
        (snap / "manifest.json").write_text(
            json.dumps(
                {
                    "collected_at": "2026-12-30T10:00:00Z",
                    "coverage": "complete",
                    "row_count": len(rows),
                    **manifest_extra,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (pr_dir / "latest").mkdir(parents=True, exist_ok=True)
        (pr_dir / "latest" / filename).write_text(
            json.dumps({"snapshot": f"snapshots/{source_key}/run1", "coverage": "complete"}),
            encoding="utf-8",
        )

    subjects = json.loads((config.data / "subjects.json").read_text()) + [
        {"id": "na-p1", "name": "박지원(해남)", "type": "LEGISLATOR", "terms": {"제22대": {}}},
        {"id": "na-p2", "name": "박지원(보궐)", "type": "LEGISLATOR", "terms": {"제22대": {}}},
    ]
    normalized_pr = npr.normalize_directory(pr_dir, subjects, {})
    linked_ids = {r["id"] for r in normalized_pr["records"]}
    assert linked_ids == {"sj-1", "tr-single", "pr-member"}
    assert "sj-homonym" not in linked_ids
    assert "tr-group" not in linked_ids
    assert "pr-party" not in linked_ids

    # 3) 수시재산공개 + 공개기록 + SNS를 인덱싱하고 API 응답을 검증한다.
    (config.data / "public_records.json").write_text(
        json.dumps(normalized_pr, ensure_ascii=False)
    )
    (config.data / "assets.json").write_text(
        json.dumps(
            {
                "source": {
                    "title": "국회공보 제2026-54호 정기재산공개",
                    "published": "2026-03-26",
                    "basis": "2025-12-31",
                    "url": "https://www.assembly.go.kr/regular.pdf",
                },
                "people": [
                    {
                        "name": "정청래",
                        "position": "국회의원",
                        "sid": "na-279",
                        "party": "더불어민주당",
                        "district": "서울 마포구을",
                        "page": 10,
                        "disclosureKind": "regular",
                        "total": {"prev": 100, "inc": 20, "dec": 10, "cur": 110, "change": 10, "valuation": 0},
                        "cats": {"예금": {"prev": 100, "cur": 110}},
                        "realestate": [],
                        "refused": [],
                        "cryptoCount": 0,
                        "checked": True,
                    }
                ],
                "occasional": [
                    {
                        "name": "김보궐",
                        "position": "국회의원",
                        "sid": "mona-new9999",
                        "party": "조국혁신당",
                        "district": "부산 금정구",
                        "page": 3,
                        "disclosureKind": "occasional",
                        "source": {
                            "title": "국회공보 제2026-90호 수시재산공개",
                            "published": "2026-08-28",
                            "basis": "2026-08-28 공보 수시공개",
                            "url": "https://www.assembly.go.kr/occasional.pdf",
                        },
                        "total": {"prev": 0, "inc": 500, "dec": 0, "cur": 500, "change": 500, "valuation": 0},
                        "cats": {"예금": {"prev": 0, "cur": 500}},
                        "realestate": [],
                        "refused": [],
                        "cryptoCount": 0,
                        "checked": True,
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
    updated = _with_assembly_profile(config, tmp_path)

    with TestClient(create_app(updated)) as client:
        profile = client.get("/api/v1/subjects/na-279").json()
        assert profile["legislator"]["sns"]["youtube"] == "https://youtube.com/@jung"
        assert profile["recordCounts"] == {
            "press_releases": 1,
            "side_jobs": 1,
            "trips": 1,
        }
        assert profile["assets"]["disclosureKind"] == "regular"

        recs_all = client.get("/api/v1/subjects/na-279/records").json()
        assert recs_all["total"] == 3
        recs_press = client.get(
            "/api/v1/subjects/na-279/records?category=press_releases"
        ).json()
        assert len(recs_press["items"]) == 1
        assert recs_press["items"][0]["title"] == "법안 통과 환영 입장문"

        # 보궐 신임 의원은 수시재산공개가 프로필에 표시되지만, 정기재산공개 순위 집합에는 섞이지 않는다.
        newcomer = client.get("/api/v1/subjects/mona-new9999").json()
        assert newcomer["assets"]["disclosureKind"] == "occasional"
        assert newcomer["assets"]["total"]["cur"] == 500
        assert newcomer["assets"]["source"]["published"] == "2026-08-28"
        rankings = client.get("/api/v1/member-rankings").json()
        assert [row["id"] for row in rankings["assets"]["rows"]] == ["na-279"]


def test_migration_versions_are_unique_across_regular_and_post_deploy():
    from pathlib import Path
    import robinhood_server.postgres as pg

    root = Path(pg.__file__).with_name("migrations")
    paths = list(root.glob("*.sql")) + list((root / "post_deploy").glob("*.sql"))
    versions = [int(p.name.split("_", 1)[0]) for p in paths]
    assert len(versions) == len(set(versions)), f"Duplicate migration versions: {sorted(p.name for p in paths)}"


def test_settings_constructs_without_writable_tempdir(monkeypatch):
    from robinhood_server.config import Settings

    monkeypatch.delenv("ROBINHOOD_PHOTO_CACHE_DIR", raising=False)
    monkeypatch.setenv("TMPDIR", "/nonexistent-readonly-tmp")
    cfg = Settings()
    assert str(cfg.photo_cache_dir) == "/tmp/robinhood-photo-cache"

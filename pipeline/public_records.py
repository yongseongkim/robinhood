"""의원 공개기록 수집·검증 CLI. 서비스 DB 발행과 독립적인 파일 수집 도구."""
import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlencode, urljoin
import uuid

import requests

ROOT = Path(__file__).resolve().parent.parent
CATALOG = Path(__file__).with_name("public_records_sources.json")
DEFAULT_OUT = ROOT / "data" / "public-records"
API_BASE = "https://open.assembly.go.kr/portal/openapi/"


class CollectionError(RuntimeError):
    pass


def sources():
    return json.loads(CATALOG.read_text(encoding="utf-8"))["sources"]


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temp.write_bytes(encode(value) + b"\n")
    temp.replace(path)


def request(session, url, params):
    try:
        response = session.get(url, params=params, timeout=60)
        response.raise_for_status()
        return response
    except requests.RequestException:
        # requests 예외 문자열에는 KEY가 포함된 URL이 들어갈 수 있다.
        raise CollectionError("HTTP 요청 실패. 인증·접속 상태를 확인하고 다시 실행하세요.") from None


def api_page(response, service):
    try:
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError
        if payload.get("RESULT", {}).get("CODE") == "INFO-200":
            return [], 0
        body = payload.get(service)
        if not isinstance(body, list):
            raise ValueError
        head = {k: v for part in body for h in part.get("head", []) for k, v in h.items()}
        if head.get("RESULT", {}).get("CODE") != "INFO-000":
            raise ValueError
        total = head["list_total_count"]
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise ValueError
        rows = [r for part in body for r in part.get("row", [])]
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError
        return rows, total
    except (ValueError, KeyError, TypeError, AttributeError):
        raise CollectionError("API 오류 또는 응답 형식 변경. 기존 수집본은 유지합니다.") from None


def collect_api(session, spec, *, term, key=None, sample=False, max_pages=1000, pause=0.4):
    if not sample and not key:
        raise CollectionError("전체 수집에는 ASSEMBLY_API_KEY 또는 SOPS 인증키가 필요합니다.")
    params = {spec["term_param"]: spec["term_format"].format(term=term)}
    rows, pages, seen = [], [], set()
    total = None
    size = 5 if sample else 100
    for page in range(1, max_pages + 1):
        query = {**params, "Type": "json", "pIndex": page, "pSize": size}
        if not sample:
            query["KEY"] = key
        response = request(session, API_BASE + spec["service"], query)
        batch, current_total = api_page(response, spec["service"])
        if total is not None and current_total != total:
            raise CollectionError("수집 도중 전체 건수가 변경되었습니다. 다시 실행하세요.")
        total = current_total
        if any(not set(spec["required_fields"]).issubset(row) for row in batch):
            raise CollectionError("필수 필드 누락: 공식 API 스키마를 다시 확인하세요.")
        for row in batch:
            if str(row[spec["term_param"]]) != params[spec["term_param"]]:
                raise CollectionError("요청한 국회 대수와 응답이 다릅니다.")
            selected = {k: row.get(k) for k in spec["fields"]}
            fingerprint = digest(encode(selected))
            if fingerprint in seen:
                raise CollectionError("중복 행 또는 반복 페이지가 감지되었습니다.")
            seen.add(fingerprint)
            rows.append(selected)
        pages.append({"page": page, "rows": len(batch), "response_sha256": digest(response.content)})
        if len(rows) > total:
            raise CollectionError("응답 건수가 API 전체 건수보다 큽니다.")
        if sample:
            return rows, {"coverage": "sample", "advertised_total": total, "params": params, "pages": pages}
        if len(rows) == total:
            return rows, {"coverage": "complete", "advertised_total": total, "params": params, "pages": pages}
        if len(batch) != size:
            raise CollectionError("페이지가 누락되거나 샘플 응답만 반환되었습니다.")
        time.sleep(pause)
    raise CollectionError("최대 페이지 수를 초과했습니다. 수집본을 발행하지 않습니다.")


class PressParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag != "input" or attrs.get("name") != "checkItem":
            return
        required = ("controlno", "title", "pubdate", "dppub", "dpserenm", "detailinfo")
        if any(not attrs.get(k) for k in required):
            raise CollectionError("보도자료 목록 형식이 변경되었습니다.")
        try:
            published = datetime.strptime(attrs["pubdate"], "%Y%m%d").date().isoformat()
        except ValueError:
            raise CollectionError("보도자료 보도일 형식이 변경되었습니다.") from None
        expected = "/policy/assemblyBodo/detail.do?" + urlencode({"controlNo": attrs["controlno"]})
        if attrs["detailinfo"] != expected or not attrs["controlno"].isdigit():
            raise CollectionError("보도자료 원문 링크 형식이 변경되었습니다.")
        self.rows.append({"control_no": attrs["controlno"], "title": attrs["title"],
                          "published_at": published, "publisher": attrs["dppub"],
                          "publisher_type": attrs["dpserenm"],
                          "url": urljoin("https://lnp.nanet.go.kr", expected),
                          "claim_type": "publisher_statement"})


def collect_press(session, spec, *, since, until, sample=False, max_pages=1000, pause=0.4):
    params = {"sDate": since, "eDate": until, "listNum": 30, "displaySort": "pubDateDesc"}
    rows, pages, seen = [], [], set()
    for page in range(1, max_pages + 1):
        response = request(session, spec["url"], {**params, "pageNum": page})
        parser = PressParser()
        parser.feed(response.text)
        batch = parser.rows
        # 정상적인 빈 검색과 차단·오류 HTML을 구분한다.
        if 'id="formInquery"' not in response.text:
            raise CollectionError("보도자료 검색 페이지를 확인할 수 없습니다.")
        for row in batch:
            if not since <= row["published_at"] <= until:
                raise CollectionError("보도자료 검색 기간이 적용되지 않았습니다.")
            if row["control_no"] in seen:
                raise CollectionError("보도자료 페이지가 반복되거나 변경되었습니다.")
            seen.add(row["control_no"])
        rows.extend(batch)
        pages.append({"page": page, "rows": len(batch), "response_sha256": digest(response.content)})
        if sample or len(batch) < 30:
            return rows, {"coverage": "sample" if sample else "date_window", "params": params, "pages": pages}
        time.sleep(pause)
    raise CollectionError("최대 페이지 수를 초과했습니다. 기간을 나눠 수집하세요.")


def load_latest(out, source, scope):
    pointer = out / "latest" / f"{source}-{scope}.json"
    if not pointer.exists():
        return []
    ref = json.loads(pointer.read_text(encoding="utf-8"))
    snapshot = out / ref["snapshot"]
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    data = (snapshot / "rows.jsonl").read_bytes()
    if digest(data) != manifest["rows_sha256"]:
        raise CollectionError("이전 수집본 해시가 맞지 않습니다.")
    return [json.loads(line) for line in data.splitlines()]


def source_periods(fields, spec):
    dates, years, dated_rows = [], [], 0
    for row in fields:
        row_dates = []
        for field in spec.get("date_fields", []):
            raw = str(row.get(field) or "").strip()
            try:
                if re.fullmatch(r"\d{8}(?: \d{6})?", raw):
                    parsed = datetime.strptime(raw[:8], "%Y%m%d").date()
                else:
                    parsed = datetime.fromisoformat(raw).date()
                row_dates.append(parsed.isoformat())
            except ValueError:
                pass
        dates.extend(row_dates)
        dated_rows += bool(row_dates)
        for field in spec.get("year_fields", []):
            year = str(row.get(field) or "")
            if re.fullmatch(r"[12]\d{3}", year):
                years.append(int(year))
    return {"source_date_fields": spec.get("date_fields", []),
            "source_date_min": min(dates) if dates else None, "source_date_max": max(dates) if dates else None,
            "dated_rows": dated_rows, "undated_rows": len(fields) - dated_rows,
            "source_year_min": min(years) if years else None, "source_year_max": max(years) if years else None}


def save_snapshot(out, source, spec, fields, info, *, term=None, allow_empty=False):
    scope = str(term) if term else "all"
    if info["coverage"] == "sample":
        scope += "-sample"
    if not fields and not allow_empty and load_latest(out, source, scope):
        raise CollectionError("이전 자료가 있는 출처의 빈 수집본입니다. 확인 후 --allow-empty를 사용하세요.")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = stamp.replace(":", "").replace("+0000", "Z") + "-" + uuid.uuid4().hex[:8]
    folder = out / "snapshots" / source / run_id
    folder.mkdir(parents=True)
    reviewed = info["coverage"] == "reviewed"
    rows = [{"id": digest(encode([source, term, row])), "source": source, "term": term,
             "identity_status": "reviewed" if reviewed else "unlinked",
             "member_id": row["member"]["mona_cd"] if reviewed else None, "fields": row} for row in fields]
    content = b"".join(encode(row) + b"\n" for row in rows)
    (folder / "rows.jsonl").write_bytes(content)
    manifest = {"schema_version": 1, "source": source, "source_url": spec["url"], "term": term,
                "collected_at": stamp, "row_count": len(rows), "rows_sha256": digest(content),
                **source_periods(fields, spec), "raw_response_saved": False, "note": spec["note"], **info}
    atomic_json(folder / "manifest.json", manifest)
    ref = {"snapshot": folder.relative_to(out).as_posix(), "collected_at": stamp,
           "row_count": len(rows), "coverage": info["coverage"]}
    atomic_json(out / "latest" / f"{source}-{scope}.json", ref)
    return ref


def validate_snapshots(out):
    count = 0
    for pointer in sorted((out / "latest").glob("*.json")):
        ref = json.loads(pointer.read_text(encoding="utf-8"))
        folder = out / ref["snapshot"]
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        content = (folder / "rows.jsonl").read_bytes()
        rows = [json.loads(line) for line in content.splitlines()]
        if digest(content) != manifest["rows_sha256"] or len(rows) != manifest["row_count"]:
            raise CollectionError(f"수집본 검증 실패: {pointer.name}")
        if ref["row_count"] != manifest["row_count"] or ref["coverage"] != manifest["coverage"]:
            raise CollectionError(f"최신 포인터와 수집본 정보 불일치: {pointer.name}")
        if len({row["id"] for row in rows}) != len(rows):
            raise CollectionError(f"중복 레코드: {pointer.name}")
        for row in rows:
            for evidence in row["fields"].get("evidence", []):
                path = out / "evidence" / evidence["sha256"]
                if digest(path.read_bytes()) != evidence["sha256"]:
                    raise CollectionError(f"근거 문서 해시 불일치: {pointer.name}")
        count += 1
    if count == 0:
        raise CollectionError("검증할 수집본이 없습니다.")
    return count


def get_key():
    import credentials
    try:
        return credentials.get("assembly_api_key")
    except (credentials.MissingCredential, subprocess.TimeoutExpired):
        raise CollectionError("ASSEMBLY_API_KEY 또는 SOPS 복호화 권한이 필요합니다. docs/INSTALL.md를 확인하세요.") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sources", help="출처·자동화 범위와 기존 수집 명령")
    collect = sub.add_parser("collect", help="겸직·국외활동·연구용역·보도자료 수집")
    automatic = {k: v for k, v in sources().items() if v["mode"] in {"assembly_api", "press_list"}}
    collect.add_argument("--source", action="append", choices=automatic, help="생략하면 자동 수집 출처 모두")
    collect.add_argument("--term", type=int, default=22)
    collect.add_argument("--sample", action="store_true", help="샘플 저장; 전체 수집본과 분리")
    collect.add_argument("--since", type=date.fromisoformat, default=date.today() - timedelta(days=30))
    collect.add_argument("--until", type=date.fromisoformat, default=date.today())
    collect.add_argument("--max-pages", type=int, default=1000)
    collect.add_argument("--allow-empty", action="store_true")
    legacy = sub.add_parser("refresh-existing", help="기존 파일 수집기 실행; DB 발행은 별도")
    legacy.add_argument("--source", action="append", required=True,
                        choices=[k for k, v in sources().items() if v["mode"] == "existing"])
    legacy.add_argument("--plan", action="store_true")
    legacy.add_argument("--timeout", type=int, default=7200)
    sub.add_parser("validate", help="최신 포인터·수집본·근거 문서 해시 검증")
    template = sub.add_parser("review-template", help="원문 대조 입력 양식")
    template.add_argument("--source", required=True, choices=[k for k, v in sources().items() if v["mode"] == "review"])
    review = sub.add_parser("import-reviewed", help="동일성·원문을 대조한 자료 입력")
    review.add_argument("input", type=Path)
    args = parser.parse_args(argv)
    if args.command == "sources":
        print(json.dumps(sources(), ensure_ascii=False, indent=2))
        return 0
    try:
        if args.command == "validate":
            print(json.dumps({"validated_snapshots": validate_snapshots(args.output)}))
            return 0
        if args.command in {"review-template", "import-reviewed"}:
            from review_public_records import import_reviewed, template_for
            result = template_for(args.source) if args.command == "review-template" else import_reviewed(args.input, args.output)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "refresh-existing":
            if args.timeout < 1:
                raise CollectionError("timeout은 양수여야 합니다.")
            for source in dict.fromkeys(args.source):
                spec = sources()[source]
                if spec.get("credential") and not args.plan:
                    get_key()
                for command in spec["commands"]:
                    if args.plan:
                        print(json.dumps({"source": source, "command": [sys.executable, *command]}, ensure_ascii=False))
                    else:
                        done = subprocess.run([sys.executable, *command], cwd=ROOT, timeout=args.timeout)
                        if done.returncode:
                            raise CollectionError(f"기존 수집기 실패: {source}")
                if not args.plan:
                    print(json.dumps({"source": source, "execution": "completed", "coverage": "not_assessed"}))
            return 0
        if args.term < 1 or args.since > args.until or args.max_pages < 1:
            raise CollectionError("대수·기간·최대 페이지 수를 확인하세요.")
        session = requests.Session()
        session.headers["User-Agent"] = "Mozilla/5.0 robinhood-public-records"
        results = []
        key = None
        for source in dict.fromkeys(args.source or automatic):
            spec = automatic[source]
            try:
                if spec["mode"] == "assembly_api":
                    if not args.sample and key is None:
                        key = get_key()
                    fields, info = collect_api(session, spec, term=args.term, key=key, sample=args.sample, max_pages=args.max_pages)
                    term = args.term
                else:
                    fields, info = collect_press(session, spec, since=args.since.isoformat(), until=args.until.isoformat(),
                                                 sample=args.sample, max_pages=args.max_pages)
                    term = None
                ref = save_snapshot(args.output, source, spec, fields, info, term=term, allow_empty=args.allow_empty)
                results.append({"source": source, "status": "collected", **ref})
            except CollectionError as exc:
                results.append({"source": source, "status": "failed", "error": str(exc)})
        atomic_json(args.output / "last-run.json", {"finished_at": datetime.now(timezone.utc).isoformat(), "results": results})
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return int(any(r["status"] == "failed" for r in results))
    except (CollectionError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.modules["public_records"] = sys.modules[__name__]
    raise SystemExit(main())

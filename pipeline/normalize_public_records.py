"""의원 공개기록 스냅샷(data/public-records/latest/) → data/normalized/public_records.json

- 겸직 결정(side-jobs), 직무상 국외활동(trips), 소규모 연구용역(research), 보도자료(press-releases) 및
  원문 대조 입력(election-disclosures, court-cases, attendance)을 도메인 레코드로 정규화한다.
- 인물 연결 안전 규칙:
  1) 원문 대조 입력(reviewed)은 공식 mona_cd로 연결한다.
  2) 자동 수집 기록은 단일 인물 이름이며 해당 대수 내 동명이인이 없을 때만 연결한다.
     복수 참가자 문자열('외', '등', ',', '/')이나 정당·위원회 보도자료는 자동 연결하지 않는다.
"""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

from common import NORMALIZED, ROOT

PUBLIC_RECORDS_DIR = ROOT / "data" / "public-records"
SINGLE_NAME_RE = re.compile(r"^([가-힣]{2,5})(?:\s*\([^)]*\))?$")
OFFICE_NAME_RE = re.compile(r"^([가-힣]{2,5})\s*(?:국회의원실|국회의원|의원실|의원)$")
MULTI_MARKERS = (",", "/", "·", "외", "등", "및", "&", " ")

CATEGORY_MAP = {
    "side-jobs": ("side_jobs", "국회의원 겸직 결정 내역"),
    "trips": ("trips", "국회의원 직무상 국외활동 신고"),
    "research": ("research", "국회의원 소규모 연구용역 보고서"),
    "press-releases": ("press_releases", "국회·국회의원 보도자료"),
    "election-disclosures": ("election_disclosures", "후보자 선거공보·공개 전과"),
    "court-cases": ("court_cases", "법원 판결·재판 진행"),
    "attendance": ("attendance", "회의 출석(원문 확인)"),
}


def base_name(name):
    return re.sub(r"\s*\([^)]*\)\s*$", "", (name or "").strip()).strip()


def normalize_date(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{8}(?:\s+\d{6})?", text):
        try:
            return datetime.strptime(text[:8], "%Y%m%d").date().isoformat()
        except ValueError:
            return None
    m = re.match(r"^(\d{4})[-.](\d{1,2})[-.](\d{1,2})", text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date().isoformat()
        except ValueError:
            return None
    return None


def extract_single_name(raw):
    text = (raw or "").strip()
    if not text:
        return None
    if any(marker in text for marker in MULTI_MARKERS):
        return None
    m = SINGLE_NAME_RE.match(text)
    return m.group(1) if m else None


def extract_office_name(publisher, publisher_type=""):
    text = (publisher or "").strip()
    if not text:
        return None
    m = OFFICE_NAME_RE.match(text)
    if m:
        return m.group(1)
    if "의원" in (publisher_type or "") and not any(marker in text for marker in MULTI_MARKERS):
        m2 = SINGLE_NAME_RE.match(text)
        if m2:
            return m2.group(1)
    return None


def build_identity_maps(subjects, assembly_subjects):
    """공식 mona_code 매핑과 대수별 유일 이름 매핑을 구축한다."""
    by_mona = {}
    term_candidates = defaultdict(lambda: defaultdict(set))

    for subject in subjects:
        if subject.get("type") != "LEGISLATOR":
            continue
        sid = subject["id"]
        name = base_name(subject.get("name"))
        if not name:
            continue
        for term_label in (subject.get("terms") or {}):
            m = re.search(r"(\d+)", term_label)
            if m:
                term_candidates[m.group(1)][name].add(sid)

    for sid, entry in (assembly_subjects or {}).items():
        profile = entry.get("profile") or entry.get("member") or {}
        if not isinstance(profile, dict):
            continue
        mona = (profile.get("mona_code") or profile.get("MONA_CD") or "").strip()
        if mona:
            by_mona[mona] = sid
        name = base_name(profile.get("name") or profile.get("HG_NM"))
        if not name:
            continue
        units = profile.get("units") or profile.get("UNITS") or ""
        found_terms = re.findall(r"제(\d+)대", units)
        if not found_terms and profile.get("is_current", profile.get("IS_CURRENT", False)):
            found_terms = ["22"]
        for term_no in found_terms:
            term_candidates[term_no][name].add(sid)

    unique_by_term = {}
    for term_no, name_map in term_candidates.items():
        unique_by_term[term_no] = {
            name: next(iter(sids))
            for name, sids in name_map.items()
            if len(sids) == 1
        }
    return by_mona, unique_by_term


def term_number(row, fallback=None):
    for key in ("term",):
        v = row.get(key)
        if v is not None:
            m = re.search(r"(\d+)", str(v))
            if m:
                return m.group(1)
    fields = row.get("fields") or {}
    for key in ("ORD_NUM", "UNIT_NM", "UNIT_CD"):
        v = str(fields.get(key) or "")
        if key == "UNIT_CD" and re.fullmatch(r"1000\d{2}", v):
            return str(int(v[-2:]))
        m = re.search(r"(\d+)", v)
        if m:
            return m.group(1)
    return str(fallback) if fallback else "22"


def normalize_row(source_key, row, manifest, by_mona, unique_by_term):
    if source_key not in CATEGORY_MAP:
        return None, "unknown_source"
    category, source_name = CATEGORY_MAP[source_key]
    fields = row.get("fields") or {}
    as_of = manifest.get("collected_at")
    source_url = manifest.get("source_url")
    term_no = term_number(row, fallback=manifest.get("term"))
    term_label = f"제{term_no}대" if term_no else None

    sid = None
    identity_basis = None
    if row.get("identity_status") == "reviewed" and row.get("member_id"):
        sid = by_mona.get(str(row["member_id"]).strip())
        identity_basis = "verified_mona_code" if sid else None
    elif source_key == "side-jobs":
        person = extract_single_name(fields.get("PN"))
        if person:
            sid = unique_by_term.get(term_no, {}).get(person)
            identity_basis = "unique_term_name" if sid else None
    elif source_key == "trips":
        person = extract_single_name(fields.get("PN"))
        if person:
            sid = unique_by_term.get(term_no, {}).get(person)
            identity_basis = "unique_term_name" if sid else None
    elif source_key == "research":
        person = extract_single_name(fields.get("ASBLM_NM"))
        if person:
            sid = unique_by_term.get(term_no, {}).get(person)
            identity_basis = "unique_term_name" if sid else None
    elif source_key == "press-releases":
        person = extract_office_name(fields.get("publisher"), fields.get("publisher_type"))
        if person:
            sid = unique_by_term.get("22", {}).get(person)
            identity_basis = "unique_office_name" if sid else None

    if not sid or not identity_basis:
        return None, "unlinked"

    if source_key == "side-jobs":
        inst = (fields.get("CCOF_INST_NM") or "").strip()
        pos = (fields.get("PSIT_NM") or "").strip()
        title = f"{inst} ({pos})" if pos else inst or "겸직 결정"
        record_date = normalize_date(fields.get("OPB_DAY"))
        status = (fields.get("CCOF_PSB_YN_CD") or "").strip() or None
        summary = f"{fields.get('YR')}년 공개" if fields.get("YR") else None
        url = source_url
        details = {
            "institution": inst or None,
            "position": pos or None,
            "decision": status,
            "year": fields.get("YR"),
        }
    elif source_key == "trips":
        dest = (fields.get("DSTN_NM") or "").strip()
        purpose = (fields.get("PURP_RSON") or "").strip()
        title = f"{dest} · {purpose}" if dest and purpose else (purpose or dest or "직무상 국외활동")
        schedule = (fields.get("SCH_DYS") or "").strip() or None
        sponsor = (fields.get("EXPNS_SUPPT_INST_NM") or "").strip() or None
        report_yn = (fields.get("REPORT_YN") or "").strip() or None
        record_date = normalize_date(schedule)
        status = f"결과보고서 {report_yn}" if report_yn else None
        summary = " · ".join(x for x in (schedule, f"경비 지원: {sponsor}" if sponsor else None) if x) or None
        url = source_url
        details = {
            "destination": dest or None,
            "purpose": purpose or None,
            "schedule": schedule,
            "sponsor": sponsor,
            "report_submitted": report_yn,
        }
    elif source_key == "research":
        title = (fields.get("RPT_TITLE") or "").strip() or "소규모 연구용역 보고서"
        record_date = normalize_date(fields.get("RG_DE"))
        parts = [
            f"{fields.get('YEAR')}년" if fields.get("YEAR") else None,
            f"{fields.get('QUARTER')}분기" if fields.get("QUARTER") else None,
            (fields.get("DIV_NM") or "").strip() or None,
        ]
        summary = " · ".join(x for x in parts if x) or None
        status = (fields.get("DIV_NM") or "").strip() or None
        url = source_url
        details = {
            "report_no": fields.get("RPT_NO"),
            "year": fields.get("YEAR"),
            "quarter": fields.get("QUARTER"),
            "division": status,
            "file_id": fields.get("FILE_ID"),
        }
    elif source_key == "press-releases":
        title = (fields.get("title") or "").strip() or "보도자료"
        record_date = normalize_date(fields.get("published_at"))
        summary = (fields.get("publisher") or "").strip() or None
        status = (fields.get("publisher_type") or "").strip() or None
        url = fields.get("url") or source_url
        details = {
            "control_no": fields.get("control_no"),
            "publisher": summary,
            "publisher_type": status,
            "claim_type": fields.get("claim_type"),
        }
    else:
        # 원문 대조 입력(election-disclosures, court-cases, attendance)
        facts = fields.get("facts") or {}
        evidence = fields.get("evidence") or {}
        title = str(facts.get("title") or facts.get("summary") or source_name)
        record_date = normalize_date(fields.get("as_of"))
        status = str(facts.get("status") or facts.get("disclosure_scope") or "").strip() or None
        summary = str(facts.get("note") or facts.get("court") or "").strip() or None
        url = evidence.get("url") or source_url
        details = {"facts": facts, "evidence": evidence}

    rec_id = row.get("id") or hashlib.sha256(
        json.dumps([source_key, sid, record_date, title], ensure_ascii=False).encode()
    ).hexdigest()

    return {
        "id": rec_id,
        "subject_id": sid,
        "category": category,
        "term": term_label,
        "record_date": record_date,
        "title": title,
        "summary": summary,
        "status": status,
        "url": url,
        "source_name": source_name,
        "identity_basis": identity_basis,
        "as_of": as_of,
        "details": details,
    }, "linked"


def normalize_directory(public_records_dir, subjects, assembly_subjects):
    latest_dir = Path(public_records_dir) / "latest"
    records = []
    seen_ids = set()
    stats = Counter()
    sources_meta = {}

    if latest_dir.is_dir():
        by_mona, unique_by_term = build_identity_maps(subjects, assembly_subjects)
        for pointer in sorted(latest_dir.glob("*.json")):
            if pointer.name.endswith("-sample.json"):
                continue
            ref = json.loads(pointer.read_text(encoding="utf-8"))
            if ref.get("coverage") == "sample":
                continue
            snap_dir = Path(public_records_dir) / ref["snapshot"]
            manifest_path = snap_dir / "manifest.json"
            rows_path = snap_dir / "rows.jsonl"
            if not manifest_path.is_file() or not rows_path.is_file():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source_key = manifest.get("source")
            sources_meta[source_key] = {
                "source": source_key,
                "url": manifest.get("source_url"),
                "collected_at": manifest.get("collected_at"),
                "coverage": manifest.get("coverage"),
                "row_count": manifest.get("row_count"),
                "note": manifest.get("note"),
            }
            for line in rows_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                normalized, outcome = normalize_row(
                    source_key, row, manifest, by_mona, unique_by_term
                )
                stats[f"{source_key}:{outcome}"] += 1
                if normalized and normalized["id"] not in seen_ids:
                    seen_ids.add(normalized["id"])
                    records.append(normalized)

    records.sort(key=lambda r: (r["record_date"] or "", r["category"], r["id"]), reverse=True)
    return {
        "records": records,
        "summary": {
            "total_linked": len(records),
            "stats": dict(stats),
            "sources": sources_meta,
        },
    }


def main():
    subjects_path = NORMALIZED / "subjects.json"
    if not subjects_path.exists():
        print("subjects.json 없음 — normalize.py를 먼저 실행", file=sys.stderr)
        return
    subjects = json.loads(subjects_path.read_text(encoding="utf-8"))
    assembly_path = NORMALIZED / "assembly.json"
    assembly = json.loads(assembly_path.read_text(encoding="utf-8")) if assembly_path.exists() else {}
    output = normalize_directory(PUBLIC_RECORDS_DIR, subjects, assembly.get("subjects") or {})
    (NORMALIZED / "public_records.json").write_text(
        json.dumps(output, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(output["summary"], ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()

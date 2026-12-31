"""원문·인물 동일성을 확인한 선거공보·판결·회의 출석 자료 입력."""
from datetime import date, datetime, timezone
import fcntl
import json
import re
from urllib.parse import parse_qsl, urlsplit

from public_records import CollectionError, digest, load_latest, save_snapshot, sources

HOSTS = {"election-disclosures": ("nec.go.kr", "nanet.go.kr"),
         "court-cases": ("scourt.go.kr", "law.go.kr"),
         "attendance": ("assembly.go.kr",)}
DISCLOSURE_SCOPE = "candidate_registration_convictions_1000000_krw_or_more_including_spent"
CASE_STATUSES = {"on-trial", "conviction-not-final", "conviction-final", "acquitted-not-final",
                 "acquitted-final", "case-dismissed", "reversed", "remanded"}


def require(condition, message):
    if not condition:
        raise CollectionError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 4000


def iso_date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def fields_only(obj, allowed, label):
    require(isinstance(obj, dict) and not set(obj) - set(allowed), f"{label}: 허용되지 않은 필드")


def template_for(source):
    if source == "election-disclosures":
        facts = {"election_id": "", "status": "disclosed-convictions", "disclosure_scope": DISCLOSURE_SCOPE,
                 "convictions": [{"offense": "", "sentence": "", "conviction_date": "", "pardon_note": None}],
                 "candidate_explanation": None}
    elif source == "court-cases":
        facts = {"court": "", "case_number": "", "status": "on-trial", "decision_date": None,
                 "offenses": [], "sentence": None, "finality_basis": None, "pardon_note": None}
    else:
        facts = {"meeting_id": "", "meeting_date": "", "committee": "", "status": "unknown"}
    return [{"source": source, "as_of": "", "member": {"mona_cd": "", "name": "", "term": 22, "district": ""},
             "facts": facts, "evidence": [{"url": "", "local_file": "", "locator": ""}],
             "review": {"reviewer": "", "reviewed_at": "", "identity_basis": "",
                        "identity_verified": False, "content_verified": False}}]


def validate_facts(source, facts):
    if source == "election-disclosures":
        fields_only(facts, {"election_id", "status", "disclosure_scope", "convictions", "candidate_explanation"}, "선거공보")
        require(text(facts.get("election_id")), "선거 ID가 필요합니다.")
        require(facts.get("disclosure_scope") == DISCLOSURE_SCOPE, "후보자 신고 전과의 공개 범위를 명시하세요.")
        require(facts.get("status") in {"disclosed-convictions", "no-disclosed-convictions"}, "공개 전과 상태를 확인하세요.")
        convictions = facts.get("convictions")
        require(isinstance(convictions, list), "공개 전과 목록이 필요합니다.")
        require(bool(convictions) == (facts["status"] == "disclosed-convictions"), "공개 전과 상태와 목록이 다릅니다.")
        for conviction in convictions:
            fields_only(conviction, {"offense", "sentence", "conviction_date", "pardon_note"}, "전과 항목")
            require(text(conviction.get("offense")) and text(conviction.get("sentence"))
                    and iso_date(conviction.get("conviction_date")), "죄명·형량·확정일을 원문과 대조하세요.")
            require(conviction.get("pardon_note") is None or text(conviction["pardon_note"]), "사면·복권 설명을 확인하세요.")
        require(facts.get("candidate_explanation") is None or text(facts["candidate_explanation"]), "후보자 소명을 확인하세요.")
        return facts["election_id"]
    if source == "court-cases":
        fields_only(facts, {"court", "case_number", "status", "decision_date", "offenses", "sentence",
                            "finality_basis", "pardon_note"}, "법원 사건")
        require(text(facts.get("court")) and text(facts.get("case_number")), "법원·사건번호가 필요합니다.")
        require(facts.get("status") in CASE_STATUSES, "재판 단계·결과를 구분하세요.")
        require(facts.get("decision_date") is None or iso_date(facts["decision_date"]), "판결일 형식을 확인하세요.")
        require(isinstance(facts.get("offenses"), list) and all(text(x) for x in facts["offenses"]), "죄명 목록을 확인하세요.")
        for field in ("sentence", "finality_basis", "pardon_note"):
            require(facts.get(field) is None or text(facts[field]), f"{field} 형식을 확인하세요.")
        if facts["status"].startswith("conviction-"):
            require(facts["offenses"] and text(facts.get("sentence")) and iso_date(facts.get("decision_date")),
                    "유죄판결에는 죄명·형량·판결일이 필요합니다.")
        if facts["status"].endswith("-final") and not facts["status"].endswith("-not-final"):
            require(text(facts.get("finality_basis")) and iso_date(facts.get("decision_date")),
                    "확정판결은 확정 여부를 확인한 근거와 판결일이 필요합니다.")
        return facts["court"] + ":" + facts["case_number"]
    fields_only(facts, {"meeting_id", "meeting_date", "committee", "status"}, "회의 출석")
    require(text(facts.get("meeting_id")) and text(facts.get("committee")) and iso_date(facts.get("meeting_date")),
            "회의 식별자·위원회·회의일이 필요합니다.")
    require(facts.get("status") in {"present", "absent", "leave", "official-trip", "unknown"}, "출석 상태를 확인하세요.")
    return facts["meeting_id"]


def prepare_record(item, input_dir):
    fields_only(item, {"source", "as_of", "member", "facts", "evidence", "review"}, "입력")
    source = item.get("source")
    require(source in HOSTS, "원문 대조 입력 대상 출처가 아닙니다.")
    require(iso_date(item.get("as_of")) and item["as_of"] <= date.today().isoformat(), "자료 기준일을 확인하세요.")
    member = item.get("member")
    fields_only(member, {"mona_cd", "name", "term", "district"}, "의원")
    require(isinstance(member.get("mona_cd"), str) and re.fullmatch(r"[A-Za-z0-9]{6,16}", member["mona_cd"]),
            "공식 의원 코드 MONA_CD가 필요합니다.")
    require(text(member.get("name")) and text(member.get("district"))
            and type(member.get("term")) is int and member["term"] > 0, "의원명·지역구·대수가 필요합니다.")
    review = item.get("review")
    fields_only(review, {"reviewer", "reviewed_at", "identity_basis", "identity_verified", "content_verified"}, "검증")
    require(review.get("identity_verified") is True and review.get("content_verified") is True,
            "인물 동일성과 원문 내용을 확인한 자료만 입력합니다.")
    require(text(review.get("reviewer")) and text(review.get("identity_basis")), "검증자와 인물 연결 근거가 필요합니다.")
    try:
        reviewed_at = datetime.fromisoformat(review.get("reviewed_at", ""))
        require(reviewed_at.tzinfo is not None and reviewed_at <= datetime.now(timezone.utc), "검증 시각에 시간대를 포함하세요.")
        require(reviewed_at.date().isoformat() >= item["as_of"], "자료 기준일보다 이전에 검증한 입력입니다.")
    except (ValueError, TypeError):
        raise CollectionError("검증 시각을 ISO 형식과 시간대로 입력하세요.") from None
    discriminator = validate_facts(source, item.get("facts"))
    facts = item["facts"]
    fact_dates = [facts.get("decision_date"), facts.get("meeting_date")]
    fact_dates += [c["conviction_date"] for c in facts.get("convictions", [])]
    require(all(day <= item["as_of"] for day in fact_dates if day), "자료 기준일 이후의 사건 날짜가 들어 있습니다.")
    evidence = item.get("evidence")
    require(isinstance(evidence, list) and 1 <= len(evidence) <= 10, "원문 근거가 1~10개 필요합니다.")
    saved_evidence, documents = [], {}
    for entry in evidence:
        fields_only(entry, {"url", "local_file", "locator"}, "근거 문서")
        require(text(entry.get("url")) and text(entry.get("local_file")) and text(entry.get("locator")),
                "원문 URL·로컬 파일·쪽/문단 위치가 필요합니다.")
        parsed = urlsplit(entry["url"])
        host = parsed.hostname or ""
        require(parsed.scheme == "https" and not parsed.username and not parsed.password
                and any(host == allowed or host.endswith("." + allowed) for allowed in HOSTS[source]),
                "해당 출처의 공식 원문 URL을 사용하세요.")
        require(not any(k.lower() in {"key", "servicekey", "api_key", "token", "password"} for k, _ in parse_qsl(parsed.query)),
                "원문 URL에 인증정보를 넣지 마세요.")
        path = input_dir / entry["local_file"]
        require(path.is_file() and 0 < path.stat().st_size <= 50_000_000, "원문 파일이 없거나 50MB를 초과합니다.")
        content = path.read_bytes()
        sha = digest(content)
        documents[sha] = content
        saved_evidence.append({"url": entry["url"], "locator": entry["locator"], "sha256": sha})
    normalized = {"record_key": digest((source + ":" + member["mona_cd"] + ":" + discriminator).encode()),
                  "as_of": item["as_of"], "member": member, "facts": item["facts"],
                  "evidence": saved_evidence, "review": review}
    return source, normalized, documents


def import_reviewed(path, out):
    payload = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(payload, list) and 1 <= len(payload) <= 500, "1~500개 자료의 JSON 배열을 입력하세요.")
    prepared = [prepare_record(item, path.parent) for item in payload]
    kinds = {source for source, _, _ in prepared}
    require(len(kinds) == 1, "한 번에 한 출처의 자료를 입력하세요.")
    source = prepared[0][0]
    keys = [row["record_key"] for _, row, _ in prepared]
    require(len(set(keys)) == len(keys), "한 입력에 같은 사건·공보·회의가 중복되었습니다.")
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".review.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = {row["fields"]["record_key"]: row["fields"] for row in load_latest(out, source, "all")}
        for _, row, _ in prepared:
            old = current.get(row["record_key"])
            if old:
                require(row["as_of"] >= old["as_of"], "이전 기준일로 최신 사건 상태를 덮어쓸 수 없습니다.")
                require(datetime.fromisoformat(row["review"]["reviewed_at"]) >= datetime.fromisoformat(old["review"]["reviewed_at"]),
                        "이전 검증본으로 최신 자료를 덮어쓸 수 없습니다.")
            current[row["record_key"]] = row
        evidence_dir = out / "evidence"
        evidence_dir.mkdir(exist_ok=True)
        for _, _, docs in prepared:
            for sha, content in docs.items():
                target = evidence_dir / sha
                if target.exists():
                    require(digest(target.read_bytes()) == sha, "기존 근거 파일의 해시가 맞지 않습니다.")
                else:
                    target.write_bytes(content)
        spec = {**sources()[source], "date_fields": ["as_of"]}
        return save_snapshot(out, source, spec, [current[k] for k in sorted(current)],
                             {"coverage": "reviewed", "imported_records": len(prepared)})

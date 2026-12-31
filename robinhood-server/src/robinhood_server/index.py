"""Build a disposable read model; publish only a complete validated database."""

from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import replace
import fcntl
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path
import sqlite3
import sys
import tempfile

from .config import Settings
from .constituency import seat_key
from .photos import normalize_photo_url

SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE subjects(id TEXT PRIMARY KEY, name TEXT, type TEXT, source TEXT, org TEXT,
 role TEXT, term TEXT, party TEXT, district TEXT, details TEXT NOT NULL);
CREATE TABLE legislator_profiles(subject_id TEXT PRIMARY KEY, mona_code TEXT, name TEXT NOT NULL,
 hanja_name TEXT, party TEXT, district TEXT, election_type TEXT, main_committee TEXT,
 committees TEXT, reelection TEXT, units TEXT, job_role TEXT, homepage TEXT,
 sns TEXT NOT NULL DEFAULT '{}', photo_url TEXT, is_current INTEGER NOT NULL DEFAULT 1, as_of TEXT);
CREATE TABLE legislator_records(id TEXT PRIMARY KEY, subject_id TEXT NOT NULL, category TEXT NOT NULL,
 term TEXT, record_date TEXT, title TEXT NOT NULL, summary TEXT, status TEXT, url TEXT,
 source_name TEXT NOT NULL, identity_basis TEXT NOT NULL, as_of TEXT, details TEXT NOT NULL);
CREATE TABLE merchants(id TEXT PRIMARY KEY, name TEXT, region TEXT, confidence TEXT,
 aliases TEXT, business_number TEXT, kind TEXT);
CREATE TABLE documents(id TEXT PRIMARY KEY, source TEXT, data TEXT NOT NULL);
CREATE TABLE extras(subject_id TEXT PRIMARY KEY, assets TEXT, activity TEXT);
CREATE TABLE transactions(id TEXT PRIMARY KEY, date TEXT, month TEXT, time TEXT, amount INTEGER NOT NULL,
 description TEXT, category TEXT, category_group TEXT, payee TEXT, payee_type TEXT, subject_id TEXT,
 merchant_id TEXT, funding_type TEXT NOT NULL, account TEXT, source TEXT, doc_id TEXT, row_ref TEXT,
 attendees INTEGER, payment TEXT, budget_item TEXT, flags TEXT, quality TEXT, duplicate_of TEXT,
 pair TEXT, retained_payment INTEGER, is_meal INTEGER, valid_period INTEGER, weekday TEXT, holiday TEXT,
 receipt_no TEXT, category_source TEXT, payee_region TEXT);
CREATE TABLE findings(id TEXT PRIMARY KEY, subject_id TEXT, funding_type TEXT, data TEXT NOT NULL);
"""


def _clean_text(value):
    text = (value or "").strip() if isinstance(value, str) else ""
    return text or None


def _normalize_sns(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in ("youtube", "facebook", "twitter", "blog"):
        val = _clean_text(raw.get(key))
        if val and val.lower().startswith(("http://", "https://")):
            out[key] = val
    return out


def normalize_legislator_profile(entry, fallback_name=None, default_as_of=None):
    """assembly.json의 신규 도메인 profile 또는 구 원시 member/formerMember 키를 경계에서 한 번 정규화한다."""
    if not isinstance(entry, dict):
        return None
    raw = entry.get("profile") or entry.get("member") or entry.get("formerMember")
    if not isinstance(raw, dict) or not raw:
        return None
    name = _clean_text(raw.get("name") or raw.get("HG_NM") or fallback_name)
    if not name:
        return None
    is_current = raw.get("is_current")
    if is_current is None:
        if entry.get("formerMember") and not entry.get("member") and not entry.get("profile"):
            is_current = False
        else:
            is_current = raw.get("IS_CURRENT", True)
    return {
        "mona_code": _clean_text(raw.get("mona_code") or raw.get("MONA_CD")),
        "name": name,
        "hanja_name": _clean_text(raw.get("hanja_name") or raw.get("HJ_NM")),
        "party": _clean_text(raw.get("party") or raw.get("POLY_NM")),
        "district": _clean_text(raw.get("district") or raw.get("ORIG_NM")),
        "election_type": _clean_text(
            raw.get("election_type") or raw.get("ELECT_GBN_NM")
        ),
        "main_committee": _clean_text(
            raw.get("main_committee") or raw.get("CMIT_NM")
        ),
        "committees": _clean_text(raw.get("committees") or raw.get("CMITS")),
        "reelection": _clean_text(raw.get("reelection") or raw.get("REELE_GBN_NM")),
        "units": _clean_text(raw.get("units") or raw.get("UNITS")),
        "job_role": _clean_text(raw.get("job_role") or raw.get("JOB_RES_NM")),
        "homepage": _clean_text(raw.get("homepage") or raw.get("HOMEPAGE")),
        "sns": _normalize_sns(raw.get("sns")),
        "photo_url": normalize_photo_url(raw.get("photo_url") or raw.get("NAAS_PIC")),
        "is_current": 1 if is_current else 0,
        "as_of": _clean_text(raw.get("as_of") or default_as_of),
    }


def merge_subject_assets(regular_asset, occasional_asset):
    """정기재산공개와 수시재산공개를 기준일 혼동 없이 주체별 자산 객체로 조합한다."""
    if regular_asset and occasional_asset:
        return {**regular_asset, "disclosureKind": "regular", "latestOccasional": occasional_asset}
    if regular_asset:
        return {**regular_asset, "disclosureKind": regular_asset.get("disclosureKind") or "regular"}
    if occasional_asset:
        return {**occasional_asset, "disclosureKind": "occasional"}
    return None


def extract_activity_payload(entry):
    """무거운 의정활동(법안·표결)만 extras.activity로 분리한다."""
    if not isinstance(entry, dict):
        return None
    bills = entry.get("bills") or {}
    votes = entry.get("votes") or {}
    if not bills and not votes:
        return None
    return {"bills": bills, "votes": votes, "match": entry.get("match")}


@contextmanager
def collection_lock(var):
    if isinstance(var, Settings):
        if var.postgres:
            from .postgres import collection_lock as postgres_lock

            with postgres_lock(var):
                yield
            return
        var = var.var
    var.mkdir(parents=True, exist_ok=True)
    with (var / "collection.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            from .postgres import JobAlreadyRunning

            raise JobAlreadyRunning("다른 수집·인덱스 작업이 실행 중입니다.") from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def read(path, fallback):
    return json.loads(path.read_text()) if path.exists() else fallback


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def public_merchant_id(internal):
    return "m-" + hashlib.sha256(internal.encode()).hexdigest()[:16]


def _pipeline(root):
    sys.path.insert(0, str(root / "pipeline"))
    from common import COUNCIL_HOSPITALITY, KA_HOSPITALITY, display_bizno
    from build_rank import _is_meal_place
    from councils import load_registry
    from rules import RULES

    return (
        COUNCIL_HOSPITALITY,
        KA_HOSPITALITY,
        display_bizno,
        _is_meal_place,
        load_registry,
        RULES,
    )


def build_index(config: Settings, *, locked=False):
    if locked:
        return _publish(config)
    with collection_lock(config):
        return _publish(config)


def _publish(config):
    if not config.postgres:
        return _build(config)
    from .postgres import publish

    config.var.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="postgres-stage-", dir=config.var
    ) as folder:
        staged = replace(
            config,
            database=Path(folder) / "stage.sqlite3",
            database_url="",
            job_database_url="",
        )
        result = _build(staged)
        publish(config, staged.database)
    # Never return a DSN, credentials or a deleted scratch path to callers/logs.
    return {**result, "database": "postgresql", "schema": config.database_schema}


def _build(config):
    council_food, political_food, mask_bizno, is_place, registry, rules = _pipeline(
        config.root
    )
    source = config.data
    required = [
        "subjects.json",
        "merchants.json",
        "documents.json",
        "expenditures.jsonl",
    ]
    for name in required:
        if not (source / name).is_file():
            raise FileNotFoundError(f"수집 자료가 없습니다: {name}")
    subjects = read(source / "subjects.json", [])
    merchants = {m["id"]: m for m in read(source / "merchants.json", [])}
    documents = read(source / "documents.json", [])
    if not subjects or not merchants or not documents:
        raise ValueError("빈 수집 자료는 조회 데이터로 발행하지 않습니다.")
    mids = {mid: public_merchant_id(mid) for mid in merchants}
    pair_map = read(source / "reversal_pairs.json", {})
    pairs = {**pair_map, **{v: k for k, v in pair_map.items()}}
    assets = read(source / "assets.json", {"people": [], "occasional": [], "source": {}})
    regular_asset_map = {v["sid"]: v for v in assets.get("people") or [] if v.get("sid")}
    occasional_asset_map = {}
    for row in assets.get("occasional") or []:
        sid = row.get("sid")
        if not sid:
            continue
        prev = occasional_asset_map.get(sid)
        prev_date = ((prev or {}).get("source") or {}).get("published") or ""
        cur_date = (row.get("source") or {}).get("published") or ""
        if prev is None or cur_date > prev_date:
            occasional_asset_map[sid] = row
    asset_map = {}
    for sid in set(regular_asset_map) | set(occasional_asset_map):
        merged = merge_subject_assets(
            regular_asset_map.get(sid), occasional_asset_map.get(sid)
        )
        if merged is not None:
            asset_map[sid] = merged
    assembly = read(source / "assembly.json", {"subjects": {}, "summary": {}})
    public_records = read(source / "public_records.json", {"records": [], "summary": {}})
    assembly_fetched_at = (assembly.get("summary") or {}).get("fetched_at")
    existing = {s["id"]: s for s in subjects}
    roster, member_aliases = [], {}
    for sid, activity in (assembly.get("subjects") or {}).items():
        prof = normalize_legislator_profile(activity, default_as_of=assembly_fetched_at)
        if not prof or not prof["mona_code"]:
            continue
        entry = {
            "id": "mona-" + prof["mona_code"],
            "subjectId": sid,
            "name": prof["name"],
            "district": prof["district"],
            "party": prof["party"],
            "electionType": prof["election_type"],
            "seatKey": seat_key(prof["district"]),
        }
        member_aliases[entry["id"]] = sid
        if prof["is_current"]:
            roster.append(entry)
        if sid not in existing:
            subject = {
                "id": sid,
                "type": "LEGISLATOR",
                "org": "국회",
                "org_source": "assembly",
                "name": prof["name"],
            }
            subjects.append(subject)
            existing[sid] = subject
        if prof["is_current"]:
            existing[sid]["currentSeat"] = entry
        existing[sid]["observations"] = activity.get("observations", [])
    by_name = defaultdict(list)
    for s in subjects:
        if s["type"] == "LEGISLATOR":
            by_name[re.sub(r"\(.*?\)$", "", s["name"]).strip()].append(s)
    for person in assets.get("people") or []:
        candidates = by_name[person["name"]]
        if not person.get("sid") and len(candidates) == 1:
            person["sid"] = candidates[0]["id"]
            asset_map[person["sid"]] = merge_subject_assets(
                person, occasional_asset_map.get(person["sid"])
            )
    editions = read(source.parent / "raw/assets/events/gazettes.json", {})
    for filing in read(source.parent / "raw/peti/filings.json", []):
        if filing["kind"] != "수시":
            continue
        candidates = by_name[filing["name"]]
        district = re.search(r"국회의원\(([^)]+)\)", filing["office"])
        if district:
            candidates = [
                s
                for s in candidates
                if any(
                    seat_key(d) == seat_key(district[1])
                    for d in [(s.get("currentSeat") or {}).get("district")]
                    + [t.get("district") for t in s.get("terms", {}).values()]
                )
            ]
        if len(candidates) != 1:
            continue
        details = {k: v for k, v in filing.items() if k != "id"}
        matches = [
            (doc, t)
            for doc in editions.values()
            if doc["date"] == filing["published"]
            for t in doc["totals"]
            if t["name"] == filing["name"]
        ]
        if len(matches) == 1:
            doc, total = matches[0]
            details.update(
                amount=total["amount"],
                url=doc["url"] + "#page=" + str(total["totalPage"]),
                title=doc["title"],
                page=total["totalPage"],
            )
        candidates[0].setdefault("filings", []).append(details)
    subject_ids = {s["id"] for s in subjects}
    document_ids = {d["doc_id"] for d in documents}
    config.database.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix="dashboard-", suffix=".sqlite3", dir=config.database.parent
    )
    os.close(fd)
    target = Path(temporary)
    db = sqlite3.connect(target)
    try:
        db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + SCHEMA)
        assembly_subjects = assembly.get("subjects") or {}
        assembly_fetched_at = (assembly.get("summary") or {}).get("fetched_at")
        inserted_subjects = set()

        def insert_legislator_profile(sid, entry, fallback_name=None):
            profile = normalize_legislator_profile(
                entry, fallback_name=fallback_name, default_as_of=assembly_fetched_at
            )
            if not profile:
                return None
            db.execute(
                "INSERT INTO legislator_profiles VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    profile["mona_code"],
                    profile["name"],
                    profile["hanja_name"],
                    profile["party"],
                    profile["district"],
                    profile["election_type"],
                    profile["main_committee"],
                    profile["committees"],
                    profile["reelection"],
                    profile["units"],
                    profile["job_role"],
                    profile["homepage"],
                    packed(profile["sns"]),
                    profile["photo_url"],
                    profile["is_current"],
                    profile["as_of"],
                ),
            )
            return profile

        for subject in subjects:
            sid = subject["id"]
            inserted_subjects.add(sid)
            terms = subject.get("terms") or {}
            term = terms.get("제22대") or next(iter(reversed(terms.values())), {})
            db.execute(
                "INSERT INTO subjects VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    subject["name"],
                    subject["type"],
                    subject.get(
                        "org_source",
                        "ka-money" if subject["type"] == "LEGISLATOR" else "",
                    ),
                    subject.get("org"),
                    subject.get("role"),
                    subject.get("term"),
                    term.get("party"),
                    term.get("district"),
                    packed(subject),
                ),
            )
            assembly_entry = assembly_subjects.get(sid)
            insert_legislator_profile(sid, assembly_entry, fallback_name=subject["name"])
            activity_payload = extract_activity_payload(assembly_entry)
            if sid in asset_map or activity_payload is not None:
                db.execute(
                    "INSERT INTO extras VALUES(?,?,?)",
                    (
                        sid,
                        packed(asset_map.get(sid)),
                        packed(activity_payload) if activity_payload is not None else None,
                    ),
                )

        # 정치자금 보고서에 아직 없는 현직 의원(보궐·승계 등)도 공식 프로필·의정활동 엔티티로 등록한다.
        for sid, assembly_entry in sorted(assembly_subjects.items()):
            if sid in inserted_subjects:
                continue
            profile = normalize_legislator_profile(
                assembly_entry, default_as_of=assembly_fetched_at
            )
            if not profile:
                continue
            synthetic_subject = {
                "id": sid,
                "name": profile["name"],
                "type": "LEGISLATOR",
                "org": "국회",
                "org_source": "assembly",
                "terms": {
                    "제22대": {
                        "party": profile["party"],
                        "district": profile["district"],
                    }
                }
                if profile["is_current"]
                else {},
            }
            db.execute(
                "INSERT INTO subjects VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    profile["name"],
                    "LEGISLATOR",
                    "assembly",
                    "국회",
                    None,
                    "제22대" if profile["is_current"] else None,
                    profile["party"],
                    profile["district"],
                    packed(synthetic_subject),
                ),
            )
            subject_ids.add(sid)
            inserted_subjects.add(sid)
            insert_legislator_profile(sid, assembly_entry, fallback_name=profile["name"])
            activity_payload = extract_activity_payload(assembly_entry)
            if sid in asset_map or activity_payload is not None:
                db.execute(
                    "INSERT INTO extras VALUES(?,?,?)",
                    (
                        sid,
                        packed(asset_map.get(sid)),
                        packed(activity_payload) if activity_payload is not None else None,
                    ),
                )

        # 의원 공개기록(겸직·국외활동·연구용역·보도자료·원문 확인 기록) 적재
        seen_record_ids = set()
        for rec in public_records.get("records") or []:
            rec_id = rec.get("id")
            sid = rec.get("subject_id")
            if not rec_id or rec_id in seen_record_ids or sid not in subject_ids:
                continue
            seen_record_ids.add(rec_id)
            db.execute(
                "INSERT INTO legislator_records VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rec_id,
                    sid,
                    rec["category"],
                    rec.get("term"),
                    rec.get("record_date"),
                    rec["title"],
                    rec.get("summary"),
                    rec.get("status"),
                    rec.get("url"),
                    rec["source_name"],
                    rec["identity_basis"],
                    rec.get("as_of"),
                    packed(rec.get("details") or {}),
                ),
            )
        for mid, merchant in sorted(merchants.items()):
            variants = merchant.get("aliases") or []
            db.execute(
                "INSERT INTO merchants VALUES(?,?,?,?,?,?,?)",
                (
                    mids[mid],
                    merchant["name"],
                    merchant.get("region"),
                    merchant.get("id_confidence"),
                    packed(variants[:8]),
                    mask_bizno(merchant.get("bizno"), merchant.get("bizno_kind")),
                    merchant.get("kind"),
                ),
            )
        for doc in documents:
            db.execute(
                "INSERT INTO documents VALUES(?,?,?)",
                (doc["doc_id"], doc["source_id"], packed(doc)),
            )
        for finding in read(source / "findings.json", []):
            db.execute(
                "INSERT INTO findings VALUES(?,?,?,?)",
                (
                    finding["id"],
                    finding["subjectId"],
                    finding["fundingType"],
                    packed(finding),
                ),
            )
        batch, total = [], 0
        with (source / "expenditures.jsonl").open() as stream:
            for line in stream:
                if not line.strip():
                    continue
                e = json.loads(line)
                if e["subject_id"] not in subject_ids:
                    raise ValueError(f"연결되지 않은 지출 주체: {e['subject_id']}")
                mid = e.get("merchant_id")
                if mid and mid not in mids:
                    raise ValueError(f"연결되지 않은 거래처: {mid}")
                if e.get("doc_id") not in document_ids:
                    raise ValueError(f"연결되지 않은 출처 문서: {e.get('doc_id')}")
                flags = e.get("quality", {}).get("flags", [])
                category = e.get("category") or "미분류"
                food = category in (
                    political_food if e["source_id"] == "ka-money" else council_food
                )
                eligible = bool(food and mid and is_place(e, merchants))
                batch.append(
                    (
                        e["id"],
                        e.get("date"),
                        (e.get("date") or "")[:7],
                        e.get("time"),
                        e["amount"],
                        e.get("description"),
                        category,
                        category.split("_")[0],
                        e.get("payee_display"),
                        e.get("payee_type"),
                        e["subject_id"],
                        mids.get(mid),
                        e["funding_type"],
                        e.get("funding_account"),
                        e["source_id"],
                        e["doc_id"],
                        e.get("row_ref"),
                        e.get("attendees"),
                        e.get("payment_method"),
                        e.get("budget_item"),
                        packed(flags),
                        packed(e.get("quality") or {}),
                        e.get("duplicate_of"),
                        pairs.get(e["id"]),
                        int(
                            e["amount"] > 0
                            and e["id"] not in pairs
                            and not e.get("duplicate_of")
                        ),
                        int(eligible),
                        int("DATE_OUTSIDE_REPORT_PERIOD" not in flags),
                        e.get("weekday"),
                        e.get("holiday"),
                        e.get("receipt_no"),
                        e.get("category_source"),
                        e.get("payee_region"),
                    )
                )
                if len(batch) >= 2000:
                    db.executemany(
                        "INSERT INTO transactions VALUES(" + ",".join("?" * 32) + ")",
                        batch,
                    )
                    total += len(batch)
                    batch.clear()
        if batch:
            db.executemany(
                "INSERT INTO transactions VALUES(" + ",".join("?" * 32) + ")", batch
            )
            total += len(batch)
        if not total:
            raise ValueError("지출이 없는 인덱스는 발행하지 않습니다.")
        db.executescript("""
        CREATE INDEX legislator_profiles_mona_code ON legislator_profiles(mona_code);
        CREATE INDEX legislator_records_subject_cat ON legislator_records(subject_id,category,record_date DESC);
        CREATE INDEX tx_report ON transactions(doc_id,date,subject_id);
        CREATE INDEX tx_council ON transactions(source,funding_type,date);
        CREATE INDEX tx_subject ON transactions(subject_id,funding_type,date);
        CREATE INDEX tx_merchant ON transactions(merchant_id,funding_type,date);
        CREATE INDEX tx_scope ON transactions(funding_type,date,duplicate_of,valid_period);
        CREATE INDEX tx_places ON transactions(funding_type,is_meal,date,merchant_id);
        CREATE INDEX finding_subject ON findings(subject_id,funding_type);
        """)
        geo_path = config.root / "site/data/geo.js"
        geo = {}
        if geo_path.exists():
            js = geo_path.read_text()
            geo = json.loads(js[js.index(",") + 1 : js.rindex(")")])
        seats = {seat_key(d["short"]): d["code"] for d in geo.get("districts", [])}
        for m in roster:
            m["districtCode"] = seats.get(m["seatKey"])
        raw = source.parent / "raw"
        checks = {f.stem: read(f, {}) for f in (raw / "source-status").glob("*.json")
                  if f.stem in {"roster", "bills-21", "bills-22", "votes", "assets", "peti", "filing-totals", "ka-money"}}
        counts = dict(
            db.execute(
                "SELECT funding_type,COUNT(*) FROM transactions WHERE duplicate_of IS NULL GROUP BY funding_type"
            )
        )
        metadata = {
            "indexed_at": datetime.now(timezone.utc).isoformat(),
            "counts": counts,
            "registry": registry(),
            "rules": rules,
            "funding": read(source / "funding_types.json", {}),
            "fiscal": read(source / "fiscal.json", {}),
            "geo": geo,
            "roster": roster,
            "memberAliases": member_aliases,
            "sourceChecks": checks,
            "asset_source": assets.get("source"),
            "assembly_summary": assembly.get("summary"),
            "public_records_summary": public_records.get("summary"),
            "asset_people": assets["people"],
            "reviews": read(config.root / "data/reviews.json", {}),
        }
        for key, value in metadata.items():
            db.execute("INSERT INTO metadata VALUES(?,?)", (key, packed(value)))
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("조회 인덱스 무결성 검사에 실패했습니다.")
        db.close()
        with target.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(target, config.database)
        return {
            "transactions": total,
            "counted": sum(counts.values()),
            "database": str(config.database),
        }
    finally:
        db.close()
        target.unlink(missing_ok=True)

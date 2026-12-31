"""열린국회정보 의정활동(공식 프로필·대표발의 법률안·표결)을 도메인 모델로 정규화하고 주체와 연결한다.

연결 기준
- 현직(제22대): 이름 + 지역구가 같으면 기존 정치자금 주체와 연결. 지역구 표기가 달라도 이름이 현직 중 유일하면 이름으로 연결.
- 정치자금 자료에 아직 없는 현직 의원(보궐·승계 등)은 `mona-<소문자 코드>` 주체로 등록해 프로필·법안·표결을 보존한다.
- 역대·비현직(제21대·전직 제22대): ALLNAMEMBER 통합명부에서 이름·지역구 또는 유일 이름으로 연결한다.
- 법률안·표결: 의원 코드(MONA_CD)로 연결된 주체 우선. 코드가 없는 비현직은 해당 대수에서 이름 또는 동명이인 정당이 유일할 때만 연결한다.
결과: data/normalized/assembly.json
"""
import json
import re
import sys
from collections import Counter, defaultdict

from common import NORMALIZED, RAW

RESULT_GROUP = {
    "원안가결": "가결", "수정가결": "가결", "대안반영폐기": "대안에 반영", "수정안반영폐기": "대안에 반영",
    "임기만료폐기": "임기만료 폐기", "철회": "철회", "부결": "부결·폐기", "폐기": "부결·폐기",
}


def base_name(n):
    return re.sub(r"\(.*?\)$", "", n or "").strip()


def compact(s):
    return re.sub(r"\s+", "", s or "")


def district_rest(d):
    """시·도 이름을 뺀 선거구 이름 ('전남광주통합특별시 해남군완도군진도군' == '전남 해남군완도군진도군')."""
    d = (d or "").strip()
    return compact(d.split(" ", 1)[1]) if " " in d else compact(d)


def result_group(r):
    return RESULT_GROUP.get(r or "", "심사 중" if not r else r)


def normalize_pic_url(raw):
    url = (raw or "").strip()
    if not url:
        return None
    if url.startswith("http://www.assembly.go.kr/"):
        return "https://" + url[len("http://"):]
    if url.startswith("https://"):
        return url
    if url.startswith("/"):
        return "https://www.assembly.go.kr" + url
    return None


def latest_slash_value(raw):
    parts = [part.strip() for part in (raw or "").split("/") if part.strip()]
    return parts[-1] if parts else None


def clean_optional(raw):
    text = (raw or "").strip()
    return text or None


def normalize_http_url(raw):
    url = clean_optional(raw)
    if not url:
        return None
    if re.match(r"^https?://", url, re.I):
        return url
    return None


def normalize_sns(row):
    if not isinstance(row, dict):
        return {}
    mapping = {
        "youtube": normalize_http_url(row.get("Y_URL")),
        "facebook": normalize_http_url(row.get("F_URL")),
        "twitter": normalize_http_url(row.get("T_URL")),
        "blog": normalize_http_url(row.get("B_URL")),
    }
    return {k: v for k, v in mapping.items() if v}


def profile_from_current(row, all_row=None, sns_row=None, as_of=None):
    """현직 인적사항(nwvrqwxyaytdsfvhu)과 통합명부(ALLNAMEMBER)·SNS를 도메인 프로필로 정규화한다."""
    all_row = all_row or {}
    return {
        "mona_code": clean_optional(row.get("MONA_CD")),
        "name": clean_optional(row.get("HG_NM")),
        "hanja_name": clean_optional(row.get("HJ_NM")) or clean_optional(all_row.get("NAAS_CH_NM")),
        "party": clean_optional(row.get("POLY_NM")),
        "district": clean_optional(row.get("ORIG_NM")),
        "election_type": clean_optional(row.get("ELECT_GBN_NM")),
        "main_committee": clean_optional(row.get("CMIT_NM")),
        "committees": clean_optional(row.get("CMITS")),
        "reelection": clean_optional(row.get("REELE_GBN_NM")),
        "units": clean_optional(row.get("UNITS")),
        "job_role": clean_optional(row.get("JOB_RES_NM")),
        "homepage": normalize_http_url(row.get("HOMEPAGE")),
        "sns": normalize_sns(sns_row),
        "photo_url": normalize_pic_url(all_row.get("NAAS_PIC")),
        "is_current": True,
        "as_of": as_of,
    }


def profile_from_all(row, sns_row=None, as_of=None):
    """통합명부(ALLNAMEMBER) 원시 행을 비현직 도메인 프로필로 정규화한다."""
    return {
        "mona_code": clean_optional(row.get("NAAS_CD")),
        "name": clean_optional(row.get("NAAS_NM")),
        "hanja_name": clean_optional(row.get("NAAS_CH_NM")),
        "party": latest_slash_value(row.get("PLPT_NM")),
        "district": latest_slash_value(row.get("ELECD_NM")),
        "election_type": latest_slash_value(row.get("ELECD_DIV_NM")),
        "main_committee": None,
        "committees": clean_optional(row.get("BLNG_CMIT_NM")),
        "reelection": clean_optional(row.get("RLCT_DIV_NM")),
        "units": clean_optional(row.get("GTELT_ERACO")),
        "job_role": None,
        "homepage": normalize_http_url(row.get("NAAS_HP_URL")),
        "sns": normalize_sns(sns_row),
        "photo_url": normalize_pic_url(row.get("NAAS_PIC")),
        "is_current": False,
        "as_of": as_of,
    }


def main():
    folder = RAW / "assembly"
    if not (folder / "manifest.json").exists():
        print("열린국회정보 자료 없음 — collect_assembly.py를 먼저 실행", file=sys.stderr)
        return
    manifest_data = json.loads((folder / "manifest.json").read_text())
    fetched_at = (manifest_data.get("files") or [{}])[0].get("fetched_at")
    members = json.loads((folder / "members_current.json").read_text())
    all_members_path = folder / "members_all.json"
    all_members = json.loads(all_members_path.read_text()) if all_members_path.exists() else []
    all_by_code = {m["NAAS_CD"]: m for m in all_members if m.get("NAAS_CD")}
    sns_path = folder / "members_sns.json"
    sns_rows = json.loads(sns_path.read_text()) if sns_path.exists() else []
    sns_by_code = {m["MONA_CD"]: m for m in sns_rows if m.get("MONA_CD")}
    bills = {age: json.loads((folder / f"bills_{age}.json").read_text()) for age in ("21", "22")}
    subjects = [s for s in json.loads((NORMALIZED / "subjects.json").read_text()) if s["type"] == "LEGISLATOR"]

    # 현직 의원 ↔ 기존 주체, 미연결 현직 의원은 공식 MONA_CD 기반 주체로 보존
    by_term = {t: [s for s in subjects if t in s.get("terms", {})] for t in ("제21대", "제22대")}
    member_name_count = Counter(m["HG_NM"] for m in members)
    code_to_sid, matched = {}, {}
    unmatched_current = 0
    for m in members:
        code = clean_optional(m.get("MONA_CD"))
        if not code:
            continue
        cands = [s for s in by_term["제22대"] if base_name(s["name"]) == m["HG_NM"]]
        exact = [s for s in cands if district_rest(s["terms"]["제22대"].get("district")) == district_rest(m["ORIG_NM"])]
        if len(exact) == 1:
            sid, how = exact[0]["id"], "이름·지역구 일치"
        elif len(cands) == 1 and member_name_count[m["HG_NM"]] == 1:
            sid, how = cands[0]["id"], "이름 일치(지역구 표기 다름)"
        else:
            sid, how = f"mona-{code.lower()}", "현직 명부(정치자금 미연결)"
            unmatched_current += 1
        code_to_sid[code] = sid
        matched[sid] = {
            "profile": profile_from_current(m, all_by_code.get(code), sns_by_code.get(code), as_of=fetched_at),
            "match": how,
        }

    # 역대·비현직 의원(제21대·전직 제22대) ↔ 기존 주체 (ALLNAMEMBER)
    for term in ("제22대", "제21대"):
        term_all = [m for m in all_members if term in (m.get("GTELT_ERACO") or "") and m.get("NAAS_CD") not in code_to_sid]
        term_name_count = Counter(m.get("NAAS_NM") for m in term_all)
        for m in term_all:
            cands = [s for s in by_term[term] if s["id"] not in matched and base_name(s["name"]) == m.get("NAAS_NM")]
            if not cands:
                continue
            districts = [district_rest(part) for part in (m.get("ELECD_NM") or "").split("/") if part.strip()]
            exact = [s for s in cands if district_rest(s["terms"][term].get("district")) in districts]
            if len(exact) == 1:
                sid, how = exact[0]["id"], f"{term} 통합명부 이름·지역구 일치"
            elif len(cands) == 1 and term_name_count[m.get("NAAS_NM")] == 1:
                sid, how = cands[0]["id"], f"{term} 통합명부 이름 일치"
            else:
                continue
            code_to_sid[m["NAAS_CD"]] = sid
            matched[sid] = {
                "profile": profile_from_all(m, sns_by_code.get(m["NAAS_CD"]), as_of=fetched_at),
                "match": how,
            }

    # 이름 → 의원 코드 (대수별). 한 이름에 코드가 둘 이상이면 동명이인이 있으므로 이름으로 연결하지 않는다.
    codes_by_name = defaultdict(lambda: defaultdict(set))
    parties_by_code = defaultdict(lambda: defaultdict(set))
    for age, rows in bills.items():
        for b in rows:
            if b.get("RST_PROPOSER") and b.get("RST_MONA_CD"):
                codes_by_name[age][b["RST_PROPOSER"]].add(b["RST_MONA_CD"])
    for age in ("21", "22"):
        vdir = folder / "votes" / age
        for p in (vdir.glob("*.json") if vdir.exists() else []):
            for mona, name, party, _result in json.loads(p.read_text())["votes"]:
                if name and mona:
                    codes_by_name[age][name].add(mona)
                    parties_by_code[age][mona].add(party)

    linked = set(code_to_sid.values())

    def by_name_ok(age, name, code, names, by_name):
        return (names[name] == 1 and by_name[name] not in linked
                and len(codes_by_name[age][name] - set(code_to_sid)) <= 1)

    def by_party(age, name, code):
        """동명이인: 이 의원 코드의 표결 정당이 한결같고, 같은 이름·같은 정당 주체가 하나뿐이면 연결한다."""
        if len(parties_by_code[age][code]) != 1:
            return None
        term, party = f"제{age}대", next(iter(parties_by_code[age][code]))
        same = [x for x in by_term[term] if base_name(x["name"]) == name and x["terms"][term].get("party") == party]
        other = [c for c in codes_by_name[age][name] if c != code and parties_by_code[age][c] == {party}]
        return same[0]["id"] if len(same) == 1 and not other and same[0]["id"] not in linked else None

    # 법률안 ↔ 주체
    per_sid = defaultdict(lambda: defaultdict(list))
    co_count = defaultdict(Counter)
    stats = Counter()
    for age, rows in bills.items():
        term = f"제{age}대"
        names = Counter(base_name(s["name"]) for s in by_term[term])
        by_name = {base_name(s["name"]): s["id"] for s in by_term[term]}
        for b in rows:
            sid = code_to_sid.get(b.get("RST_MONA_CD"))
            if sid is None and b.get("RST_PROPOSER"):
                n = b["RST_PROPOSER"]
                if by_name_ok(age, n, b.get("RST_MONA_CD"), names, by_name):
                    sid = by_name[n]
                    stats[f"{age}_name"] += 1
                elif names[n] > 1 and (sid := by_party(age, n, b.get("RST_MONA_CD"))):
                    stats[f"{age}_party"] += 1
                elif names[n] >= 1:
                    stats[f"{age}_ambiguous"] += 1
                else:
                    stats[f"{age}_no_subject"] += 1
            elif sid:
                stats[f"{age}_code"] += 1
            if sid:
                per_sid[sid][age].append([b["BILL_NO"], b["BILL_NAME"], b.get("COMMITTEE"), b.get("PROPOSE_DT"),
                                          b.get("PROC_RESULT"), b.get("DETAIL_LINK")])
            for code in (b.get("PUBL_MONA_CD") or "").split(","):
                code = code.strip()
                if code in code_to_sid:
                    co_count[code_to_sid[code]][age] += 1

    # 본회의 표결 (collect_votes.py가 받은 만큼)
    votes = defaultdict(lambda: defaultdict(Counter))
    vote_list = defaultdict(lambda: defaultdict(list))
    vstats = Counter()
    for age in ("21", "22"):
        vdir = folder / "votes" / age
        if not vdir.exists():
            continue
        term = f"제{age}대"
        names = Counter(base_name(s["name"]) for s in by_term[term])
        by_name = {base_name(s["name"]): s["id"] for s in by_term[term]}
        for p in vdir.glob("*.json"):
            rec = json.loads(p.read_text())
            vstats[f"{age}_bills"] += 1
            for mona, name, _party, result in rec["votes"]:
                sid = code_to_sid.get(mona)
                if sid is None and name and by_name_ok(age, name, mona, names, by_name):
                    sid = by_name[name]
                elif sid is None and name and names[name] > 1:
                    sid = by_party(age, name, mona)
                if sid is None:
                    vstats[f"{age}_unmatched_votes"] += 1
                    continue
                votes[sid][age][result] += 1
                vote_list[sid][age].append(((rec.get("VOTE_DATE") or "")[:8], rec.get("BILL_NAME"), result, rec["BILL_ID"]))

    out = {}
    for sid in set(matched) | set(per_sid) | set(votes):
        entry = dict(matched.get(sid, {"profile": None, "match": None}))
        entry["bills"] = {}
        for age in ("21", "22"):
            lst = sorted(per_sid[sid][age], key=lambda r: r[3] or "", reverse=True)
            if not lst and not co_count[sid][age]:
                continue
            entry["bills"][age] = {
                "lead": len(lst), "co": co_count[sid][age] if sid in matched else None,
                "results": dict(Counter(result_group(r[4]) for r in lst)), "list": lst,
            }
        if sid in votes:
            entry["votes"] = {}
            for age, cnt in votes[sid].items():
                lst = sorted(vote_list[sid][age], reverse=True)
                cast = cnt["찬성"] + cnt["반대"] + cnt["기권"]
                entry["votes"][age] = {
                    "counts": dict(cnt), "total": sum(cnt.values()), "participation": cast / sum(cnt.values()) if cnt else None,
                    # 반대·기권은 모두, 나머지는 최근 20건만 저장해 발행 데이터 크기를 제한한다.
                    "dissent": [[d[:4] + "-" + d[4:6] + "-" + d[6:8] if len(d) == 8 else d, n, r] for d, n, r, _ in lst if r in ("반대", "기권")],
                    "recent": [[d[:4] + "-" + d[4:6] + "-" + d[6:8] if len(d) == 8 else d, n, r] for d, n, r, _ in lst[:20]],
                }
        out[sid] = entry

    summary = {
        "members_current": len(members),
        "members_matched": len(matched),
        "members_unmatched_current": unmatched_current,
        "members_with_photo": sum(1 for v in matched.values() if (v.get("profile") or {}).get("photo_url")),
        "votes": dict(vstats),
        "bills": {age: len(rows) for age, rows in bills.items()},
        "attribution": dict(stats),
        "fetched_at": fetched_at,
    }
    (NORMALIZED / "assembly.json").write_text(json.dumps({"summary": summary, "subjects": out}, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)


if __name__ == "__main__":
    main()

import json
from statistics import median
from urllib.parse import quote

from .catalog import report_info
from .db import array_values, escaped_like, is_postgres, payload, records
from .index import public_merchant_id
from .photos import normalize_photo_url
from .scopes import month_series, report_period


class NotFound(LookupError):
    pass


class Repository:
    def __init__(self, db, config):
        self.db, self.config = db, config

    def resolve_member(self, sid):
        if sid.startswith("mona-"):
            return payload(self.db, "memberAliases", {}).get(sid, sid)
        return sid

    def directory(self, region="", q="", party="", district_code=""):
        people = payload(self.db, "roster", [])
        from .constituency import region_label, seat_key
        region = region_label(region)
        normalized = seat_key(region)
        province, _, rest = normalized.partition(" ")
        district_codes = None
        if region and rest:
            geo = payload(self.db, "geo", {})
            city = next((c for c in geo.get("sigungu", []) if c["name"] == region), None)
            if city:
                district_codes = {code for n in geo.get("neighborhoods", []) if n["municipality"] == city["code"]
                                  for code in n["districtCodes"]}
        def matches(m):
            key = m["seatKey"]
            in_region = (m.get("districtCode") in district_codes if district_codes is not None
                         else not region or key == normalized or (key.startswith(province + " ") and rest in key[len(province)+1:]))
            return (in_region
                    and (not q or q in m["name"] or region_label(q) in region_label(m["district"]))
                    and (not party or m["party"] == party)
                    and (not district_code or m.get("districtCode") == district_code))
        rows = sorted((m for m in people if matches(m)), key=lambda m: (m["district"], m["name"]))
        summary = payload(self.db, "assembly_summary", {}) or {}
        return {"rows": rows, "total": len(rows), "asOf": summary.get("fetched_at"),
                "parties": sorted({m["party"] for m in people if m.get("party")}),
                "check": payload(self.db, "sourceChecks", {}).get("roster")}

    def reports(self):
        result = []
        for row in self.db.execute("SELECT id,data FROM documents WHERE source='ka-money' ORDER BY id DESC"):
            info = report_info(row["id"])
            if info:
                doc = json.loads(row["data"])
                result.append({"id": row["id"], "title": doc["title"], "period": doc["period"],
                               "year": info[0], "assembly": info[1], "checkedAt": doc.get("fetched_at")})
        return result

    def report_scope(self, report=None, start=None, end=None):
        reports = self.reports()
        if not reports:
            raise NotFound("수집된 정치자금 보고서가 없습니다.")
        report = report or reports[0]["id"]
        if report not in {r["id"] for r in reports}:
            raise ValueError("수집되지 않은 보고서입니다.")
        return report_period(report, start, end)

    def where(self, scope, extra="", values=()):
        sql = "t.duplicate_of IS NULL AND t.valid_period=1 AND t.funding_type=? AND t.date>=? AND t.date<=?"
        args = [scope["fundingType"], scope["start"], scope["end"]]
        if scope.get("reportId"):
            sql += " AND t.doc_id=?"
            args.append(scope["reportId"])
        if extra:
            sql += " AND " + extra
            args.extend(values)
        return sql, args

    def aggregates(self, scope, extra="", values=()):
        where, args = self.where(scope, extra, values)
        row = dict(
            self.db.execute(
                f"""SELECT SUM(t.amount) amount,COUNT(*) count,
          COALESCE(SUM(t.retained_payment),0) payments,COUNT(DISTINCT t.month) months,
          MIN(t.date) "firstDate",MAX(t.date) "lastDate" FROM transactions t WHERE {where}""",
                args,
            ).fetchone()
        )
        row["monthlyAverage"] = row["amount"] / row["months"] if row["months"] else None
        monthly = records(
            self.db,
            f"""SELECT t.month,SUM(t.amount) amount,COUNT(*) count,
          SUM(t.retained_payment) payments FROM transactions t WHERE {where} GROUP BY t.month ORDER BY t.month""",
            args,
        )
        categories = records(
            self.db,
            f"""SELECT t.category_group name,SUM(t.amount) amount,COUNT(*) count
          FROM transactions t WHERE {where} GROUP BY t.category_group ORDER BY amount DESC""",
            args,
        )
        return {
            "summary": row,
            "monthly": month_series(scope["start"], scope["end"], monthly),
            "categories": categories,
        }

    def subject(self, sid, report=None):
        row = self.db.execute("SELECT * FROM subjects WHERE id=?", (sid,)).fetchone()
        if not row:
            raise NotFound("지출 주체를 찾을 수 없습니다.")
        raw = json.loads(row["details"])
        term = (raw.get("terms") or {}).get(
            (report_info(report) or (None, "제22대"))[1], {}
        )
        term = raw.get("report_terms", {}).get(report, term)
        holders = []
        for holder in raw.get("holders") or []:
            holders.append(
                {
                    "name": holder.get("name"),
                    "party": holder.get("party"),
                    "start": holder.get("period_start"),
                    "end": holder.get("period_end"),
                    "sourceUrl": holder.get("source_url"),
                    "sourceTitle": holder.get("source_title"),
                    "confidence": holder.get("confidence"),
                }
            )
        reports = [
            r[0]
            for r in self.db.execute(
                "SELECT DISTINCT doc_id FROM transactions WHERE subject_id=? AND funding_type='POLITICAL_FUND' ORDER BY doc_id DESC",
                (sid,),
            )
        ]
        return {
            "id": row["id"],
            "name": row["name"],
            "type": row["type"],
            "source": row["source"],
            "reports": reports,
            "org": row["org"],
            "role": row["role"],
            "term": row["term"],
            "party": term.get("party", row["party"]),
            "district": term.get("district", row["district"]),
            "attribution": raw.get("attribution_note"),
            "holders": holders,
            "currentSeat": raw.get("currentSeat"),
        }

    def member_rows(self, scope, party="", q="", region="", category=""):
        term = report_info(scope["reportId"])[1]
        path = '$.terms."' + term + '"'
        extra = "s.type='LEGISLATOR' AND json_type(s.details,?)='object'"
        values = [path]
        party_expr = f"json_extract(s.details, '$.terms.\"{term}\".party')"
        district_expr = f"json_extract(s.details, '$.terms.\"{term}\".district')"
        if is_postgres(self.db):
            extra = (
                "s.type='LEGISLATOR' AND jsonb_typeof(s.details->'terms'->?)='object'"
            )
            values = [term]
            party_expr = f"s.details->'terms'->'{term}'->>'party'"
            district_expr = f"s.details->'terms'->'{term}'->>'district'"
        report = scope["reportId"]
        if is_postgres(self.db):
            report_expr = f"s.details->'report_terms'->'{report}'"
            party_expr = f"COALESCE({report_expr}->>'party',{party_expr})"
            district_expr = f"COALESCE({report_expr}->>'district',{district_expr})"
        else:
            path = f'$.report_terms."{report}"'
            party_expr = f"COALESCE(json_extract(s.details,'{path}.party'),{party_expr})"
            district_expr = f"COALESCE(json_extract(s.details,'{path}.district'),{district_expr})"
        if party:
            extra += f" AND {party_expr}=?"
            values.append(party)
        if q:
            extra += f" AND (s.name LIKE ? ESCAPE '\\' OR {district_expr} LIKE ? ESCAPE '\\')"
            values.extend([escaped_like(q), escaped_like(q)])
        if region:
            parts = region.split()
            for index, part in enumerate(parts):
                if part == "전남광주":
                    # Current administrative boundaries include the merger;
                    # historical reports retain their original district names.
                    extra += f" AND ({district_expr} LIKE ? ESCAPE '\\' OR {district_expr} LIKE ? ESCAPE '\\')"
                    values.extend(["전남%", "광주%"])
                else:
                    extra += f" AND {district_expr} LIKE ? ESCAPE '\\'"
                    values.append(escaped_like(part)[1:] if index == 0 else escaped_like(part))
        if category:
            extra += " AND t.category_group=?"
            values.append(category)
        where, args = self.where(scope, extra, values)
        rows = records(
            self.db,
            f"""SELECT s.id,s.name,{party_expr} party,{district_expr} district,
          SUM(t.amount) amount,COUNT(*) count FROM transactions t JOIN subjects s ON s.id=t.subject_id
          WHERE {where} GROUP BY s.id HAVING SUM(t.amount)>0 ORDER BY amount DESC,s.id""",
            args,
        )
        return rows, extra, values

    def members(
        self, scope, party="", q="", region="", page=1, page_size=12, sort="name"
    ):
        rows, extra, values = self.member_rows(scope, party, q, region)
        all_values = [r["amount"] for r in rows]
        if sort == "name":
            rows.sort(key=lambda r: (r["name"], r["id"]))
        ids = [r["id"] for r in rows]
        selected = f"t.subject_id IN (SELECT value FROM {array_values(self.db, '?')})"
        filters, args = selected, [json.dumps(ids)]
        agg = self.aggregates(scope, filters, args)
        return {
            **agg,
            "scope": scope,
            "total": len(rows),
            "page": page,
            "pageSize": page_size,
            "median": median(all_values) if all_values else None,
            "rows": rows[(page - 1) * page_size : page * page_size],
        }

    def legislator_profile(self, sid):
        sid = self.resolve_member(sid)
        row = self.db.execute(
            "SELECT * FROM legislator_profiles WHERE subject_id=?", (sid,)
        ).fetchone()
        if not row:
            return None
        photo_source = normalize_photo_url(row["photo_url"])
        photo_url = (
            f"/api/v1/subjects/{quote(sid, safe='')}/photo" if photo_source else None
        )
        sns = json.loads(row["sns"]) if row["sns"] else {}
        return {
            "monaCode": row["mona_code"],
            "name": row["name"],
            "hanjaName": row["hanja_name"],
            "party": row["party"],
            "district": row["district"],
            "electionType": row["election_type"],
            "mainCommittee": row["main_committee"],
            "committees": row["committees"],
            "reelection": row["reelection"],
            "units": row["units"],
            "jobRole": row["job_role"],
            "homepage": row["homepage"],
            "sns": sns,
            "isCurrent": bool(row["is_current"]),
            "hasPhoto": bool(photo_source),
            "photoUrl": photo_url,
            "asOf": row["as_of"],
        }

    def legislator_record_counts(self, sid):
        sid = self.resolve_member(sid)
        rows = self.db.execute(
            "SELECT category, COUNT(*) count FROM legislator_records WHERE subject_id=? GROUP BY category",
            (sid,),
        )
        return {row["category"]: row["count"] for row in rows}

    def legislator_records(self, sid, category="", limit=50):
        sid = self.resolve_member(sid)
        self.subject(sid)
        counts = self.legislator_record_counts(sid)
        sql_query = "SELECT * FROM legislator_records WHERE subject_id=?"
        args = [sid]
        if category:
            sql_query += " AND category=?"
            args.append(category)
        sql_query += " ORDER BY COALESCE(record_date, '') DESC, id DESC LIMIT ?"
        args.append(limit)
        rows = records(self.db, sql_query, args)
        return {
            "subjectId": sid,
            "category": category or None,
            "counts": counts,
            "total": sum(counts.values()),
            "items": [
                {
                    "id": row["id"],
                    "category": row["category"],
                    "term": row["term"],
                    "date": row["record_date"],
                    "title": row["title"],
                    "summary": row["summary"],
                    "status": row["status"],
                    "url": row["url"],
                    "sourceName": row["source_name"],
                    "identityBasis": row["identity_basis"],
                    "asOf": row["as_of"],
                    "details": json.loads(row["details"]) if row["details"] else {},
                }
                for row in rows
            ],
        }

    def profile(self, sid, scope, page=1):
        sid = self.resolve_member(sid)
        subject = self.subject(sid, scope.get("reportId"))
        legislator = (
            self.legislator_profile(sid) if subject["type"] == "LEGISLATOR" else None
        )
        record_counts = (
            self.legislator_record_counts(sid)
            if subject["type"] == "LEGISLATOR"
            else {}
        )
        row = self.db.execute(
            "SELECT details FROM subjects WHERE id=?", (sid,)
        ).fetchone()
        raw = json.loads(row[0])
        extras = self.db.execute(
            "SELECT * FROM extras WHERE subject_id=?", (sid,)
        ).fetchone()
        asset = json.loads(extras["assets"]) if extras and extras["assets"] else None
        activity = (
            json.loads(extras["activity"]) if extras and extras["activity"] else None
        )
        if asset:
            drop_keys = ("name", "sid", "position", "party", "district")
            asset = {k: v for k, v in asset.items() if k not in drop_keys}
            asset.setdefault("disclosureKind", "regular")
            if not asset.get("source"):
                asset["source"] = payload(self.db, "asset_source")
            if isinstance(asset.get("latestOccasional"), dict):
                asset["latestOccasional"] = {
                    k: v
                    for k, v in asset["latestOccasional"].items()
                    if k not in drop_keys
                }
        assembly_summary = payload(self.db, "assembly_summary", {}) or {}
        if activity or legislator:
            activity = {
                "billDates": assembly_summary.get("billDates", {}),
                "voteDates": assembly_summary.get("voteDates", {}),
                "checks": payload(self.db, "sourceChecks", {}),
                "bills": (activity or {}).get("bills") or {},
                "votes": (activity or {}).get("votes") or {},
                "fetchedAt": assembly_summary.get("fetched_at"),
            }
        income_year = scope["start"][:4]
        income = raw.get("income", {}).get(income_year, {})
        return {
            "subject": subject,
            "legislator": legislator,
            "recordCounts": record_counts,
            "scope": scope,
            **self.aggregates(scope, "t.subject_id=?", [sid]),
            "income": [
                {"name": k, "amount": v}
                for k, v in income.items()
                if "중복 가능" not in k
            ],
            "incomeCarry": {k: v for k, v in income.items() if "중복 가능" in k},
            "incomeYear": income_year,
            "assets": asset,
            "filings": sorted(raw.get("filings", []), key=lambda f: (f["published"], f.get("basis") or ""), reverse=True),
            "seatObservations": raw.get("observations", []),
            "activity": activity,
            "transactions": self.transactions(scope, subject_id=sid, page=page),
            "findings": self.findings(
                subject_id=sid, funding=scope["fundingType"], limit=10
            ),
        }

    def member_photo_source(self, sid):
        sid = self.resolve_member(sid)
        self.subject(sid)
        row = self.db.execute(
            "SELECT photo_url FROM legislator_profiles WHERE subject_id=?", (sid,)
        ).fetchone()
        return normalize_photo_url(row["photo_url"]) if row else None

    def member_news_context(self, sid):
        sid = self.resolve_member(sid)
        subject = self.subject(sid)
        if subject["type"] != "LEGISLATOR":
            return None
        row = self.db.execute(
            "SELECT name, is_current FROM legislator_profiles WHERE subject_id=?",
            (sid,),
        ).fetchone()
        return {
            "sid": sid,
            "name": row["name"] if row else subject["name"],
            "isCurrent": bool(row["is_current"]) if row else None,
        }

    def transaction(self, tid):
        row = self.db.execute(
            "SELECT * FROM transactions WHERE id=?", (tid,)
        ).fetchone()
        if not row:
            raise NotFound("거래를 찾을 수 없습니다.")
        data = self.transaction_row(dict(row))
        data["scope"] = {
            "kind": "transaction",
            "label": "거래 1건",
            "start": row["date"],
            "end": row["date"],
            "fundingType": row["funding_type"],
            "unit": "KRW",
            "note": "공개자료의 수록 월과 거래 1건의 금액을 구분합니다.",
        }
        data["subject"] = self.subject(
            row["subject_id"], row["doc_id"] if report_info(row["doc_id"]) else None
        )
        data["document"] = self.document(row["doc_id"])
        data["pair"] = (
            self.transaction_row(
                dict(
                    self.db.execute(
                        "SELECT * FROM transactions WHERE id=?", (row["pair"],)
                    ).fetchone()
                )
            )
            if row["pair"]
            and self.db.execute(
                "SELECT 1 FROM transactions WHERE id=?", (row["pair"],)
            ).fetchone()
            else None
        )
        data["findings"] = self.findings(
            subject_id=row["subject_id"],
            funding=row["funding_type"],
            evidence_id=tid,
            limit=1000,
        )
        return data

    def transaction_row(self, row):
        subject = self.subject(
            row["subject_id"], row["doc_id"] if report_info(row["doc_id"]) else None
        )
        merchant = (
            self.db.execute(
                "SELECT * FROM merchants WHERE id=?", (row["merchant_id"],)
            ).fetchone()
            if row["merchant_id"]
            else None
        )
        payee = merchant["name"] if merchant else row["payee"]
        if row["payee_type"] == "INDIVIDUAL":
            payee = "개인(비공개)"
        return {
            "id": row["id"],
            "date": row["date"],
            "time": row["time"],
            "amount": row["amount"],
            "description": row.get("description"),
            "category": row["category"],
            "payeeRegion": row.get("payee_region"),
            "subjectId": row["subject_id"],
            "subjectName": subject["name"],
            "merchantId": row["merchant_id"],
            "payee": payee,
            "fundingType": row["funding_type"],
            "account": row["account"],
            "attendees": row["attendees"],
            "payment": row["payment"],
            "budgetItem": row["budget_item"],
            "docId": row["doc_id"],
            "receiptNo": row.get("receipt_no"),
            "categorySource": row.get("category_source"),
            "rowRef": row["row_ref"],
            "flags": json.loads(row["flags"]),
            "quality": json.loads(row["quality"]),
            "duplicateOf": row["duplicate_of"],
            "pairId": row["pair"],
            "weekday": row["weekday"],
            "holiday": row["holiday"],
            "perPerson": row["amount"] / row["attendees"]
            if row["attendees"]
            and row["attendees"] > 0
            and row["amount"] > 0
            and row["funding_type"] != "POLITICAL_FUND"
            else None,
        }

    def transactions(
        self,
        scope,
        subject_id="",
        merchant_id="",
        category="",
        q="",
        page=1,
        page_size=12,
        meal_only=False,
    ):
        extra, values = [], []
        for column, value in [
            ("subject_id", subject_id),
            ("merchant_id", merchant_id),
            ("category_group", category),
        ]:
            if value:
                extra.append(f"t.{column}=?")
                values.append(value)
        if q:
            extra.append("t.description LIKE ? ESCAPE '\\'")
            values.append(escaped_like(q))
        if meal_only:
            extra.append("t.is_meal=1")
        where, args = self.where(scope, " AND ".join(extra), values)
        total = self.db.execute(
            f"SELECT COUNT(*) FROM transactions t WHERE {where}", args
        ).fetchone()[0]
        rows = records(
            self.db,
            f"SELECT t.* FROM transactions t WHERE {where} ORDER BY t.date DESC,t.id LIMIT ? OFFSET ?",
            [*args, page_size, (page - 1) * page_size],
        )
        return {
            "scope": scope,
            "total": total,
            "page": page,
            "pageSize": page_size,
            "rows": [self.transaction_row(r) for r in rows],
        }

    def document(self, doc_id):
        row = self.db.execute(
            "SELECT data FROM documents WHERE id=?", (doc_id,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def finding_filter(self, subject_id="", funding="", q="", evidence_id="", rule_id=""):
        conditions, args = ["1=1"], []
        if subject_id:
            conditions.append("subject_id=?")
            args.append(subject_id)
        if funding:
            conditions.append("funding_type=?")
            args.append(funding)
        if q:
            conditions.append("CAST(data AS TEXT) LIKE ? ESCAPE '\\'")
            args.append(escaped_like(q))
        if rule_id:
            conditions.append("data->>'ruleId'=?")
            args.append(rule_id)
        if evidence_id:
            conditions.append(
                f"EXISTS (SELECT 1 FROM {array_values(self.db, 'findings.data', 'evidenceIds')} WHERE value=?)"
            )
            args.append(evidence_id)
        return " AND ".join(conditions), args

    def findings_page(self, subject_id="", funding="", q="", page=1, page_size=30, *, rule_id=""):
        where, args = self.finding_filter(subject_id, funding, q, rule_id=rule_id)
        total = self.db.execute(
            "SELECT COUNT(*) FROM findings WHERE " + where, args
        ).fetchone()[0]
        return {
            "rows": self.findings(
                subject_id, funding, q, page_size, (page - 1) * page_size, rule_id=rule_id
            ),
            "total": total,
            "page": page,
            "pageSize": page_size,
            "note": "표시는 위반 확정이 아닌 추가 확인의 근거입니다.",
        }

    def findings(
        self, subject_id="", funding="", q="", limit=30, offset=0, evidence_id="", rule_id=""
    ):
        where, args = self.finding_filter(subject_id, funding, q, evidence_id, rule_id)
        rows = records(
            self.db,
            "SELECT data FROM findings WHERE "
            + where
            + " ORDER BY id LIMIT ? OFFSET ?",
            [*args, limit, offset],
        )
        result = []
        for row in rows:
            f = json.loads(row["data"])
            observed = f.get("observed", {})
            if observed.get("merchantId"):
                observed["merchantId"] = public_merchant_id(observed["merchantId"])
            f["reviewHistory"] = payload(self.db, "reviews", {}).get(f["id"], [])
            result.append(f)
        return result

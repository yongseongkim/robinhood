"""공개기록의 수집 범위, 페이지 누락, 근거 추적과 정정 보존 검증."""
import copy
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import public_records as pr
import review_public_records as review


def response(payload=None, text=""):
    data = json.dumps(payload).encode() if payload is not None else text.encode()
    return SimpleNamespace(content=data, text=text, json=lambda: payload, raise_for_status=lambda: None)


def api_response(rows, total):
    return response({"nasnutdbapnfphwyr": [{"head": [{"list_total_count": total}, {"RESULT": {"CODE": "INFO-000"}}]}, {"row": rows}]})


def trip(i):
    return {"UNIT_CD": "100022", "PN": f"검증용 의원 {i}", "SCH_DYS": "2026.1.1~1.2", "EXPNS_SUPPT_INST_NM": "자비"}


def session_with(*responses):
    iterator = iter(responses)
    return SimpleNamespace(get=lambda *a, **kw: next(iterator))


def test_pagination_sample_isolation_and_hashes(tmp_path):
    spec = pr.sources()["trips"]
    batch = [trip(i) for i in range(100)]
    rows, info = pr.collect_api(session_with(api_response(batch, 101), api_response([trip(100)], 101)),
                                spec, term=22, key="secret", pause=0)
    assert len(rows) == 101 and info["coverage"] == "complete"
    full = pr.save_snapshot(tmp_path, "trips", spec, rows, info, term=22)
    sample_rows, sample_info = pr.collect_api(session_with(api_response([trip(0)], 101)), spec, term=22, sample=True)
    pr.save_snapshot(tmp_path, "trips", spec, sample_rows, sample_info, term=22)
    assert len(pr.load_latest(tmp_path, "trips", "22")) == 101
    assert len(pr.load_latest(tmp_path, "trips", "22-sample")) == 1
    assert pr.validate_snapshots(tmp_path) == 2
    manifest_text = (tmp_path / full["snapshot"] / "manifest.json").read_text()
    assert "secret" not in manifest_text and "KEY" not in manifest_text
    (tmp_path / full["snapshot"] / "rows.jsonl").write_text("modified")
    with pytest.raises((pr.CollectionError, ValueError)):
        pr.validate_snapshots(tmp_path)


@pytest.mark.parametrize("responses", [
    [api_response([trip(i) for i in range(5)], 101)],
    [api_response([trip(i) for i in range(100)], 101), api_response([trip(100)], 102)],
    [api_response([trip(i) for i in range(100)], 101), api_response([trip(0)], 101)],
    [api_response([{**trip(0), "UNIT_CD": "100021"}], 1)],
    [api_response([{"UNIT_CD": "100022"}], 1)],
    [response({"RESULT": {"CODE": "ERROR-290", "MESSAGE": "secret"}})],
])
def test_incomplete_changed_or_invalid_responses_are_rejected(responses):
    with pytest.raises(pr.CollectionError) as exc:
        pr.collect_api(session_with(*responses), pr.sources()["trips"], term=22, key="secret", pause=0)
    assert "secret" not in str(exc.value)


def test_http_exception_does_not_expose_credential():
    def fail(*args, **kwargs):
        raise requests.ConnectionError("https://example.org?KEY=secret")
    with pytest.raises(pr.CollectionError) as exc:
        pr.collect_api(SimpleNamespace(get=fail), pr.sources()["trips"], term=22, key="secret")
    assert "secret" not in str(exc.value)


def test_zero_result_and_empty_refresh_preserve_previous(tmp_path):
    spec = pr.sources()["trips"]
    pr.save_snapshot(tmp_path, "trips", spec, [trip(0)], {"coverage": "complete"}, term=22)
    old = (tmp_path / "latest/trips-22.json").read_bytes()
    fields, info = pr.collect_api(session_with(response({"RESULT": {"CODE": "INFO-200"}})), spec, term=22, key="secret")
    with pytest.raises(pr.CollectionError):
        pr.save_snapshot(tmp_path, "trips", spec, fields, info, term=22)
    assert (tmp_path / "latest/trips-22.json").read_bytes() == old


def press_page(rows):
    html = '<form id="formInquery"></form>'
    for i in range(rows):
        html += (f'<input name="checkItem" controlNo="{i}" title="제목 &amp; 검증" pubDate="20261117" '
                 f'dpPub="검증 의원실" dpSereNm="국회의원" detailInfo="/policy/assemblyBodo/detail.do?controlNo={i}">')
    return response(text=html)


def test_press_metadata_range_and_repeated_page():
    spec = pr.sources()["press-releases"]
    rows, info = pr.collect_press(session_with(press_page(1)), spec, since="2026-11-01", until="2026-11-17")
    assert rows[0]["title"] == "제목 & 검증" and info["coverage"] == "date_window"
    with pytest.raises(pr.CollectionError):
        pr.collect_press(session_with(press_page(1)), spec, since="2026-11-01", until="2026-11-16")
    with pytest.raises(pr.CollectionError):
        pr.collect_press(session_with(press_page(30), press_page(30)), spec, since="2026-11-01", until="2026-11-17", pause=0)
    with pytest.raises(pr.CollectionError):
        pr.collect_press(session_with(response(text="blocked")), spec, since="2026-11-01", until="2026-11-17")


def reviewed_case(tmp_path, member="TEST0001"):
    item = review.template_for("court-cases")[0]
    item.update(as_of="2026-11-16", member={"mona_cd": member, "name": "검증용 인물", "term": 22, "district": "검증용 지역구"})
    item["facts"].update(court="검증용 법원", case_number="검증용 사건번호")
    item["review"].update(reviewer="test", reviewed_at="2026-11-16T12:00:00+09:00", identity_basis="공식 발표와 의원 코드 대조",
                          identity_verified=True, content_verified=True)
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("검증용 합성 문서: 실제 인물 또는 사건이 아님")
    item["evidence"] = [{"url": "https://www.scourt.go.kr/test", "local_file": "evidence.txt", "locator": "1쪽"}]
    return item


def import_items(tmp_path, out, *items):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(items, ensure_ascii=False))
    return review.import_reviewed(path, out)


def test_reviewed_import_merges_preserves_history_and_evidence(tmp_path):
    out = tmp_path / "out"
    first = reviewed_case(tmp_path)
    ref = import_items(tmp_path, out, first)
    second = reviewed_case(tmp_path, "TEST0002")
    import_items(tmp_path, out, second)
    assert len(pr.load_latest(out, "court-cases", "all")) == 2
    revised = copy.deepcopy(first)
    revised["as_of"] = "2026-11-17"
    revised["review"]["reviewed_at"] = "2026-11-17T12:00:00+09:00"
    revised["facts"].update(status="acquitted-final", decision_date="2026-11-17", finality_basis="공식 확정 안내 대조")
    import_items(tmp_path, out, revised)
    assert len(pr.load_latest(out, "court-cases", "all")) == 2
    original = json.loads((out / ref["snapshot"] / "rows.jsonl").read_text())
    assert original["fields"]["facts"]["status"] == "on-trial"
    assert original["identity_status"] == "reviewed" and original["member_id"] == "TEST0001"
    assert pr.validate_snapshots(out) == 1
    with pytest.raises(pr.CollectionError):
        import_items(tmp_path, out, first)
    evidence = original["fields"]["evidence"][0]
    (out / "evidence" / evidence["sha256"]).write_text("tampered")
    with pytest.raises(pr.CollectionError):
        pr.validate_snapshots(out)


@pytest.mark.parametrize("change", [
    lambda x: x["review"].update(identity_verified=False),
    lambda x: x["review"].update(content_verified=False),
    lambda x: x["member"].update(mona_cd=""),
    lambda x: x["member"].update(private_address="금지된 필드"),
    lambda x: x["facts"].update(status="conviction-final", offenses=["검증용"], sentence="검증용", decision_date="2026-11-01"),
    lambda x: x["evidence"][0].update(url="https://scourt.go.kr.example.com/fake"),
    lambda x: x["evidence"][0].update(locator=""),
    lambda x: x["evidence"][0].update(url="https://www.scourt.go.kr/test?token=secret"),
    lambda x: x["facts"].update(decision_date="2026-11-17"),
])
def test_unverified_or_unproven_claims_never_change_latest(tmp_path, change):
    item = reviewed_case(tmp_path)
    out = tmp_path / "out"
    import_items(tmp_path, out, item)
    before = (out / "latest/court-cases-all.json").read_bytes()
    change(item)
    with pytest.raises(pr.CollectionError):
        import_items(tmp_path, out, item)
    assert (out / "latest/court-cases-all.json").read_bytes() == before


def test_absent_convictions_are_scope_limited_and_template_is_unreviewed(tmp_path):
    item = review.template_for("election-disclosures")[0]
    with pytest.raises(pr.CollectionError):
        review.prepare_record(item, tmp_path)
    facts = item["facts"]
    facts.update(election_id="20240410", status="no-disclosed-convictions", convictions=[])
    assert review.validate_facts("election-disclosures", facts) == "20240410"
    facts["status"] = "no-criminal-record"
    with pytest.raises(pr.CollectionError):
        review.validate_facts("election-disclosures", facts)


def test_mixed_collection_reports_failures_without_losing_other_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pr, "collect_api", lambda *a, **kw: (_ for _ in ()).throw(pr.CollectionError("API 오류")))
    monkeypatch.setattr(pr, "collect_press", lambda *a, **kw: ([{"published_at": "2026-11-17"}], {"coverage": "sample"}))
    status = pr.main(["--output", str(tmp_path), "collect", "--sample", "--source", "trips", "--source", "press-releases"])
    assert status == 1
    result = json.loads(capsys.readouterr().out)
    assert [r["status"] for r in result] == ["failed", "collected"]
    assert (tmp_path / "latest/press-releases-all.json").exists() is False
    assert (tmp_path / "latest/press-releases-all-sample.json").exists()
    assert (tmp_path / "last-run.json").exists()


def test_latest_pointer_and_existing_evidence_are_validated(tmp_path):
    item = reviewed_case(tmp_path)
    out = tmp_path / "out"
    import_items(tmp_path, out, item)
    pointer = out / "latest/court-cases-all.json"
    ref = json.loads(pointer.read_text())
    pr.atomic_json(pointer, {**ref, "row_count": 500})
    with pytest.raises(pr.CollectionError):
        pr.validate_snapshots(out)
    pr.atomic_json(pointer, ref)
    before = pointer.read_bytes()
    record = pr.load_latest(out, "court-cases", "all")[0]
    evidence = out / "evidence" / record["fields"]["evidence"][0]["sha256"]
    evidence.write_text("tampered")
    with pytest.raises(pr.CollectionError):
        import_items(tmp_path, out, item)
    assert pointer.read_bytes() == before


def test_cli_import_handles_validation_and_persists_reviewed_record(tmp_path):
    out = tmp_path / "out"
    path = tmp_path / "input.json"
    path.write_text(json.dumps(review.template_for("court-cases")))
    command = [sys.executable, str(Path(pr.__file__)), "--output", str(out), "import-reviewed", str(path)]
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode == 1 and "Traceback" not in failed.stderr
    path.write_text(json.dumps([reviewed_case(tmp_path)]))
    done = subprocess.run(command, capture_output=True, text=True)
    assert done.returncode == 0 and json.loads(done.stdout)["coverage"] == "reviewed"
    assert pr.validate_snapshots(out) == 1


def test_report_year_and_partial_registration_dates_remain_distinct():
    fields = [{"YEAR": "2026", "RG_DE": None}, {"YEAR": "2025", "RG_DE": "20251031 000000"},
              {"YEAR": "2024", "RG_DE": "2024-07-29"}, {"YEAR": "2026", "RG_DE": "invalid"}]
    result = pr.source_periods(fields, pr.sources()["research"])
    assert result["source_date_min"] == "2024-07-29" and result["source_date_max"] == "2025-10-31"
    assert result["source_year_max"] == 2026 and result["source_year_min"] == 2024
    assert result["dated_rows"] == 2 and result["undated_rows"] == 2

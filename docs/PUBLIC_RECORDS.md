# 의원 공개기록 수집·검증

`pipeline/public_records.py`는 기존 의원 자료 수집기를 실행하고 겸직·국외활동·연구용역·보도자료를 파일로 수집하는 CLI입니다. 선거공보 전과·법원 사건·회의 출석은 원문 대조 결과를 검증해 입력합니다. 출처와 실제 필드는 [기계 판독 목록](../pipeline/public_records_sources.json), 에이전트 실행 절차는 [robinhood-public-data 스킬](../.agents/skills/robinhood-public-data/SKILL.md)에 있습니다.

새 범주는 `data/public-records/`에 보관합니다. 현재 서비스 DB·API·웹과 정기 worker에는 연결하지 않았습니다. 기존 `robinhood collect`와 `pipeline/run_all.sh`의 발행 범위는 그대로입니다.

## 실행

저장소 루트에서 [설치 안내](INSTALL.md)의 수집 환경을 사용합니다. 새 CLI는 기존 `requests` 패키지를 사용하며 별도 Python 의존성을 추가하지 않습니다.

```bash
.venv/bin/python pipeline/public_records.py sources
.venv/bin/python pipeline/public_records.py collect --term 22
.venv/bin/python pipeline/public_records.py validate
```

`collect`의 기본 출처는 `side-jobs`, `trips`, `research`, `press-releases`입니다. 대수 기본값은 22이며 미래 국회는 `--term`으로 지정합니다. 국회 API는 `ASSEMBLY_API_KEY` 또는 기존 SOPS `assembly_api_key`를 사용합니다. 인증키가 없으면 해당 출처는 실패로 보고하며 보도자료 등 독립적인 수집은 계속합니다. 출처 중 하나라도 실패하면 종료 코드는 1입니다.

```bash
.venv/bin/python pipeline/public_records.py collect --source trips --source side-jobs --term 22
.venv/bin/python pipeline/public_records.py collect --source press-releases --since 2026-11-01 --until 2026-11-17
.venv/bin/python pipeline/public_records.py --output /tmp/robinhood-records-check collect --sample
.venv/bin/python pipeline/public_records.py --output /tmp/robinhood-records-check validate
```

샘플은 국회 API의 최대 5건 또는 보도자료 첫 페이지입니다. 별도 `*-sample.json` 포인터에 저장하고 전체 수집본을 덮어쓰지 않습니다. 보도자료 기본 범위는 실행일 기준 최근 30일이며, 전체 과거 보도자료라는 뜻은 아닙니다. `--since`·`--until`은 보도자료에만 적용됩니다. API 자료는 지정한 대수의 응답 전체를 조회합니다.

기존 수집기 네 종류도 공통 명령에서 실행합니다. 파일 수집 단계이며 파싱·정규화·DB 발행은 기존 파이프라인의 별도 단계입니다. `--term`, 기간 필터, 샘플 모드는 이 명령에 적용하지 않습니다.

```bash
.venv/bin/python pipeline/public_records.py refresh-existing --source political-funds --source assets --plan
.venv/bin/python pipeline/public_records.py refresh-existing --source political-funds --source assets
.venv/bin/python pipeline/public_records.py refresh-existing --source assembly --source votes --timeout 14400
```

기존 수집기의 완료 상태는 `execution=completed`, `coverage=not_assessed`로 구분합니다. 최신성은 원래 manifest와 보고기간을 확인해야 합니다. 재산 수집기는 최신 정기공개만 받고 수시공개를 처리하지 않습니다. 표결 최초 수집은 오래 걸릴 수 있고 이미 받은 의안은 이어받습니다. 기존 방식의 서비스 갱신·DB 발행은 [설치 안내](INSTALL.md#데이터-준비와-최초-적재)를 따릅니다.

## 파일과 검증

```text
data/public-records/
  snapshots/<source>/<run-id>/rows.jsonl
  snapshots/<source>/<run-id>/manifest.json
  latest/<source>-<term-or-all>.json
  latest/<source>-<term-or-all>-sample.json
  evidence/<sha256>
  last-run.json
```

- 각 수집본은 별도 디렉터리에 보존하고 성공한 경우에만 최신 포인터를 교체합니다. API 오류·필수 필드 누락·다른 대수·전체 건수 변동·중복 페이지·부분 응답은 실패합니다. 이전 자료가 있는데 새 결과가 비면 기본으로 실패합니다. 공식 삭제 등 정당한 빈 결과를 확인한 경우에만 `--allow-empty`를 사용합니다.
- manifest의 `collected_at`은 수집 시각, `source_date_min/max`는 제공된 날짜 필드의 범위입니다. 날짜는 ISO 형식으로 통일하고 `dated_rows`·`undated_rows`로 날짜 누락을 구분합니다. `source_year_min/max`는 별도로 제공된 연도 필드의 범위입니다. 연구용역은 2026년 보고서에 등록일이 비어 있을 수 있어 등록일 최댓값만으로 최신 보고연도를 판단하지 않습니다. 국외활동의 비정형 일정이나 빈 등록일을 수집일로 채우지 않습니다. 보도자료 검색 기간은 `params`에 별도로 기록합니다.
- API의 `advertised_total`, 페이지별 건수·응답 SHA-256, 저장 행의 SHA-256을 기록합니다. 인증키와 원문 HTTP 응답은 저장하지 않고, 허용한 공개 필드만 저장합니다. API 응답 해시는 기록하지만 원문 응답 바이트를 보관한 것으로 간주하지 않습니다.
- `complete`는 해당 API·대수·수집 시점의 응답을 모두 받았다는 뜻입니다. 기관의 미공개 자료까지 포괄한다는 뜻은 아닙니다. `sample`, `date_window`, `reviewed`는 각각 샘플·지정 보도일 범위·원문 대조 입력을 뜻합니다.
- 자동 수집 행은 `identity_status=unlinked`, `member_id=null`입니다. 복수 참가자 문자열이나 의원 이름만으로 공식 인물을 자동 연결하지 않습니다. `validate`는 최신 포인터가 가리키는 행 수·해시·중복 ID·근거 파일 해시를 확인합니다.

## 원문 대조 입력

입력 양식은 CLI에서 생성합니다. 양식의 빈 값과 `false`는 원문 확인 후 채웁니다. 입력 JSON은 Git에서 제외된 `data/`나 임시 디렉터리에 저장합니다.

```bash
.venv/bin/python pipeline/public_records.py review-template --source election-disclosures > /tmp/election-review.json
.venv/bin/python pipeline/public_records.py review-template --source court-cases > /tmp/court-review.json
.venv/bin/python pipeline/public_records.py review-template --source attendance > /tmp/attendance-review.json
.venv/bin/python pipeline/public_records.py import-reviewed /tmp/court-review.json
.venv/bin/python pipeline/public_records.py validate
```

한 번의 입력은 같은 출처의 1~500개 레코드입니다. 다음 공통 필드가 필요합니다.

| 필드 | 내용 |
|---|---|
| `member` | 공식 `mona_cd`, 의원명, 대수, 지역구. 동명이인은 이름만으로 연결하지 않음 |
| `as_of` | 자료가 설명하는 기준일 `YYYY-MM-DD`. 파일 다운로드 날짜와 구분 |
| `evidence` | 공식 HTTPS URL, 입력 JSON 기준 로컬 원문 파일 경로, 쪽·문단 등 위치 |
| `review` | 검증자, 시간대를 포함한 ISO 검증 시각, 인물 연결 근거, 동일성·내용 확인 여부 |
| `facts` | 출처별 양식의 사실 필드. 연락처·정확한 거주지 등 임의 필드는 허용하지 않음 |

원문 파일은 SHA-256 이름으로 `evidence/`에 보관합니다. 검증 코드는 형식·공식 도메인·해시·확인 여부를 검사하지만, 원문을 실제로 읽었는지나 입력한 주장이 참인지를 대신 판정하지 않습니다. 에이전트도 문서를 열어 확인한 뒤에만 확인값을 설정합니다.

입력은 의원과 선거·법원 사건·회의 식별자로 병합합니다. 다른 의원의 기존 자료는 유지하며 같은 사건은 새 기준일과 검증 시각의 기록으로 갱신합니다. 이전 수집본은 보존하고 이전 기준일로 최신 상태를 덮어쓰는 입력은 거절합니다.

### 선거공보·전과

[선관위 도서관 후보자선전물](https://library.nec.go.kr/neweps/3/1/paper.do)과 [국회도서관 제22대 선거공보 소장자료 예시](https://dl.nanet.go.kr/detail/NONB12025000019284)를 원문 탐색에 사용합니다. 모든 현직 의원의 원문이 확보되었다고 가정하지 않습니다. 2024년 총선과 이후 재보궐선거는 각 선거의 후보자 자료로 확인합니다.

`election_id`, `disclosure_scope`, 전과 항목별 죄명·형량·확정일을 입력합니다. `no-disclosed-convictions`는 해당 신고 범위에 기록이 없다는 확인이며 전체 범죄경력이 없다는 뜻이 아닙니다. 자료가 없거나 읽지 못했으면 이 상태로 입력하지 않습니다. 후보자 소명과 확인된 사면·복권 설명은 별도 필드로 보존합니다.

확인한 [공직선거법 제49조](https://law.go.kr/lsLawLinkInfo.do?chrClsCd=010202&lsJoLnkSeq=1000238672)의 신고 범위는 벌금 100만원 이상의 형이며 실효된 형도 포함합니다. 법령이 바뀌면 범위와 스키마를 재검토합니다. [선관위 답변](https://www.nec.go.kr/site/nec/law/qnaView.do?bcIdx=39591&cbIdx=1245)은 등록 내용 그대로의 보관·공유와 선관위 자체의 선거 후 공개 제한을 구분하며, 개인정보보호법 등은 별개로 설명합니다. 공보 이미지 전체의 재사용은 도서관의 저작권 안내를 확인합니다.

### 법원 사건

[판결서 인터넷 열람 안내](https://sladmin.scourt.go.kr/common/wcd/wcd_desc.jsp)대로 공개 판결서에는 비실명 처리가 있습니다. 익명 피고인을 이름이나 정황으로 추측해 의원에 연결하지 않습니다. 법원·사건번호·동일성 근거를 확인한 자료만 입력하며, 기사 제목만으로 입력하지 않습니다.

`on-trial`, `conviction-not-final`, `conviction-final`, `acquitted-not-final`, `acquitted-final`, `case-dismissed`, `reversed`, `remanded`를 구분합니다. 유죄판결에는 죄명·형량·판결일, 확정판결에는 `finality_basis`가 필요합니다. 무죄·파기·환송·사면 등 후속 확인 결과도 같은 사건의 최신 상태에 반영합니다. 수사·기소 전용 자동 수집기는 포함하지 않습니다.

### 회의 출석

회의록의 회의 식별자·회의일·위원회와 출석 명단을 대조합니다. 상태는 `present`, `absent`, `leave`, `official-trip`, `unknown`입니다. 표결이 없거나 발언이 없는 것을 결석으로 바꾸지 않습니다.

## 유지보수

API 서비스 코드·필드는 공식 메타데이터 `https://open.assembly.go.kr/portal/data/openapi/selectOpenApiMeta.do?infId=<dataset_id>&infSeq=2`에서 확인할 수 있습니다. `dataset_id`는 기계 판독 목록에 있습니다. 보도자료는 국회도서관 검색 페이지의 목록 메타데이터를 읽고 본문·첨부를 일괄 복제하지 않습니다. 구조 변경 시 파서를 수정하고 아래 검증을 실행합니다.

```bash
.venv/bin/python -m pytest -q tests/test_public_records.py
.venv/bin/python pipeline/public_records.py --output /tmp/robinhood-records-check collect --sample
.venv/bin/python pipeline/public_records.py --output /tmp/robinhood-records-check validate
```

-- 국회의원 공개기록(겸직·국외활동·연구용역·보도자료·원문 확인 기록) 전용 엔티티 테이블.
CREATE TABLE IF NOT EXISTS legislator_records (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id),
    category TEXT NOT NULL,
    term TEXT,
    record_date TEXT,
    title TEXT NOT NULL,
    summary TEXT,
    status TEXT,
    url TEXT,
    source_name TEXT NOT NULL,
    identity_basis TEXT NOT NULL,
    as_of TEXT,
    details JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS legislator_records_subject_cat
    ON legislator_records(subject_id, category, record_date DESC);

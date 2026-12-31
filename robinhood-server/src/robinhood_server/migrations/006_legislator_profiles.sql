-- 국회의원 공식 인적·프로필 엔티티를 대용량 의정활동(extras.activity)과 분리해 저장한다.
CREATE TABLE IF NOT EXISTS legislator_profiles (
    subject_id TEXT PRIMARY KEY REFERENCES subjects(id),
    mona_code TEXT,
    name TEXT NOT NULL,
    hanja_name TEXT,
    party TEXT,
    district TEXT,
    election_type TEXT,
    main_committee TEXT,
    committees TEXT,
    reelection TEXT,
    units TEXT,
    job_role TEXT,
    homepage TEXT,
    sns JSONB NOT NULL DEFAULT '{}'::jsonb,
    photo_url TEXT,
    is_current SMALLINT NOT NULL DEFAULT 1,
    as_of TEXT
);
CREATE INDEX IF NOT EXISTS legislator_profiles_mona_code
    ON legislator_profiles(mona_code);

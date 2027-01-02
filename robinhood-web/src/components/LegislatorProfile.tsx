import { useEffect, useState } from "react";
import { Empty, External, Notice, Panel, Section } from "./ui";
import type {
  LegislatorProfile,
  LegislatorRecord,
  LegislatorRecordsResponse,
  NewsItem,
  NewsResponse,
  Profile as ProfileData,
} from "../types";

export function formatPublishedAt(value?: string | null) {
  if (!value) return "날짜 미기재";
  return value.slice(0, 16).replace("T", " ");
}

function avatarInitials(name: string) {
  const clean = name.replace(/\s*\([^)]*\)\s*$/, "").trim();
  return clean.slice(0, 2) || "의원";
}

const SNS_LABELS: [keyof NonNullable<LegislatorProfile["sns"]>, string][] = [
  ["youtube", "유튜브"],
  ["facebook", "페이스북"],
  ["twitter", "X"],
  ["blog", "블로그"],
];

const RECORD_CATEGORIES: { key: string; label: string }[] = [
  { key: "press_releases", label: "보도자료" },
  { key: "side_jobs", label: "겸직 결정" },
  { key: "trips", label: "국외활동" },
  { key: "research", label: "연구용역" },
  { key: "election_disclosures", label: "선거공보" },
  { key: "court_cases", label: "법원 사건" },
  { key: "attendance", label: "회의 출석" },
];

const RECORD_CATEGORY_LABEL = Object.fromEntries(
  RECORD_CATEGORIES.map((item) => [item.key, item.label]),
);

const IDENTITY_BASIS_LABEL: Record<string, string> = {
  verified_mona_code: "원문 확인 연결",
  unique_term_name: "대수 내 단독 동명 연결",
  unique_office_name: "의원실 명칭 연결",
};

export function LegislatorHeader({ data }: { data: ProfileData }) {
  const legislator: LegislatorProfile | null | undefined = data.legislator;
  const photoUrl = legislator?.photoUrl || null;
  const [photoFailed, setPhotoFailed] = useState(false);

  useEffect(() => {
    setPhotoFailed(false);
  }, [data.subject.id, photoUrl]);

  const displayParty = legislator?.party || data.subject.party;
  const displayDistrict = legislator?.district || data.subject.district;
  const partyDiffers =
    Boolean(legislator?.party) &&
    Boolean(data.subject.party) &&
    legislator?.party !== data.subject.party;

  const badges = [
    legislator?.isCurrent === true
      ? "현직"
      : legislator?.isCurrent === false
        ? "역대 의원"
        : null,
    displayParty,
    displayDistrict,
    legislator?.electionType,
    legislator?.reelection,
  ].filter(Boolean) as string[];

  const profileRows: [string, string][] = [
    ["소속 위원회", legislator?.committees || ""],
    ["위원회 직책", legislator?.jobRole || ""],
    ["역대 당선", legislator?.units || ""],
  ].filter((row): row is [string, string] => Boolean(row[1]));

  const channelLinks: { label: string; url: string }[] = [];
  if (legislator?.homepage) {
    const raw = legislator.homepage.trim();
    const normalized = /^https?:\/\//i.test(raw) ? raw : "https://" + raw;
    channelLinks.push({ label: "홈페이지", url: normalized });
  }
  if (legislator?.sns) {
    for (const [key, label] of SNS_LABELS) {
      const url = legislator.sns[key];
      if (url) channelLinks.push({ label, url });
    }
  }

  return (
    <header className="page-header profile-hero">
      <div className="profile-portrait" aria-hidden={photoFailed || !photoUrl}>
        {photoUrl && !photoFailed ? (
          <img
            src={photoUrl}
            alt={data.subject.name + " 국회의원 공식 프로필 사진"}
            loading="lazy"
            onError={() => setPhotoFailed(true)}
          />
        ) : (
          <span className="profile-initials">
            {avatarInitials(data.subject.name)}
          </span>
        )}
      </div>
      <div className="profile-hero-body">
        <div className="eyebrow">나랏일보고서 / 의원 프로필</div>
        <div className="profile-title-row">
          <h1>{data.subject.name}</h1>
          {legislator?.hanjaName && (
            <span className="profile-hanja">{legislator.hanjaName}</span>
          )}
        </div>
        {badges.length > 0 && (
          <div className="profile-badges">
            {badges.map((badge, index) => (
              <span
                key={badge + "-" + index}
                className={
                  "profile-badge" + (index === 0 ? " profile-badge-strong" : "")
                }
              >
                {badge}
              </span>
            ))}
          </div>
        )}
        {(profileRows.length > 0 || channelLinks.length > 0) && (
          <dl className="profile-meta-grid">
            {profileRows.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
            {channelLinks.length > 0 && (
              <div>
                <dt>공식 채널</dt>
                <dd className="profile-channels">
                  {channelLinks.map((ch) => (
                    <External key={ch.label + ch.url} url={ch.url}>
                      {ch.label}
                    </External>
                  ))}
                </dd>
              </div>
            )}
          </dl>
        )}
        {partyDiffers && (
          <p className="caption">
            선택 보고분({data.scope.label}) 기준 정당은 {data.subject.party}
            이며,{" "}
            {legislator?.isCurrent === false
              ? "열린국회정보 기준"
              : "현직 기준 최신"}{" "}
            정당은 {legislator?.party}입니다.
          </p>
        )}
        {legislator && (
          <p className="caption">
            프로필·사진·SNS 출처: 대한민국 국회 열린국회정보
            {legislator.asOf
              ? " · " + legislator.asOf.slice(0, 10) + " 수집"
              : ""}
          </p>
        )}
      </div>
    </header>
  );
}

function NewsList({
  items,
  showSummary = false,
}: {
  items: NewsItem[];
  showSummary?: boolean;
}) {
  return (
    <ul className="news-list">
      {items.map((item) => (
        <li key={item.link} className="news-item">
          <div className="news-item-head">
            <External url={item.link}>{item.title}</External>
          </div>
          <div className="news-item-meta">
            {item.publisher && <span>{item.publisher}</span>}
            <span>{formatPublishedAt(item.publishedAt)}</span>
          </div>
          {showSummary && item.summary && (
            <p className="news-item-summary">{item.summary}</p>
          )}
        </li>
      ))}
    </ul>
  );
}

type ResourceBox<T> = {
  data?: T;
  error: string;
  loading: boolean;
  retry: () => void;
};

export function LegislatorNewsPreview({
  news,
  onOpenTab,
}: {
  news: ResourceBox<NewsResponse>;
  onOpenTab: () => void;
}) {
  const data = news.data;
  return (
    <Panel
      title="관련 최신 뉴스"
      description={
        data?.status === "ok"
          ? data.sourceLabel + " · 공식 공개자료와 별도의 외부 검색 결과"
          : "공식 공개자료와 별도의 외부 검색 결과"
      }
      className="news-panel"
    >
      {news.loading ? (
        <p className="caption">최신 기사를 불러오는 중입니다.</p>
      ) : data?.status === "ok" && data.items.length > 0 ? (
        <>
          <NewsList items={data.items.slice(0, 5)} />
          <div className="news-panel-footer">
            <p className="caption">{data.disclaimer}</p>
            <button className="button-link" onClick={onOpenTab}>
              뉴스 더 보기 →
            </button>
          </div>
        </>
      ) : (
        <Empty>
          {news.error ||
            (data?.status === "unavailable"
              ? "외부 뉴스 검색에 일시적으로 연결하지 못했습니다."
              : "표시할 관련 최신 기사가 없습니다.")}
        </Empty>
      )}
    </Panel>
  );
}

export function LegislatorNewsTab({
  news,
}: {
  news: ResourceBox<NewsResponse>;
}) {
  const data = news.data;
  return (
    <Section
      title="관련 최신 뉴스"
      description={
        data?.status === "ok"
          ? [
              data.sourceLabel,
              data.query ? "검색어: " + data.query : "",
              data.fetchedAt ? formatPublishedAt(data.fetchedAt) + " 조회" : "",
            ]
              .filter(Boolean)
              .join(" · ")
          : "외부 뉴스 검색 결과"
      }
    >
      <Notice>
        {data?.disclaimer ||
          "외부 뉴스 검색 결과이며 본 사이트의 공식 검증·편집 자료가 아닙니다. 동명이인이나 무관한 기사가 포함될 수 있습니다."}
      </Notice>
      {news.loading ? (
        <Panel>
          <p className="caption">최신 기사를 불러오는 중입니다.</p>
        </Panel>
      ) : news.error ? (
        <Panel>
          <Empty>{news.error}</Empty>
          <button className="button-link" onClick={news.retry}>
            다시 불러오기
          </button>
        </Panel>
      ) : data?.status === "ok" && data.items.length > 0 ? (
        <Panel>
          <NewsList items={data.items} showSummary />
        </Panel>
      ) : (
        <Empty>
          {data?.status === "unavailable"
            ? "외부 뉴스 검색에 일시적으로 연결하지 못했습니다. 잠시 후 다시 확인해 주세요."
            : "조건에 맞는 최근 기사를 찾지 못했습니다."}
        </Empty>
      )}
    </Section>
  );
}

export function LegislatorRecordsTab({
  records,
  selectedCategory,
  onSelectCategory,
}: {
  records: ResourceBox<LegislatorRecordsResponse>;
  selectedCategory: string;
  onSelectCategory: (category: string) => void;
}) {
  const data = records.data;
  const counts = data?.counts || {};
  const availableCategories = RECORD_CATEGORIES.filter(
    (c) => (counts[c.key] || 0) > 0,
  );
  const visibleItems: LegislatorRecord[] = data?.items || [];

  return (
    <Section
      title="공식 공개기록"
      description="열린국회정보·국회도서관의 보도자료, 겸직 결정, 직무상 국외활동, 소규모 연구용역"
    >
      <Notice>
        공개된 메타데이터와 원문 링크를 그대로 표시합니다. 보도자료는 의원실
        발표이며, 겸직·국외활동·연구용역 기록만으로 위법성이나 현재 유지 여부를
        판단하지 않습니다. 동명이인 오연결을 막기 위해 복수 참가자나 동명이인
        항목은 자동 연결에서 제외합니다.
      </Notice>
      {availableCategories.length > 0 && (
        <div
          className="record-filter-row"
          role="group"
          aria-label="공개기록 분류"
        >
          <button
            type="button"
            aria-pressed={!selectedCategory}
            className={
              "record-filter-chip" + (!selectedCategory ? " selected" : "")
            }
            onClick={() => onSelectCategory("")}
          >
            전체 ({data?.total || 0})
          </button>
          {availableCategories.map((cat) => (
            <button
              key={cat.key}
              type="button"
              aria-pressed={selectedCategory === cat.key}
              className={
                "record-filter-chip" +
                (selectedCategory === cat.key ? " selected" : "")
              }
              onClick={() => onSelectCategory(cat.key)}
            >
              {cat.label} ({counts[cat.key]})
            </button>
          ))}
        </div>
      )}
      {records.loading ? (
        <Panel>
          <p className="caption">공개기록을 불러오는 중입니다.</p>
        </Panel>
      ) : records.error ? (
        <Panel>
          <Empty>{records.error}</Empty>
          <button className="button-link" onClick={records.retry}>
            다시 불러오기
          </button>
        </Panel>
      ) : visibleItems.length > 0 ? (
        <Panel>
          <ul className="news-list">
            {visibleItems.map((item) => (
              <li key={item.id} className="news-item">
                <div className="record-item-badges">
                  <span className="profile-badge">
                    {RECORD_CATEGORY_LABEL[item.category] || item.category}
                  </span>
                  {item.status && (
                    <span className="profile-badge">{item.status}</span>
                  )}
                  <span className="caption">
                    {IDENTITY_BASIS_LABEL[item.identityBasis] ||
                      item.identityBasis}
                  </span>
                </div>
                <div className="news-item-head">
                  {item.url ? (
                    <External url={item.url}>{item.title}</External>
                  ) : (
                    <strong>{item.title}</strong>
                  )}
                </div>
                <div className="news-item-meta">
                  <span>{item.date || "일자 미기재"}</span>
                  {item.term && <span>{item.term}</span>}
                  <span>{item.sourceName}</span>
                </div>
                {item.summary && (
                  <p className="news-item-summary">{item.summary}</p>
                )}
              </li>
            ))}
          </ul>
        </Panel>
      ) : (
        <Empty>
          {selectedCategory
            ? "선택한 분류에 연결된 공개기록이 없습니다."
            : "현재 이 의원에 연결된 공개기록이 없습니다."}
        </Empty>
      )}
    </Section>
  );
}

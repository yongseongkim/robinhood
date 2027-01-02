import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ArrowRight, Search as SearchIcon } from "lucide-react";
import { query, useMeta, useResource } from "../api";
import { changeFilters, href, Link, useLocation } from "../router";
import { count, shortWon, won } from "../format";
import {
  ButtonLink,
  Empty,
  PageHeader,
  Pagination,
  Panel,
  ResourceState,
  Select,
  SourceNote,
} from "../components/ui";
import { FindingCard } from "./Findings";
import type {
  Finding,
  Places as PlacesData,
  Roster,
  Sources as SourcesData,
  TransactionPage,
} from "../types";

const POPULAR_KEYWORDS = [
  "호텔",
  "출장",
  "주유",
  "축기",
  "간담회",
  "현수막",
  "용역",
  "반환",
];

type SearchMode = "transactions" | "places" | "findings" | "members";

export function Search() {
  const meta = useMeta();
  const { params } = useLocation();
  const q = params.get("q") || "";
  const explicitMode = params.get("mode") as SearchMode | null;
  const funding = params.get("fundingType") || "POLITICAL_FUND";
  const isPolitical = funding === "POLITICAL_FUND";
  const report = params.get("report") || meta.reports[0]?.id || "";
  const councilYears = meta.councilYears?.length
    ? meta.councilYears.map(String)
    : ["2024", "2023"];
  const year = params.get("year") || councilYears[0] || "2024";
  const page = Number(params.get("page")) || 1;
  const [draft, setDraft] = useState(q);

  useEffect(() => {
    setDraft(q);
  }, [q]);

  const txParams = isPolitical
    ? {
        fundingType: funding,
        report,
        q,
        page: !explicitMode || explicitMode === "transactions" ? page : 1,
        pageSize: 12,
      }
    : {
        fundingType: funding,
        start: `${year}-01-01`,
        end: `${year}-12-31`,
        q,
        page: !explicitMode || explicitMode === "transactions" ? page : 1,
        pageSize: 12,
      };

  // 장소 집계 API는 정치자금과 의회운영업무추진비만 지원하므로 그 외 의회 재원은 업무추진비 기준으로 조회한다.
  const placeFunding =
    funding === "POLITICAL_FUND" || funding === "COUNCIL_OPERATION"
      ? funding
      : "COUNCIL_OPERATION";

  const txRes = useResource<TransactionPage>("transactions?" + query(txParams));
  const placeRes = useResource<PlacesData>(
    "places?" +
      query({
        fundingType: placeFunding,
        start: isPolitical ? undefined : `${year}-01-01`,
        end: isPolitical ? undefined : `${year}-12-31`,
        q,
        page: explicitMode === "places" ? page : 1,
        pageSize: 10,
      }),
  );
  const findingRes = useResource<{
    rows: Finding[];
    total: number;
    page: number;
    pageSize: number;
  }>(
    "findings?" +
      query({
        fundingType: funding,
        q,
        page: explicitMode === "findings" ? page : 1,
        pageSize: 10,
      }),
  );
  const rosterRes = useResource<Roster>(
    "roster?" + query({ q: q || undefined }),
  );

  // URL에 탭이 명시되지 않은 통합 검색에서는 의원 실명 일치 → 거래 → 장소 → 포착 → 의원 순으로 실제 결과가 있는 탭을 연다.
  const mode: SearchMode =
    explicitMode ||
    (!q
      ? "transactions"
      : rosterRes.data?.rows.some((m) => m.name === q)
        ? "members"
        : (txRes.data?.total || 0) > 0
          ? "transactions"
          : (placeRes.data?.total || 0) > 0
            ? "places"
            : (findingRes.data?.total || 0) > 0
              ? "findings"
              : (rosterRes.data?.total || 0) > 0
                ? "members"
                : "transactions");

  const sourcesRes = useResource<SourcesData>(
    mode === "findings" ? "sources" : null,
  );
  const rulesById = Object.fromEntries(
    (sourcesRes.data?.rules || []).map((r) => [r.id, r]),
  );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    changeFilters({ q: draft.trim(), mode: "", page: "" });
  };

  const toggleFunding = (forceTransactions = false) => {
    const nextMode =
      forceTransactions || mode === "members" ? "transactions" : mode;
    if (isPolitical) {
      changeFilters({
        fundingType: "COUNCIL_OPERATION",
        mode: nextMode,
        report: "",
        year: councilYears[0] || "2024",
        page: "",
      });
    } else {
      changeFilters({
        fundingType: "POLITICAL_FUND",
        mode: nextMode,
        report: meta.reports[0]?.id || "",
        year: "",
        page: "",
      });
    }
  };

  const scope = txRes.data?.scope;
  const fundingLabel = meta.fundingTypes[funding]?.label || funding;

  return (
    <div className="page stack">
      <PageHeader
        title={q ? `"${q}" 검색 결과` : "목적별 통합 검색"}
        context="목적별 통합 검색"
        description="의원·동네·가게뿐 아니라 개별 거래 내역 키워드와 포착 기록까지 재원을 분리해 확인합니다."
      />

      <div className="search-controls-panel">
        <form className="search-query-row" role="search" onSubmit={submit}>
          <div className="search-query-box">
            <SearchIcon size={17} aria-hidden="true" />
            <input
              aria-label="검색어"
              placeholder="의원 이름, 동네, 가게명 또는 지출 키워드 (예: 호텔, 주유, 간담회)"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
            />
            {draft && (
              <button
                type="button"
                className="search-clear-btn"
                onClick={() => {
                  setDraft("");
                  changeFilters({ q: "", page: "" });
                }}
              >
                지우기 ×
              </button>
            )}
          </div>
          <Select
            label="검색 재원"
            value={funding}
            options={Object.entries(meta.fundingTypes).map(([value, f]) => ({
              value,
              label: "재원: " + f.label,
            }))}
            onChange={(nextFunding) =>
              changeFilters({
                fundingType: nextFunding,
                mode: mode === "members" ? "transactions" : mode,
                report:
                  nextFunding === "POLITICAL_FUND"
                    ? meta.reports[0]?.id || ""
                    : "",
                year: nextFunding === "POLITICAL_FUND" ? "" : year,
                page: "",
              })
            }
          />
          {isPolitical ? (
            <Select
              label="정치자금 보고서"
              value={report}
              options={meta.reports.map((r) => ({
                value: r.id,
                label: r.year + "년 " + r.assembly + " 보고분",
              }))}
              onChange={(nextReport) =>
                changeFilters({ report: nextReport, page: "" })
              }
            />
          ) : (
            <Select
              label="집계 연도"
              value={year}
              options={councilYears.map((y) => ({
                value: y,
                label: y + "년",
              }))}
              onChange={(nextYear) =>
                changeFilters({ year: nextYear, page: "" })
              }
            />
          )}
          <button type="submit" className="intent-submit">
            검색 적용
          </button>
        </form>

        <div className="purpose-tabs" role="tablist" aria-label="검색 목적">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "transactions"}
            className={mode === "transactions" ? "selected" : ""}
            onClick={() => changeFilters({ mode: "transactions", page: "" })}
          >
            개별 거래 키워드 ({count(txRes.data?.total)}건)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "places"}
            className={mode === "places" ? "selected" : ""}
            onClick={() => changeFilters({ mode: "places", page: "" })}
          >
            연결된 장소·가게 ({count(placeRes.data?.total)}곳)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "findings"}
            className={mode === "findings" ? "selected" : ""}
            onClick={() => changeFilters({ mode: "findings", page: "" })}
          >
            포착·이슈 기록 ({count(findingRes.data?.total)}건)
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "members"}
            className={mode === "members" ? "selected" : ""}
            onClick={() => changeFilters({ mode: "members", page: "" })}
          >
            의원·지역구 ({count(rosterRes.data?.total)}명)
          </button>
          <button
            type="button"
            className="switch-funding"
            onClick={() => toggleFunding(false)}
          >
            {isPolitical
              ? "지방의회 업무추진비로 전환 →"
              : "정치자금 보고분으로 전환 →"}
          </button>
        </div>
      </div>

      <div className="scope-bar">
        {mode === "members" ? (
          <div>
            <span className="inline-badge blue-solid">현직 의원 명부</span>
            <span>
              열린국회정보 현직 명부 기준
              {rosterRes.data?.asOf
                ? ` (${rosterRes.data.asOf.slice(0, 10)} 확인)`
                : ""}
            </span>
            <span className="fund-label">
              재원·연도 필터와 별개로 이름·선거구 대조
            </span>
          </div>
        ) : (
          <div>
            <span className="inline-badge blue-solid">단일 재원 집계</span>
            <span>
              {scope
                ? `${scope.label} (${scope.start} – ${scope.end})`
                : fundingLabel}
            </span>
            <span className="fund-label">
              다른 재원과 합산하지 않음 · 취소·반환 음수 건 별도 표기
            </span>
          </div>
        )}
      </div>

      <div className="search-columns">
        <div className="stack">
          {mode === "transactions" &&
            (!txRes.data ? (
              <ResourceState {...txRes} />
            ) : (
              <>
                <div className="section-heading">
                  <h2>
                    개별 거래 내역
                    {q ? ` · “${q}” 포함` : ""} {count(txRes.data.total)}건
                  </h2>
                  <p className="caption">
                    각 카드는 거래 1건이며 클릭 시 원문 출처와 행 번호를 확인할
                    수 있습니다.
                  </p>
                </div>
                {txRes.data.rows.length ? (
                  <div className="tx-card-list">
                    {txRes.data.rows.map((t) => (
                      <article className="tx-result-card" key={t.id}>
                        <div className="tx-result-top">
                          <div className="tx-result-meta">
                            <span className="numeric caption">{t.date}</span>
                            <Link
                              className="tx-result-subject"
                              href={href(
                                "/members/" + encodeURIComponent(t.subjectId),
                                isPolitical
                                  ? { report: t.docId }
                                  : {
                                      fundingType: t.fundingType,
                                      year: t.date.slice(0, 4),
                                    },
                              )}
                            >
                              {t.subjectName}
                            </Link>
                            {t.category && (
                              <span className="inline-badge blue">
                                {t.category.replaceAll("_", " · ")}
                              </span>
                            )}
                          </div>
                          <span
                            className={
                              "tx-result-amount numeric" +
                              (t.amount < 0 ? " negative" : "")
                            }
                          >
                            {t.amount < 0 && (
                              <span className="inline-badge amber">
                                취소·반환
                              </span>
                            )}
                            {won(t.amount)}
                          </span>
                        </div>
                        <p className="tx-result-desc">
                          {t.description || "집행 목적 미기재"}
                        </p>
                        <div className="tx-result-bottom">
                          <span>
                            거래처:{" "}
                            {t.merchantId ? (
                              <Link
                                href={href("/places/" + t.merchantId, {
                                  fundingType: t.fundingType,
                                  mealOnly: "false",
                                  report: scope?.reportId,
                                  start: scope?.start,
                                  end: scope?.end,
                                })}
                              >
                                {t.payee}
                              </Link>
                            ) : (
                              t.payee || "미기재"
                            )}
                            {t.payeeRegion ? ` · ${t.payeeRegion}` : ""}
                            {t.quality.ocr ? " · OCR 정제 자료" : ""}
                          </span>
                          <Link
                            className="text-link"
                            href={"/transactions/" + encodeURIComponent(t.id)}
                          >
                            거래 상세 · 원문 행 확인 <ArrowRight size={12} />
                          </Link>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : (
                  <Empty>
                    선택한 재원·기간에 해당 키워드가 포함된 거래가 없습니다.
                    다른 재원이나 상단 탭(장소·의원)을 확인해 보세요.
                  </Empty>
                )}
                <Pagination
                  page={txRes.data.page}
                  pageSize={txRes.data.pageSize}
                  total={txRes.data.total}
                  onChange={(nextPage) => changeFilters({ page: nextPage })}
                />
              </>
            ))}

          {mode === "places" &&
            (!placeRes.data ? (
              <ResourceState {...placeRes} />
            ) : (
              <>
                <div className="section-heading">
                  <h2>연결된 장소·가게 {count(placeRes.data.total)}곳</h2>
                  <p className="caption">
                    {placeFunding === funding
                      ? "공개된 식사 기록 기준 거래처입니다."
                      : "장소 집계는 정치자금과 의회운영업무추진비 기준으로 제공됩니다."}
                  </p>
                </div>
                {placeRes.data.rows.length ? (
                  <div className="tx-card-list">
                    {placeRes.data.rows.map((p) => (
                      <article className="tx-result-card" key={p.id}>
                        <div className="tx-result-top">
                          <div className="tx-result-meta">
                            <Link
                              className="tx-result-subject"
                              href={href("/places/" + p.id, {
                                fundingType: placeRes.data?.scope.fundingType,
                                start: placeRes.data?.scope.start,
                                end: placeRes.data?.scope.end,
                              })}
                            >
                              {p.name}
                            </Link>
                            <span className="inline-badge green">
                              {p.region || "지역 미기재"}
                            </span>
                          </div>
                          <span className="tx-result-amount numeric">
                            {count(p.payments)}건 · {shortWon(p.amount)}
                          </span>
                        </div>
                        <div className="tx-result-bottom">
                          <span>
                            {count(p.payerCount)}명 명의 보고서에 등장
                          </span>
                          <Link
                            className="text-link"
                            href={href("/places/" + p.id, {
                              fundingType: placeRes.data?.scope.fundingType,
                              start: placeRes.data?.scope.start,
                              end: placeRes.data?.scope.end,
                            })}
                          >
                            장소 상세 보기 <ArrowRight size={12} />
                          </Link>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : (
                  <Empty>조건에 맞는 장소 기록이 없습니다.</Empty>
                )}
                <Pagination
                  page={placeRes.data.page}
                  pageSize={placeRes.data.pageSize}
                  total={placeRes.data.total}
                  onChange={(nextPage) => changeFilters({ page: nextPage })}
                />
              </>
            ))}

          {mode === "findings" &&
            (!findingRes.data ? (
              <ResourceState {...findingRes} />
            ) : (
              <>
                <div className="section-heading">
                  <h2>포착·이슈 기록 {count(findingRes.data.total)}건</h2>
                  <p className="caption">
                    자동 포착은 위반 확정이 아니며 정상 사유와 원문을 함께
                    확인해야 합니다.
                  </p>
                </div>
                {findingRes.data.rows.length ? (
                  <div className="tx-card-list">
                    {findingRes.data.rows.map((f) => (
                      <FindingCard
                        key={f.id}
                        finding={f}
                        rule={rulesById[f.ruleId]}
                        fundingFilter={funding}
                      />
                    ))}
                  </div>
                ) : (
                  <Empty>조건에 맞는 포착 기록이 없습니다.</Empty>
                )}
                <Pagination
                  page={findingRes.data.page}
                  pageSize={findingRes.data.pageSize}
                  total={findingRes.data.total}
                  onChange={(nextPage) => changeFilters({ page: nextPage })}
                />
              </>
            ))}

          {mode === "members" &&
            (!rosterRes.data ? (
              <ResourceState {...rosterRes} />
            ) : (
              <>
                <div className="section-heading">
                  <h2>현직 의원·지역구 {count(rosterRes.data.total)}명</h2>
                  <p className="caption">
                    열린국회정보 현직 명부에서 이름과 선거구로 대조한
                    결과입니다.
                  </p>
                </div>
                {rosterRes.data.rows.length ? (
                  <div className="person-grid">
                    {rosterRes.data.rows.slice(0, 18).map((m) => (
                      <Panel
                        key={m.id}
                        title={m.name}
                        description={[m.district, m.party]
                          .filter(Boolean)
                          .join(" · ")}
                      >
                        <ButtonLink to={"/members/" + m.id}>
                          의원 프로필 보기
                        </ButtonLink>
                      </Panel>
                    ))}
                  </div>
                ) : (
                  <Empty>
                    이름이나 선거구가 일치하는 현직 의원이 없습니다.
                  </Empty>
                )}
              </>
            ))}
        </div>

        <aside className="stack">
          <section className="dark-callout-card">
            <span className="inline-badge lime">목적별 추천 검색어</span>
            <h2>시민들이 자주 찾아보는 지출 키워드</h2>
            <p>
              클릭하면 선택한 재원의 개별 거래 내역에서 해당 단어가 포함된 집행
              목적을 바로 모아 봅니다.
            </p>
            <div className="keyword-chip-grid">
              {POPULAR_KEYWORDS.map((kw) => (
                <button
                  key={kw}
                  type="button"
                  className="keyword-chip"
                  onClick={() =>
                    changeFilters({
                      q: kw,
                      mode: "transactions",
                      page: "",
                    })
                  }
                >
                  {kw}
                </button>
              ))}
            </div>
          </section>

          <Panel title="키워드 검색 시 확인할 점">
            <p className="caption">
              1. 예컨대 “호텔”에는 숙박비뿐 아니라 웨딩홀·호텔 행사장 경조사비,
              정책 간담회 비용, 결제 오류 반환 건이 함께 포함됩니다.
            </p>
            <p className="caption">
              2. 단어가 같더라도 실제 집행 목적과 원문 행 번호를 거래 상세
              화면에서 반드시 확인하세요.
            </p>
            <button
              type="button"
              className="button-link"
              onClick={() => toggleFunding(true)}
            >
              {isPolitical
                ? `지방의회 경비에서 ${q ? `“${q}”` : "키워드"} 검색 →`
                : `정치자금에서 ${q ? `“${q}”` : "키워드"} 검색 →`}
            </button>
          </Panel>
        </aside>
      </div>

      <SourceNote>
        정치자금과 지방의회 경비는 회계 출처가 달라 합산하지 않습니다. 원문
        문서에서 금액·날짜·분류를 직접 대조할 수 있습니다.
      </SourceNote>
    </div>
  );
}

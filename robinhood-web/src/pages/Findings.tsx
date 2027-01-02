import { query, useMeta, useResource } from "../api";
import { changeFilters, Link, useLocation } from "../router";
import { count, won } from "../format";
import {
  ButtonLink,
  Empty,
  Notice,
  Pagination,
  ResourceState,
  SearchForm,
  Select,
  SourceNote,
} from "../components/ui";
import type { Finding, Rule, Sources as SourcesData } from "../types";

export const referenceNames: Record<string, string> = {
  REGULATORY: "법령 기준 대조",
  STATISTICAL: "통계 비교",
  EXACT_MATCH: "반복·중복 패턴",
  KEYWORD: "상호·내용 단어",
  DISCLOSURE: "공개·자료 품질",
};

const PATTERN_PRESETS = [
  { key: "", label: "전체 포착", q: "", funding: "" },
  {
    key: "meal_std",
    label: "A1 · 1인당 식대 초과",
    q: "MEAL_OVER_PER_PERSON_STANDARD",
    funding: "COUNCIL_OPERATION",
  },
  {
    key: "meal_99",
    label: "A1 · 고액 식사 99백분위",
    q: "KA_HIGH_MEAL_AMOUNT",
    funding: "POLITICAL_FUND",
  },
  {
    key: "hours",
    label: "A3 · 심야·주말 집행",
    q: "RESTRICTED_",
    funding: "COUNCIL_OPERATION",
  },
  {
    key: "repeat",
    label: "B3 · 동일 금액 반복",
    q: "RECURRING_SAME_AMOUNT",
    funding: "",
  },
  {
    key: "service",
    label: "C1 · 고액·반복 용역",
    q: "SERVICE",
    funding: "POLITICAL_FUND",
  },
];

function headlineMetric(observed: Record<string, unknown>) {
  const maxRatio =
    typeof observed.maxRatio === "number" ? observed.maxRatio : null;
  const ratioMed =
    typeof observed.ratioToMedian === "number" ? observed.ratioToMedian : null;
  const maxPerPerson =
    typeof observed.maxPerPerson === "number" ? observed.maxPerPerson : null;
  const maxAmount =
    typeof observed.maxAmount === "number" ? observed.maxAmount : null;
  const txCount =
    typeof observed.transactionCount === "number"
      ? observed.transactionCount
      : null;
  if (maxRatio) return "기준 대비 " + maxRatio.toFixed(2) + "배";
  if (ratioMed) return "중앙값 대비 " + ratioMed.toFixed(2) + "배";
  if (maxPerPerson) return "1인당 최대 " + won(maxPerPerson);
  if (maxAmount) return "1건 최대 " + won(maxAmount);
  if (txCount) return "관련 거래 " + count(txCount) + "건";
  return "규칙 대조 포착";
}

function observedSummary(observed: Record<string, unknown>) {
  const parts: string[] = [];
  if (typeof observed.transactionCount === "number")
    parts.push("포착 거래 " + count(observed.transactionCount) + "건");
  if (typeof observed.maxPerPerson === "number")
    parts.push("1인당 최대 " + won(observed.maxPerPerson));
  if (typeof observed.maxAmount === "number")
    parts.push("최대 금액 " + won(observed.maxAmount));
  if (typeof observed.totalAmount === "number")
    parts.push("합계 " + won(observed.totalAmount));
  if (typeof observed.occurrences === "number")
    parts.push("발생 " + count(observed.occurrences) + "회");
  return parts.join(" · ") || "근거 거래에서 세부 수치를 확인합니다.";
}

function inferFundingLabel(
  finding: Finding,
  fundingFilter: string,
  labels: Record<string, { label: string }>,
) {
  if (finding.fundingType && labels[finding.fundingType])
    return labels[finding.fundingType].label;
  if (fundingFilter && labels[fundingFilter])
    return labels[fundingFilter].label;
  if (finding.ruleId.startsWith("KA_") || finding.id.includes("ka"))
    return labels.POLITICAL_FUND?.label || "정치자금";
  return "공개 지출 기록";
}

export function FindingCard({
  finding,
  rule,
  fundingFilter = "",
}: {
  finding: Finding;
  rule?: Rule;
  fundingFilter?: string;
}) {
  const meta = useMeta();
  const refLabel =
    referenceNames[rule?.reference_type || finding.reference.type] ||
    "규칙 대조";
  const badgeCode = (rule?.code || finding.code || "규칙") + " · " + refLabel;
  const fundLabel = inferFundingLabel(
    finding,
    fundingFilter,
    meta.fundingTypes,
  );
  const isPolitical = fundLabel.includes("정치자금");
  const firstTx = finding.evidenceIds[0];
  return (
    <article className="finding-card">
      <div className="finding-card-top">
        <div className="finding-badges">
          <span className="inline-badge lime">{badgeCode}</span>
          <span className={"inline-badge " + (isPolitical ? "blue" : "green")}>
            {fundLabel}
          </span>
        </div>
        <span className="finding-metric numeric">
          {headlineMetric(finding.observed)}
        </span>
      </div>
      <h3>{rule?.name || "추가 확인 표시"}</h3>
      <p className="caption">{observedSummary(finding.observed)}</p>
      <div className="finding-normal-box">
        <strong>대조 기준: {finding.reference.description}</strong>
        <p>
          정상적인 설명일 수 있는 경우:{" "}
          {rule?.normal_cases?.slice(0, 2).join(" · ") ||
            "공식 직무 수행이거나 증빙서류에 사유가 기재된 정상 집행일 수 있습니다."}
        </p>
      </div>
      <div className="finding-card-footer">
        <span className="caption">
          {finding.reviewHistory?.length
            ? "검토 기록 있음"
            : "사람 검토 이력 없음"}{" "}
          · 원문 거래 {count(finding.evidenceIds.length)}건 연결
        </span>
        {firstTx ? (
          <ButtonLink
            primary
            to={"/transactions/" + encodeURIComponent(firstTx)}
          >
            근거 거래 원문 보기
          </ButtonLink>
        ) : (
          <Link className="text-link" href="/sources?tab=methods">
            규칙 기준 보기 →
          </Link>
        )}
      </div>
    </article>
  );
}

export function Findings() {
  const meta = useMeta();
  const { params } = useLocation();
  const presetKey = params.get("preset") || "";
  const activePreset = PATTERN_PRESETS.find((p) => p.key === presetKey);
  const funding =
    params.get("fundingType") ?? (activePreset ? activePreset.funding : "");
  const userQ = params.get("q") || "";
  const effectiveQ = userQ || activePreset?.q || "";
  const subjectId = params.get("subjectId") || "";
  const page = Number(params.get("page")) || 1;

  const sources = useResource<SourcesData>("sources");
  const findings = useResource<{
    rows: Finding[];
    total: number;
    page: number;
    pageSize: number;
  }>(
    "findings?" +
      query({
        subjectId,
        fundingType: funding,
        q: effectiveQ,
        page,
        pageSize: 12,
      }),
  );

  const rules = sources.data?.rules || [];
  const rulesById = Object.fromEntries(rules.map((r) => [r.id, r]));
  const totalFindings = sources.data?.findingCount;

  return (
    <>
      <section className="hero-briefing">
        <div className="hero-inner">
          <div className="hero-top">
            <div className="hero-copy">
              <div className="hero-eyebrow">
                <span className="inline-badge lime">
                  형광펜 포착 · 자동 규칙 대조
                </span>
                <span className="numeric">
                  {count(rules.length || 28)}개 자동 규칙 ·{" "}
                  {count(totalFindings)}건 포착
                </span>
              </div>
              <h1>형광펜 포착 · 한 번 더 볼 지출 기록</h1>
              <p>
                통계 비교와 법령 기준 대조에서 자동으로 걸러진 지출 패턴을
                목적별로 탐색합니다. 모든 카드에 정상 사유와 원문 근거를 함께
                둡니다.
              </p>
            </div>
            <aside className="hero-guardrail">
              <strong>자동 포착 ≠ 법령 위반 확정</strong>
              <p>
                포착 건수로 개인 점수나 위반 순위를 매기지 않습니다. 감사·조사·
                사법 판단과 통계적 이상치를 엄격히 구분합니다.
              </p>
            </aside>
          </div>
        </div>
      </section>

      <div className="page stack">
        <div className="search-controls-panel">
          <div
            className="purpose-tabs"
            role="group"
            aria-label="포착 패턴 분류"
          >
            {PATTERN_PRESETS.map((preset) => (
              <button
                key={preset.key || "all"}
                type="button"
                className={
                  presetKey === preset.key &&
                  !userQ &&
                  (!subjectId || preset.key !== "")
                    ? "selected"
                    : ""
                }
                onClick={() =>
                  changeFilters({
                    preset: preset.key,
                    fundingType: preset.funding,
                    subjectId: preset.key === "" ? "" : subjectId,
                    q: "",
                    page: "",
                  })
                }
              >
                {preset.key === "" && totalFindings
                  ? `${preset.label} (${count(totalFindings)}건)`
                  : preset.label}
              </button>
            ))}
          </div>
          <div className="search-query-row">
            <Select
              label="표시 재원"
              value={funding}
              options={[
                { value: "", label: "재원 · 전체" },
                ...Object.entries(meta.fundingTypes).map(([value, f]) => ({
                  value,
                  label: f.label,
                })),
              ]}
              onChange={(fundingType) =>
                changeFilters({ fundingType, page: "" })
              }
            />
            <SearchForm
              value={userQ}
              placeholder="규칙 코드, 항목 또는 내용 검색"
              onSearch={(q) => changeFilters({ q, preset: "", page: "" })}
            />
            {(presetKey || userQ || funding || subjectId) && (
              <button
                type="button"
                className="chip"
                onClick={() =>
                  changeFilters({
                    preset: "",
                    q: "",
                    fundingType: "",
                    subjectId: "",
                    page: "",
                  })
                }
              >
                필터 초기화 ×
              </button>
            )}
          </div>
        </div>

        {subjectId && findings.data && (
          <Notice>
            선택한 보고 주체의 자동 포착 기록 {count(findings.data.total)}건만
            표시하고 있습니다.{" "}
            <button
              type="button"
              onClick={() => changeFilters({ subjectId: "", page: "" })}
            >
              전체 포착 보기
            </button>
          </Notice>
        )}

        {!findings.data ? (
          <ResourceState {...findings} />
        ) : findings.data.rows.length ? (
          <>
            <div className="findings-grid">
              {findings.data.rows.map((f) => (
                <FindingCard
                  key={f.id}
                  finding={f}
                  rule={rulesById[f.ruleId]}
                  fundingFilter={funding}
                />
              ))}
            </div>
            <Pagination
              page={findings.data.page}
              pageSize={findings.data.pageSize}
              total={findings.data.total}
              onChange={(nextPage) => changeFilters({ page: nextPage })}
            />
          </>
        ) : (
          <Empty>
            선택한 조건에 맞는 포착 기록이 없습니다. 재원이나 패턴 분류를 바꿔
            주세요.
          </Empty>
        )}

        <SourceNote>
          자동 포착은 원문을 한 번 더 확인할 이유를 뜻하며 위반 확정이 아닙니다.
          각 규칙의 계산 공식과 한계는{" "}
          <Link href="/sources?tab=methods">분석 기준 안내</Link>에서 확인할 수
          있습니다.
        </SourceNote>
      </div>
    </>
  );
}

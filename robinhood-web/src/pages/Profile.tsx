import { useState } from "react";
import { query, useMeta, useResource } from "../api";
import { changeFilters, href, Link, useLocation } from "../router";
import { count, percent, shortWon, won } from "../format";
import {
  LegislatorHeader,
  LegislatorNewsPreview,
  LegislatorNewsTab,
  LegislatorRecordsTab,
} from "../components/LegislatorProfile";
import {
  Bars,
  Empty,
  External,
  KeyValues,
  MonthlyChart,
  Notice,
  PageHeader,
  Pagination,
  Panel,
  ReportControls,
  reportDates,
  ResourceState,
  ScopeBar,
  SearchForm,
  Section,
  Select,
  SourceNote,
  Stat,
  Tabs,
  Transactions,
} from "../components/ui";
import type {
  Document,
  LegislatorRecordsResponse,
  NewsResponse,
  Profile as ProfileData,
} from "../types";

function DocumentCard({ id }: { id?: string }) {
  const resource = useResource<Document>(
    id ? "documents/" + encodeURIComponent(id) : null,
  );
  if (!id) return <Empty>선택한 범위에 연결된 거래 문서가 없습니다.</Empty>;
  if (!resource.data) return <ResourceState {...resource} />;
  const d = resource.data;
  return (
    <Panel title="출처 문서" description={d.publisher}>
      <h3>{d.title}</h3>
      <KeyValues
        rows={[
          ["형식", d.format],
          ["대상 기간", d.period],
          ["수집일", d.fetched_at?.slice(0, 10)],
        ]}
      />
      <External url={d.url}>
        {d.format.includes("OCR") ? "정제자료 확인" : "공식 문서 확인"}
      </External>
      {d.origin_note && <p className="caption">{d.origin_note}</p>}
    </Panel>
  );
}

export function Profile({ id }: { id: string }) {
  const { params } = useLocation();
  const meta = useMeta();
  const report = params.get("report") || meta.reports[0]?.id || "ka:2024-22",
    year = params.get("year") || String(meta.councilYears?.[0] || 2024),
    funding = params.get("fundingType") || "COUNCIL_OPERATION";
  const resource = useResource<ProfileData>(
    "subjects/" +
      encodeURIComponent(id) +
      "?" +
      query({
        report,
        year,
        fundingType: funding,
        page: params.get("page") || 1,
        ...reportDates(params),
      }),
  );
  const data = resource.data;
  const tab = params.get("tab") || "overview";
  const [billQuery, setBillQuery] = useState("");
  const leg = data?.subject.type === "LEGISLATOR";
  const recordCategory = params.get("recordCategory") || "";
  const shouldLoadNews = Boolean(leg && (tab === "overview" || tab === "news"));
  const newsResource = useResource<NewsResponse>(
    shouldLoadNews
      ? "subjects/" + encodeURIComponent(id) + "/news?limit=20"
      : null,
  );
  const recordsResource = useResource<LegislatorRecordsResponse>(
    leg && tab === "records"
      ? "subjects/" +
          encodeURIComponent(id) +
          "/records?" +
          query({ category: recordCategory, limit: 100 })
      : null,
  );
  if (!data) return <ResourceState {...resource} />;
  const age =
    (meta.reports.find((r) => r.id === report)?.assembly || "").replace(
      /\D/g,
      "",
    ) || "22";
  const bills = data.activity?.bills[age],
    votes = data.activity?.votes[age];
  const asset = data.assets;
  const recent = data.filings?.find(
    (f) => !asset || f.published > asset.source.published,
  );
  const preview = data.transactions.rows[0];
  const showMoney = tab === "money";
  const current = (next: string) => changeFilters({ tab: next, page: "" });
  const totalRecords = Object.values(data.recordCounts || {}).reduce(
    (sum, n) => sum + n,
    0,
  );
  const tabItems = leg
    ? [
        { value: "overview", label: "한눈에" },
        { value: "money", label: "정치자금" },
        { value: "assets", label: "신고재산" },
        { value: "activity", label: "법안·표결" },
        {
          value: "records",
          label:
            totalRecords > 0
              ? "공개기록 (" + count(totalRecords) + ")"
              : "공개기록",
        },
        { value: "news", label: "뉴스" },
        { value: "sources", label: "출처" },
      ]
    : [
        { value: "overview", label: "한눈에" },
        { value: "money", label: "직책 경비" },
        { value: "sources", label: "출처" },
      ];
  return (
    <div className="page stack">
      {leg ? (
        <>
          <LegislatorHeader data={data} />
          {data.seatObservations?.length ? (
            <SourceNote>
              열린국회정보 명부 · 최근 확인{" "}
              {data.seatObservations[data.seatObservations.length - 1].asOf}
              {data.subject.currentSeat && (
                <> · {data.subject.currentSeat.district}</>
              )}
            </SourceNote>
          ) : null}
        </>
      ) : (
        <PageHeader
          title={data.subject.name}
          context="직책 프로필"
          description={[
            data.subject.district || data.subject.org,
            data.subject.party,
            data.subject.role,
            data.subject.term,
          ]
            .filter(Boolean)
            .join(" · ")}
        />
      )}
      <Tabs items={tabItems} value={tab} onChange={current} />
      {(tab === "overview" || tab === "money") && (
        <div className="filters">
          {leg ? (
            <ReportControls params={params} />
          ) : (
            <>
              <Select
                label="집계 연도"
                value={year}
                options={meta.councilYears.map((y) => ({
                  value: String(y),
                  label: y + "년",
                }))}
                onChange={(year) => changeFilters({ year })}
              />
              <Select
                label="경비 재원"
                value={funding}
                options={Object.entries(meta.fundingTypes)
                  .filter(([f]) => f !== "POLITICAL_FUND")
                  .map(([value, f]) => ({ value, label: f.label }))}
                onChange={(fundingType) => changeFilters({ fundingType })}
              />
            </>
          )}
        </div>
      )}
      {(tab === "overview" || tab === "money") && (
        <>
          <ScopeBar scope={data.scope} />
          <div className="metrics">
            <Stat
              accent
              label={leg ? "보고분 정치자금 지출" : "선택 기간 직책 경비"}
              value={shortWon(data.summary.amount)}
              exact={data.summary.amount}
              detail={
                data.scope.label + " · " + count(data.summary.count) + "건"
              }
            />
            {leg ? (
              <>
                <Stat
                  label="신고 순재산"
                  value={shortWon(recent ? recent.amount : asset?.total.cur)}
                  exact={recent ? recent.amount : asset?.total.cur}
                  detail={
                    recent
                      ? (recent.basis || "등록일 미상") + " 기준 · 수시공개"
                      : asset
                        ? asset.source.basis +
                          (asset.disclosureKind === "occasional"
                            ? " 기준 · 수시공개"
                            : " 기준 · 정기공개")
                        : "현재 수집 자료와 미연결"
                  }
                />
                <Stat
                  label="대표발의"
                  value={bills ? count(bills.lead) + "건" : "미연결"}
                  detail={"제" + age + "대 · 수집본 기준"}
                />
                <Stat
                  label="본회의 표결 참여"
                  value={percent(votes?.participation)}
                  detail="찬성·반대·기권 / 전체 표결"
                />
              </>
            ) : (
              <>
                <Stat
                  label="거래 확인 개월"
                  value={count(data.summary.months) + " / 12개월"}
                  detail="선택 재원의 거래가 수록된 달"
                />
                <Stat
                  label="월평균 집행액"
                  value={shortWon(data.summary.monthlyAverage)}
                  exact={data.summary.monthlyAverage}
                  detail={
                    data.summary.months > 0
                      ? "합계 ÷ 집계 " + data.summary.months + "개월"
                      : "집계된 거래가 없습니다"
                  }
                />
                <Stat
                  label="자동 포착 기록"
                  value={count(data.findings.length) + "건"}
                  detail="위반 확정 아님 · 원문 대조용"
                />
              </>
            )}
          </div>
          {!leg && (
            <Notice>
              {data.subject.attribution ||
                "개인의 전체 지출이 아니라 해당 직책에 편성된 경비입니다."}
            </Notice>
          )}
          <div className="two-columns">
            <Panel title="항목별 지출 합계" description={data.scope.label}>
              <Bars
                rows={data.categories}
                total={data.summary.amount}
                color={leg ? "blue" : "green"}
              />
            </Panel>
            <Panel
              title="월별 지출 추이"
              description={
                data.scope.start.slice(0, 4) + "년 · 선택 범위의 각 월 합계"
              }
            >
              <MonthlyChart data={data.monthly} />
            </Panel>
          </div>
        </>
      )}
      {tab === "overview" && (
        <div className="three-columns">
          <section className="dark-callout-card">
            <span className="inline-badge lime">
              {leg ? "정치자금 · 최근 거래 & 포착" : "직책 경비 · 최근 집행"}
            </span>
            {preview ? (
              <>
                <div className="spotlight-figure lime">
                  단건 지출 {won(preview.amount)}
                </div>
                <p>
                  {preview.payee} · {preview.description}
                </p>
                <p>
                  {preview.date} · {preview.payment || "결제수단 미기재"}
                </p>
                <Link
                  className="lime-link"
                  href={"/transactions/" + preview.id}
                >
                  거래 한 건 확인 →
                </Link>
              </>
            ) : (
              <p>선택한 범위에 거래 기록이 없습니다.</p>
            )}
            {data.findings.length > 0 && (
              <Link
                className="lime-link"
                href={href("/findings", { subjectId: data.subject.id })}
              >
                자동 포착 기록 {count(data.findings.length)}건 확인 →
              </Link>
            )}
            <button
              type="button"
              className="button-link primary"
              onClick={() => current("money")}
            >
              지출 내역 보기 →
            </button>
          </section>
          {leg ? (
            <>
              <Panel
                title="신고재산"
                description={
                  recent
                    ? recent.published + " 수시공개"
                    : asset
                      ? asset.source.basis +
                        (asset.disclosureKind === "occasional"
                          ? " 수시신고 기준"
                          : " 정기신고 기준")
                      : "수집 자료와 미연결"
                }
              >
                {recent ? (
                  <>
                    <div className="person-amount">
                      {recent.amount == null
                        ? "금액 확인 중"
                        : shortWon(recent.amount)}
                    </div>
                    <p>
                      {recent.basis || "등록기준일 미확인"} 기준 · 가족 신고분
                      포함
                    </p>
                    <button
                      className="button-link"
                      onClick={() => current("assets")}
                    >
                      신고 내역 보기 →
                    </button>
                  </>
                ) : asset ? (
                  <>
                    <KeyValues
                      rows={[
                        [
                          "전년 → 당년",
                          shortWon(asset.total.prev) +
                            " → " +
                            shortWon(asset.total.cur),
                        ],
                        ["1년 증감", won(asset.total.change)],
                      ]}
                    />
                    <p className="caption">
                      신고가액은 시세와 다를 수 있습니다. 가족 신고분과 정치자금
                      계좌가 포함됩니다.
                    </p>
                    <button
                      className="button-link"
                      onClick={() => current("assets")}
                    >
                      재산 항목 보기 →
                    </button>
                  </>
                ) : (
                  <Empty>연결된 정기 재산신고가 없습니다.</Empty>
                )}
              </Panel>
              <Panel
                title="법안·표결"
                description={"제" + age + "대 · 수집본 기준"}
              >
                {bills ? (
                  <>
                    <p>
                      대표발의 {count(bills.lead)} · 공동발의 {count(bills.co)}
                    </p>
                    {bills.list[0] && (
                      <>
                        <h3>{bills.list[0][1]}</h3>
                        <p className="caption">
                          의안 {bills.list[0][0]} · {bills.list[0][3]}
                        </p>
                        <p className="caption">
                          처리 결과: {bills.list[0][4] || "수집 필드 미기재"}
                        </p>
                      </>
                    )}
                    <button
                      className="button-link"
                      onClick={() => current("activity")}
                    >
                      법안·표결 내역 보기 →
                    </button>
                  </>
                ) : (
                  <Empty>지방의회 의정활동은 아직 연결되지 않았습니다.</Empty>
                )}
              </Panel>
            </>
          ) : (
            <>
              <Panel
                title="직책·보유자 이력"
                description={data.subject.term || "공개 연혁 기준"}
              >
                {data.subject.holders?.length ? (
                  <KeyValues
                    rows={data.subject.holders.map((h) => [
                      h.name,
                      `${h.start}–${h.end}`,
                    ])}
                  />
                ) : (
                  <Empty>확인된 보유자 이력이 없습니다.</Empty>
                )}
              </Panel>
              <Panel title="집계 범위와 출처" description={data.scope.label}>
                <p className="caption">
                  지방의회 직책 경비는 국회의원 정치자금과 별도 재원으로
                  집계합니다.
                </p>
                <button
                  className="button-link"
                  onClick={() => current("sources")}
                >
                  원자료 출처 확인 →
                </button>
              </Panel>
            </>
          )}
        </div>
      )}
      {tab === "overview" && leg && (
        <LegislatorNewsPreview
          news={newsResource}
          onOpenTab={() => current("news")}
        />
      )}
      {tab === "records" && leg && (
        <LegislatorRecordsTab
          records={recordsResource}
          selectedCategory={recordCategory}
          onSelectCategory={(cat) => changeFilters({ recordCategory: cat })}
        />
      )}
      {tab === "news" && leg && <LegislatorNewsTab news={newsResource} />}
      {showMoney && (
        <>
          <Section
            title="거래 내역"
            description="표의 금액은 각 거래 1건입니다. 취소·반환은 음수로 표시합니다."
          >
            <Transactions scope={data.scope} rows={data.transactions.rows} />
            <Pagination
              {...data.transactions}
              onChange={(page) => changeFilters({ page })}
            />
          </Section>
          {data.income.length > 0 && (
            <Panel
              title="정치자금 수입 유형"
              description={
                data.incomeYear +
                "년 수입 항목별 합계 · 지출 보고분과 범위가 다를 수 있음"
              }
            >
              <Bars
                rows={data.income.sort((a, b) => b.amount - a.amount)}
                color="green"
              />
              <Notice>
                이월·누계 항목은 중복 가능성이 있어 별도로 둡니다. 잔액이나 개인
                이익을 계산하지 않습니다.
              </Notice>
              <details>
                <summary>이월·누계 수록값 확인</summary>
                <KeyValues
                  rows={Object.entries(data.incomeCarry).map(([k, v]) => [
                    k,
                    won(v),
                  ])}
                />
              </details>
            </Panel>
          )}
        </>
      )}
      {tab === "assets" && !!data.filings?.length && (
        <Section title="수시 재산공개">
          {data.filings.map((f) => (
            <Panel
              key={f.published + "-" + f.basis}
              title={f.published + " 수시공개"}
              description={(f.basis || "미확인") + " 등록 기준"}
            >
              <div className="person-amount">
                {f.amount == null ? "신고 총액 확인 중" : won(f.amount)}
              </div>
              <External url={f.url}>
                {f.title
                  ? f.title + " · " + f.page + "쪽"
                  : "공직윤리시스템에서 이름·공개일로 확인"}
              </External>
            </Panel>
          ))}
        </Section>
      )}
      {tab === "assets" &&
        (asset ? (
          <>
            <SourceNote>
              {asset.disclosureKind === "occasional"
                ? "수시재산공개 · "
                : "정기재산공개 · "}
              {asset.source.basis} 기준 · {asset.source.published} 공개 · 가족
              신고분 포함
            </SourceNote>
            {asset.latestOccasional && (
              <Panel
                title="이후 수시재산공개"
                description={
                  asset.latestOccasional.source.published +
                  " 공개 · 정기공개와 기준일이 달라 별도 표시합니다"
                }
              >
                <KeyValues
                  rows={[
                    ["신고 순재산", won(asset.latestOccasional.total.cur)],
                    [
                      "종전 대비 증감",
                      won(asset.latestOccasional.total.change),
                    ],
                    ["출처 공보", asset.latestOccasional.source.title],
                  ]}
                />
                <External url={asset.latestOccasional.source.url}>
                  수시재산공개 공보 확인 · {asset.latestOccasional.page}쪽
                </External>
              </Panel>
            )}
            <div className="metrics">
              <Stat
                accent
                label="당년 신고 순재산"
                value={shortWon(asset.total.cur)}
                exact={asset.total.cur}
                detail={asset.source.basis + " 기준"}
              />
              <Stat
                label="전년 신고액"
                value={shortWon(asset.total.prev)}
                exact={asset.total.prev}
              />
              <Stat
                label="1년 증감"
                value={shortWon(asset.total.change)}
                exact={asset.total.change}
              />
              <Stat
                label="가액변동분"
                value={shortWon(asset.total.valuation)}
                exact={asset.total.valuation}
              />
            </div>
            <Section title="종류별 신고가액 비교">
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>분류</th>
                      <th className="right">전년 신고액</th>
                      <th className="right">당년 신고액</th>
                      <th className="right">변화</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(asset.cats).map(([name, v]) => (
                      <tr key={name}>
                        <td>{name}</td>
                        <td className="right numeric">{won(v.prev)}</td>
                        <td className="right numeric">{won(v.cur)}</td>
                        <td className="right numeric">{won(v.cur - v.prev)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Section>
            <Section title="부동산 항목">
              <div className="two-columns">
                {asset.realestate.map((v, i) => (
                  <Panel
                    key={i}
                    title={v.kind}
                    description={v.relation + " 신고분"}
                  >
                    <KeyValues
                      rows={[
                        ["소재지", [v.sido, v.sgg, v.emd].join(" ")],
                        ["면적", v.area.join(" · ")],
                        ["권리", v.lease ? "전세·임차권" : "소유"],
                        ["전년 → 당년", won(v.prev) + " → " + won(v.cur)],
                        ["변동 사유", v.reason || "미기재"],
                      ]}
                    />
                  </Panel>
                ))}
              </div>
            </Section>
            <SourceNote>
              <External url={asset.source.url}>{asset.source.title}</External> ·{" "}
              {asset.page}쪽. 고지거부:{" "}
              {asset.refused.length
                ? asset.refused.join(" · ")
                : "수집 결과 표기 없음"}
              . 재산 증가액은 소득이나 수익률이 아닙니다.
            </SourceNote>
          </>
        ) : (
          <Empty>이 인물에 연결된 정기 재산신고가 없습니다.</Empty>
        ))}
      {tab === "activity" &&
        (data.activity ? (
          <>
            <Tabs
              value={params.get("activity") || "bills"}
              onChange={(activity) => {
                setBillQuery("");
                changeFilters({ activity });
              }}
              items={[
                { value: "bills", label: "대표발의 법안" },
                { value: "votes", label: "본회의 표결" },
              ]}
            />
            {(params.get("activity") || "bills") === "bills" ? (
              (() => {
                const filteredBills = (bills?.list || []).filter((b) =>
                  b[1].includes(billQuery.trim()),
                );
                return (
                  <Section
                    title={"대표발의 " + count(bills?.lead) + "건"}
                    description={
                      "공동발의 " +
                      count(bills?.co) +
                      "건은 별도 집계 · 제" +
                      age +
                      "대"
                    }
                  >
                    <SearchForm
                      value={billQuery}
                      placeholder="법안명 검색"
                      onSearch={setBillQuery}
                    />
                    {filteredBills.map((b) => (
                      <Panel
                        key={b[0]}
                        title={b[1]}
                        description={"의안번호 " + b[0]}
                      >
                        <div className="record-meta">
                          {b[3]} · {b[2]} · 처리 결과: {b[4] || "미기재"}
                        </div>
                        <External url={b[5]}>국회 의안정보에서 확인</External>
                      </Panel>
                    ))}
                    {!filteredBills.length && (
                      <Empty>
                        {billQuery.trim()
                          ? "검색어와 일치하는 대표발의 법안이 없습니다."
                          : "선택한 대수의 대표발의 자료가 없습니다."}
                      </Empty>
                    )}
                  </Section>
                );
              })()
            ) : votes ? (
              <>
                <div className="metrics">
                  {Object.entries(votes.counts).map(([name, value], i) => (
                    <Stat
                      key={name}
                      label={name}
                      value={count(value) + "건"}
                      accent={i === 0}
                      detail={
                        "제" + age + "대 · 전체 " + count(votes.total) + "건"
                      }
                    />
                  ))}
                </div>
                <Notice>
                  참여율은 (찬성+반대+기권) ÷ 전체 표결입니다. 불참 사유나
                  위원회 출석 여부를 나타내지 않습니다.
                </Notice>
                {[
                  ["최근 표결 기록", votes.recent],
                  ["반대·기권 기록", votes.dissent],
                ].map(([title, list]) => (
                  <Section
                    key={String(title)}
                    title={String(title)}
                    description="표결 날짜 · 안건명 · 선택"
                  >
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>표결일</th>
                            <th>안건</th>
                            <th>선택</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(list as [string, string, string][]).map((r, i) => (
                            <tr key={i}>
                              <td>{r[0]}</td>
                              <td>{r[1]}</td>
                              <td>{r[2]}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </Section>
                ))}
              </>
            ) : (
              <Empty>선택한 대수의 표결 자료가 없습니다.</Empty>
            )}
            <SourceNote>
              법안 최근 발의일{" "}
              {data.activity.billDates?.[age]?.latest || "미확인"} · 법안 확인{" "}
              {data.activity.billDates?.[age]?.checkedAt?.slice(0, 10) ||
                "미확인"}{" "}
              · 최근 표결일 {data.activity.voteDates?.[age] || "미확인"} · 표결
              확인{" "}
              {data.activity.checks?.votes?.lastSuccess?.slice(0, 10) ||
                "미확인"}
              .{" "}
              {(data.activity.checks?.votes?.state === "partial" ||
                data.activity.checks?.["bills-" + age]?.state === "partial") &&
                "일부 자료 갱신 실패. "}
              처리 결과가 비어 있으면 미기재로 표시합니다. 법안 목록과 표결
              기록을 임의로 연결하지 않습니다.
            </SourceNote>
          </>
        ) : (
          <Empty>현재 수집한 의정활동 자료와 연결되지 않았습니다.</Empty>
        ))}
      {tab === "sources" && (
        <>
          <DocumentCard id={leg ? report : preview?.docId} />
          {asset && (
            <Panel title="재산 출처" description={asset.source.basis + " 기준"}>
              <External url={asset.source.url}>
                {asset.source.title} · {asset.page}쪽
              </External>
            </Panel>
          )}
          {data.subject.holders.length > 0 && (
            <Section title="직책 보유자 확인 근거">
              {data.subject.holders.map((h, i) => (
                <Panel
                  title={h.name}
                  description={h.start + "–" + h.end}
                  key={i}
                >
                  <External url={h.sourceUrl}>
                    {h.sourceTitle || "의회 공식 연혁"}
                  </External>
                </Panel>
              ))}
            </Section>
          )}
        </>
      )}
      <SourceNote>
        {data.scope.note}{" "}
        {data.subject.attribution ||
          "회계 보고 명의와 실제 결제·참석자는 다를 수 있습니다."}
      </SourceNote>
    </div>
  );
}

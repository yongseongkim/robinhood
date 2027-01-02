import { useState } from "react";
import type { FormEvent } from "react";
import { ArrowRight, MapPin, Search as SearchIcon } from "lucide-react";
import { query, useGeo, useMeta, useResource } from "../api";
import { changeFilters, href, Link, navigate, useLocation } from "../router";
import { count, shortWon, won } from "../format";
import { RegionMap } from "../components/maps";
import {
  Bars,
  ButtonLink,
  Empty,
  External,
  Panel,
  ResourceState,
  Section,
  Select,
  SourceNote,
} from "../components/ui";
import type {
  Finding,
  Overview,
  Places as PlacesData,
  Ranking,
  Sources as SourcesData,
} from "../types";

type IntentMode = "all" | "region" | "members" | "transactions" | "findings";

const INTENT_MODES: {
  value: IntentMode;
  label: string;
  placeholder: string;
}[] = [
  {
    value: "all",
    label: "전체 통합 검색",
    placeholder:
      "의원 이름, 동네, 가게명 또는 지출 키워드 (예: 정청래, 연수1동, 여의도, 호텔)",
  },
  {
    value: "region",
    label: "내 동네 (읍·면·동/구)",
    placeholder: "시·군·구 또는 동 이름 입력 (예: 마포구, 연수구, 분당)",
  },
  {
    value: "members",
    label: "의원 검증 (실명)",
    placeholder: "현직 국회의원 이름 또는 선거구 입력 (예: 정청래, 송영길)",
  },
  {
    value: "transactions",
    label: "가게·지출 키워드",
    placeholder: "거래 목적 키워드 입력 (예: 호텔, 주유, 간담회, 출장, 축기)",
  },
  {
    value: "findings",
    label: "포착 기록",
    placeholder: "포착 규칙 코드 또는 패턴 단어 입력 (예: A1, 식대, 심야)",
  },
];

export function Home() {
  const { params } = useLocation();
  const geo = useGeo();
  const meta = useMeta();
  const [intent, setIntent] = useState<IntentMode>("all");
  const [searchText, setSearchText] = useState("");

  const region = params.get("region") || "";
  const province = region.split(" ")[0];
  const cities = (geo?.sigungu || []).filter((f) => f.sido_short === province);
  const city = cities.find((f) => f.name === region);
  const neighborhoods = (geo?.neighborhoods || []).filter(
    (f) => f.municipality === city?.code,
  );
  const dong = neighborhoods.find((f) => f.code === params.get("dong"));
  const district = params.get("district") || "";

  const resource = useResource<Overview>("overview?" + query({ region }));
  // 시·도를 고르기 전 초기 화면에서도 빈 상자 대신 마포구 예시를 보여 주되, 시·도 셀렉트 값은 비워 둔다.
  const sampleOverview = useResource<Overview>(
    !region ? "overview?" + query({ region: "서울 마포구" }) : null,
  );
  const sourcesRes = useResource<SourcesData>("sources");
  const mealFindings = useResource<{ rows: Finding[]; total: number }>(
    "findings?" +
      query({
        fundingType: "COUNCIL_OPERATION",
        q: "MEAL_OVER_PER_PERSON_STANDARD",
        pageSize: 6,
      }),
  );
  const topPlaces = useResource<PlacesData>(
    "places?" +
      query({
        fundingType: "POLITICAL_FUND",
        region: "서울 영등포구",
        sort: "payments",
        pageSize: 4,
      }),
  );
  const topSpenders = useResource<Ranking>(
    "rankings?" + query({ target: "members", metric: "amount" }),
  );
  const topAssets = useResource<Ranking>(
    "rankings?" + query({ target: "assets", metric: "change" }),
  );

  const data = resource.data;
  if (!data) return <ResourceState {...resource} />;

  const candidates = data.roster.rows.filter(
    (m) => !dong || dong.districtCodes.includes(m.districtCode || ""),
  );
  const members = candidates.filter(
    (m) => !district || m.districtCode === district || m.district === district,
  );
  const local =
    data.council || (!region ? sampleOverview.data?.council : undefined);
  const councilYear = local?.scope.start.slice(0, 4);
  // 지역을 고르면 예시 카드 대신 선택한 지역구 의원 목록으로 바꾼다.
  const sampleMembers = !province
    ? (sampleOverview.data?.roster.rows || []).slice(0, 2)
    : [];

  const selectRegion = (nextRegion: string) =>
    changeFilters({ region: nextRegion, dong: "", district: "" });

  const scrollToLocalRegion = () => {
    window.requestAnimationFrame(() => {
      document
        .getElementById("local-region")
        ?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  };

  const matchNeighborhood = (q: string, allowPartial: boolean) => {
    const list = geo?.neighborhoods || [];
    const matched =
      list.find((d) => d.name === q) ||
      (allowPartial ? list.find((d) => d.name.includes(q)) : undefined);
    if (!matched) return null;
    const ownerCity = (geo?.sigungu || []).find(
      (c) => c.code === matched.municipality,
    );
    return ownerCity ? { city: ownerCity.name, dong: matched.code } : null;
  };

  const submitIntentSearch = (e: FormEvent) => {
    e.preventDefault();
    const q = searchText.trim();
    if (!q) {
      navigate(intent === "findings" ? "/findings" : "/search");
      return;
    }
    if (intent === "findings") {
      navigate(href("/findings", { q }));
      return;
    }
    if (intent === "region") {
      const matchedDong = matchNeighborhood(q, true);
      if (matchedDong) {
        changeFilters({
          region: matchedDong.city,
          dong: matchedDong.dong,
          district: "",
        });
        scrollToLocalRegion();
        return;
      }
      const matchedCity = (geo?.sigungu || []).find(
        (c) => c.name.includes(q) || (c.sgg && c.sgg.includes(q)),
      );
      const matchedSido = (geo?.sido || []).find(
        (s) => s.name.includes(q) || (s.short && s.short.includes(q)),
      );
      if (matchedCity) {
        selectRegion(matchedCity.name);
        scrollToLocalRegion();
        return;
      }
      if (matchedSido) {
        selectRegion(matchedSido.short || matchedSido.name);
        scrollToLocalRegion();
        return;
      }
      navigate(href("/search", { q, mode: "members" }));
      return;
    }
    if (intent === "members") {
      navigate(href("/search", { q, mode: "members" }));
      return;
    }
    if (intent === "transactions") {
      navigate(href("/search", { q, mode: "transactions" }));
      return;
    }
    const exactDong = matchNeighborhood(q, false);
    if (exactDong) {
      changeFilters({
        region: exactDong.city,
        dong: exactDong.dong,
        district: "",
      });
      scrollToLocalRegion();
      return;
    }
    const exactCity = (geo?.sigungu || []).find(
      (c) => c.name === q || c.sgg === q,
    );
    if (exactCity) {
      selectRegion(exactCity.name);
      scrollToLocalRegion();
      return;
    }
    // 통합 검색은 mode를 고정하지 않아 거래·장소·의원 중 실제 결과가 있는 탭으로 자동 연결한다.
    navigate(href("/search", { q }));
  };

  const totalTx = Object.values(meta.counts || {}).reduce((s, v) => s + v, 0);
  const years = meta.reports.map((r) => r.year);
  const yearRange =
    years.length > 1
      ? `${Math.min(...years)}–${Math.max(...years)}`
      : String(years[0] || 2025);

  const topMealFinding = [...(mealFindings.data?.rows || [])].sort(
    (a, b) =>
      Number(b.observed.maxPerPerson || 0) -
      Number(a.observed.maxPerPerson || 0),
  )[0];
  const mealPerPerson = Number(topMealFinding?.observed.maxPerPerson || 0);
  const mealRatio = Number(topMealFinding?.observed.maxRatio || 0);
  const mealTotal = Number(topMealFinding?.observed.totalAmount || 0);

  const featuredPlace =
    [...(topPlaces.data?.rows || [])].sort(
      (a, b) => b.payerCount - a.payerCount,
    )[0] || topPlaces.data?.rows[0];

  const topSpender = topSpenders.data?.rows[0];
  const topAsset = topAssets.data?.rows[0];
  const activeMode =
    INTENT_MODES.find((m) => m.value === intent) || INTENT_MODES[0];

  return (
    <>
      <section className="hero-briefing">
        <div className="hero-inner">
          <div className="hero-top">
            <div className="hero-copy">
              <div className="hero-eyebrow">
                <span className="inline-badge lime">
                  LIVE PUBLIC RECORDS · {yearRange}
                </span>
                <span className="numeric">
                  거래 {count(totalTx)}건 · 출처 문서 {count(meta.documents)}개
                  {sourcesRes.data
                    ? ` · 자동 포착 ${count(sourcesRes.data.findingCount)}건`
                    : ""}
                </span>
              </div>
              <h1>우리 지역 정치인의 돈, 어디서 어떻게 쓰였나</h1>
              <p>
                내 동네 의원부터 여의도 단골 식당, 자동 포착된 특이 지출까지 —
                기간·재원·원문 출처와 함께 바로 확인하세요.
              </p>
            </div>
            <aside className="hero-guardrail">
              <strong>형광펜 원칙 · 위반 단정 금지</strong>
              <p>
                모든 숫자는 같은 기간·같은 재원 안에서만 비교하며, 클릭 시 원문
                영수증·공식 문서로 직결됩니다.
              </p>
            </aside>
          </div>

          <div className="intent-search-card">
            <div className="intent-mode-bar">
              <div
                className="intent-tabs"
                role="tablist"
                aria-label="통합 검색 목적"
              >
                {INTENT_MODES.map((m) => (
                  <button
                    key={m.value}
                    type="button"
                    role="tab"
                    aria-selected={intent === m.value}
                    className={intent === m.value ? "selected" : ""}
                    onClick={() => setIntent(m.value)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
              <span className="intent-hint numeric">
                개별 거래 목적·장소·의원 실시간 대조
              </span>
            </div>

            <form
              className="intent-form"
              role="search"
              onSubmit={submitIntentSearch}
            >
              <SearchIcon size={18} aria-hidden="true" />
              <input
                aria-label="통합 검색어"
                placeholder={activeMode.placeholder}
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
              />
              <button type="submit" className="intent-submit">
                목적별 검색
                <ArrowRight size={15} aria-hidden="true" />
              </button>
            </form>

            <div className="curiosity-row">
              <span className="curiosity-label">지금 많이 찾는 질문:</span>
              <Link
                className="curiosity-chip"
                href={href("/places", { region: "서울 영등포구" })}
              >
                #여의도 단골 식당 Top
              </Link>
              <Link
                className="curiosity-chip"
                href={href("/rankings", { target: "members" })}
              >
                #정치자금 지출 1위 비교
              </Link>
              <Link
                className="curiosity-chip"
                href={href("/rankings", { target: "assets", metric: "change" })}
              >
                #1년 신고재산 급증 Top
              </Link>
              <Link
                className="curiosity-chip"
                href={href("/findings", { preset: "meal_std" })}
              >
                #1인당 식대 초과 포착
              </Link>
              <Link
                className="curiosity-chip"
                href={href("/search", { q: "호텔", mode: "transactions" })}
              >
                #키워드 “호텔” 검색
              </Link>
            </div>
          </div>

          <div className="spotlight-section">
            <div className="spotlight-header">
              <div className="spotlight-title-group">
                <span className="inline-badge lime">형광펜 포착</span>
                <h2>지금 바로 볼 공개 기록 브리핑</h2>
              </div>
              <Link className="spotlight-more" href="/findings">
                포착·이슈{" "}
                {sourcesRes.data
                  ? count(sourcesRes.data.findingCount) + "건 "
                  : ""}
                전체 보기 →
              </Link>
            </div>

            <div className="spotlight-grid">
              <Link
                className="spotlight-card"
                href={href("/findings", { preset: "meal_std" })}
              >
                <div className="spotlight-card-top">
                  <span className="inline-badge lime">
                    A1 · 식대 기준 초과 포착
                  </span>
                  <span className="spotlight-meta numeric">
                    지방의회 · {councilYear || "최근"}
                  </span>
                </div>
                <div className="spotlight-figure lime">
                  {mealPerPerson
                    ? "1인당 " + won(mealPerPerson)
                    : "식대 기준 대조"}
                </div>
                <h3>
                  {mealRatio
                    ? `훈령 식대 기준 대비 ${mealRatio.toFixed(2)}배 초과 집행 포착`
                    : "기재 인원 기준 식대 단가 대조"}
                </h3>
                <p className="spotlight-detail">
                  {mealTotal ? `합계 ${won(mealTotal)} · ` : ""}위반 확정 아님 ·
                  증빙서류에 사유 기재 시 예외 가능
                </p>
                <span className="spotlight-cta">
                  근거 거래·정상 사유 확인 →
                </span>
              </Link>

              <Link
                className="spotlight-card"
                href={
                  featuredPlace
                    ? href("/places/" + featuredPlace.id, {
                        fundingType: "POLITICAL_FUND",
                        start: topPlaces.data?.scope.start,
                        end: topPlaces.data?.scope.end,
                      })
                    : href("/places", { region: "서울 영등포구" })
                }
              >
                <div className="spotlight-card-top">
                  <span className="inline-badge lime">
                    여의도 단골 식당 Top
                  </span>
                  <span className="spotlight-meta numeric">
                    정치자금 · {yearRange}
                  </span>
                </div>
                <div className="spotlight-figure">
                  {featuredPlace
                    ? `${count(featuredPlace.payerCount)}명 · ${count(featuredPlace.payments)}건`
                    : "여의도 식사 기록"}
                </div>
                <h3>
                  {featuredPlace
                    ? `${featuredPlace.name} · 기간 순지출 ${shortWon(featuredPlace.amount)}`
                    : "서울 영등포구 다수 보고서 등장 식당"}
                </h3>
                <p className="spotlight-detail">
                  동일 거래처가 여러 의원 회계보고서에 반복 등장한 공개 식사
                  기록입니다.
                </p>
                <span className="spotlight-cta">식당별 방문 보고서 보기 →</span>
              </Link>

              <Link
                className="spotlight-card"
                href={href("/rankings", { target: "members" })}
              >
                <div className="spotlight-card-top">
                  <span className="inline-badge lime">
                    보고분 지출 1위 · 중앙값 대비
                  </span>
                  <span className="spotlight-meta numeric">
                    정치자금 · {count(topSpenders.data?.n)}명
                  </span>
                </div>
                <div className="spotlight-figure">
                  {topSpender
                    ? `${shortWon(topSpender.value)}${
                        topSpender.ratioToMedian
                          ? ` (${topSpender.ratioToMedian.toFixed(2)}배)`
                          : ""
                      }`
                    : "보고분 지출 비교"}
                </div>
                <h3>
                  {topSpenders.data?.rows.length
                    ? topSpenders.data.rows.slice(0, 3).map((r, i) => (
                        <span key={r.id || r.name}>
                          {i > 0 && " · "}
                          <span className="spotlight-entry">
                            {r.name}({shortWon(r.value)})
                          </span>
                        </span>
                      ))
                    : "동일 보고 기간 지출 상위"}
                </h3>
                <p className="spotlight-detail">
                  {topSpenders.data?.scope.label || "최근 보고분"} · 중앙값{" "}
                  {shortWon(topSpenders.data?.median)} 기준 동일 재원 비교
                </p>
                <span className="spotlight-cta">정당·항목별 순위 보기 →</span>
              </Link>

              <Link
                className="spotlight-card"
                href={href("/rankings", { target: "assets", metric: "change" })}
              >
                <div className="spotlight-card-top">
                  <span className="inline-badge lime">
                    1년 신고재산 급증 Top
                  </span>
                  <span className="spotlight-meta numeric">
                    국회공보 · {topAssets.data?.scope.start || "정기공개"}
                  </span>
                </div>
                <div className="spotlight-figure lime">
                  {topAsset ? "+" + shortWon(topAsset.value) : "신고재산 증감"}
                </div>
                <h3>
                  {topAssets.data?.rows.length
                    ? topAssets.data.rows.slice(0, 3).map((r, i) => (
                        <span key={r.id || r.name}>
                          {i > 0 && " · "}
                          <span className="spotlight-entry">
                            {r.name}(+{shortWon(r.value)})
                          </span>
                        </span>
                      ))
                    : "정기 재산신고 1년 증감 상위"}
                </h3>
                <p className="spotlight-detail">
                  신고가액 기준 · 시세나 실현 소득과 다르며 가족 신고분이
                  포함됩니다.
                </p>
                <span className="spotlight-cta">재산 변동·부동산 보기 →</span>
              </Link>
            </div>
          </div>
        </div>
      </section>

      <div className="page stack" id="local-region">
        <div className="region-section-head">
          <div>
            <div className="caption">나랏일보고서 / 홈 · 내 지역</div>
            <h2>우리 지역 국회의원</h2>
            <p className="caption">
              시·도와 시·군·구를 선택해 현재 지역구 의원의 지출, 신고재산과
              의정활동을 확인하세요.
            </p>
          </div>
        </div>

        <div className="filters">
          <MapPin size={16} aria-hidden="true" />
          <Select
            label="시·도"
            value={province}
            options={[
              { value: "", label: "시·도 선택" },
              ...(geo?.sido || []).map((f) => ({
                value: f.short || f.name,
                label: f.name,
              })),
            ]}
            onChange={selectRegion}
          />
          {province && (
            <Select
              label="시·군·구"
              value={city?.name || ""}
              options={[
                { value: "", label: "시·군·구 전체" },
                ...cities.map((f) => ({
                  value: f.name,
                  label: f.sgg || f.name,
                })),
              ]}
              onChange={(v) => selectRegion(v || province)}
            />
          )}
          {city && (
            <Select
              label="읍·면·동"
              value={dong?.code || ""}
              options={[
                { value: "", label: "읍·면·동 전체" },
                ...neighborhoods.map((f) => ({
                  value: f.code,
                  label: f.name,
                })),
              ]}
              onChange={(dong) => changeFilters({ dong, district: "" })}
            />
          )}
          {province && (
            <Select
              label="국회 선거구"
              value={district}
              options={[
                { value: "", label: "선거구 전체" },
                ...candidates.map((m) => ({
                  value: m.districtCode || m.district,
                  label: m.district,
                })),
              ]}
              onChange={(district) => changeFilters({ district })}
            />
          )}
        </div>

        {dong && (
          <SourceNote>
            {dong.method === "statute"
              ? "공직선거법 별표 1의 읍·면·동 구역과 대조한 결과입니다."
              : "행정동 경계와 선거구 경계를 겹쳐 추정한 결과입니다."}{" "}
            {dong.districtCodes.length !== 1 &&
              "주소에 따라 선거구가 달라질 수 있습니다. "}
            <External url="https://law.go.kr/LSW/flDownload.do?flSeq=163897897">
              법정 선거구 구역표 확인
            </External>
          </SourceNote>
        )}

        <div className="two-columns">
          <Panel
            title="지역 선택"
            description="지도에서 시·도를 누르면 해당 지역 의원과 의회 경비로 바로 좁혀집니다."
          >
            <RegionMap
              dark
              features={geo?.sido || []}
              viewBox={geo?.projection.national.viewBox}
              selected={province}
              onSelect={(f) => selectRegion(f.short || f.name)}
            />
          </Panel>

          <Panel
            title={region || "전국 현직 의원"}
            description={
              "열린국회정보 명부 확인 " +
              (data.roster.asOf?.slice(0, 10) || "날짜 미확인")
            }
          >
            {province && (
              <RegionMap
                dark
                autoFit
                features={
                  city
                    ? (geo?.districts || []).filter((f) =>
                        candidates.some((m) => m.districtCode === f.code),
                      )
                    : cities
                }
                selected={
                  city
                    ? candidates.find((m) => m.districtCode === district)
                        ?.district
                    : region
                }
                onSelect={(f) =>
                  city
                    ? changeFilters({ district: f.code })
                    : selectRegion(f.name)
                }
              />
            )}
            <div className="person-amount">{count(members.length)}명</div>
            {data.roster.check?.state === "partial" && (
              <p>최근 명부 확인에 실패해 직전 수집본을 표시합니다.</p>
            )}
            {!province && sampleMembers.length > 0 && (
              <div className="stack">
                <p className="caption">
                  예시 지역 미리보기 · 서울 마포구 (시·도를 선택하면 내 동네로
                  바뀝니다)
                </p>
                <div className="two-columns">
                  {sampleMembers.map((m) => (
                    <Panel
                      key={m.id}
                      title={m.name}
                      description={[m.district, m.party]
                        .filter(Boolean)
                        .join(" · ")}
                    >
                      <ButtonLink to={"/members/" + m.id}>
                        의원 상세 보기
                      </ButtonLink>
                    </Panel>
                  ))}
                </div>
              </div>
            )}
            <ButtonLink to={href("/members", { region })}>
              현직 의원 전체 보기
            </ButtonLink>
          </Panel>
        </div>

        {province && (
          <Section
            title="이 지역 국회의원"
            description="현재 명부 기준 · 정치자금은 프로필에서 보고 연도를 선택할 수 있습니다."
          >
            {members.length ? (
              <div className="person-grid">
                {members.map((m) => (
                  <Panel
                    key={m.id}
                    title={m.name}
                    description={[m.district, m.party]
                      .filter(Boolean)
                      .join(" · ")}
                  >
                    <ButtonLink to={"/members/" + m.id}>프로필 보기</ButtonLink>
                  </Panel>
                ))}
              </div>
            ) : (
              <Empty>
                선택한 범위와 연결된 현직 의원이 없습니다. 선거구 구역표를
                확인해 주세요.
              </Empty>
            )}
          </Section>
        )}

        {local && (
          <Panel
            title={
              (!region ? "예시 지역 · " : "") +
              local.council.name +
              " · 직책·반기별 업무추진비 Top 3"
            }
            description={
              local.scope.label +
              " · 연간 합계 " +
              shortWon(local.summary.amount) +
              " · 정치자금과 별도 재원"
            }
          >
            <div className="council-top-grid">
              {local.roles.slice(0, 3).map((r, i) => (
                <Link
                  className="council-role-card"
                  key={r.id}
                  href={href("/members/" + r.id, {
                    fundingType: "COUNCIL_OPERATION",
                    year: councilYear,
                  })}
                >
                  <div className="council-role-top">
                    <span className={"inline-badge " + (i === 0 ? "lime" : "")}>
                      {i + 1}위
                    </span>
                    <span className="council-role-amount numeric">
                      {shortWon(r.amount)}
                    </span>
                  </div>
                  <h3>{r.subject.role}</h3>
                  <p className="caption">
                    {r.subject.term} ·{" "}
                    {r.subject.holders.map((h) => h.name).join(" · ") ||
                      "보유자 미확인"}
                  </p>
                </Link>
              ))}
            </div>
            <ButtonLink
              to={href("/councils", {
                council: local.council.source_id,
              })}
            >
              지방의회 전체 보기
            </ButtonLink>
          </Panel>
        )}

        <div className="two-columns">
          <Panel
            title="국회의원 정치자금 단골 식당 Top 4"
            description="서울 영등포구 · 공개된 식사 기록 결제 건수순"
          >
            {topPlaces.data ? (
              <Bars
                rows={topPlaces.data.rows.slice(0, 4).map((p) => ({
                  name: `${p.name} (${count(p.payerCount)}명)`,
                  amount: p.payments,
                  display: `${count(p.payments)}건 · ${shortWon(p.amount)}`,
                  title: `${count(p.payments)}건 · 순지출 ${won(p.amount)}`,
                }))}
              />
            ) : (
              <ResourceState {...topPlaces} />
            )}
            <ButtonLink to={href("/places", { region: "서울 영등포구" })}>
              장소 지도 전체 보기
            </ButtonLink>
          </Panel>

          <Panel
            title={
              (topSpenders.data?.scope.label || "정치자금 보고분") +
              " 지출 Top 3"
            }
            description={
              "동일 보고 기간 " +
              count(topSpenders.data?.n) +
              "명 비교 · 중앙값 " +
              shortWon(topSpenders.data?.median)
            }
          >
            {topSpenders.data ? (
              <Bars
                rows={[
                  ...topSpenders.data.rows.slice(0, 3).map((r) => ({
                    name: `${r.name} · ${r.party || "미기재"}`,
                    amount: r.value,
                  })),
                  ...(topSpenders.data.median
                    ? [
                        {
                          name: "전체 의원 중앙값 (비교 기준선)",
                          amount: topSpenders.data.median,
                        },
                      ]
                    : []),
                ]}
              />
            ) : (
              <ResourceState {...topSpenders} />
            )}
            <ButtonLink to="/rankings">비교·랭킹 전체 보기</ButtonLink>
          </Panel>
        </div>

        <SourceNote>
          정치자금: KA-money OCR 정제본 · 의회 경비: 서울 26개 의회 공개자료 ·
          재산·법안·표결: 국회공보·열린국회정보. 지도: SGIS / admdongkor,
          오마이뉴스 선거구 경계. 기간과 재원은 절대 합산하지 않으며, 자동
          포착은 위반 확정이 아닙니다.
        </SourceNote>
      </div>
    </>
  );
}

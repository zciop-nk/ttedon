"use client";
/**
 * /market — 떼돈 장터: 매물 보기 / 양수 희망 등록 / 매칭 / 지역 시세 (UI05-01·03·12, Phase 2).
 * 백엔드 app/api/market.py · app/market/service.py 의 실제 응답 모양과 1:1.
 * - 표본 0건이면 "데이터 수집 중"을 정직하게 표기하고, 없는 매물·시세를 지어내지 않는다.
 * - 시세 표본이 5건 미만이면 "표본이 적어 시세로 단정하지 않아요"를 함께 보여 준다.
 * - 매물·양수 희망 금액은 모두 희망가(실거래 통계 아님)다.
 * - API 미연결·오류면 성공처럼 보이지 않고 오류 상태와 다시 불러오기만 보여 준다.
 */
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { SignalBadge, V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import {
  describeV2Error,
  v2Api,
  type MarketList,
  type MarketListing,
  type MarketMatch,
  type MarketPrices,
  type MarketWanted,
  type V2ErrorInfo,
  type WantedInput,
} from "@/lib/v2-api";
import { dDayLabel, formatCount, formatDateKo, formatKrw } from "@/lib/v2-format";
import {
  DEFAULT_RADIUS_KM,
  RADIUS_OPTIONS_KM,
  formatDistanceKm,
  geoErrorMessage,
  toGeoQuery,
  type GeoRadius,
} from "@/lib/market-geo";

type TabKey = "listings" | "wanted" | "matches" | "prices";

const TABS: { key: TabKey; label: string }[] = [
  { key: "listings", label: "넘겨요" },
  { key: "wanted", label: "구해요" },
  { key: "prices", label: "시세" },
  { key: "matches", label: "이야기" },
];

type LoadState =
  | { kind: "idle" }
  | { kind: "loading"; tab: TabKey }
  | { kind: "ready"; tab: TabKey; data: unknown }
  | { kind: "error"; tab: TabKey; error: V2ErrorInfo };

const CATEGORY_OPTIONS = ["헬스", "필라테스"] as const;

const FLAG_LEVEL: Record<string, "red" | "amber" | "neutral"> = {
  expired: "red",
  no_remaining: "red",
  expiring_soon: "amber",
  fee_unknown: "amber",
};

function listingTitle(l: MarketListing): string {
  const biz = [l.business_name, l.branch].filter(Boolean).join(" ");
  return biz || `${l.industry} 양도 매물`;
}

function rangeText(min: number, max: number): string {
  return min === max ? formatKrw(min) : `${formatKrw(min)} ~ ${formatKrw(max)}`;
}

export function MarketClient() {
  const [tab, setTab] = useState<TabKey>("listings");
  const [regionDraft, setRegionDraft] = useState("");
  const [region, setRegion] = useState("");
  const [industry, setIndustry] = useState("");
  const [state, setState] = useState<LoadState>({ kind: "idle" });
  const [reloadTick, setReloadTick] = useState(0);
  // 내 위치 반경 검색(F06-03) — 위치는 이 요청에만 쓰고 저장하지 않는다
  const [geo, setGeo] = useState<GeoRadius | null>(null);
  const [radiusKm, setRadiusKm] = useState<number>(DEFAULT_RADIUS_KM);
  const [geoMessage, setGeoMessage] = useState("");
  const geoQuery = tab === "listings" ? toGeoQuery(geo) : null;
  const geoLat = geoQuery?.lat ?? null;
  const geoLng = geoQuery?.lng ?? null;
  const geoRadius = geoQuery?.radiusKm ?? null;

  const queryKey = `${region}|${industry}|${geoLat}|${geoLng}|${geoRadius}`;

  useEffect(() => {
    const controller = new AbortController();
    const query = {
      industry: industry || undefined,
      region: region.trim() || undefined,
      ...(geoLat !== null && geoLng !== null && geoRadius !== null
        ? { lat: geoLat, lng: geoLng, radiusKm: geoRadius }
        : {}),
    };
    const call =
      tab === "listings"
        ? v2Api.listListings(query, { signal: controller.signal })
        : tab === "wanted"
          ? v2Api.listWanted(query, { signal: controller.signal })
          : tab === "matches"
            ? v2Api.listMatches({ signal: controller.signal })
            : v2Api.listPrices(query, { signal: controller.signal });
    call
      .then((data) => {
        if (!controller.signal.aborted) setState({ kind: "ready", tab, data });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setState({ kind: "error", tab, error: describeV2Error(err) });
      });
    return () => controller.abort();
  }, [tab, queryKey, reloadTick, region, industry, geoLat, geoLng, geoRadius]);

  function changeTab(next: TabKey) {
    if (next === tab) return;
    setState({ kind: "loading", tab: next });
    setTab(next);
  }

  function reload() {
    setState({ kind: "loading", tab });
    setReloadTick((n) => n + 1);
  }

  function changeIndustry(next: string) {
    setState({ kind: "loading", tab });
    setIndustry(next);
  }

  function applyRegion(e?: FormEvent) {
    e?.preventDefault();
    const next = regionDraft.trim();
    if (next === region) {
      reload();
      return;
    }
    setState({ kind: "loading", tab });
    setRegion(next);
  }

  function findNearby() {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGeoMessage("이 브라우저에서는 위치를 쓸 수 없어요. 지역으로 찾아 주세요.");
      return;
    }
    setGeoMessage("내 위치를 확인하고 있어요…");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setState({ kind: "loading", tab });
        setGeo({ lat: pos.coords.latitude, lng: pos.coords.longitude, radiusKm });
        setGeoMessage(`내 위치 반경 ${radiusKm}km 안의 매물만 가까운 순으로 보여 드려요.`);
      },
      (err) => setGeoMessage(geoErrorMessage(err.code)),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  }

  function changeRadius(next: number) {
    setRadiusKm(next);
    if (geo) {
      setState({ kind: "loading", tab });
      setGeo({ ...geo, radiusKm: next });
      setGeoMessage(`내 위치 반경 ${next}km 안의 매물만 가까운 순으로 보여 드려요.`);
    }
  }

  function clearNearby() {
    setState({ kind: "loading", tab });
    setGeo(null);
    setGeoMessage("");
  }

  const readyData = state.kind === "ready" && state.tab === tab ? state.data : null;
  const tabError = state.kind === "error" && state.tab === tab ? state.error : null;
  const loadingNow = !tabError && !(state.kind === "ready" && state.tab === tab);

  return (
    <V2Shell tab current="/market" width="mid" title="장터">
      <div className="v2-tabs" role="group" aria-label="떼돈 장터">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            className="v2-tab"
            aria-pressed={tab === t.key}
            onClick={() => changeTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="v41-market-lead">
        <Sticker tone="lime">서로 OK해야 넘어가요</Sticker>
        <p className="v2-micro">금액은 모두 판매자가 적은 희망가라 실제 거래 가격이 아니에요. 연락처는 보여 주지 않고, 신청이 수락되면 거래 대화로 이야기해요.</p>
      </div>

      <div className="v2-row" style={{ marginBottom: 20, flexWrap: "wrap" }}>
        <Link className="v2-btn v2-btn--sm" href="/market/new">매물 올리기</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/deals">내 거래</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/saved">찜한 매물</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check/listing">양도받기 전 점검</Link>
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/partners">제휴 혜택</Link>
      </div>

      {tab !== "matches" ? (
        <>
          <form className="v2-filters v2-filters--2" onSubmit={applyRegion} aria-label="지역·업종 거르기">
            <div className="v2-field">
              <label className="v2-label" htmlFor="mk-region">지역 (구·동)</label>
              <input
                id="mk-region"
                className="v2-input"
                value={regionDraft}
                onChange={(e) => setRegionDraft(e.target.value)}
                placeholder="예: 금천구"
                maxLength={40}
                enterKeyHint="search"
              />
            </div>
            <div className="v2-field">
              <label className="v2-label" htmlFor="mk-industry">업종</label>
              <select id="mk-industry" className="v2-select" value={industry} onChange={(e) => changeIndustry(e.target.value)}>
                <option value="">전체</option>
                {CATEGORY_OPTIONS.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
            </div>
          </form>
          <div className="v2-row v2-mt12">
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={() => applyRegion()}>
              지역 적용
            </button>
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={reload}>
              새로 불러오기
            </button>
            <span className="v2-micro">위치는 구·동까지만 적어 주세요. 집 주소는 받지 않아요.</span>
          </div>
          {tab === "listings" && (
            <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }} role="group" aria-label="내 위치 반경 검색">
              <label className="v2-label" htmlFor="mk-radius">반경</label>
              <select
                id="mk-radius"
                className="v2-select"
                value={radiusKm}
                onChange={(e) => changeRadius(Number(e.target.value))}
              >
                {RADIUS_OPTIONS_KM.map((km) => (
                  <option key={km} value={km}>{km}km</option>
                ))}
              </select>
              <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={findNearby}>
                내 위치로 찾기
              </button>
              {geo && (
                <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={clearNearby}>
                  위치 해제
                </button>
              )}
              <span className="v2-micro" role="status" aria-live="polite">
                {geoMessage || "내 위치는 이 검색에만 쓰고 저장하지 않아요. 매물 위치는 약 1km 격자의 대략 위치예요."}
              </span>
            </div>
          )}
        </>
      ) : (
        <p className="v2-micro">
          넘길 이용권과 구하는 조건을 업종·지역·남은 횟수·예산·만료일로 비교해 잘 맞는 순서로 이어 드려요.
          <button type="button" className="v2-linkbtn v2-ml8" onClick={reload}>새로 불러오기</button>
        </p>
      )}

      <div className="v2-mt16">
        {loadingNow && !tabError && (
          <p className="v2-p" role="status" aria-live="polite">
            장터 정보를 불러오고 있어요.
          </p>
        )}

        {tabError && (
          <div className="v2-notice" role="alert">
            <b>{tabError.title}</b>
            <span>{tabError.detail}</span>
            <p className="v2-micro">불러오지 못했어요. 없는 매물이나 숫자를 지어내지 않았어요.</p>
            <div className="v2-row v2-mt8">
              <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={reload}>
                다시 불러오기
              </button>
            </div>
          </div>
        )}

        {readyData !== null && tab === "listings" && (
          <ListingsView data={readyData as MarketList<MarketListing>} nearbyKm={geoRadius} onShowAll={clearNearby} />
        )}
        {readyData !== null && tab === "prices" && <PricesView data={readyData as MarketPrices} />}
        {readyData !== null && tab === "matches" && (
          <MatchesView data={readyData as { items: MarketMatch[]; count: number; as_of?: string | null; max_score?: number; method?: string | null }} />
        )}
        {tab === "wanted" && (
          <WantedTab
            key={`${region}|${industry}`}
            list={readyData as { items: MarketWanted[]; count: number } | null}
            loading={loadingNow}
            error={tabError}
            defaultRegion={region}
            defaultIndustry={industry}
            onRegistered={() => setReloadTick((n) => n + 1)}
            onGoListings={() => changeTab("listings")}
          />
        )}
      </div>
    </V2Shell>
  );
}

/* ───────────────────────── 매물 보기 ───────────────────────── */

function ListingsView({ data, nearbyKm, onShowAll }: { data: MarketList<MarketListing>; nearbyKm: number | null; onShowAll: () => void }) {
  const hidden = nearbyKm !== null ? data.without_location_count ?? 0 : 0;
  const empty = data.count === 0 || data.items.length === 0;
  return (
    <section aria-label="넘겨요">
      <div className="v2-row">
        <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "데이터 수집 중" : `넘겨요 ${data.count}건`} />
        {data.as_of && <span className="v2-cap">기준일 {formatDateKo(data.as_of)}</span>}
      </div>
      {hidden > 0 && (
        <p className="v2-p v2-mt8">
          위치를 적지 않은 매물 {hidden}건은 거리를 알 수 없어 빠졌어요.
          <button type="button" className="v2-linkbtn v2-ml8" onClick={onShowAll}>위치 없이 모두 보기</button>
        </p>
      )}
      {empty && nearbyKm !== null ? (
        <div className="v2-state">
          <h2>{nearbyKm}km 안에서 찾은 매물이 없어요</h2>
          <p>반경을 넓히거나 지역 이름으로 찾아 보세요.</p>
        </div>
      ) : empty ? (
        <div className="v2-state">
          <h2>이 동네에는 아직 넘길 이용권이 없어요</h2>
          <p>모인 매물이 0건이에요. 데이터 수집 중이라 없는 매물을 채워 보여 드리지 않아요. 구하는 조건을 남겨 두면 조건이 맞을 때 알려 드려요.</p>
        </div>
      ) : (
        <div className="v2-mt8">
          {data.items.map((item) => (
            <article key={item.listing_id} className="v2-listing">
              <div className="v2-listing__top">
                <div className="v2-listing__main">
                  <h3 className="v2-listing__name">
                    <Link href={`/market/listings/${encodeURIComponent(item.listing_id)}`}>{listingTitle(item)}</Link>
                  </h3>
                  <p className="v2-listing__meta">
                    <span>{item.industry}</span>
                    <span>{[item.region, item.district, item.neighborhood].filter(Boolean).join(" ")}</span>
                    {typeof item.distance_km === "number" && (
                      <span>내 위치에서 {formatDistanceKm(item.distance_km)}</span>
                    )}
                    {item.remaining_sessions !== null && item.remaining_sessions !== undefined && (
                      <span>
                        남은 {formatCount(item.remaining_sessions)}회
                        {item.total_sessions ? ` / 총 ${formatCount(item.total_sessions)}회` : ""}
                      </span>
                    )}
                    {item.expires_on && (
                      <span>
                        만료 {formatDateKo(item.expires_on)} ({dDayLabel(item.days_left)})
                      </span>
                    )}
                    {item.price_per_session !== null && item.price_per_session !== undefined && (
                      <span>회당 {formatKrw(item.price_per_session)}</span>
                    )}
                  </p>
                </div>
                <div className="v2-price">
                  <span className="v2-price__label">희망가</span>
                  {item.price !== null && item.price !== undefined ? (
                    formatKrw(item.price)
                  ) : (
                    <span className="v2-price__none">가격 미정</span>
                  )}
                </div>
              </div>
              <div className="v2-listing__tags">
                {item.check?.attached ? (
                  <SignalBadge level="green" label="안심 점검 연결됨" />
                ) : (
                  <SignalBadge level="neutral" label="안심 점검 전" />
                )}
                {item.flags.map((f) => (
                  <SignalBadge
                    key={f.code}
                    level={FLAG_LEVEL[f.code] ?? "neutral"}
                    label={f.label}
                  />
                ))}
                {item.transfer_fee_known && item.transfer_fee !== null && item.transfer_fee !== undefined && (
                  <span className="v2-cap">양도 수수료 {formatKrw(item.transfer_fee)}</span>
                )}
                {item.original_price !== null && item.original_price !== undefined && (
                  <span className="v2-cap">원래 결제가 {formatKrw(item.original_price)}</span>
                )}
              </div>
              {item.description && <p className="v2-micro v2-mt8">{item.description}</p>}
              <div className="v2-row v2-mt12" style={{ flexWrap: "wrap" }}>
                <Link className="v2-btn v2-btn--outline v2-btn--sm" href={`/market/listings/${encodeURIComponent(item.listing_id)}`}>판매글 보기</Link>
                <Link className="v2-btn v2-btn--sec v2-btn--sm" href={`/market/listings/${encodeURIComponent(item.listing_id)}/detail`}>매물 상세</Link>
              </div>
            </article>
          ))}
        </div>
      )}
      <p className="v2-micro v2-mt8">
        매물의 희망가는 판매자가 적은 금액이라 실거래 가격이 아니에요. 실제 양도 가능 여부·수수료·명의 변경은 센터의 최신 약관과 확인에
        따릅니다.
      </p>
    </section>
  );
}

/* ───────────────────────── 지역 시세 ───────────────────────── */

function PricesView({ data }: { data: MarketPrices }) {
  const empty = data.status === "insufficient_data" || data.sample_count === 0 || data.groups.length === 0;
  return (
    <section aria-label="시세">
      <div className="v2-row" style={{ marginBottom: 12, flexWrap: "wrap" }}>
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/prices">가격 알림·기록·보고서</Link>
      </div>
      <div className="v2-row">
        <SignalBadge
          level={empty ? "neutral" : data.sample_count < 5 ? "amber" : "green"}
          label={
            empty
              ? "데이터 수집 중"
              : data.sample_count < 5
                ? `표본 ${data.sample_count}건 · 적음`
                : `표본 ${data.sample_count}건`
          }
        />
        {data.as_of && <span className="v2-cap">기준일 {formatDateKo(data.as_of)}</span>}
      </div>

      {empty ? (
        <div className="v2-state">
          <h2>아직 시세 표본이 없어요</h2>
          <p>{data.note || "표본 0건이에요. 데이터 수집 중이라 숫자를 지어내지 않아요."}</p>
        </div>
      ) : (
        <>
          {data.sample_count < 5 && (
            <div className="v2-notice v2-notice--amber v2-mt12" role="note">
              <b>표본이 적어 시세로 단정하지 않아요</b>
              <span>지금은 표본 {data.sample_count}건이에요. 참고로만 봐 주세요.</span>
            </div>
          )}
          {data.groups.map((g) => (
            <div key={`${g.region}|${g.industry}`} className="v2-sec">
              <div className="v2-row">
                <h3 className="v2-h3">
                  {g.region} · {g.industry}
                </h3>
                <span className="v2-cap">표본 {g.sample_count}건</span>
                <SignalBadge level="neutral" label="희망가 기준" />
              </div>
              <div className="v2-mt8">
                <table className="v2-table v2-table--stack">
                  <caption>활성 양도 매물의 희망가로 계산한 참고 시세예요. 실거래 가격이 아니에요.</caption>
                  <thead>
                    <tr>
                      <th scope="col">구분</th>
                      <th scope="col" className="v2-num">중앙값</th>
                      <th scope="col">범위</th>
                    </tr>
                  </thead>
                  <tbody>
                    {([["1회당 가격", "회당", "/회", g.price_per_session], ["하루 가격", "하루", "/일", g.price_per_day]] as const).map(([label, unit, suffix, stats]) => stats && (
                      <tr key={label}>
                        <td className="v2-table__head">
                          <span className="v2-cellmain">{label}</span>
                          <span className="v2-cellsub">표본 {stats.sample_count}건</span>
                        </td>
                        <td className="v2-num" data-label={`중앙값 (${unit})`}>
                          <span className="v2-num">{formatKrw(stats.median)}</span>
                          <span className="v2-cellsub">{suffix}</span>
                        </td>
                        <td data-label={`범위 (${unit})`}>{rangeText(stats.min, stats.max)}</td>
                      </tr>
                    ))}
                    <tr>
                      <td className="v2-table__head">
                        <span className="v2-cellmain">희망가 총액</span>
                        <span className="v2-cellsub">표본 {g.asking_price.sample_count}건</span>
                      </td>
                      <td className="v2-num" data-label="중앙값 (총액)">
                        <span className="v2-num">{formatKrw(g.asking_price.median)}</span>
                      </td>
                      <td data-label="범위 (총액)">{rangeText(g.asking_price.min, g.asking_price.max)}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              {g.basis && <p className="v2-micro v2-mt8">{g.basis}</p>}
            </div>
          ))}
        </>
      )}
      {!empty && data.note && <p className="v2-micro v2-mt8">{data.note}</p>}
      <p className="v2-micro v2-mt8">시세는 등록된 매물의 희망가를 모은 참고 자료예요. 실제 거래 가격이 아닐 수 있어요.</p>
    </section>
  );
}

/* ───────────────────────── 매칭 ───────────────────────── */

function MatchesView({
  data,
}: {
  data: { items: MarketMatch[]; count: number; as_of?: string | null; max_score?: number; method?: string | null };
}) {
  const empty = data.count === 0 || data.items.length === 0;
  return (
    <section aria-label="이야기">
      <div className="v2-row">
        <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "데이터 수집 중" : `잘 맞는 짝 ${data.count}건`} />
        {data.as_of && <span className="v2-cap">기준일 {formatDateKo(data.as_of)}</span>}
      </div>
      {empty ? (
        <div className="v2-state">
          <h2>조건이 맞는 짝이 아직 없어요</h2>
          <p>모인 짝이 0건이에요. 데이터 수집 중이며, 양쪽이 동의하면 그때만 서로에게 알려 드려요.</p>
        </div>
      ) : (
        <div className="v2-mt8">
          {data.items.map((m) => (
            <article key={`${m.listing_id}-${m.wanted_id}`} className="v2-listing">
              <div className="v2-listing__top">
                <div className="v2-listing__main">
                  <h3 className="v2-listing__name">{listingTitle(m.listing)}</h3>
                  <p className="v2-listing__meta">
                    <span>{m.listing.industry}</span>
                    <span>{[m.listing.region, m.listing.district].filter(Boolean).join(" ")}</span>
                    {m.wanted.district && m.wanted.district !== m.listing.district && (
                      <span>양수 희망 {m.wanted.district}</span>
                    )}
                  </p>
                </div>
                <div className="v2-price">
                  <span className="v2-price__label">잘 맞는 정도</span>
                  {formatCount(m.score)}
                  <span className="v2-price__sub"> / {formatCount(m.max_score)}점</span>
                </div>
              </div>
              <div className="v2-kv">
                <span className="v2-kv__k">매물 희망가</span>
                <span className="v2-kv__v v2-num">
                  {m.listing.price !== null && m.listing.price !== undefined ? formatKrw(m.listing.price) : "미정"}
                </span>
              </div>
              <div className="v2-kv">
                <span className="v2-kv__k">양수 희망 예산</span>
                <span className="v2-kv__v v2-num">
                  {m.wanted.max_budget !== null && m.wanted.max_budget !== undefined
                    ? formatKrw(m.wanted.max_budget)
                    : "예산 조건 없음"}
                </span>
              </div>
              <div className="v2-kv">
                <span className="v2-kv__k">남은 횟수</span>
                <span className="v2-kv__v">
                  {m.listing.remaining_sessions !== null && m.listing.remaining_sessions !== undefined
                    ? `${formatCount(m.listing.remaining_sessions)}회`
                    : "미확인"}
                  {m.wanted.min_remaining_sessions !== null &&
                  m.wanted.min_remaining_sessions !== undefined
                    ? ` (희망 최소 ${formatCount(m.wanted.min_remaining_sessions)}회)`
                    : ""}
                </span>
              </div>
              {m.reasons.length > 0 && (
                <ul className="v2-altnotes">
                  {m.reasons.map((r) => (
                    <li key={r} className="v2-micro">· {r}</li>
                  ))}
                </ul>
              )}
              <div className="v2-row v2-mt8">
                <Link className="v2-btn v2-btn--outline v2-btn--sm" href={`/market/listings/${encodeURIComponent(m.listing_id)}/detail`}>
                  {m.listing.is_mine ? "내 매물 보기" : "매물 보고 신청하기"}
                </Link>
              </div>
            </article>
          ))}
        </div>
      )}
      <p className="v2-micro v2-mt8">
        잘 맞는 정도는 업종·지역·남은 횟수·예산·만료일을 정해진 비율로 비교한 값이에요. 조건이 맞는 후보를 보여 줄 뿐, 거래를 보증하지
        않아요. 연락처는 보여 주지 않아요.
      </p>
      <div className="v2-row v2-mt12">
        <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/market/cases">양도 이야기 모아 보기</Link>
      </div>
    </section>
  );
}

/* ───────────────────────── 양수 희망 등록 ───────────────────────── */

function WantedTab({
  list,
  loading,
  error,
  defaultRegion,
  defaultIndustry,
  onRegistered,
  onGoListings,
}: {
  list: { items: MarketWanted[]; count: number } | null;
  loading: boolean;
  error: V2ErrorInfo | null;
  defaultRegion: string;
  defaultIndustry: string;
  onRegistered: () => void;
  onGoListings: () => void;
}) {
  const [industry, setIndustry] = useState(defaultIndustry || "");
  const [region, setRegion] = useState(defaultRegion);
  const [district, setDistrict] = useState("");
  const [maxBudget, setMaxBudget] = useState("");
  const [minSessions, setMinSessions] = useState("");
  const [description, setDescription] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState<V2ErrorInfo | null>(null);
  const [done, setDone] = useState<MarketWanted | null>(null);
  const [invalid, setInvalid] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setDone(null);
    if (!industry) {
      setInvalid("업종을 골라 주세요 (헬스·필라테스).");
      return;
    }
    const reg = region.trim();
    if (reg.length < 1 || reg.length > 80) {
      setInvalid("지역은 1~80자로 적어 주세요 (예: 서울 금천구).");
      return;
    }
    let budget: number | undefined;
    if (maxBudget.trim() !== "") {
      const parsed = Number(maxBudget.trim());
      if (!Number.isInteger(parsed) || parsed < 0 || parsed > 1_000_000_000) {
        setInvalid("희망 예산은 0원 이상의 정수로 적어 주세요 (예: 150000).");
        return;
      }
      budget = parsed;
    }
    let sessions: number | undefined;
    if (minSessions.trim() !== "") {
      const parsed = Number(minSessions.trim());
      if (!Number.isInteger(parsed) || parsed < 0 || parsed > 1000) {
        setInvalid("최소 남은 횟수는 0~1000 사이의 정수로 적어 주세요.");
        return;
      }
      sessions = parsed;
    }
    setInvalid("");
    setSubmitError(null);
    setBusy(true);
    try {
      const body: WantedInput = {
        industry,
        region: reg,
        ...(district.trim() ? { district: district.trim() } : {}),
        ...(budget !== undefined ? { max_budget: budget } : {}),
        ...(sessions !== undefined ? { min_remaining_sessions: sessions } : {}),
        ...(description.trim() ? { description: description.trim() } : {}),
        match_consent: consent,
      };
      const created = await v2Api.registerWanted(body);
      setDone(created);
      setDistrict("");
      setMaxBudget("");
      setMinSessions("");
      setDescription("");
      setConsent(false);
      onRegistered();
    } catch (err) {
      setSubmitError(describeV2Error(err));
    } finally {
      setBusy(false);
    }
  }

  const empty = !list || list.count === 0 || list.items.length === 0;

  return (
    <section aria-label="구해요">
      <h2 className="v2-h2">구하는 이용권, 조건을 남겨 주세요</h2>
      <p className="v2-p v2-mt4">
        사고 싶은 이용권의 조건을 남겨 두면 파는 분이 동의한 매물과 조건이 맞을 때 알려 드려요. 적어 주신 예산은 희망가라 실제 거래
        금액은 아니에요.
      </p>

      <form className="v2-form v2-mt12" onSubmit={submit} noValidate>
        <div className="v2-grid2">
          <div className="v2-field">
            <label className="v2-label" htmlFor="wd-industry">업종</label>
            <select
              id="wd-industry"
              className="v2-select"
              value={industry}
              onChange={(e) => setIndustry(e.target.value)}
              disabled={busy}
            >
              <option value="">업종 선택</option>
              {CATEGORY_OPTIONS.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
          <div className="v2-field">
            <label className="v2-label" htmlFor="wd-region">지역 (시·구)</label>
            <input
              id="wd-region"
              className="v2-input"
              value={region}
              onChange={(e) => setRegion(e.target.value)}
              placeholder="예: 서울 금천구"
              maxLength={80}
              disabled={busy}
            />
          </div>
        </div>
        <div className="v2-grid2">
          <div className="v2-field">
            <label className="v2-label" htmlFor="wd-district">구·동 (선택)</label>
            <input
              id="wd-district"
              className="v2-input"
              value={district}
              onChange={(e) => setDistrict(e.target.value)}
              placeholder="예: 금천구"
              maxLength={40}
              disabled={busy}
            />
          </div>
          <div className="v2-field">
            <label className="v2-label" htmlFor="wd-budget">희망 예산 (원 · 선택)</label>
            <input
              id="wd-budget"
              className="v2-input v2-num"
              inputMode="numeric"
              pattern="[0-9]*"
              value={maxBudget}
              onChange={(e) => setMaxBudget(e.target.value.replace(/[^\d]/g, ""))}
              placeholder="예) 150000"
              disabled={busy}
            />
          </div>
        </div>
        <div className="v2-field">
          <label className="v2-label" htmlFor="wd-sessions">최소 남은 횟수 (선택)</label>
          <input
            id="wd-sessions"
            className="v2-input v2-num"
            inputMode="numeric"
            pattern="[0-9]*"
            value={minSessions}
            onChange={(e) => setMinSessions(e.target.value.replace(/[^\d]/g, ""))}
            placeholder="예) 10"
            disabled={busy}
          />
          <p className="v2-help">희망 예산은 실거래가가 아니에요. 비워 두면 예산 조건 없이 남겨요.</p>
        </div>
        <div className="v2-field">
          <label className="v2-label" htmlFor="wd-description">조건 메모 (선택)</label>
          <textarea
            id="wd-description"
            className="v2-textarea v2-textarea--short"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="예) 금천구, 주 3회 가능, 양도 수수료 판매자 부담"
            maxLength={300}
            disabled={busy}
          />
        </div>
        <label className="v2-check">
          <input type="checkbox" checked={consent} disabled={busy} onChange={(e) => setConsent(e.target.checked)} />
          <span>이 조건을 장터에 보여 주고, 맞는 매물과 이어 주는 데 동의해요</span>
        </label>
        <p className="v2-help">동의하지 않으면 나만 볼 수 있고 매칭되지 않아요. 나중에 ‘내 거래’에서 바꿀 수 있어요.</p>
        {invalid && (
          <p className="v2-help v2-errtext" role="alert">
            {invalid}
          </p>
        )}
        {submitError && (
          <div className="v2-notice" role="alert">
            <b>{submitError.title}</b>
            <span>{submitError.detail}</span>
            <p className="v2-micro">조건이 저장되지 않았어요. 입력한 내용은 이 화면에 그대로 두었어요.</p>
          </div>
        )}
        {done && (
          <div className="v2-notice v2-notice--success" role="status">
            <b>{done.match_consent ? "조건을 등록하고 매칭을 시작했어요" : "조건을 나만 보게 저장했어요"}</b>
            <span>
              {done.industry} · {done.region}
              {done.district ? ` ${done.district}` : ""}
              {done.max_budget !== null && done.max_budget !== undefined ? ` · 희망 예산 ${formatKrw(done.max_budget)}` : ""}
            </span>
          </div>
        )}
        <div className="v2-form__actions">
          <button type="submit" className="v2-btn" disabled={busy}>
            {busy ? "등록하는 중…" : "조건 등록하기"}
          </button>
          <button type="button" className="v2-btn v2-btn--outline" onClick={onGoListings}>
            넘겨요 보러 가기
          </button>
        </div>
      </form>

      <div className="v2-sec">
        <div className="v2-sec__head">
          <h3 className="v2-h3">등록된 구해요 조건</h3>
        </div>
        {error && (
          <div className="v2-notice" role="alert">
            <b>{error.title}</b>
            <span>{error.detail}</span>
          </div>
        )}
        {!error && loading && !list && (
          <p className="v2-p" role="status">등록된 조건을 불러오고 있어요.</p>
        )}
        {!error && list && (
          <>
            <div className="v2-row">
              <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "데이터 수집 중" : `구해요 ${list.count}건`} />
            </div>
            {empty ? (
              <p className="v2-p v2-mt8">아직 등록된 구해요 조건이 없어요. 첫 조건을 남겨 보세요.</p>
            ) : (
              <div className="v2-mt8">
                {list.items.map((w) => (
                  <article key={w.wanted_id} className="v2-listing">
                    <div className="v2-listing__top">
                      <div className="v2-listing__main">
                        <h4 className="v2-listing__name">
                          {w.industry} · {w.region}
                          {w.district ? ` ${w.district}` : ""}
                        </h4>
                        <p className="v2-listing__meta">
                          {w.min_remaining_sessions !== null && w.min_remaining_sessions !== undefined && (
                            <span>최소 남은 {formatCount(w.min_remaining_sessions)}회</span>
                          )}
                          {w.max_price_per_session !== null && w.max_price_per_session !== undefined && (
                            <span>회당 최대 {formatKrw(w.max_price_per_session)}</span>
                          )}
                          {w.min_days_left !== null && w.min_days_left !== undefined && (
                            <span>만료 {formatCount(w.min_days_left)}일 이상</span>
                          )}
                          {w.created_at && <span>{formatDateKo(w.created_at)} 등록</span>}
                        </p>
                      </div>
                      <div className="v2-price">
                        <span className="v2-price__label">희망 예산</span>
                        {w.max_budget !== null && w.max_budget !== undefined ? (
                          formatKrw(w.max_budget)
                        ) : (
                          <span className="v2-price__none">예산 미정</span>
                        )}
                      </div>
                    </div>
                    {w.description && <p className="v2-micro v2-mt4">{w.description}</p>}
                  </article>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}

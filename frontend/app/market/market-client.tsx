"use client";
/**
 * /market — 떼돈 장터: 매물 보기 / 양수 희망 등록 / 매칭 / 지역 시세 (UI05-01·03·12, Phase 2).
 * 백엔드 app/api/market.py · app/market/service.py 의 실제 응답 모양과 1:1.
 * - 표본 0건이면 "모으는 중"을 정직하게 표기하고, 없는 매물·시세를 지어내지 않는다.
 * - 시세 표본이 5건 미만이면 "매물이 적어서 정확하지 않을 수 있어요"를 함께 보여 준다.
 * - 매물·양수 희망 금액은 모두 희망가(실거래 통계 아님)다.
 * - API 미연결·오류면 성공처럼 보이지 않고 오류 상태와 다시 불러오기만 보여 준다.
 */
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { SignalBadge, V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { TdIcon } from "@/components/td/icon";
import { RowLink } from "@/components/td/flow";
import { Button } from "@/components/ui/basics";
import { Sheet } from "@/components/ui/interactive";
import { Select } from "@/components/ui/select";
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

type Conditions = { region: string; industry: string; geo: GeoRadius | null };
const NO_CONDITIONS: Conditions = { region: "", industry: "", geo: null };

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
  const [region, setRegion] = useState("");
  const [industry, setIndustry] = useState("");
  const [state, setState] = useState<LoadState>({ kind: "idle" });
  const [reloadTick, setReloadTick] = useState(0);
  // 내 위치 반경 검색(F06-03) — 위치는 이 요청에만 쓰고 저장하지 않는다
  const [geo, setGeo] = useState<GeoRadius | null>(null);
  // 찾는 조건 시트 — 고치는 동안에는 초안에만 두고, '이 조건으로 보기'를 눌러야 목록에 반영한다
  const [sheetOpen, setSheetOpen] = useState(false);
  const [draft, setDraft] = useState<Conditions>(NO_CONDITIONS);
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

  function openConditions() {
    setDraft({ region, industry, geo });
    setGeoMessage("");
    setSheetOpen(true);
  }

  function applyConditions(next: Conditions) {
    setState({ kind: "loading", tab });
    setRegion(next.region.trim());
    setIndustry(next.industry);
    setGeo(next.geo);
    setReloadTick((n) => n + 1);
    setSheetOpen(false);
  }

  function findNearby() {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGeoMessage("이 브라우저에서는 위치를 쓸 수 없어요. 지역으로 찾아 주세요.");
      return;
    }
    setGeoMessage("내 위치를 확인하고 있어요…");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setDraft((d) => ({
          ...d,
          geo: { lat: pos.coords.latitude, lng: pos.coords.longitude, radiusKm: d.geo?.radiusKm ?? DEFAULT_RADIUS_KM },
        }));
        setGeoMessage("내 위치를 찾았어요. 반경을 고르면 가까운 순으로 보여 드려요.");
      },
      (err) => setGeoMessage(geoErrorMessage(err.code)),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  }

  const nearby = tab === "listings" && geo !== null;
  const summary = [
    region || (nearby ? "" : "모든 지역"),
    nearby ? `내 위치 ${geo.radiusKm}km` : "",
    industry || "모든 업종",
  ].filter(Boolean).join(" · ");
  const filtered = Boolean(region || industry || nearby);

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

      {tab !== "matches" ? (
        <div className="mk-bar">
          <button type="button" className="mk-cond" aria-haspopup="dialog" aria-label={`찾는 조건 바꾸기. 지금은 ${summary}`} onClick={openConditions}>
            <TdIcon name="search" />
            <span>{summary}</span>
            <TdIcon name="down" />
          </button>
          {tab === "listings" && <Link className="v2-btn" href="/market/new">매물 올리기</Link>}
        </div>
      ) : (
        <p className="v2-micro">
          파는 이용권과 구하는 조건이 잘 맞는 순서로 보여 드려요.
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
            <p className="v2-micro">불러오지 못했어요. 다시 시도해 주세요.</p>
            <div className="v2-row v2-mt8">
              <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={reload}>
                다시 불러오기
              </button>
            </div>
          </div>
        )}

        {readyData !== null && tab === "listings" && (
          <ListingsView
            data={readyData as MarketList<MarketListing>}
            nearbyKm={geoRadius}
            filtered={filtered}
            onReload={reload}
            onShowAll={() => applyConditions({ region, industry, geo: null })}
            onClear={() => applyConditions(NO_CONDITIONS)}
            onGoWanted={() => changeTab("wanted")}
          />
        )}
        {readyData !== null && tab === "prices" && <PricesView data={readyData as MarketPrices} onReload={reload} />}
        {readyData !== null && tab === "matches" && (
          <MatchesView data={readyData as { items: MarketMatch[]; count: number; as_of?: string | null; max_score?: number; method?: string | null }} onReload={reload} />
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

      <nav className="mk-more" aria-label="장터 더 보기">
        <RowLink href="/market/deals" title="내 거래" sub="올린 매물과 주고받은 신청" />
        <RowLink href="/market/saved" title="찜한 매물" />
        <RowLink href="/check/listing" title="양도받기 전 점검" sub="판매글을 붙여넣으면 위험한 조건을 찾아요" />
        <RowLink href="/market/partners" title="제휴 혜택" />
      </nav>
      <div className="v41-market-lead mk-foot">
        <Sticker tone="lime">서로 OK해야 넘어가요</Sticker>
        <p className="v2-micro">연락처는 보여 주지 않아요. 신청이 수락되면 거래 대화로 이야기해요.</p>
      </div>

      <Sheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        title="어떤 이용권을 찾으세요?"
        footer={<>
          <Button variant="outline" onClick={() => { setDraft(NO_CONDITIONS); setGeoMessage(""); }}>조건 지우기</Button>
          <Button onClick={() => applyConditions(draft)}>이 조건으로 보기</Button>
        </>}
      >
        <form className="v2 mk-sheet" onSubmit={(e) => { e.preventDefault(); applyConditions(draft); }}>
          <Choices label="업종" value={draft.industry} onChange={(industry) => setDraft((d) => ({ ...d, industry }))}
            options={[{ value: "", label: "전체" }, ...CATEGORY_OPTIONS.map((c) => ({ value: c, label: c }))]} />
          <div className="v2-field">
            <label className="v2-label" htmlFor="mk-region">지역</label>
            <input
              id="mk-region"
              className="v2-input"
              value={draft.region}
              onChange={(e) => { const region = e.target.value; setDraft((d) => ({ ...d, region })); }}
              placeholder="예: 금천구"
              maxLength={40}
              enterKeyHint="search"
            />
            <span className="v2-micro">구·동까지만 적어 주세요. 집 주소는 받지 않아요.</span>
          </div>
          {tab === "listings" && (
            <div className="v2-field">
              {draft.geo ? (
                <>
                  <Choices label="내 위치에서" value={String(draft.geo.radiusKm)}
                    onChange={(km) => setDraft((d) => (d.geo ? { ...d, geo: { ...d.geo, radiusKm: Number(km) } } : d))}
                    options={RADIUS_OPTIONS_KM.map((km) => ({ value: String(km), label: `${km}km` }))} />
                  <button type="button" className="v2-linkbtn mk-clear" onClick={() => { setDraft((d) => ({ ...d, geo: null })); setGeoMessage(""); }}>위치 해제</button>
                </>
              ) : (
                <button type="button" className="v2-btn v2-btn--outline" onClick={findNearby}>내 위치로 찾기</button>
              )}
              <span className="v2-micro" role="status" aria-live="polite">
                {geoMessage || "내 위치는 저장하지 않아요. 매물 위치는 1km 정도 차이가 날 수 있어요."}
              </span>
            </div>
          )}
        </form>
      </Sheet>
    </V2Shell>
  );
}

/** 고를 게 몇 개뿐일 때 쓰는 한 줄 선택. 펼치지 않고 바로 눌러요. */
function Choices({ label, value, options, onChange }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (v: string) => void;
}) {
  return (
    <div className="v2-field" role="group" aria-label={label}>
      <span className="v2-label" aria-hidden="true">{label}</span>
      <div className="v2-tabs mk-choices">
        {options.map((o) => (
          <button key={o.value} type="button" className="v2-tab" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>
        ))}
      </div>
    </div>
  );
}

function AsOf({ date, onReload }: { date?: string | null; onReload: () => void }) {
  return (
    <span className="mk-asof">
      {date && <span className="v2-cap">기준일 {formatDateKo(date)}</span>}
      <button type="button" className="mk-reload" aria-label="새로 불러오기" onClick={onReload}><TdIcon name="refresh" /></button>
    </span>
  );
}

/* ───────────────────────── 매물 보기 ───────────────────────── */

function ListingsView({ data, nearbyKm, filtered, onReload, onShowAll, onClear, onGoWanted }: {
  data: MarketList<MarketListing>;
  nearbyKm: number | null;
  /** 지역·업종·내 위치 중 하나라도 걸려 있으면 true */
  filtered: boolean;
  onReload: () => void;
  onShowAll: () => void;
  onClear: () => void;
  onGoWanted: () => void;
}) {
  const hidden = nearbyKm !== null ? data.without_location_count ?? 0 : 0;
  const empty = data.count === 0 || data.items.length === 0;
  return (
    <section aria-label="넘겨요">
      <div className="v2-row">
        <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "모으는 중" : `넘겨요 ${data.count}건`} />
        <AsOf date={data.as_of} onReload={onReload} />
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
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={onClear}>조건 지우고 모두 보기</button>
        </div>
      ) : empty ? (
        <div className="v2-state">
          <h2>{filtered ? "이 조건에 맞는 이용권이 없어요" : "아직 넘길 이용권이 없어요"}</h2>
          <p>{filtered ? "찾은 매물이 0건이에요." : "모인 매물이 0건이에요."} 구하는 조건을 남겨 두면 맞는 매물이 올라올 때 알려 드려요.</p>
          <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={onGoWanted}>구하는 조건 남기기</button>
          {filtered && <button type="button" className="v2-linkbtn mk-clear" onClick={onClear}>조건 지우고 모두 보기</button>}
        </div>
      ) : (
        <div className="v2-mt8">
          {data.items.map((item) => (
            <article key={item.listing_id} className="v2-listing mk-card">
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
            </article>
          ))}
        </div>
      )}
      <p className="v2-micro v2-mt8">
        희망가는 판매자가 적은 금액이에요. 양도할 수 있는지, 수수료가 있는지는 센터에 꼭 확인해 주세요.
      </p>
    </section>
  );
}

/* ───────────────────────── 지역 시세 ───────────────────────── */

function PricesView({ data, onReload }: { data: MarketPrices; onReload: () => void }) {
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
              ? "모으는 중"
              : data.sample_count < 5
                ? `매물 ${data.sample_count}건 · 아직 적어요`
                : `매물 ${data.sample_count}건`
          }
        />
        <AsOf date={data.as_of} onReload={onReload} />
      </div>

      {empty ? (
        <div className="v2-state">
          <h2>아직 시세를 낼 매물이 없어요</h2>
          <p>{data.note || "매물이 모이면 시세를 보여 드릴게요."}</p>
        </div>
      ) : (
        <>
          {data.sample_count < 5 && (
            <div className="v2-notice v2-notice--amber v2-mt12" role="note">
              <b>매물이 적어서 정확하지 않을 수 있어요</b>
              <span>지금은 {data.sample_count}건뿐이에요. 참고로만 봐 주세요.</span>
            </div>
          )}
          {data.groups.map((g) => (
            <div key={`${g.region}|${g.industry}`} className="v2-sec">
              <div className="v2-row">
                <h3 className="v2-h3">
                  {g.region} · {g.industry}
                </h3>
                <span className="v2-cap">매물 {g.sample_count}건</span>
                <SignalBadge level="neutral" label="희망가 기준" />
              </div>
              <div className="v2-mt8">
                <table className="v2-table v2-table--stack">
                  <caption>지금 올라온 매물의 희망가로 계산했어요. 실제 거래 가격이 아니에요.</caption>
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
                          <span className="v2-cellsub">{stats.sample_count}건</span>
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
                        <span className="v2-cellsub">{g.asking_price.sample_count}건</span>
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
      <p className="v2-micro v2-mt8">희망가를 모은 참고 자료예요. 실제 거래 가격과 다를 수 있어요.</p>
    </section>
  );
}

/* ───────────────────────── 매칭 ───────────────────────── */

function MatchesView({
  data,
  onReload,
}: {
  data: { items: MarketMatch[]; count: number; as_of?: string | null; max_score?: number; method?: string | null };
  onReload: () => void;
}) {
  const empty = data.count === 0 || data.items.length === 0;
  return (
    <section aria-label="이야기">
      <div className="v2-row">
        <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "모으는 중" : `잘 맞는 짝 ${data.count}건`} />
        <AsOf date={data.as_of} onReload={onReload} />
      </div>
      {empty ? (
        <div className="v2-state">
          <h2>조건이 맞는 짝이 아직 없어요</h2>
          <p>아직 맞는 짝이 없어요. 두 분 모두 동의했을 때만 서로 알려 드려요.</p>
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
                      <span>구하는 곳 {m.wanted.district}</span>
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
                <span className="v2-kv__k">희망 예산</span>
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
                    : "모름"}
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
        업종·지역·남은 횟수·예산·만료일이 얼마나 맞는지 비교했어요. 거래를 보증하지는 않아요. 연락처는 보여 주지 않아요.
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
        사고 싶은 이용권의 조건을 남겨 주세요. 맞는 매물이 올라오면 알려 드려요.
      </p>

      <form className="v2-form v2-mt12" onSubmit={submit} noValidate>
        <div className="v2-grid2">
          <div className="v2-field">
            <label className="v2-label" htmlFor="wd-industry">업종</label>
            <Select id="wd-industry" label="업종" value={industry} disabled={busy} onChange={setIndustry}
              options={[{ value: "", label: "업종 선택" }, ...CATEGORY_OPTIONS]} />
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
          <p className="v2-help">비워 두면 예산과 상관없이 찾아요.</p>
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
        <p className="v2-help">동의하지 않으면 나만 볼 수 있어요. ‘내 거래’에서 언제든 바꿀 수 있어요.</p>
        {invalid && (
          <p className="v2-help v2-errtext" role="alert">
            {invalid}
          </p>
        )}
        {submitError && (
          <div className="v2-notice" role="alert">
            <b>{submitError.title}</b>
            <span>{submitError.detail}</span>
            <p className="v2-micro">저장하지 못했어요. 적은 내용은 그대로 있어요.</p>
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
              <SignalBadge level={empty ? "neutral" : "green"} label={empty ? "모으는 중" : `구해요 ${list.count}건`} />
            </div>
            {empty ? (
              <p className="v2-p v2-mt8">아직 구하는 분이 없어요. 첫 조건을 남겨 보세요.</p>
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

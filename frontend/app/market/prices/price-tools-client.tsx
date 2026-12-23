"use client";
/**
 * /market/prices — 가격 챙기기 (F07-01·02·05·07·08).
 * 여기서 남긴 가격·알림·업체는 이 계정에만 저장된다. 다른 이용자의 시세에 섞이지 않는다.
 */
import { useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Guard } from "@/components/td/ui";
import { AmountField, DateField, amountOf, todayKst } from "@/components/ui/fields";
import { request } from "@/lib/api";
import {
  alertCondition, alertStatus, downloadFile, failText, reportStatus,
  type PriceAlert, type PriceReport, type PriceSample, type Vendor,
} from "@/lib/plan-price";
import { formatDateKo, formatKrw } from "@/lib/v2-format";
import { unitCompareText, unitPriceQuery, type UnitPriceResult } from "@/lib/unit-price";

type List<T> = { count: number; items: T[] };
type Data = { samples: PriceSample[]; reports: PriceReport[]; alerts: PriceAlert[]; vendors: Vendor[] };
type Note = { at: string; ok?: string; bad?: string } | null;
const INDUSTRIES = ["헬스", "필라테스"] as const;
const post = <T,>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });

export function PriceToolsClient() {
  const [industry, setIndustry] = useState<string>("헬스");
  const [region, setRegion] = useState("");
  const [note, setNote] = useState<Note>(null);
  const { busy, run } = useAction();
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [samples, reports, alerts, vendors] = await Promise.all([
      request<List<PriceSample>>("/api/market/price-samples", { signal }),
      request<List<PriceReport>>("/api/market/price-reports", { signal }),
      request<List<PriceAlert>>("/api/market/price-alerts", { signal }),
      request<List<Vendor>>("/api/market/vendors", { signal }),
    ]);
    return { samples: samples.items, reports: reports.items, alerts: alerts.items, vendors: vendors.items };
  });
  /** 결과는 누른 버튼이 있는 구역(at)에 보여 준다. */
  const act = (at: string, key: string, job: () => Promise<string>) => run(key, async () => {
    setNote(null);
    try { const ok = await job(); setNote({ at, ok }); reload(); } catch (e) { setNote({ at, bad: failText(e) }); }
  });
  const place = region.trim();

  return (
    <ProductShell current="/market" back="/market" title="가격 챙기기">
      <p className="p mt-8">본 가격을 남기고, 원하는 가격이 되면 알려 드려요. 여기 남긴 내용은 나만 볼 수 있어요.</p>

      <section className="mt-16" aria-label="업종과 지역">
        <div className="field">
          <label htmlFor="pt-industry">업종</label>
          <select id="pt-industry" className="inp" value={industry} onChange={(e) => setIndustry(e.target.value)}>
            {INDUSTRIES.map((x) => <option key={x}>{x}</option>)}
          </select>
        </div>
        <div className="field mt-12">
          <label htmlFor="pt-region">지역 (시·구)</label>
          <input id="pt-region" className="inp" value={region} maxLength={80} placeholder="예: 서울 금천구" onChange={(e) => setRegion(e.target.value)} />
          <p className="help">아래에서 가격, 알림, 업체를 남길 때 이 업종과 지역을 써요.</p>
        </div>
      </section>

      {error ? <Failed message={error} onRetry={reload} /> : !data ? <Loading>남긴 가격을 불러오고 있어요.</Loading> : <>
        <section aria-labelledby="pt-alerts">
          <h2 className="grp" id="pt-alerts">목표 가격 알림</h2>
          <AlertForm disabled={!!busy || !place} busy={busy === "alert"} onSubmit={(body) => act("alerts", "alert", async () => {
            const out = await post<{ created: boolean; evaluation?: { reached_count: number } }>("/api/market/price-alerts", { industry, region: place, ...body });
            if (!out.created) return "같은 조건의 알림을 이미 지켜보고 있어요.";
            return out.evaluation?.reached_count ? "이미 목표 가격이에요. 알림함에 남겨 뒀어요." : "알림을 저장했어요.";
          })} />
          {!place && <p className="cap mt-8">먼저 위에서 지역을 적어 주세요.</p>}
          <Result at="alerts" note={note} />
          {data.alerts.length === 0 ? <p className="sub mt-12">아직 저장한 알림이 없어요.</p> : <>
            <ul className="mt-12">
              {data.alerts.map((a) => (
                <li key={a.alert_id} className="rowlink">
                  <span className="t"><b>{a.region} · {a.industry}</b><span>{alertCondition(a)}</span><span>{alertStatus(a)}</span></span>
                  <button type="button" className="btn sec xs" style={{ flex: "none", width: "auto" }} disabled={!!busy}
                    aria-label={`${a.region} ${a.industry} 알림 지우기`}
                    onClick={() => act("alerts", `del-${a.alert_id}`, async () => {
                      await request(`/api/market/price-alerts/${encodeURIComponent(a.alert_id)}`, { method: "DELETE" });
                      return "알림을 지웠어요.";
                    })}>지우기</button>
                </li>
              ))}
            </ul>
            {data.alerts.some((a) => a.status === "watching") && <button type="button" className="btn sec sm mt-12" disabled={!!busy} onClick={() => act("alerts", "check", async () => {
              const out = await post<{ reached_count: number }>("/api/market/price-alerts/evaluate", {});
              return out.reached_count ? `목표 가격에 도달한 알림이 ${out.reached_count}건 있어요.` : "지켜보는 알림은 아직 목표 가격이 아니에요.";
            })}>{busy === "check" ? "확인하는 중…" : "지금 가격 확인하기"}</button>}
          </>}
          <p className="cap mt-8">가격을 새로 남기거나 &lsquo;지금 가격 확인하기&rsquo;를 누르면 바로 비교해요.</p>
        </section>

        <section aria-labelledby="pt-unit">
          <h2 className="grp" id="pt-unit">하루 단가 비교</h2>
          <p className="sub">기간제 이용권 가격을 만료일(또는 이용 기간)과 함께 적어, 하루 단가가 주변 시세보다 싼지 비교해요.</p>
          <UnitPriceCheck industry={industry} region={place} />
        </section>

        <section aria-labelledby="pt-add">
          <h2 className="grp" id="pt-add">본 가격 남기기</h2>
          <PriceForm disabled={!!busy || !place} busy={busy === "price"} onSubmit={(kind, body) => act("add", "price", async () => {
            await post(kind === "public" ? "/api/market/price-samples" : "/api/market/price-reports", { industry, region: place, ...body });
            return kind === "public" ? "공개 가격으로 저장했어요. 내 시세에 바로 들어가요." : "들은 가격으로 저장했어요. 확인된 가격이 아니라 시세에는 넣지 않아요.";
          })} />
          {!place && <p className="cap mt-8">먼저 위에서 지역을 적어 주세요.</p>}
          <Result at="add" note={note} />
          {data.samples.length + data.reports.length > 0 && <>
            <h3 className="lbl-s mt-16">내가 남긴 가격</h3>
            <ul>
              {data.samples.map((s) => <PriceRow key={s.sample_id} row={s} status="공개 가격 · 시세에 포함" url={s.source_url} />)}
              {data.reports.map((r) => <PriceRow key={r.report_id} row={r} status={reportStatus(r.verification_status)} />)}
            </ul>
          </>}
        </section>

        <section aria-labelledby="pt-report">
          <h2 className="grp" id="pt-report">가격 보고서</h2>
          <p className="sub">{place ? `${place} · ${industry}` : `모든 지역 · ${industry}`} 가격을 출처, 확인한 날과 함께 PDF로 정리해요.</p>
          <button type="button" className="btn sec mt-12" disabled={!!busy} onClick={() => act("report", "pdf", async () => {
            const q = new URLSearchParams({ industry, ...(place ? { region: place } : {}) });
            await downloadFile(`/api/market/price-report/pdf?${q}`, "ttedon-price-report.pdf");
            return "보고서 내려받기를 시작했어요.";
          })}>{busy === "pdf" ? "만드는 중…" : "PDF로 받기"}</button>
          <Result at="report" note={note} />
        </section>

        <section aria-labelledby="pt-vendors">
          <h2 className="grp" id="pt-vendors">살펴보는 업체</h2>
          <VendorForm disabled={!!busy || !place} busy={busy === "vendor"} onSubmit={(body) => act("vendors", "vendor", async () => {
            const v = await post<Vendor>("/api/market/vendors", { industry, region: place, ...body });
            return v.business_status_checked ? `업체를 저장했어요. 사업자 상태: ${v.business_status_label}` : "업체를 저장했어요. 사업자 상태는 확인하지 못했어요.";
          })} />
          <Result at="vendors" note={note} />
          {data.vendors.length === 0 ? <p className="sub mt-12">아직 저장한 업체가 없어요.</p> : (
            <ul className="mt-12">
              {data.vendors.map((v) => (
                <li key={v.vendor_id} className="rowlink">
                  <span className="t"><b>{[v.name, v.branch].filter(Boolean).join(" ")}</b>
                    <span>{v.industry} · {v.region} {v.district}</span>
                    <span>{v.business_status_checked ? `사업자 상태: ${v.business_status_label}` : "사업자 상태 미확인"}</span></span>
                </li>
              ))}
            </ul>
          )}
          <a className="btn sec mt-12" href="/market/vendors/compare">같은 업종 업체 나란히 비교하기</a>
        </section>
      </>}
    </ProductShell>
  );
}

function Result({ at, note }: { at: string; note: Note }) {
  const mine = note?.at === at ? note : null;
  return <>
    <div aria-live="polite">{mine?.ok && <Guard icon="check">{mine.ok}</Guard>}</div>
    {mine?.bad && <div className="td-err mt-12" role="alert">{mine.bad}</div>}
  </>;
}

function PriceRow({ row, status, url }: { row: PriceSample | PriceReport; status: string; url?: string | null }) {
  return (
    <li className="rowlink">
      <span className="t">
        <b>{row.business_name || `${row.region} · ${row.industry}`}</b>
        <span>{formatKrw(row.price)}{row.price_per_session != null ? ` · 1회 ${formatKrw(row.price_per_session)}` : ""}{row.price_per_day != null ? ` · 하루 ${formatKrw(row.price_per_day)}` : ""}</span>
        <span>{formatDateKo(row.observed_on)} 확인 · {url ? <a className="link" href={url} target="_blank" rel="noreferrer noopener">{row.source}</a> : row.source}</span>
        <span>{status}</span>
      </span>
    </li>
  );
}

/** 하루 단가·회당 단가를 시세와 비교한다(F07-04). 결과는 서버 계산값 그대로 보여 준다. */
function UnitPriceCheck({ industry, region }: { industry: string; region: string }) {
  const [price, setPrice] = useState("");
  const [expiresOn, setExpiresOn] = useState("");
  const [durationDays, setDurationDays] = useState("");
  const [sessions, setSessions] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<UnitPriceResult | null>(null);
  const n = amountOf(price);
  const days = durationDays.replace(/\D/g, "");
  const ready = !!n && n > 0 && !!(expiresOn || days) || (!!n && Number(sessions) > 0);
  async function check() {
    if (busy || !n) return;
    setBusy(true); setError("");
    try {
      const q = unitPriceQuery({ price: n, expiresOn: expiresOn || undefined, durationDays: expiresOn ? undefined : days, remainingSessions: sessions, industry, region });
      setResult(await request<UnitPriceResult>(`/api/market/unit-price?${q}`));
    } catch (e) { setError(failText(e)); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (ready) check(); }}>
      <AmountField id="up-price" className="mt-12" label="이용권 가격" value={price} onChange={setPrice} max={100_000_000} placeholder="예: 300,000" />
      <DateField id="up-exp" className="mt-12" label="만료일 (선택)" value={expiresOn} onChange={setExpiresOn} help="기간권의 남은 기간을 알면 하루 단가를 계산해요." />
      {!expiresOn && <div className="field mt-12"><label htmlFor="up-days">또는 이용 기간 (일)</label>
        <input id="up-days" className="inp num" inputMode="numeric" value={durationDays} maxLength={4} placeholder="예: 30"
          onChange={(e) => setDurationDays(e.target.value.replace(/\D/g, ""))} /></div>}
      <div className="field mt-12"><label htmlFor="up-sess">남은 횟수 (선택)</label>
        <input id="up-sess" className="inp num" inputMode="numeric" value={sessions} maxLength={5} placeholder="예: 18"
          onChange={(e) => setSessions(e.target.value.replace(/\D/g, ""))} /></div>
      <button type="submit" className="btn sec mt-12" disabled={busy || !ready}>{busy ? "비교하는 중…" : "하루 단가 비교하기"}</button>
      {error && <div className="td-err mt-12" role="alert">{error}</div>}
      {result && <div className="mt-12">
        <p className="sub">{result.as_of} 기준 · 입력 {formatKrw(result.input.price)}{result.input.days_left != null ? ` · ${result.input.days_left}일` : ""}{result.input.remaining_sessions != null ? ` · ${result.input.remaining_sessions}회` : ""}</p>
        {result.status === "insufficient_input" ? <p className="sub">{result.note}</p> : (
          <div className="kv">
            {result.unit_prices.price_per_day != null && <><span className="k">하루 단가</span><span className="v num">{formatKrw(result.unit_prices.price_per_day)}<small>{unitCompareText(result.comparison.price_per_day)}</small></span></>}
            {result.unit_prices.price_per_session != null && <><span className="k">1회 단가</span><span className="v num">{formatKrw(result.unit_prices.price_per_session)}<small>{unitCompareText(result.comparison.price_per_session)}</small></span></>}
            {result.unit_prices.price_per_month != null && <><span className="k">월 단가</span><span className="v num">{formatKrw(result.unit_prices.price_per_month)}</span></>}
          </div>
        )}
        <p className="cap mt-8">{result.note}</p>
      </div>}
    </form>
  );
}

function AlertForm({ disabled, busy, onSubmit }: { disabled: boolean; busy: boolean; onSubmit: (body: { target_price: number; unit: string; direction: string }) => void }) {
  const [price, setPrice] = useState("");
  const [unit, setUnit] = useState("price_per_session");
  const [direction, setDirection] = useState("below");
  const n = amountOf(price);
  return (
    <form onSubmit={(e: FormEvent) => { e.preventDefault(); if (n) onSubmit({ target_price: n, unit, direction }); }}>
      <div className="seg" role="group" aria-label="가격 기준">
        {([["price_per_session", "1회 가격"], ["asking_price", "전체 가격"]] as const).map(([k, label]) => (
          <button key={k} type="button" aria-pressed={unit === k} onClick={() => setUnit(k)}>{label}</button>
        ))}
      </div>
      <AmountField id="pt-target" className="mt-12" label="목표 가격" value={price} onChange={setPrice} max={100_000_000} placeholder="예: 15,000" />
      <div className="seg mt-12" role="group" aria-label="알림 조건">
        {([["below", "이하가 되면"], ["above", "이상이 되면"]] as const).map(([k, label]) => (
          <button key={k} type="button" aria-pressed={direction === k} onClick={() => setDirection(k)}>{label}</button>
        ))}
      </div>
      <button type="submit" className="btn pri mt-12" disabled={disabled || !n || n > 100_000_000}>{busy ? "저장하는 중…" : "알림 저장하기"}</button>
    </form>
  );
}

function PriceForm({ disabled, busy, onSubmit }: { disabled: boolean; busy: boolean; onSubmit: (kind: "public" | "heard", body: Record<string, unknown>) => void }) {
  const today = todayKst();
  const [kind, setKind] = useState<"public" | "heard">("public");
  const [name, setName] = useState("");
  const [price, setPrice] = useState("");
  const [sessions, setSessions] = useState("");
  const [durationDays, setDurationDays] = useState("");
  const [on, setOn] = useState(today);
  const [source, setSource] = useState("");
  const [url, setUrl] = useState("");
  const n = amountOf(price);
  const count = sessions ? Number(sessions) : undefined;
  const days = durationDays ? Number(durationDays) : undefined;
  const ready = n != null && n > 0 && n <= 100_000_000 && !!source.trim() && !!on && on <= today && (count === undefined || (count >= 1 && count <= 10_000)) && (days === undefined || (days >= 1 && days <= 3650));
  return (
    <form onSubmit={(e: FormEvent) => {
      e.preventDefault();
      if (!ready) return;
      onSubmit(kind, {
        price: n, observed_on: on, source: source.trim(),
        ...(name.trim() ? { business_name: name.trim() } : {}),
        ...(count !== undefined ? { remaining_sessions: count } : {}),
        ...(days !== undefined ? { duration_days: days } : {}),
        ...(kind === "public" && url.trim() ? { source_url: url.trim() } : {}),
      });
    }}>
      <div className="seg" role="group" aria-label="가격 종류">
        {([["public", "공개된 가격"], ["heard", "상담에서 들은 가격"]] as const).map(([k, label]) => (
          <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}>{label}</button>
        ))}
      </div>
      <div className="field mt-12"><label htmlFor="pt-name">업체 이름 (선택)</label>
        <input id="pt-name" className="inp" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></div>
      <AmountField id="pt-price" className="mt-12" label="전체 가격" value={price} onChange={setPrice} max={100_000_000} />
      <AmountField id="pt-sessions" className="mt-12" label="횟수 (선택)" unit="회" value={sessions} onChange={(v) => setSessions(v.replace(/\D/g, ""))} max={10_000} placeholder="예: 30" help="횟수를 적으면 1회 가격도 계산해요." />
      <AmountField id="pt-days" className="mt-12" label="이용 기간 (선택)" unit="일" value={durationDays} onChange={(v) => setDurationDays(v.replace(/\D/g, ""))} max={3650} placeholder="예: 30" help="기간제 이용권이면 하루 단가도 계산해요." />
      <DateField id="pt-on" className="mt-12" label="확인한 날" value={on} onChange={setOn} max={today} />
      <div className="field mt-12"><label htmlFor="pt-source">어디서 봤나요?</label>
        <input id="pt-source" className="inp" value={source} maxLength={120} placeholder={kind === "public" ? "예: 업체 홈페이지 가격표" : "예: 방문 상담"} onChange={(e) => setSource(e.target.value)} />
        <p className="help">직원 이름이나 전화번호는 적지 마세요.</p></div>
      {kind === "public" && <div className="field mt-12"><label htmlFor="pt-url">가격이 나온 주소 (선택)</label>
        <input id="pt-url" className="inp" type="url" value={url} maxLength={300} placeholder="https://" onChange={(e) => setUrl(e.target.value)} /></div>}
      <button type="submit" className="btn pri mt-12" disabled={disabled || !ready}>{busy ? "저장하는 중…" : "가격 저장하기"}</button>
    </form>
  );
}

function VendorForm({ disabled, busy, onSubmit }: { disabled: boolean; busy: boolean; onSubmit: (body: Record<string, string>) => void }) {
  const [name, setName] = useState("");
  const [district, setDistrict] = useState("");
  const [biz, setBiz] = useState("");
  const digits = biz.replace(/\D/g, "");
  const ready = !!name.trim() && !!district.trim() && (digits.length === 0 || digits.length === 10);
  return (
    <form onSubmit={(e: FormEvent) => {
      e.preventDefault();
      if (ready) onSubmit({ name: name.trim(), district: district.trim(), ...(digits ? { business_number: digits } : {}) });
    }}>
      <div className="field"><label htmlFor="pt-vendor">업체 이름</label>
        <input id="pt-vendor" className="inp" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></div>
      <div className="field mt-12"><label htmlFor="pt-district">동네</label>
        <input id="pt-district" className="inp" value={district} maxLength={40} placeholder="예: 가산동" onChange={(e) => setDistrict(e.target.value)} /></div>
      <div className="field mt-12"><label htmlFor="pt-biz">사업자번호 (선택)</label>
        <input id="pt-biz" className="inp num" inputMode="numeric" value={biz} maxLength={12} placeholder="숫자 10자리" onChange={(e) => setBiz(e.target.value)} />
        <p className="help">적으면 영업 중인지 확인해요. 번호는 일부를 가려서 저장해요.</p></div>
      <button type="submit" className="btn sec mt-12" disabled={disabled || !ready}>{busy ? "저장하는 중…" : "업체 저장하기"}</button>
    </form>
  );
}

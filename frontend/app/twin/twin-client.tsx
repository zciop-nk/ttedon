"use client";
/**
 * /twin — 돈의 디지털 트윈 + 사용 빈도 시뮬레이션.
 * - 분야별 분리 집계: 이용권 잔여가치·받을 차용금·갚을 차용금·환불 예정액·30일 만료 위험은
 *   서로 다른 돈이라 하나로 합산하지 않는다(서버 no_combined_total=true를 그대로 따른다).
 * - 시뮬레이션: current_pace / reduced / pause × 30/90일 손실(만료 소멸 예상)과
 *   본전까지 필요한 주당 횟수, 대안(계속·휴회·양도·해지) 비교표.
 * - 생활 변화 시나리오(F02-04): 이직·이사·부상·출산·출장·육아 등 1~5종을 동시에 골라
 *   기준선(지금 속도) 대비 30일·60일·90일 손실을 다시 계산해 비교한다
 *   (`E2-10-0045` 60일 시나리오 UI · `E2-09-0027` 90일 비교 UI).
 * - API 미연결·오류면 숫자를 지어내지 않고 오류 상태만 보여 준다.
 */
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { DisclaimerLine, LedgerCard, MoneyRow, SignalBadge, V2Shell } from "@/components/v2";
import { SecHead, Sticker } from "@/components/td/v41";
import {
  describeV2Error,
  v2Api,
  type LifeScenarioComparison,
  type LifeScenariosResult,
  type TwinHorizon,
  type TwinLoanItem,
  type TwinPassItem,
  type TwinPassSimulation,
  type TwinRefundItem,
  type TwinRiskItem,
  type TwinScenario,
  type TwinScenarioName,
  type TwinSection,
  type TwinSimulateResult,
  type TwinSummary,
  type V2ErrorInfo,
} from "@/lib/v2-api";
import {
  LIFE_CHANGE_OPTIONS,
  MAX_LIFE_CHANGES,
  describeLifeDelta,
  lifeOptionLabel,
  previewCombinedFactor,
  toggleLifeChange,
} from "@/lib/life-scenario";
import { dDayLabel, formatCount, formatDateKo, formatKrw, formatWeeklyUses } from "@/lib/v2-format";

type SummaryState =
  | { kind: "loading" }
  | { kind: "ready"; summary: TwinSummary }
  | { kind: "error"; error: V2ErrorInfo };

type SimState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; result: TwinSimulateResult }
  | { kind: "error"; error: V2ErrorInfo };

type LifeState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; result: LifeScenariosResult }
  | { kind: "error"; error: V2ErrorInfo };

const SCENARIO_META: { key: TwinScenarioName; label: string; hint: string }[] = [
  { key: "current_pace", label: "지금 속도 그대로", hint: "×1" },
  { key: "reduced", label: "절반으로 줄임", hint: "×0.5" },
  { key: "pause", label: "잠시 멈춤", hint: "×0" },
];

const PACE_SOURCE_LABEL: Record<string, string> = {
  override: "직접 입력",
  usage_log: "사용 기록",
  contract_elapsed: "계약 경과일",
  no_usage: "사용 기록 0회",
  insufficient_data: "기록 부족",
};

type FilterKey = "all" | "passes" | "loans" | "refunds" | "risk";
/** 요약 칸용 짧은 금액: 만 원 단위로 떨어지면 "576만 원", 아니면 원 단위 그대로. 서버 값은 그대로 두고 표기만 줄여요. */
const shortKrw = (v: number) => v === 0 ? "0원" : v % 10000 === 0 ? `${(v / 10000).toLocaleString("ko-KR")}만 원` : formatKrw(v);

const INVALID_WEEKLY: V2ErrorInfo = {
  status: 0,
  code: "invalid_input",
  title: "주당 사용 횟수를 다시 확인해 주세요",
  detail: "0 이상의 숫자로 적어 주세요. 비워 두면 사용 기록으로 계산해요.",
  disconnected: false,
};

export function TwinClient() {
  const [summaryState, setSummaryState] = useState<SummaryState>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [passId, setPassId] = useState("");
  const [weeklyInput, setWeeklyInput] = useState("");
  const [simState, setSimState] = useState<SimState>({ kind: "idle" });
  const [lifeSelected, setLifeSelected] = useState<string[]>([]);
  const [lifeState, setLifeState] = useState<LifeState>({ kind: "idle" });
  const [lifeLimit, setLifeLimit] = useState(false);
  const [filter, setFilter] = useState<FilterKey>("all");
  const simAbort = useRef<AbortController | null>(null);
  const lifeAbort = useRef<AbortController | null>(null);
  const passIdRef = useRef("");

  const simulate = useCallback((pid: string, weekly: string) => {
    if (!pid) return;
    const trimmed = weekly.trim();
    const parsed = trimmed === "" ? undefined : Number(trimmed);
    if (parsed !== undefined && (!Number.isFinite(parsed) || parsed < 0)) {
      setSimState({ kind: "error", error: INVALID_WEEKLY });
      return;
    }
    simAbort.current?.abort();
    const controller = new AbortController();
    simAbort.current = controller;
    setSimState({ kind: "loading" });
    v2Api
      .simulateTwin({ pass_id: pid, ...(parsed !== undefined ? { current_weekly_uses: parsed } : {}) }, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setSimState({ kind: "ready", result });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setSimState({ kind: "error", error: describeV2Error(err) });
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .getTwinSummary({ signal: controller.signal })
      .then((summary) => {
        if (controller.signal.aborted) return;
        setSummaryState({ kind: "ready", summary });
        // 요약이 오면 첫 이용권(또는 보던 이용권)을 골라 바로 서버 계산을 돌린다. 지어내는 값 없음.
        const list = summary.passes_remaining_value.items;
        const chosen = list.find((p) => p.record_id === passIdRef.current) ?? list[0];
        if (chosen) {
          passIdRef.current = chosen.record_id;
          setPassId(chosen.record_id);
          simulate(chosen.record_id, "");
        }
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setSummaryState({ kind: "error", error: describeV2Error(err) });
      });
    return () => controller.abort();
  }, [attempt, simulate]);

  useEffect(() => () => {
    simAbort.current?.abort();
    lifeAbort.current?.abort();
  }, []);

  const passes = summaryState.kind === "ready" ? summaryState.summary.passes_remaining_value.items : [];

  function retrySummary() {
    setSummaryState({ kind: "loading" });
    setSimState({ kind: "idle" });
    lifeAbort.current?.abort();
    setLifeState({ kind: "idle" });
    setAttempt((n) => n + 1);
  }

  function changePass(next: string) {
    passIdRef.current = next;
    setWeeklyInput("");
    setPassId(next);
    simulate(next, "");
    // 다른 이용권의 생활 변화 결과가 남지 않게 지운다.
    lifeAbort.current?.abort();
    setLifeState({ kind: "idle" });
  }

  function submitWeekly(e: FormEvent) {
    e.preventDefault();
    simulate(passId, weeklyInput);
  }

  function toggleLife(kind: string) {
    const next = toggleLifeChange(lifeSelected, kind);
    if (next.limitReached) {
      setLifeLimit(true);
      return;
    }
    setLifeLimit(false);
    setLifeSelected(next.selected);
    // 고른 변화가 바뀌면 예전 결과는 더 이상 이 선택의 답이 아니다.
    lifeAbort.current?.abort();
    setLifeState({ kind: "idle" });
  }

  function runLife() {
    if (!passId || lifeSelected.length === 0) return;
    const trimmed = weeklyInput.trim();
    const parsed = trimmed === "" ? undefined : Number(trimmed);
    if (parsed !== undefined && (!Number.isFinite(parsed) || parsed < 0)) {
      setLifeState({ kind: "error", error: INVALID_WEEKLY });
      return;
    }
    lifeAbort.current?.abort();
    const controller = new AbortController();
    lifeAbort.current = controller;
    setLifeLimit(false);
    setLifeState({ kind: "loading" });
    v2Api
      .lifeScenarios(
        {
          pass_id: passId,
          changes: lifeSelected.map((kind) => ({ kind })),
          ...(parsed !== undefined ? { current_weekly_uses: parsed } : {}),
        },
        { signal: controller.signal },
      )
      .then((result) => {
        if (!controller.signal.aborted) setLifeState({ kind: "ready", result });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setLifeState({ kind: "error", error: describeV2Error(err) });
      });
  }

  const summary = summaryState.kind === "ready" ? summaryState.summary : null;

  return (
    <V2Shell tab current="/twin" width="wide" title="내 돈">
      {summaryState.kind === "loading" && (
        <div className="v2-state" role="status" aria-live="polite">
          <span className="v2-state__icon" aria-hidden="true">
            <span className="v2-state__won">₩</span>
          </span>
          <h2>내 돈 기록을 불러오고 있어요</h2>
          <p>이용권·차용금·환불 예정액을 분야별로 모으고 있어요.</p>
        </div>
      )}

      {summaryState.kind === "error" && (
        <div className="v2-state" role="alert">
          <span className="v2-state__icon" data-tone="due" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 4.5 20.5 19h-17z" />
              <path d="M12 10v4M12 16.6v.1" />
            </svg>
          </span>
          <h2>{summaryState.error.title}</h2>
          <p>{summaryState.error.detail}</p>
          <div className="v2-row">
            <button type="button" className="v2-btn v2-btn--sm" onClick={retrySummary}>
              다시 불러오기
            </button>
            <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check">
              비회원 계약서 점검하기
            </Link>
          </div>
        </div>
      )}

      {summary && (() => {
        const secs: { key: FilterKey; num: string; title: string; section: TwinSection<unknown>; empty: string; items: ReactNode }[] = [
          { key: "passes", num: "01", title: "이용권", section: summary.passes_remaining_value as TwinSection<unknown>, empty: "등록된 이용권이 없어요.", items: <PassSection section={summary.passes_remaining_value} /> },
          { key: "loans", num: "02", title: "받을 차용금", section: summary.loans_receivable as TwinSection<unknown>, empty: "아직 빌려준 돈 기록이 없어요.", items: <LoanSection section={summary.loans_receivable} /> },
          { key: "loans", num: "02", title: "갚을 차용금", section: summary.loans_payable as TwinSection<unknown>, empty: "아직 빌린 돈 기록이 없어요.", items: <LoanSection section={summary.loans_payable} /> },
          { key: "refunds", num: "03", title: "환불 예정액", section: summary.refunds_expected as TwinSection<unknown>, empty: "아직 환불 예정 기록이 없어요.", items: <RefundSection section={summary.refunds_expected} /> },
          { key: "risk", num: "04", title: "30일 만료 위험", section: summary.at_risk_30d as TwinSection<unknown>, empty: "30일 안에 만료되는 이용권이 없어요.", items: <RiskSection section={summary.at_risk_30d} /> },
        ];
        const shown = secs.filter((s) => filter === "all" || s.key === filter);
        const counts: Record<FilterKey, number> = {
          all: summary.passes_remaining_value.count + summary.loans_receivable.count + summary.loans_payable.count + summary.refunds_expected.count + summary.at_risk_30d.count,
          passes: summary.passes_remaining_value.count,
          loans: summary.loans_receivable.count + summary.loans_payable.count,
          refunds: summary.refunds_expected.count,
          risk: summary.at_risk_30d.count,
        };
        return <>
          <div className="v41-strip-head">
            <Sticker tone="sun">진짜 받은 돈부터</Sticker>
            <span className="v41-st-date num">기준일 {formatDateKo(summary.as_of) || "미확인"}</span>
          </div>

          <div className="v41-strip" role="group" aria-label="분야별 요약 — 합산하지 않아요">
            <div>
              <span className="v41-st-l">이용권 남은 가치</span>
              <b className="v41-st-v num">{valued(summary.passes_remaining_value) ? shortKrw(summary.passes_remaining_value.total_krw) : "—"}</b>
              <span className="v41-st-b"><i className="chip amber sm">추정</i> {summary.passes_remaining_value.count}건</span>
            </div>
            <div>
              <span className="v41-st-l">받을 차용금</span>
              <b className="v41-st-v num">{valued(summary.loans_receivable) ? shortKrw(summary.loans_receivable.total_krw) : "—"}</b>
              <span className="v41-st-b"><i className="chip amber sm">추정</i> {summary.loans_receivable.count}건</span>
            </div>
            <div>
              <span className="v41-st-l">갚을 차용금</span>
              <b className="v41-st-v num">{valued(summary.loans_payable) ? shortKrw(summary.loans_payable.total_krw) : "—"}</b>
              <span className="v41-st-b"><i className="chip blue sm">예정</i> {summary.loans_payable.count}건</span>
            </div>
          </div>

          <div className="v41-legend">
            <span><i className="chip forest sm">확정</i> 실제로 확인된 돈</span>
            <span><i className="chip amber sm">추정</i> 남은 횟수 단순 환산</span>
            <span><i className="chip blue sm">예정</i> 앞으로 갚거나 받을 돈</span>
          </div>
          <p className="v41-legend-note">성격이 다른 금액이라 하나로 더하지 않았어요. 칸마다 따로 봐 주세요.</p>

          <div className="v41-chips" role="group" aria-label="분야 고르기">
            {([["all", "전체"], ["passes", "이용권"], ["loans", "차용"], ["refunds", "환불"], ["risk", "만료 위험"]] as [FilterKey, string][]).map(([k, label]) => (
              <button key={k} type="button" className="v41-chip" aria-pressed={filter === k} onClick={() => setFilter(k)}>
                {label} <b className="num">{counts[k]}</b>
              </button>
            ))}
          </div>

          {shown.map((s, i) => {
            const has = s.section.count > 0 && s.section.items.length > 0;
            const v = valued(s.section);
            return (
              <section key={`${s.key}-${s.title}`} className="v41-sec" aria-label={s.title}>
                <SecHead num={String(i + 1).padStart(2, "0")} title={`${s.title} ${s.section.count}건`}
                  right={has && v ? `합계 ${formatKrw(s.section.total_krw)}` : has ? "계산할 수 없어요" : undefined} />
                {has ? <div className="v41-list">{s.items}</div> : <p className="v2-p v41-empty">{s.empty}</p>}
                {has && s.section.basis && <p className="v2-micro v41-basis">{s.section.basis}</p>}
                {has && <p className="v2-micro v41-ref">근거 번호:{" "}<span className="v2-ref">{s.section.record_ids.length ? s.section.record_ids.join(", ") : "없음"}</span></p>}
              </section>
            );
          })}

          <p className="v2-micro v41-sep">{summary.separation_note}</p>
          <DisclaimerLine text="모든 금액은 남은 횟수 단순 환산 같은 (추정) 값이에요. 실제 환불액·양도 대금·청구액이 아니고, 서로 다른 분야를 합산하지 않아요." />

          <section aria-labelledby="sim-title" className="v41-sim">
            <SecHead num={String(shown.length + 1).padStart(2, "0")} title={<span id="sim-title">쓰는 만큼, 덜 쓰면 어떨까요</span>} right="(예상)" />
            {passes.length === 0 ? (
              <div className="v2-state">
                <h2>미리 볼 이용권이 없어요</h2>
                <p>이용권을 등록하면 자주 쓸 때·덜 쓸 때 30일·90일 뒤 달라지는 금액과 본전까지 필요한 주당 횟수를 보여 드려요.</p>
                <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/register">
                  이용권 등록하기
                </Link>
              </div>
            ) : (
              <>
                <form className="v2-sim-controls" onSubmit={submitWeekly} noValidate>
                  <div className="v2-field">
                    <label className="v2-label" htmlFor="sim-pass">이용권</label>
                    <select id="sim-pass" className="v2-select" value={passId} onChange={(e) => changePass(e.target.value)}>
                      {passes.map((p) => (
                        <option key={p.record_id} value={p.record_id}>
                          {p.label} · {p.product_name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="v2-field">
                    <label className="v2-label" htmlFor="sim-weekly">주당 사용 횟수 (선택)</label>
                    <input id="sim-weekly" className="v2-input v2-num" type="number" inputMode="decimal" min={0} step="0.5" placeholder="기록으로 계산"
                      value={weeklyInput} onChange={(e) => setWeeklyInput(e.target.value)} />
                  </div>
                  <button type="submit" className="v2-btn v2-btn--sm" disabled={simState.kind === "loading" || !passId}>
                    {simState.kind === "loading" ? "미리 보는 중…" : "이 횟수로 미리 보기"}
                  </button>
                </form>
                <p className="v2-help">
                  주당 사용 횟수를 비워 두면 계약일·사용 기록에서 계산해요. 기록이 부족하면 숫자를 지어내지 않고 ‘모름’으로 남겨요.
                </p>

                {simState.kind === "loading" && (
                  <p className="v2-p v2-mt12" role="status" aria-live="polite">
                    자주 쓸 때·덜 쓸 때 30일·90일 뒤 달라지는 금액을 미리 보고 있어요.
                  </p>
                )}

                {simState.kind === "error" && (
                  <div className="v2-notice v2-mt12" role="alert">
                    <b>{simState.error.title}</b>
                    <span>{simState.error.detail}</span>
                    <div className="v2-row v2-mt8">
                      <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={() => simulate(passId, weeklyInput)}>
                        다시 시도
                      </button>
                    </div>
                  </div>
                )}

                {simState.kind === "ready" && <SimulationResult result={simState.result} passId={passId} />}
              </>
            )}
          </section>

          {passes.length > 0 && (
            <LifeScenarioSection
              sectionNum={String(shown.length + 2).padStart(2, "0")}
              passId={passId}
              selected={lifeSelected}
              state={lifeState}
              limitReached={lifeLimit}
              weeklyInput={weeklyInput}
              onToggle={toggleLife}
              onSubmit={runLife}
            />
          )}
        </>;
      })()}

      <section className="v2-sec" aria-labelledby="twin-plan">
        <h2 className="v2-h3" id="twin-plan">이용 계획</h2>
        <p className="v2-micro">이용 습관을 보고 일정을 만들어요. 새로 사기 전에 다 쓸 수 있을지도 확인해요.</p>
        <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/twin/plan">이용 계획 보기</Link>
        </div>
      </section>

      <section className="v2-sec" aria-labelledby="twin-family">
        <h2 className="v2-h3" id="twin-family">가족과 나눠 보기</h2>
        <p className="v2-micro">동의한 항목만 공유해요. 결제 금액·카드·계좌는 공유하지 않아요.</p>
        <div className="v2-row v2-mt8" style={{ flexWrap: "wrap" }}>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/family">가족 만료·이용 보기</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/family/share">가족 공유 범위</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/family/alias">가족 별칭·초대</Link>
        </div>
      </section>
    </V2Shell>
  );
}

/* ───────────────────────── 분야별 분리 집계 섹션 ───────────────────────── */

/* ───────────────────────── 분야별 분리 집계 행 ───────────────────────── */

function valued(section: TwinSection<unknown>): number {
  return Math.max(section.count - (section.unknown_count ?? 0), 0);
}

function PassSection({ section }: { section: TwinSection<TwinPassItem> }) {
  return (
    <>
      {section.items.map((it) => (
        <MoneyRow
          key={it.record_id}
          label={`${it.label} · ${it.product_name}`}
          sub={
            <>
              {it.remaining_sessions !== null ? `남은 ${formatCount(it.remaining_sessions)}회` : "남은 횟수 모름"} ·{" "}
              {it.expires_on ? `${formatDateKo(it.expires_on)}까지 (${dDayLabel(it.days_left)})` : "만료일 미확인"} ·{" "}
              <span className="v2-ref">근거 번호 {it.record_id}</span>
            </>
          }
          amountKrw={it.value_krw}
          basis="estimated"
          note={it.basis}
        />
      ))}
    </>
  );
}

function LoanSection({ section }: { section: TwinSection<TwinLoanItem> }) {
  return (
    <>
      {section.items.map((it) => (
        <MoneyRow
          key={it.record_id}
          label={it.label}
          sub={
            <>
              상대 {it.counterparty_ref || "미확인"} · {it.due_on ? `${formatDateKo(it.due_on)}까지` : "기한 미확인"} ·{" "}
              <span className="v2-ref">근거 번호 {it.record_id}</span>
            </>
          }
          amountKrw={it.value_krw}
          basis="estimated"
          note={it.basis}
        />
      ))}
    </>
  );
}

function RefundSection({ section }: { section: TwinSection<TwinRefundItem> }) {
  return (
    <>
      {section.items.map((it, i) => (
        <MoneyRow
          key={`${it.record_id ?? "refund"}-${i}`}
          label={it.label}
          sub={
            <>
              {it.expected_refund_on ? `${formatDateKo(it.expected_refund_on)} 예정` : "예정일 미확인"}
              {it.status ? ` · ${it.status}` : ""} · <span className="v2-ref">근거 번호 {it.record_id ?? it.evidence_ref ?? "미확인"}</span>
            </>
          }
          amountKrw={it.value_krw}
          basis={it.confirmed ? "confirmed" : "estimated"}
          note={it.basis}
        />
      ))}
    </>
  );
}

function RiskSection({ section }: { section: TwinSection<TwinRiskItem> }) {
  return (
    <>
      {section.items.map((it) => (
        <MoneyRow
          key={it.record_id}
          label={it.label}
          sub={
            <>
              만료 {formatDateKo(it.expires_on)} ({dDayLabel(it.days_left)}) · 남은 {formatCount(it.remaining_sessions)}회 ·{" "}
              <span className="v2-ref">근거 번호 {it.record_id}</span>
            </>
          }
          amountKrw={it.value_krw}
          basis="estimated"
          note={it.basis}
        />
      ))}
    </>
  );
}

/* ───────────────────────── 시뮬레이션 결과 ───────────────────────── */

function SimulationResult({ result, passId }: { result: TwinSimulateResult; passId: string }) {
  const sim = result.passes.find((p) => p.pass_id === passId) ?? result.passes[0];
  if (!sim) {
    return (
      <div className="v2-notice v2-mt12" role="alert">
        <b>계산 결과가 없어요</b>
        <span>이 이용권의 미리보기를 받지 못했어요. 숫자를 지어내지 않았어요.</span>
      </div>
    );
  }
  return <SimulationView sim={sim} />;
}

function horizonCell(h: TwinHorizon, label: string) {
  if (h.unused_expiry_value_krw === null) {
    return (
      <>
        <span className="v2-cellnone">계산할 수 없어요</span>
        <span className="v2-cellsub">{h.basis || `${label} 기준을 알 수 없어요`}</span>
      </>
    );
  }
  const sub =
    h.expires_within_horizon === true && h.expiring_sessions !== null
      ? `만료 시 ${formatCount(h.expiring_sessions)}회 소멸 예상`
      : h.expires_within_horizon === false
        ? `${label} 안 만료 없음`
        : "만료일 미확인";
  return (
    <>
      <span className="v2-num">{formatKrw(h.unused_expiry_value_krw)}</span>
      <span className="v2-cellsub">{sub}</span>
    </>
  );
}

function SimulationView({ sim }: { sim: TwinPassSimulation }) {
  const first = sim.scenarios.current_pace;
  const comparisons = SCENARIO_META.map((m) => ({ ...m, scenario: sim.scenarios[m.key] as TwinScenario }));
  return (
    <div className="v2-mt12">
      <LedgerCard
        eyebrow="사용 빈도별 미리보기 · (예상)"
        title={`${sim.business_name} · ${sim.product_name}`}
        meta={
          <>
            <span>기준일 {formatDateKo(sim.as_of) || "미확인"}</span>
            <span>
              {sim.expires_on ? `만료 ${formatDateKo(sim.expires_on)} (${dDayLabel(sim.days_left)})` : "만료일 미확인"}
            </span>
            <span>
              남은 {sim.remaining_sessions !== null ? `${formatCount(sim.remaining_sessions)}회` : "모름"}
              {sim.total_sessions !== null ? ` / 총 ${formatCount(sim.total_sessions)}회` : ""}
            </span>
            <span>{sim.price_per_session_krw !== null ? `회당 ${formatKrw(sim.price_per_session_krw)}` : "회당 가격 모름"}</span>
          </>
        }
        footer={
          <>
            <DisclaimerLine text="30일·90일 손실과 회수 금액은 모두 (예상) 추정이에요. 실제 환불·양도 대금·청구액이 아니며, 이 계산은 이용권 1개 기준이라 다른 이용권·차용금과 합산하지 않아요." />
            <div className="v2-altnotes">
              {sim.notes.map((n) => (
                <p key={n} className="v2-micro">· {n}</p>
              ))}
            </div>
          </>
        }
        closeMark="— 이용권 1개 기준 —"
      >
        <div className="v2-kv">
          <span className="v2-kv__k">지금 사용 속도</span>
          <span className="v2-kv__v v2-num">
            {sim.current_weekly_uses === null ? "모름" : `주 ${formatWeeklyUses(sim.current_weekly_uses)}`}
            <span className="v2-cap"> · {PACE_SOURCE_LABEL[sim.pace_source] ?? sim.pace_source}</span>
          </span>
        </div>
        <p className="v2-micro">{sim.pace_basis}</p>

        <div className="v2-sec">
          <h3 className="v2-h3">30일·90일 뒤 달라지는 금액 (예상)</h3>
          <div className="v2-mt8">
            <table className="v2-table v2-table--stack">
              <caption>
                손실은 만료일이 올 때 남은 횟수가 소멸하면 사라지는 (예상) 금액이에요. 만료일이나 사용 기록이 없으면 계산하지 않고
                ‘계산할 수 없어요’로 둬요.
              </caption>
              <thead>
                <tr>
                  <th scope="col">어떻게 쓸 때</th>
                  <th scope="col" className="v2-num">주당 사용</th>
                  <th scope="col" className="v2-num">30일 손실 (예상)</th>
                  <th scope="col" className="v2-num">90일 손실 (예상)</th>
                </tr>
              </thead>
              <tbody>
                {comparisons.map(({ key, label, hint, scenario }) => (
                  <tr key={key}>
                    <td className="v2-table__head">
                      <span className="v2-cellmain">{label}</span>
                      <span className="v2-cellsub">
                        {hint}
                        {key === "current_pace" ? " · 지금 기록 기준" : ""}
                      </span>
                    </td>
                    <td className="v2-num" data-label="주당 사용">
                      <span className="v2-num">{formatWeeklyUses(scenario.weekly_uses)}</span>
                    </td>
                    <td className="v2-num" data-label="30일 손실 (예상)">
                      {horizonCell(scenario.horizon_30d, "30일")}
                    </td>
                    <td className="v2-num" data-label="90일 손실 (예상)">
                      {horizonCell(scenario.horizon_90d, "90일")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul className="v2-stack v2-stack--tight v2-mt8">
            {comparisons.map(({ key, label, scenario }) => (
              <li key={key} className="v2-micro">
                <b>{label}</b> · 30일: {scenario.horizon_30d.basis || "기준 없음"} / 90일: {scenario.horizon_90d.basis || "기준 없음"}
              </li>
            ))}
          </ul>
        </div>

        <div className="v2-sec">
          <div className="v2-twin-sec__top">
            <h3 className="v2-twin-sec__label">본전까지 필요한 주당 횟수</h3>
            {sim.break_even.possible_before_expiry === true && <SignalBadge level="green" label="지금 속도면 가능" />}
            {sim.break_even.possible_before_expiry === false && <SignalBadge level="amber" label="지금 속도로는 부족" />}
            {sim.break_even.possible_before_expiry === null && <SignalBadge level="neutral" label="계산 못 함" />}
          </div>
          <div className="v2-kv">
            <span className="v2-kv__k">필요 주당 횟수</span>
            <span className="v2-kv__v v2-num">
              {sim.break_even.weekly_uses_required === null
                ? "계산할 수 없어요"
                : `주 ${formatCount(sim.break_even.weekly_uses_required)}회`}
            </span>
          </div>
          <p className="v2-micro">{sim.break_even.basis || "만료일·남은 횟수가 확인돼야 계산할 수 있어요."}</p>
          <p className="v2-micro v2-mt4">
            지금 속도(주 {formatWeeklyUses(sim.current_weekly_uses)}) · 남은 {formatCount(sim.remaining_sessions)}회 · 회당{" "}
            {sim.price_per_session_krw !== null ? formatKrw(sim.price_per_session_krw) : "모름"}
            {first.weekly_uses !== null ? ` · 90일 쓰면 약 ${formatCount(first.horizon_90d.used_sessions)}회 사용 예상` : ""}
          </p>
        </div>

        <div className="v2-sec">
          <h3 className="v2-h3">본전 지키는 방법 비교 (90일 · 예상)</h3>
          <div className="v2-mt8">
            <table className="v2-table v2-table--stack">
              <caption>대안별 90일 회수 추정액은 (예상)이며 확정된 환불·양도 대금이 아니에요. 휴회·양도·환불은 센터 확인이 필요해요.</caption>
              <thead>
                <tr>
                  <th scope="col">방법</th>
                  <th scope="col" className="v2-num">90일 추정 회수 (예상)</th>
                  <th scope="col">확인 필요</th>
                </tr>
              </thead>
              <tbody>
                {sim.alternatives.map((alt) => (
                  <tr key={alt.id}>
                    <td className="v2-table__head">
                      <span className="v2-cellmain">{alt.label}</span>
                      {alt.recommended && (
                        <span className="v2-listing__tags">
                          <SignalBadge level="green" label="추정 회수 가장 큼" />
                        </span>
                      )}
                      <span className="v2-cellsub">
                        {alt.basis}
                        {alt.id === "transfer"
                          ? ` · 양도 수수료 ${alt.fee_known && alt.fee_krw !== null && alt.fee_krw !== undefined ? formatKrw(alt.fee_krw) : "미확인"}`
                          : ""}
                      </span>
                    </td>
                    <td className="v2-num" data-label="90일 추정 회수 (예상)">
                      {alt.estimated_recovery_krw !== null ? (
                        <span className="v2-num">{formatKrw(alt.estimated_recovery_krw)}</span>
                      ) : (
                        <span className="v2-cellnone">계산할 수 없어요</span>
                      )}
                    </td>
                    <td data-label="확인 필요">
                      <SignalBadge
                        level={alt.requires_confirmation ? "amber" : "neutral"}
                        label={alt.requires_confirmation ? "센터 확인 필요" : "추가 확인 없음"}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </LedgerCard>
    </div>
  );
}

/* ───────────────────────── 생활 변화 시나리오 (F02-04 · E2-10-0045 · E2-09-0027) ───────────────────────── */

const factorText = (value: number) => String(Math.round(value * 10000) / 10000);

function LifeScenarioSection({
  sectionNum,
  passId,
  selected,
  state,
  limitReached,
  weeklyInput,
  onToggle,
  onSubmit,
}: {
  sectionNum: string;
  passId: string;
  selected: string[];
  state: LifeState;
  limitReached: boolean;
  weeklyInput: string;
  onToggle: (kind: string) => void;
  onSubmit: () => void;
}) {
  const loading = state.kind === "loading";
  const trimmed = weeklyInput.trim();
  const parsedWeekly = trimmed === "" ? undefined : Number(trimmed);
  const weeklyInUse =
    parsedWeekly !== undefined && Number.isFinite(parsedWeekly) && parsedWeekly >= 0 ? parsedWeekly : undefined;

  return (
    <section aria-labelledby="life-title" className="v41-life">
      <SecHead num={sectionNum} title={<span id="life-title">생활 변화가 생기면?</span>} right="(예상)" />
      <p className="v2-p v41-life-lead">
        이직·이사·부상처럼 이용 일정이 바뀌는 일이 생긴다고 가정해요. 지금 속도와 비교해 30일·60일·90일 뒤 사라질 수 있는
        금액을 다시 계산해요. 여러 개를 함께 고를 수 있어요.
      </p>

      <fieldset className="v41-life-field">
        <legend className="v41-life-legend">
          생길 수 있는 변화 고르기
          <span>여러 개 선택 · 최대 {MAX_LIFE_CHANGES}개</span>
        </legend>
        <div className="v41-life-grid">
          {LIFE_CHANGE_OPTIONS.map((option) => {
            const on = selected.includes(option.kind);
            return (
              <button
                key={option.kind}
                type="button"
                className="v41-life-opt"
                aria-pressed={on}
                onClick={() => onToggle(option.kind)}
              >
                <span className="v41-life-opt__label">{option.label}</span>
                <span className="v41-life-opt__factor num">×{option.factor}</span>
              </button>
            );
          })}
        </div>
      </fieldset>
      <p className="v2-micro v41-life-why">
        ×숫자는 “이렇게 바뀐다고 가정”한 주당 이용 횟수 계수예요. 고른 계수는 서로 곱해져요(예: 부상 ×0.3 + 육아 ×0.6 → ×0.18).
      </p>

      <div className="v41-life-picked" role="status" aria-live="polite">
        {selected.length === 0 ? (
          <span className="v41-life-picked__empty">아직 고른 생활 변화가 없어요. 하나 이상 골라 주세요.</span>
        ) : (
          <>
            <b>{selected.length}가지 선택</b>
            <span className="num">고른 계수 곱 ×{factorText(previewCombinedFactor(selected))}</span>
            <span className="v41-life-picked__list">{selected.map((kind) => lifeOptionLabel(kind)).join(" · ")}</span>
          </>
        )}
      </div>
      {limitReached && (
        <p className="v41-life-limit" role="alert">
          생활 변화는 최대 {MAX_LIFE_CHANGES}개까지 고를 수 있어요. 하나를 빼고 다른 변화를 골라 주세요.
        </p>
      )}

      <button
        type="button"
        className="v2-btn v41-life-go"
        onClick={onSubmit}
        disabled={selected.length === 0 || loading || !passId}
      >
        {loading
          ? "비교하는 중…"
          : selected.length === 0
            ? "생활 변화를 먼저 골라 주세요"
            : "이 변화로 30·60·90일 비교하기"}
      </button>
      <p className="v2-help v41-life-help">
        {weeklyInUse !== undefined
          ? `위 미리보기에서 입력한 주당 ${weeklyInUse}회를 지금 속도로 놓고 계산해요.`
          : "주당 사용 횟수를 비워 두면 사용 기록·계약 경과일에서 계산한 지금 속도를 기준으로 삼아요."}
      </p>

      {loading && (
        <p className="v2-p v41-life-wait" role="status" aria-live="polite">
          생활 변화를 반영한 30일·60일·90일 손실을 다시 계산하고 있어요.
        </p>
      )}

      {state.kind === "error" && (
        <div className="v2-notice v2-mt12" role="alert">
          <b>{state.error.title}</b>
          <span>{state.error.detail}</span>
          <div className="v2-row v2-mt8">
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={onSubmit}>
              다시 시도
            </button>
          </div>
        </div>
      )}

      {state.kind === "ready" && <LifeScenarioResult result={state.result} passId={passId} />}
    </section>
  );
}

const lifeWeeklyText = (value: number | null) => (value === null ? "모름" : `주 ${formatWeeklyUses(value)}`);

function LifeScenarioResult({ result, passId }: { result: LifeScenariosResult; passId: string }) {
  const sim = result.passes.find((p) => p.pass_id === passId) ?? result.passes[0];
  if (!sim) {
    return (
      <div className="v2-notice v2-mt12" role="alert">
        <b>계산 결과가 없어요</b>
        <span>이 이용권의 생활 변화 시나리오를 받지 못했어요. 숫자를 지어내지 않았어요.</span>
      </div>
    );
  }
  const paceText = PACE_SOURCE_LABEL[sim.pace_source] ?? sim.pace_source;
  return (
    <div className="v41-life-result v2-mt12">
      <header className="v41-life-rhead">
        <p className="v41-life-kicker">생활 변화 시나리오 · (예상)</p>
        <h3 className="v41-life-rtitle">{sim.product_name || "이용권"}</h3>
        <p className="v41-life-rmeta">
          <span>기준일 {formatDateKo(sim.as_of) || "미확인"}</span>
          <span>{sim.expires_on ? `만료 ${formatDateKo(sim.expires_on)} (${dDayLabel(sim.days_left)})` : "만료일 미확인"}</span>
          <span>
            남은 {sim.remaining_sessions !== null ? `${formatCount(sim.remaining_sessions)}회` : "모름"}
            {sim.total_sessions !== null ? ` / 총 ${formatCount(sim.total_sessions)}회` : ""}
          </span>
        </p>
      </header>

      <div className="v41-life-pace" role="group" aria-label="지금 속도와 생활 변화 후 주당 사용 횟수">
        <div>
          <span className="v41-life-pace__k">지금 속도</span>
          <b className="num">{lifeWeeklyText(sim.baseline_weekly_uses)}</b>
          <small>{paceText}</small>
        </div>
        <span className="v41-life-pace__arrow" aria-hidden="true">→</span>
        <div>
          <span className="v41-life-pace__k">생활 변화 후</span>
          <b className="num">{lifeWeeklyText(sim.changes_weekly_uses)}</b>
          <small className="num">×{factorText(result.combined_weekly_factor)}</small>
        </div>
      </div>
      {sim.pace_basis && <p className="v2-micro">{sim.pace_basis}</p>}

      <ul className="v41-life-applied" aria-label="적용한 생활 변화">
        {result.changes.map((change) => (
          <li key={change.kind}>
            <b>{change.label}</b>
            <span className="num"> ×{factorText(change.weekly_factor)}</span>
            {change.why && <span className="v41-life-applied__why"> · {change.why}</span>}
          </li>
        ))}
      </ul>

      {sim.status !== "ok" ? (
        <div className="v2-notice v2-mt12" role="status">
          <b>계산할 수 없어요</b>
          <span>{sim.message || "남은 횟수나 이용 속도를 알 수 없어 생활 변화 시나리오를 계산하지 않았어요."}</span>
        </div>
      ) : (
        <>
          <h4 className="v41-life-h4">30일·60일·90일 손실 비교 (예상)</h4>
          <div className="v41-life-hgrid">
            {sim.comparisons.map((comparison) => (
              <LifeHorizonCard key={comparison.horizon_days} comparison={comparison} />
            ))}
          </div>
        </>
      )}

      {result.note && <p className="v2-micro v41-life-note">· {result.note}</p>}
      <p className="v2-micro v41-life-note">
        · 30일·60일·90일 손실은 그 기간 안에 만료일이 올 때만 생겨요. 만료가 더 뒤라면 “만료 없음”으로 0원이에요.
      </p>
      <DisclaimerLine text="모든 금액은 남은 횟수를 회당 가격으로 단순 환산한 (예상) 값이에요. 실제 환불·양도 대금·청구액이 아니고, 이 계산은 이용권 1개 기준이라 다른 이용권·차용금과 합산하지 않아요." />
    </div>
  );
}

function LifeHorizonCard({ comparison }: { comparison: LifeScenarioComparison }) {
  const delta = describeLifeDelta(comparison);
  const baseline = comparison.baseline;
  const changed = comparison.changed;
  const label = `${comparison.horizon_days}일`;
  const valueText = (h: TwinHorizon) => (h.unused_expiry_value_krw === null ? "계산할 수 없어요" : formatKrw(h.unused_expiry_value_krw));
  const subText = (h: TwinHorizon) => {
    if (h.expires_within_horizon === true && h.expiring_sessions !== null) {
      return `만료 시 ${formatCount(h.expiring_sessions)}회 소멸 예상`;
    }
    if (h.expires_within_horizon === false) return `${label} 안 만료 없음`;
    return "만료일 미확인";
  };
  return (
    <article className="v41-life-hcard" data-direction={delta.tone} aria-label={`${label} 뒤 손실 비교`}>
      <header className="v41-life-hhead">
        <b className="num">{label} 뒤</b>
        <span className="v41-life-delta">
          {delta.headline}
          {delta.sessions && <small className="num">소멸 예상 {delta.sessions}</small>}
        </span>
      </header>
      <dl className="v41-life-rows">
        <div>
          <dt>지금 속도대로</dt>
          <dd>
            <b className="num">{valueText(baseline)}</b>
            <small>{subText(baseline)}</small>
          </dd>
        </div>
        <div>
          <dt>생활 변화 후</dt>
          <dd>
            <b className="num">{valueText(changed)}</b>
            <small>{subText(changed)}</small>
          </dd>
        </div>
      </dl>
      {(baseline.unused_expiry_value_krw === null || changed.unused_expiry_value_krw === null) && (
        <p className="v41-life-hbasis">{changed.basis || baseline.basis}</p>
      )}
    </article>
  );
}

"use client";
/**
 * /twin — 돈의 디지털 트윈 + 사용 빈도 시뮬레이션.
 * - 분야별 분리 집계: 이용권 잔여가치·받을 차용금·갚을 차용금·환불 예정액·30일 만료 위험은
 *   서로 다른 돈이라 하나로 합산하지 않는다(서버 no_combined_total=true를 그대로 따른다).
 * - 시뮬레이션: current_pace / reduced / pause × 30/90일 손실(만료 소멸 예상)과
 *   본전까지 필요한 주당 횟수, 대안(계속·휴회·양도·해지) 비교표.
 * - API 미연결·오류면 숫자를 지어내지 않고 오류 상태만 보여 준다.
 */
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { BasisTag, DisclaimerLine, LedgerCard, MoneyRow, SignalBadge, V2Shell } from "@/components/v2";
import {
  describeV2Error,
  v2Api,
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
  const simAbort = useRef<AbortController | null>(null);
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

  useEffect(() => () => simAbort.current?.abort(), []);

  const passes = summaryState.kind === "ready" ? summaryState.summary.passes_remaining_value.items : [];

  function retrySummary() {
    setSummaryState({ kind: "loading" });
    setSimState({ kind: "idle" });
    setAttempt((n) => n + 1);
  }

  function changePass(next: string) {
    passIdRef.current = next;
    setWeeklyInput("");
    setPassId(next);
    simulate(next, "");
  }

  function submitWeekly(e: FormEvent) {
    e.preventDefault();
    simulate(passId, weeklyInput);
  }

  const summary = summaryState.kind === "ready" ? summaryState.summary : null;

  return (
    <V2Shell where="내 돈 미리보기" width="wide">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">내 돈 미리보기</span>
        <h1 className="v2-h1">내 돈을 분야별로 따로, 있는 그대로 보여 드려요</h1>
        <p className="v2-lead">
          이용권 남은 횟수·받을 차용금·갚을 차용금·환불 예정액은 서로 다른 돈이라 하나로 합치지 않아요. 자주 쓰거나 덜 쓰면 30일·90일
          뒤 무엇이 얼마나 달라지는지 미리 보여 드려요.
        </p>
      </header>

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

      {summary && (
        <div className="v2-cols">
          <div>
            <div className="v2-notice v2-notice--info" role="note">
              <b>분야별로 따로, 합산하지 않아요</b>
              <span>
                이용권 남은 횟수·받을 차용금·갚을 차용금·환불 예정액·만료 위험은 서로 다른 돈이라 하나로 합치지 않아요. 각 칸의
                합계와 근거 번호만 따로 봐 주세요.
              </span>
            </div>

            <div className="v2-mt16">
              <LedgerCard
                eyebrow="분야별로 따로 보기"
                title="내 돈 미리보기"
                meta={
                  <>
                    <span>기준일 {formatDateKo(summary.as_of) || "미확인"}</span>
                    <span>만든 날 {formatDateKo(summary.generated_at) || "미확인"}</span>
                  </>
                }
                footer={
                  <>
                    <DisclaimerLine text="모든 금액은 남은 횟수 단순 환산 같은 (추정) 값이에요. 실제 환불액·양도 대금·청구액이 아니고, 서로 다른 분야를 합산하지 않아요." />
                    <p className="v2-micro v2-mt8">근거 번호를 함께 적어 두었어요. 원본 기록에서 같은 번호를 찾아 확인할 수 있어요.</p>
                  </>
                }
                closeMark="— 분야별로 따로 —"
              >
                <PassSection section={summary.passes_remaining_value} />
                <LoanSection section={summary.loans_receivable} empty="아직 빌려준 돈 기록이 없어요." />
                <LoanSection section={summary.loans_payable} empty="아직 빌린 돈 기록이 없어요." />
                <RefundSection section={summary.refunds_expected} />
                <RiskSection section={summary.at_risk_30d} />
              </LedgerCard>
            </div>
          </div>

          <div>
            <section aria-labelledby="sim-title">
              <div className="v2-sec__head">
                <h2 className="v2-h2" id="sim-title">쓰는 만큼, 덜 쓰면 어떨까요</h2>
              </div>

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
                      <select
                        id="sim-pass"
                        className="v2-select"
                        value={passId}
                        onChange={(e) => changePass(e.target.value)}
                      >
                        {passes.map((p) => (
                          <option key={p.record_id} value={p.record_id}>
                            {p.label} · {p.product_name}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="v2-field">
                      <label className="v2-label" htmlFor="sim-weekly">주당 사용 횟수 (선택)</label>
                      <input
                        id="sim-weekly"
                        className="v2-input v2-num"
                        type="number"
                        inputMode="decimal"
                        min={0}
                        step="0.5"
                        placeholder="기록으로 계산"
                        value={weeklyInput}
                        onChange={(e) => setWeeklyInput(e.target.value)}
                      />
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
          </div>
        </div>
      )}
    </V2Shell>
  );
}

/* ───────────────────────── 분야별 분리 집계 섹션 ───────────────────────── */

function valuedCount(section: TwinSection<unknown>): number {
  return Math.max(section.count - (section.unknown_count ?? 0), 0);
}

function SectionBlock({
  label,
  section,
  empty,
  children,
}: {
  label: string;
  section: TwinSection<unknown>;
  empty: string;
  children: ReactNode;
}) {
  const hasItems = section.count > 0 && section.items.length > 0;
  const valued = valuedCount(section);
  const totalAmount = hasItems && valued > 0 ? section.total_krw : null;
  return (
    <div className="v2-twin-sec">
      <div className="v2-twin-sec__top">
        <h3 className="v2-twin-sec__label">{label}</h3>
        <BasisTag basis="estimated" />
        <span className="v2-cap">
          {section.count}건{section.unknown_count ? ` · 모름 ${section.unknown_count}건` : ""}
        </span>
        {section.not_added_to_any_total && <SignalBadge level="neutral" label="다른 합계에 더하지 않음" />}
      </div>
      <div className="v2-twin-sec__total">
        <MoneyRow
          label={`${label} 합계`}
          amountKrw={totalAmount}
          nullText={hasItems ? "계산할 수 없어요" : "아직 기록이 없어요"}
          sub={!hasItems ? empty : undefined}
          note={section.basis}
        />
      </div>
      {hasItems && <div className="v2-twin-items">{children}</div>}
      {section.note && <p className="v2-micro v2-mt8">{section.note}</p>}
      <p className="v2-micro v2-mt8">
        근거 번호:{" "}
        <span className="v2-ref">{section.record_ids.length ? section.record_ids.join(", ") : "없음"}</span>
      </p>
    </div>
  );
}

function PassSection({ section }: { section: TwinSection<TwinPassItem> }) {
  return (
    <SectionBlock label="이용권 남은 횟수 추정가치" section={section} empty="등록된 이용권이 없어요.">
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
    </SectionBlock>
  );
}

function LoanSection({ section, empty }: { section: TwinSection<TwinLoanItem>; empty: string }) {
  return (
    <SectionBlock label={section.label} section={section} empty={empty}>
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
    </SectionBlock>
  );
}

function RefundSection({ section }: { section: TwinSection<TwinRefundItem> }) {
  return (
    <SectionBlock label={section.label} section={section} empty="아직 환불 예정 기록이 없어요.">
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
    </SectionBlock>
  );
}

function RiskSection({ section }: { section: TwinSection<TwinRiskItem> }) {
  return (
    <SectionBlock label={section.label} section={section} empty="30일 안에 만료되는 이용권이 없어요.">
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
    </SectionBlock>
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

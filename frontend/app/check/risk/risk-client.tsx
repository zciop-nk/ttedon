"use client";
/**
 * /check/risk — 손실 예측 (UI01-03, v4.1).
 * /check/listing 또는 /check에서 만든 점검(check_id)을 서버에서 다시 읽어,
 * "꼭 확인할 조건 3가지"와 잠긴 상세 1줄만 보여 준다. 점검 기록이 없으면 지어내지 않고 안내한다.
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { CheckItemBlock, SignalBadge, V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";
import { describeV2Error, v2Api, type CheckView, type V2ErrorInfo } from "@/lib/v2-api";
import { formatDateKo } from "@/lib/v2-format";

type Load = { kind: "idle" } | { kind: "loading" } | { kind: "ready"; view: CheckView } | { kind: "error"; error: V2ErrorInfo };

export function RiskClient() {
  const id = useSearchParams().get("id") ?? "";
  const [state, setState] = useState<Load>(id ? { kind: "loading" } : { kind: "idle" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    v2Api
      .getCheck(id, { signal: controller.signal })
      .then((view) => { if (!controller.signal.aborted) setState({ kind: "ready", view }); })
      .catch((err) => { if (!controller.signal.aborted) setState({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [id, attempt]);

  const view = state.kind === "ready" ? state.view : null;
  const openItems = view ? view.items.filter((it) => !it.locked) : [];
  const cautions = openItems.filter((it) => it.level !== "green");
  const checks = cautions.slice(0, 3);

  return (
    <V2Shell tab current="/check" back="/check/listing" width="narrow" title="손실 예측">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">떼돈 체크 · 손실 예측</span>
        <h1 className="v2-h1">그대로 받으면 얼마나 나갈 수 있을까요?</h1>
        <p className="v2-lead">점검에서 찾은 주의 건수를 먼저 보고, 양도 전에 꼭 확인할 조건부터 챙겨요.</p>
      </header>

      {state.kind === "idle" && (
        <div className="v2-state">
          <span className="v2-state__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <path d="M4 18.5 9 12l4 3.5L20 6" /><path d="M4 20h16" />
            </svg>
          </span>
          <h2>먼저 점검할 매물이 있어요</h2>
          <p>손실 예측은 점검을 한 뒤에 열려요. 판매글이나 계약서를 먼저 점검해 주세요.</p>
          <div className="v2-row" style={{ justifyContent: "center", marginTop: 16 }}>
            <Link className="v2-btn" href="/check/listing">매물 점검하기</Link>
            <Link className="v2-btn v2-btn--outline" href="/check">계약서 점검하기</Link>
          </div>
        </div>
      )}

      {state.kind === "loading" && <p className="v2-p" role="status">점검 결과를 불러오고 있어요.</p>}

      {state.kind === "error" && (
        <div className="v2-notice" role="alert">
          <b>{state.error.title}</b>
          <span>{state.error.detail}</span>
          <div className="v2-row v2-mt8">
            <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" onClick={() => { setState({ kind: "loading" }); setAttempt((n) => n + 1); }}>다시 불러오기</button>
            <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check/listing">새로 점검하기</Link>
          </div>
        </div>
      )}

      {view && (
        <>
          <div className="v2-row">
            <Sticker tone="sun">꼭 확인할 조건부터</Sticker>
          </div>

          <section className="v2-summaryrow" aria-label="손실 예측 요약">
            <div className="v2-summaryrow__main">
              <div className="v2-row">
                <SignalBadge level={view.summary.overall} />
                <span className="v2-cap">기준일 {formatDateKo(view.as_of) || "미확인"}</span>
              </div>
              <h2 className="v2-h2 v2-mt8">{view.summary.headline}</h2>
              <p className="v2-p v2-mt8">예상 손실 금액은 결제 금액·남은 횟수가 확인돼야 계산해요. 여기서는 찾은 주의 건수와 조건만 보여 드려요.</p>
            </div>
            <div className="v2-stat">
              <span className="v2-stat__num" data-tone={view.summary.caution_count > 0 ? "due" : undefined}>{view.summary.caution_count}</span>
              <span className="v2-stat__unit">건</span>
              <span className="v2-stat__label">주의 건수 (위험 {view.summary.red_count} · 확인 필요 {view.summary.amber_count})</span>
            </div>
          </section>

          <section className="v2-sec" aria-labelledby="risk-checks">
            <div className="v2-sec__head">
              <h2 className="v2-h2" id="risk-checks">꼭 확인할 조건 {checks.length}가지</h2>
            </div>
            {checks.length === 0 ? (
              <p className="v2-p">열려 있는 주의 항목이 없어요. 양호 항목 {view.summary.green_count}건만 확인됐어요.</p>
            ) : (
              <div className="v2-mt8">
                {checks.map((item) => <CheckItemBlock key={item.id} item={item} />)}
              </div>
            )}
            {view.locked_count > 0 && (
              <div className="v2-notice v2-notice--amber v2-mt12" role="note">
                <b>주의할 조항 {view.locked_count}건은 전체 보기에서</b>
                <span>잠긴 상세는 무료 미리보기 범위 밖이라 문구를 지어내지 않고 잠가 두었어요.</span>
              </div>
            )}
            {(view.summary.red_count + view.summary.amber_count) > checks.length && (
              <p className="v2-micro v2-mt8">
                주의 항목 중 {checks.length}건만 먼저 공개했어요. 나머지는 전체 보기에서 이어서 확인해요.
              </p>
            )}
          </section>

          <div className="v2-form__actions v41-stack">
            <Link className="v2-btn v2-btn--block" href="/check">전체 점검 결과 보기</Link>
            <Link className="v2-btn v2-btn--outline v2-btn--block" href="/check/listing">다른 매물 점검하기</Link>
          </div>
          <p className="v2-micro v2-mt12">{view.disclaimer}</p>
        </>
      )}
    </V2Shell>
  );
}

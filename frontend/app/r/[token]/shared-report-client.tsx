"use client";
/**
 * /r/[token] — 마스킹된 공유 점검서 (UI01-08).
 * 서버가 공개 마스킹을 다시 건 스냅샷만 그린다. 만료(410)·없음(404)·미연결이면 정직한 오류 상태만 보여 준다.
 * 확인 도장은 상태 의미가 있을 때만 1개: "떼돈 확인" + 기준일.
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CheckItemBlock, DisclaimerLine, LedgerCard, SignalBadge, V2Shell } from "@/components/v2";
import { SHARE_CTA_EXPERIMENT, shareCtaCopy, variantFromAssignment, type ExperimentVariant } from "@/lib/experiments";
import { recordSharedView, rememberShareRef } from "@/lib/share-funnel";
import { describeV2Error, v2Api, type SharedReport, type V2ErrorInfo } from "@/lib/v2-api";
import { formatDateKo, formatDateShort, formatUntilKo } from "@/lib/v2-format";
import { browserVisitorId } from "@/lib/visitor";

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; report: SharedReport }
  | { kind: "error"; error: V2ErrorInfo };

export function SharedReportClient({ token }: { token: string }) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [variant, setVariant] = useState<ExperimentVariant>("A");

  useEffect(() => {
    const controller = new AbortController();
    v2Api
      .getSharedReport(token, { signal: controller.signal })
      .then((report) => {
        if (controller.signal.aborted) return;
        setState({ kind: "ready", report });
        // B09 공유 유입: 확인서를 연 방문자를 click → free로 기록한다(실패해도 화면은 그대로).
        // 이 방문자가 자기 점검을 결제로 열면 서버가 paid를 센다.
        rememberShareRef(token);
        void recordSharedView(v2Api, token, browserVisitorId());
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setState({ kind: "error", error: describeV2Error(err) });
      });
    return () => controller.abort();
  }, [token, attempt]);

  // B10 전환 실험: 확인서 CTA 문구를 서버가 고정 배정한 군으로 바꾸고 노출을 기록한다.
  useEffect(() => {
    let live = true;
    void v2Api
      .getExperimentAssignment(SHARE_CTA_EXPERIMENT)
      .then((assignment) => {
        if (!live) return;
        setVariant(variantFromAssignment(assignment));
        void v2Api.recordExperimentExposure(SHARE_CTA_EXPERIMENT, { context: "shared_report" }).catch(() => {});
      })
      .catch(() => {});
    return () => { live = false; };
  }, []);

  const retry = useCallback(() => {
    setState({ kind: "loading" });
    setAttempt((n) => n + 1);
  }, []);

  return (
    <V2Shell where="공유 점검서">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">공유 점검서 · 비공개 링크</span>
        <h1 className="v2-h1">떼돈 안심 체크 확인서</h1>
        <p className="v2-lead">
          계약서 문구를 기준으로 점검한 결과를 공유한 확인서예요. 성명·전화·계좌·결제번호는 자동으로 가려져 있어요.
        </p>
      </header>

      {state.kind === "loading" && (
        <div className="v2-state" role="status" aria-live="polite">
          <span className="v2-state__icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <path d="M6.5 3.5h7l4 4v12a1 1 0 0 1-1 1h-10a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z" />
              <path d="M13.5 3.5v4h4M9 12.5h6M9 16h4" />
            </svg>
          </span>
          <h2>확인서를 불러오고 있어요</h2>
          <p>잠시만 기다려 주세요.</p>
        </div>
      )}

      {state.kind === "error" && (
        <div className="v2-state" role="alert">
          <span className="v2-state__icon" data-tone="due" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 4.5 20.5 19h-17z" />
              <path d="M12 10v4M12 16.6v.1" />
            </svg>
          </span>
          <h2>{state.error.title}</h2>
          <p>{state.error.detail}</p>
          <div className="v2-row">
            <button type="button" className="v2-btn v2-btn--sm" onClick={retry}>
              다시 불러오기
            </button>
            <Link className="v2-btn v2-btn--outline v2-btn--sm" href="/check">
              내 계약서 점검하기
            </Link>
          </div>
        </div>
      )}

      {state.kind === "ready" && <ReportView report={state.report} variant={variant} />}
    </V2Shell>
  );
}

function ReportView({ report, variant }: { report: SharedReport; variant: ExperimentVariant }) {
  const cta = shareCtaCopy(variant);
  const sealDate = formatDateShort(report.as_of ?? report.created_at);
  const sealTone = report.summary.overall === "red" ? "due" : "brand";
  const itemCount = report.items.length;
  return (
    <>
      <div className="v2-summaryrow">
        <div className="v2-summaryrow__main">
          <div className="v2-row">
            <SignalBadge level={report.summary.overall} />
            <span className="v2-cap">기준일 {formatDateKo(report.as_of) || "미확인"}</span>
          </div>
          <h2 className="v2-h2 v2-mt8">{report.summary.headline}</h2>
        </div>
        <div className="v2-stat">
          <span className="v2-stat__num" data-tone={report.summary.caution_count > 0 ? "due" : undefined}>
            {report.summary.caution_count}
          </span>
          <span className="v2-stat__unit">건</span>
          <span className="v2-stat__label">
            주의 건수 (위험 {report.summary.red_count} · 확인 필요 {report.summary.amber_count})
          </span>
        </div>
      </div>

      <div className="v2-mt16">
        <LedgerCard
          eyebrow="공개 점검서"
          title="계약서 사전 점검 결과"
          docNo={report.check_id || undefined}
          meta={
            <>
              <span>기준일 {formatDateKo(report.as_of) || "미확인"}</span>
              <span>발급일 {formatDateKo(report.created_at) || "미확인"}</span>
              <span>조회 {report.views}회</span>
            </>
          }
          seal={{ text: "떼돈 확인", date: sealDate || undefined, tone: sealTone }}
          total={
            <div className="v2-mrow">
              <div className="v2-mrow__main">
                <div className="v2-mrow__label">점검 항목 합계</div>
                <div className="v2-mrow__sub">
                  확인 {report.summary.confirmed_count}건 · 추정 {report.summary.estimated_count}건
                </div>
              </div>
              <div className="v2-mrow__amount v2-num">{itemCount}건</div>
            </div>
          }
          footer={
            <>
              <DisclaimerLine text={report.disclaimer} />
              <p className="v2-micro v2-mt8">
                <b>본전·면책 고지</b> 이 확인서는 지출한 금액의 회수(본전)나 양도·환불을 보장하지 않아요. 실제 양도 가능 여부·수수료·명의
                변경은 센터의 최신 약관과 확인에 따릅니다.
              </p>
            </>
          }
          closeMark="— 떼돈 확인 —"
        >
          {report.items.map((item) => (
            <CheckItemBlock key={item.id} item={item} />
          ))}
        </LedgerCard>
      </div>

      <p className="v2-cap v2-mt12">
        {formatDateKo(report.created_at) || "발급일 미확인"} 발급
        {report.expires_at ? ` · ${formatUntilKo(report.expires_at)}까지 열려요` : ""}
        {report.privacy?.masked ? " · 이름·연락처·계좌·결제번호를 가린 공개본이에요" : ""}
      </p>

      <div className="v2-row v2-mt24">
        <Link
          className="v2-btn v2-btn--outline v2-btn--sm"
          href="/check"
          data-experiment={cta.variant}
          onClick={() => { void v2Api.recordExperimentConversion(SHARE_CTA_EXPERIMENT).catch(() => {}); }}
        >
          {cta.label}
        </Link>
      </div>
      <p className="v2-micro v2-mt8">{cta.note}</p>
    </>
  );
}

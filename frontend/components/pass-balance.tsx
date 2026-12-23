"use client";
/**
 * F01-04 복합 이용권 — GET /api/passes/{id}/balance.
 * 횟수와 기간을 섞은 이용권은 둘 중 먼저 끝나는 조건까지만 쓸 수 있어요.
 * 계산은 서버가 하고, 화면은 그대로 보여 주기만 해요(숫자를 지어내지 않음).
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { Fold } from "@/components/td/flow";
import { DocRow } from "@/components/td/v41-doc";
import { Chip } from "@/components/td/ui";
import { errorMessage, passTools } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import {
  balanceKindLabel,
  balanceTone,
  countText,
  limitingTone,
  remainingPct,
  type HybridBalance,
} from "@/lib/pass-tools";

function useBalance(passId: string, pacePerWeek?: number | null) {
  const [b, setB] = useState<HybridBalance | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    const ac = new AbortController();
    passTools
      .balance(passId, pacePerWeek == null ? {} : { pace_per_week: pacePerWeek }, ac.signal)
      .then((x) => {
        if (!ac.signal.aborted) {
          setErr("");
          setB(x);
        }
      })
      .catch((e) => {
        if (!ac.signal.aborted) setErr(errorMessage(e));
      });
    return () => ac.abort();
  }, [passId, pacePerWeek]);
  return { b, err };
}

export function PassBalanceBody({ passId }: { passId: string }) {
  const { b, err } = useBalance(passId);
  if (err) return <div className="td-err mt-12" role="alert">{err}</div>;
  if (!b) return <p className="sub mt-12" role="status">남은 횟수와 기간을 계산하고 있어요.</p>;
  const pct = remainingPct(b.count.remaining, b.count.total);
  return (
    <div className="pt">
      <div className="pt-head">
        <Chip tone={balanceTone(b.status)}>{b.status_label}</Chip>
        <b className="pt-headline num">{b.headline}</b>
        <p className="cap mt-4">
          {balanceKindLabel(b.kind)} · {b.product_name} · 기준일 {formatDate(b.as_of)}
        </p>
      </div>

      <div className="paper mt-12">
        <span className="v41-doc-kicker">남은 조건</span>
        <div className="v41-doc-ledger">
          <DocRow
            k="남은 횟수"
            v={countText(b.count.remaining, "회")}
            small={b.count.total != null ? `총 ${b.count.total}회 중 ${b.count.used ?? 0}회 사용` : "총 횟수 확인 필요"}
          />
          <DocRow
            k="남은 기간"
            v={
              b.period.days_left == null
                ? "만료일 확인 필요"
                : b.period.days_left < 0
                  ? `${Math.abs(b.period.days_left)}일 지남`
                  : `${b.period.days_left}일 남음`
            }
            small={b.period.expires_on ? `${formatDate(b.period.expires_on)}까지` : undefined}
          />
          {b.period.paused && b.period.active_days_left != null && (
            <DocRow k="휴회 빼고 쓸 수 있는 날" v={`${b.period.active_days_left}일`} small="휴회가 끝난 다음부터 만료일까지" />
          )}
          {b.count.remaining_value != null && (
            <DocRow k="남은 횟수로 계산한 금액" v={`${b.count.remaining_value.toLocaleString("ko-KR")}원`} small="참고 금액 · 실제 환불액 아님" />
          )}
        </div>
        {pct != null && (
          <div className="pt-meter" aria-label={`남은 횟수 ${pct}%`}>
            <span style={{ width: `${pct}%` }} />
          </div>
        )}
      </div>

      <div className="guard mt-12" role="note">
        <div>
          <span className="pt-lbl">먼저 끝나는 조건</span>
          <b>{b.limiting.label}</b>
          <p className="mt-4">{b.limiting.detail}</p>
        </div>
      </div>
      <div className="mt-8">
        <Chip tone={limitingTone(b.limiting.factor)} sm>
          {b.limiting.label}
        </Chip>
        {b.required_per_week != null && (
          <p className="cap mt-8">
            남은 기간 동안 다 쓰려면 주 {b.required_per_week}회 페이스가 필요해요.
          </p>
        )}
        {b.pace.note && <p className="cap mt-4">{b.pace.note}</p>}
      </div>

      {(b.conflicts ?? []).map((c) => (
        <div key={c.code} className="guard amber mt-12" role="note">
          {c.message}
        </div>
      ))}

      <h3 className="lbl-s mt-16">복합 이용권 표시 규칙</h3>
      <ol className="pt-rules">
        {b.rules.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ol>
      <p className="cap mt-8">{b.note}</p>

      <div className="btn-row mt-16">
        <Link className="btn sec" href={`/passes/${encodeURIComponent(passId)}/pause`}>
          휴회·연장 기록하기
        </Link>
      </div>
    </div>
  );
}

/** 이용권 상세 안에 접어 넣는 요약. 복합 이용권일 때만 펼쳐 두고, 아니면 접힌 채로 둬요. */
export function PassBalanceFold({ passId, hybrid }: { passId: string; hybrid: boolean }) {
  const { b } = useBalance(passId);
  const sub = b
    ? `${b.headline} · ${b.limiting.label}`
    : hybrid
      ? "횟수와 기간 중 먼저 끝나는 조건을 계산해요"
      : undefined;
  return (
    <Fold title={hybrid ? "복합 이용권 계산" : "잔여 계산"} sub={sub} open={hybrid}>
      <PassBalanceBody passId={passId} />
    </Fold>
  );
}

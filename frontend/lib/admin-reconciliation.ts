// B16 정산 대사 — /admin/reconciliation 화면의 분류 라벨·요약 카드·행 표시 문구.
import type {
  ReconciliationClassification,
  ReconciliationOverview,
  ReconciliationRow,
  ReconciliationRun,
  SettlementBatchSummary,
} from "./v2-api.ts";

export const CLASSIFICATION_LABEL: Record<ReconciliationClassification, string> = {
  matched: "일치",
  amount_mismatch: "금액불일치",
  internal_missing: "내부누락",
  pg_missing: "PG누락",
};

export function classificationLabel(c: ReconciliationClassification): string {
  return CLASSIFICATION_LABEL[c] ?? c;
}

export type ChipTone = "forest" | "amber" | "coral" | "line";

export function classificationTone(c: ReconciliationClassification): ChipTone {
  if (c === "matched") return "forest";
  if (c === "amount_mismatch") return "coral";
  if (c === "internal_missing") return "amber";
  return "line";
}

export function formatKrwOrDash(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return `${value.toLocaleString("ko-KR")}원`;
}

export function formatSignedKrw(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (value === 0) return "0원";
  return `${value > 0 ? "+" : "-"}${Math.abs(value).toLocaleString("ko-KR")}원`;
}

export type SummaryCard = {
  key: ReconciliationClassification | "needs_review";
  label: string;
  count: number;
  value: string;
  amount: string;
  tone: ChipTone;
};

export function reconciliationSummaryCards(run: ReconciliationRun): SummaryCard[] {
  const s = run.summary;
  return [
    { key: "matched", label: "일치", count: s.matched_count, value: `${s.matched_count}건`, amount: formatKrwOrDash(s.matched_total_krw), tone: "forest" },
    { key: "amount_mismatch", label: "금액불일치", count: s.amount_mismatch_count, value: `${s.amount_mismatch_count}건`, amount: "차액 확인 필요", tone: "coral" },
    { key: "internal_missing", label: "내부누락", count: s.internal_missing_count, value: `${s.internal_missing_count}건`, amount: "PG 정산에만 있음", tone: "amber" },
    { key: "pg_missing", label: "PG누락", count: s.pg_missing_count, value: `${s.pg_missing_count}건`, amount: "내부 기록에만 있음", tone: "line" },
    { key: "needs_review", label: "검토 필요", count: s.needs_review_count, value: `${s.needs_review_count}건`, amount: `합계 차이 ${formatSignedKrw(s.difference_krw)}`, tone: s.needs_review_count > 0 ? "coral" : "forest" },
  ];
}

export type ReconciliationRowView = {
  key: string;
  paymentId: string;
  label: string;
  tone: ChipTone;
  settlementAmount: string;
  internalAmount: string;
  difference: string;
  note: string;
  testMode: boolean;
};

/** 대조 결과 행을 화면 표에 맞춰 바꾼다. 서버가 준 순서(불일치 → 누락 → 일치)를 유지한다. */
export function reconciliationRowViews(run: ReconciliationRun): ReconciliationRowView[] {
  return run.rows.map((row: ReconciliationRow, index: number) => ({
    key: `${row.classification}-${row.payment_id}-${index}`,
    paymentId: row.payment_id,
    label: classificationLabel(row.classification),
    tone: classificationTone(row.classification),
    settlementAmount: formatKrwOrDash(row.settlement_amount_krw),
    internalAmount: formatKrwOrDash(row.internal_amount_krw),
    difference: row.difference_krw === null ? "—" : formatSignedKrw(row.difference_krw),
    note: row.note ?? "",
    testMode: row.internal_test_mode,
  }));
}

export function reconciliationRunHeadline(run: ReconciliationRun): string {
  const s = run.summary;
  if (s.needs_review_count === 0) return `모두 일치해요 · ${s.matched_count}건 · 차이 ${formatSignedKrw(s.difference_krw)}`;
  return `일치 ${s.matched_count}건 · 검토 필요 ${s.needs_review_count}건 · 합계 차이 ${formatSignedKrw(s.difference_krw)}`;
}

export function reconciliationStatusNote(overview: ReconciliationOverview): string {
  if (!overview.payment_connected) {
    return `실제 PG는 아직 연결되지 않았어요(${overview.billing_provider}). 올려 주신 정산 CSV와 내부 결제 기록만 결정형으로 대조해요.`;
  }
  return `${overview.billing_provider} PG가 설정돼 있어요. 정산 CSV는 PG 관리자 콘솔에서 내려받은 파일을 올려 주세요.`;
}

export function canRunReconciliation(overview: ReconciliationOverview): boolean {
  return overview.batches.length > 0;
}

export function batchLabel(batch: SettlementBatchSummary): string {
  const name = batch.filename || batch.batch_id;
  return `${name} · ${batch.row_count}건 · ${formatKrwOrDash(batch.total_krw)}`;
}

export function internalSourceNote(overview: ReconciliationOverview): string {
  if (overview.internal_paid_count === 0) return "대조할 내부 결제 기록(승인·환불 완료)이 없어요.";
  if (overview.internal_test_mode_count === overview.internal_paid_count) {
    return `대조 대상 내부 결제 ${overview.internal_paid_count}건이 모두 테스트 결제예요. 실제 정산과 맞추려면 실제 결제 기록이 필요해요.`;
  }
  return `대조 대상 내부 결제 ${overview.internal_paid_count}건(그중 테스트 ${overview.internal_test_mode_count}건)과 비교해요.`;
}

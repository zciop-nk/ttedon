// 계약서 OCR 비교 화면 도우미 (2026-12-22). OCR 상태·불확실 필드·좌표를 화면 말로 옮긴다.
// 실제 OCR이 실행되지 않은 규칙/텍스트층 결과를 "인식 성공"처럼 보여 주지 않는다.
import type { PassForm } from "./pass-form.ts";

export type FieldMeta = {
  present: boolean; uncertain: boolean; reason: string | null; confidence: number | null; source: string;
  page: number | null; char_start: number | null; char_end: number | null; bbox: number[] | null;
};
export type FieldEvidence = { field: string; value: unknown; page: number; char_start: number; char_end: number;
  matched_text: string; bbox: number[] | null; page_width: number | null; page_height: number | null; confidence: number | null };
export type OcrLine = { text: string; bbox: number[] | null; confidence?: number | null; char_start?: number | null; char_end?: number | null };
export type OcrPage = { page: number; text: string; source?: string; ocr_status?: string | null; engine?: string | null;
  width?: number | null; height?: number | null; lines?: OcrLine[] };
export type OcrQuality = { status?: string; applied?: string[]; exif_rotated?: boolean; resized?: boolean; blur_score?: number;
  is_blurry?: boolean; possibly_cropped?: boolean; retake_recommended?: boolean; warnings?: string[]; processed_size?: number[]; note?: string };
export type OcrInfo = { status?: string | null; engine?: string | null; measured?: boolean; verified?: boolean; external?: boolean;
  charged?: boolean; consent_external?: boolean; model?: string | null };

export const FIELD_TO_FORM: { [path: string]: keyof PassForm } = {
  "business.name": "name", "business.branch": "branch", "contract.product_name": "product",
  "contract.total_sessions": "sessions", "contract.price": "price", "contract.signed_on": "signedOn",
  "contract.expires_on": "expiresOn", "payment.method": "method", "payment.amount": "amount",
  "payment.paid_on": "paidOn", "payment.installment.months": "months",
  "payment.installment.paid_count": "paidCount", "payment.installment.next_billing_on": "nextBilling",
  "usage.used_sessions": "used",
};
export const FORM_TO_FIELD: { [key in keyof PassForm]?: string } = Object.fromEntries(
  Object.entries(FIELD_TO_FORM).map(([path, key]) => [key, path]),
);
export const FIELD_TITLE: { [path: string]: string } = {
  "business.name": "업체 이름", "business.branch": "지점", "business.biz_reg_no": "사업자등록번호",
  "contract.product_name": "상품 이름", "contract.total_sessions": "총 횟수", "contract.price": "계약 금액",
  "contract.signed_on": "계약일", "contract.expires_on": "만료일", "payment.method": "결제 방식",
  "payment.amount": "결제 금액", "payment.paid_on": "결제일", "payment.card_label": "카드사",
  "payment.installment.months": "할부 개월 수", "payment.installment.paid_count": "납부 회차",
  "payment.installment.next_billing_on": "다음 청구일", "usage.used_sessions": "사용 횟수", "usage.last_used_on": "마지막 이용일",
};

export const REASON_LABEL: { [reason: string]: string } = {
  missing: "문서에서 읽지 못했어요. 직접 채워 주세요.",
  low_confidence: "글자가 흐려요. 원문과 꼭 맞춰 봐 주세요.",
  unverified_not_ocr: "원문과 같은지 봐 주세요.",
  unverified_not_located: "원문에서 이 값을 찾지 못했어요.",
  not_located_in_source: "원문에서 이 값을 찾지 못했어요.",
  unverified_no_source: "원문이 남아 있지 않아요. 직접 확인해 주세요.",
};
/** 자동으로 읽은 모든 칸에 똑같이 붙는 이유. 화면 위에서 한 번만 말하고 칸마다 되풀이하지 않아요. */
export const COMMON_REASON = "unverified_not_ocr";

export function fieldNote(path: string | undefined, meta?: { [path: string]: FieldMeta } | null): string {
  if (!path || !meta?.[path]) return "";
  const m = meta[path];
  return m.uncertain && m.reason ? REASON_LABEL[m.reason] ?? "확인이 필요해요" : "";
}

export function uncertainFormKeys(meta?: { [path: string]: FieldMeta } | null): (keyof PassForm)[] {
  if (!meta) return [];
  const out: (keyof PassForm)[] = [];
  for (const [path, m] of Object.entries(meta)) {
    const key = FIELD_TO_FORM[path];
    if (key && m.uncertain && !out.includes(key)) out.push(key);
  }
  return out;
}

export function uncertainFormNotes(meta?: { [path: string]: FieldMeta } | null): { [key in keyof PassForm]?: string } {
  const out: { [key in keyof PassForm]?: string } = {};
  if (!meta) return out;
  for (const [path, m] of Object.entries(meta)) {
    const key = FIELD_TO_FORM[path];
    if (key && m.uncertain) out[key] = fieldNote(path, meta);
  }
  return out;
}

export function uncertainSummary(meta?: { [path: string]: FieldMeta } | null): { path: string; label: string; note: string }[] {
  if (!meta) return [];
  return Object.entries(meta).filter(([, m]) => m.uncertain).map(([path, m]) => ({
    path, label: FIELD_TITLE[path] ?? path, note: m.reason ? REASON_LABEL[m.reason] ?? "확인이 필요해요" : "확인이 필요해요",
  }));
}

export type StatusChip = { label: string; tone: "forest" | "amber" | "coral" | "line"; honest: string; isRealOcr: boolean };

/** 어떻게 읽었는지를 사람 말로. 사진 글자를 실제로 읽은 경우가 아니면 읽었다고 말하지 않는다. */
export function ocrStatusInfo(intake: { parser?: string; ocr_status?: string | null; ocr_engine?: string | null;
  ocr_measured?: boolean; ocr?: OcrInfo | null }): StatusChip {
  const status = intake.ocr_status ?? intake.ocr?.status ?? null;
  const measured = Boolean(intake.ocr_measured ?? intake.ocr?.measured);
  if (status === "recognized" || (measured && status == null)) {
    return { label: "사진 글자를 읽었어요", tone: "forest", isRealOcr: true,
      honest: `사진이나 스캔한 문서의 글자를 읽었어요. ${intake.ocr?.external ? "동의하신 대로 외부 AI를 썼어요." : "서버 안에서만 읽었어요."} 잘못 읽을 수 있으니 원문과 맞춰 봐 주세요.` };
  }
  if (status === "text_layer") {
    return { label: "PDF에 들어 있던 글자를 옮겼어요", tone: "amber", isRealOcr: false,
      honest: "PDF 안에 저장된 글자를 옮긴 거예요. 사진이나 스캔한 글자는 읽지 않았어요." };
  }
  if (status === "stub_text" || status == null) {
    return { label: "일부 글자만 자동으로 옮겼어요", tone: "amber", isRealOcr: false,
      honest: "문서에서 찾은 글자만 옮겼어요. 사진 속 글자는 읽지 않았어요." };
  }
  if (status === "ocr_pending") {
    return { label: "사진 글자를 읽지 못했어요", tone: "coral", isRealOcr: false,
      honest: "지금은 사진 속 글자를 읽을 수 없어요. 직접 입력해 주세요." };
  }
  if (status === "unavailable") {
    return { label: "사진 글자를 읽지 못했어요", tone: "coral", isRealOcr: false,
      honest: "지금은 글자를 읽을 수 없어요. 직접 입력해 주세요." };
  }
  return { label: "글자를 읽다가 멈췄어요", tone: "coral", isRealOcr: false,
    honest: "글자를 읽지 못했어요. 다시 찍거나 직접 입력해 주세요." };
}

/** 서버가 붙이는 안내 가운데 읽는 방식을 설명하는 말. 화면 위가 아니라 '어떻게 읽었나요?'에만 보여요. */
export const isMethodNote = (w: string) => /OCR|Vision|규칙|텍스트층|엔진/i.test(w);

export type EvidenceStep = FieldEvidence;
/** 문서를 읽는 순서(쪽 → 글자 위치)로 근거를 세워요. 화면에 없는 쪽과 같은 칸의 중복은 빼요. */
export function evidenceSteps(evidence: FieldEvidence[] | null | undefined, pages: number[]): EvidenceStep[] {
  const seen = new Set<string>();
  return [...(evidence ?? [])].filter((e) => pages.includes(e.page) && FIELD_TO_FORM[e.field])
    .sort((a, b) => a.page - b.page || a.char_start - b.char_start)
    .filter((e) => !seen.has(e.field) && !!seen.add(e.field));
}

export const READ_ZOOM = 1.25;
/** 읽을 문장이 화면 가운데 조금 위에 오게 옮길 거리. 종이 밖이 보이지 않게 끝에서 멈춰요. 좌표가 없으면 null. */
export function cameraFor(bbox: number[] | null | undefined, width: number | null | undefined, height: number | null | undefined,
  v: { w: number; h: number; ph: number; scroll: number }, scale = READ_ZOOM): { x: number; y: number; scale: number } | null {
  if (!bbox || bbox.length !== 4 || !width || !height || !v.w || !v.h || !v.ph) return null;
  const cx = ((bbox[0] + bbox[2]) / 2 / width) * v.w * scale, cy = ((bbox[1] + bbox[3]) / 2 / height) * v.ph * scale;
  const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));
  const x = clamp(v.w / 2 - cx, v.w - v.w * scale, 0), tall = v.ph * scale;
  const y = tall <= v.h ? v.scroll : clamp(v.h * 0.42 + v.scroll - cy, v.scroll + v.h - tall, v.scroll);
  return { x: Math.round(x), y: Math.round(y), scale };
}

export function qualitySummary(q?: OcrQuality | null): string[] {
  if (!q) return [];
  const out = [...(q.warnings ?? [])];
  if (q.exif_rotated) out.unshift("사진 방향을 바로잡았어요");
  if (q.resized && q.processed_size?.length) out.push(`사진을 ${q.processed_size[0]}×${q.processed_size[1]}로 줄였어요`);
  return out;
}

/** 돌려 저장한 쪽을 바로 세울 때, 서버가 준 칸(돌아간 방향)을 세운 방향으로 옮겨요. turn은 PDF 쪽의 회전 각도(시계 방향). */
export function uprightBox(b: number[] | null, w: number | null, h: number | null, turn: number): { bbox: number[] | null; w: number | null; h: number | null } {
  if (!turn || !w || !h) return { bbox: b, w, h };
  const size = turn === 180 ? { w, h } : { w: h, h: w };
  if (!b || b.length !== 4) return { bbox: b, ...size };
  const [x0, y0, x1, y1] = b;
  return { ...size, bbox: turn === 90 ? [y0, w - x1, y1, w - x0] : turn === 270 ? [h - y1, x0, h - y0, x1] : [w - x1, h - y1, w - x0, h - y0] };
}

export function percentBox(bbox: number[] | null | undefined, width?: number | null, height?: number | null) {
  if (!bbox || bbox.length !== 4 || !width || !height) return null;
  return { left: `${(bbox[0] / width) * 100}%`, top: `${(bbox[1] / height) * 100}%`,
    width: `${Math.max(((bbox[2] - bbox[0]) / width) * 100, 0.5)}%`, height: `${Math.max(((bbox[3] - bbox[1]) / height) * 100, 0.5)}%` };
}

export function evidenceForPath(path: string | undefined, evidence?: FieldEvidence[] | null): FieldEvidence | null {
  if (!path || !evidence) return null;
  return evidence.find((e) => e.field === path) ?? null;
}

/** 원문 페이지 텍스트를 활성 필드의 문자 범위로 잘라 앞·강조·뒤로 나눈다. */
export function splitHighlight(text: string, start: number | null | undefined, end: number | null | undefined) {
  if (start == null || end == null || start < 0 || end <= start || end > text.length) return { before: text, hit: "", after: "" };
  return { before: text.slice(0, start), hit: text.slice(start, end), after: text.slice(end) };
}

/**
 * /check 화면의 파일 입력과 확인 질문에서 쓰는 순수 함수.
 */
import type { CheckView } from "./v2-api";

export const CHECK_FILE_ACCEPT = "image/jpeg,image/png,image/webp,application/pdf,.jpg,.jpeg,.png,.webp,.pdf";
const MAX_FILE_BYTES = 10 * 1024 * 1024;

/** 보내기 전에 걸러 낼 문제. 문제가 없으면 빈 문자열. 마지막 판단은 서버가 한다. */
export function checkFileProblem(file: { name: string; size: number } | null): string {
  if (!file) return "점검할 사진이나 PDF를 골라 주세요.";
  if (!/\.(jpe?g|png|webp|pdf)$/i.test(file.name)) return "JPG·PNG·WEBP 사진이나 PDF만 읽을 수 있어요.";
  if (file.size === 0) return "빈 파일이에요. 다른 파일을 골라 주세요.";
  if (file.size > MAX_FILE_BYTES) return "10MB 이하 파일만 올릴 수 있어요.";
  return "";
}

/** 파일로 점검했을 때 어떻게 읽었는지. 글로 점검했으면 빈 문자열. */
export function readNote(view: Pick<CheckView, "source" | "ocr">): string {
  if (view.source !== "upload") return "";
  const base =
    view.ocr.status === "recognized"
      ? `사진 속 글자를 읽어서 점검했어요.${view.ocr.external === true ? " 동의하신 대로 외부 AI를 썼어요." : ""} 잘못 읽은 글자가 있을 수 있으니 원문과 비교해 주세요.`
      : view.ocr.status === "text_layer"
        ? "PDF에 들어 있던 글자로 점검했어요. 사진이나 스캔한 부분은 읽지 않았어요."
        : "파일에서 찾은 글자로만 점검했어요. 빠진 문장이 없는지 원문과 비교해 주세요.";
  const warnings = Array.isArray(view.ocr.warnings) ? view.ocr.warnings : [];
  const skipped = warnings.map((w) => /^([\d, ]+)쪽은 스캔/.exec(String(w))?.[1]).find(Boolean);
  return skipped ? `${base} ${skipped}쪽은 읽지 못해서 점검에 빠졌어요.` : base;
}

export type QuestionRow = {
  id: string;
  question: string;
  /** 잠긴 항목이면 이유를 싣지 않는다 */
  why: string;
  quote: string;
  locked: boolean;
};

/** 질문마다 점검 항목의 이유와 계약서 문장을 붙인다. */
export function questionRows(view: Pick<CheckView, "items" | "questions">): QuestionRow[] {
  return view.questions.map((q) => {
    const item = view.items.find((i) => i.id === q.related_item_id);
    const locked = item?.locked === true;
    return { id: q.id, question: q.question, why: locked ? "" : q.why, quote: item?.evidence[0]?.quote ?? "", locked };
  });
}

/** 메신저에 붙여 넣을 글. 질문만 담고 점검 결과나 계약서 문장은 넣지 않는다. */
export function questionsText(rows: QuestionRow[]): string {
  return ["계약하기 전에 확인하고 싶어요.", ...rows.map((r, i) => `${i + 1}. ${r.question}`)].join("\n");
}

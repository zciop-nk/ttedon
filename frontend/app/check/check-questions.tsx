"use client";
/** 점검 결과로 만든 확인 질문. 항목마다 업체에 물어볼 말과, 열린 항목이면 이유와 계약서 문장을 함께 보여 준다. */
import { useState } from "react";
import { questionRows, questionsText } from "@/lib/check-input";
import type { CheckView } from "@/lib/v2-api";

export function CheckQuestions({ view }: { view: CheckView }) {
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");
  const rows = questionRows(view);
  if (!rows.length) return null;

  async function copy() {
    try {
      await navigator.clipboard.writeText(questionsText(rows));
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  }

  return (
    <section className="v2-sec" aria-labelledby="questions-title">
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="questions-title">서명 전에 물어볼 질문</h2>
      </div>
      <p className="v2-p">업체에 물어보고, 답은 계약서나 문자로 남겨 두세요.</p>
      <ol className="v2-asks v2-mt12">
        {rows.map((row) => (
          <li key={row.id}>
            <b>{row.question}</b>
            {row.why && <p className="v2-cap">{row.why}</p>}
            {row.quote && (
              <blockquote className="v2-quote">
                <span className="v2-quote__tag">계약서 문장</span>
                <mark>{row.quote}</mark>
              </blockquote>
            )}
          </li>
        ))}
      </ol>
      {rows.some((row) => row.locked) && <p className="v2-cap v2-mt12">잠긴 항목은 질문만 보여 드려요. 이유와 계약서 문장은 잠금을 풀면 나와요.</p>}
      <button type="button" className="v2-btn v2-btn--outline v2-btn--block v2-mt12" onClick={copy}>
        {copied === "copied" ? "질문을 복사했어요" : "질문 모두 복사"}
      </button>
      <p className="v2-cap" role="status">
        {copied === "failed" ? "복사하지 못했어요. 질문을 길게 눌러 직접 복사해 주세요." : ""}
      </p>
    </section>
  );
}

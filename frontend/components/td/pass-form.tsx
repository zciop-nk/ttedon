"use client";
// A2-2·A2-3 이용권 입력 칸 (직접 입력 · 문서 인식 초안 확인 · 수정 공용). 값 검사는 lib/pass-form.ts.
import Link from "next/link";
import type { ReactNode } from "react";
import { METHODS, type PassForm } from "@/lib/pass-form";
import { Lead, RowLink } from "./flow";
import { Face, SCENE } from "./ui";
import { AmountInput, DateInput } from "@/components/ui/fields";

const comma = (s: string) => { const d = s.replace(/\D/g, ""); return d ? Number(d).toLocaleString("ko-KR") : ""; };
type Errors = { [key in keyof PassForm]?: string };

export function PassFields({ f, set, errors, show, missing = [], disabled, uncertain = [], edited = [], notes = {}, sources = {}, onFocusField }: {
  f: PassForm; set: (f: PassForm) => void; errors: Errors; show: boolean;
  missing?: (keyof PassForm)[]; disabled?: boolean; uncertain?: (keyof PassForm)[]; edited?: (keyof PassForm)[];
  notes?: { [key in keyof PassForm]?: string }; sources?: { [key in keyof PassForm]?: ReactNode }; onFocusField?: (key: keyof PassForm) => void }) {
  const field = (key: keyof PassForm, label: string, input: ReactNode, help?: string) => {
    const err = show ? errors[key] : undefined;
    const needCheck = uncertain.includes(key) && !err;
    const note = needCheck ? (notes[key] || "확인이 필요해요") : "";
    return <div className={`field mt-12 ${needCheck ? "ocr-uncertain" : ""}`} data-field={key}>
      <label htmlFor={`pf-${key}`}>{label}{missing.includes(key) && !f[key] ? <span className="ocr-need">읽지 못했어요</span> : needCheck ? <span className="ocr-need">확인 필요</span> : edited.includes(key) && f[key] ? <span className="ocr-mine">내가 고침</span> : null}</label>{input}
      {err ? <p className="help err" role="alert">{err}</p> : note ? <p className="help ocr-note" role="note">{note}</p> : help ? <p className="help">{help}</p> : null}{sources[key]}</div>;
  };
  const cls = (key: keyof PassForm) => `inp ${(show && errors[key]) || (missing.includes(key) && !f[key]) ? "err" : ""} ${uncertain.includes(key) && !(show && errors[key]) ? "uncertain" : ""}`;
  const text = (key: keyof PassForm, ph: string, { money, ...extra }: { inputMode?: "numeric"; type?: string; maxLength?: number; money?: boolean } = {}) =>
    <input id={`pf-${key}`} className={`${cls(key)} ${extra.inputMode ? "num" : ""}`} placeholder={ph} value={money ? comma(f[key]) : f[key]} disabled={disabled} {...extra}
      onFocus={() => onFocusField?.(key)} onChange={(e) => { onFocusField?.(key); set({ ...f, [key]: e.target.value }); }} />;
  const money = (key: keyof PassForm, ph: string) => <AmountInput id={`pf-${key}`} value={f[key]} disabled={disabled} placeholder={ph} onFocus={() => onFocusField?.(key)}
    invalid={!!((show && errors[key]) || (missing.includes(key) && !f[key]))} extraClass={uncertain.includes(key) && !(show && errors[key]) ? "uncertain" : ""}
    onChange={(v) => { onFocusField?.(key); set({ ...f, [key]: v }); }} />;
  const date = (key: keyof PassForm, opt = false, compact = true) => <DateInput id={`pf-${key}`} value={f[key]} disabled={disabled} optional={opt} compact={compact} clearLabel="날짜 지우기"
    invalid={!!((show && errors[key]) || (missing.includes(key) && !f[key]))} extraClass={uncertain.includes(key) && !(show && errors[key]) ? "uncertain" : ""}
    onChange={(v) => { onFocusField?.(key); set({ ...f, [key]: v }); }} />;
  return <>
    <h2 className="lbl-s">업체와 상품</h2>
    {field("name", "업체 이름", text("name", "예: B필라테스", { maxLength: 120 }))}
    {field("branch", "지점 (선택)", text("branch", "예: 망원점", { maxLength: 80 }))}
    {field("product", "상품 이름", text("product", "예: 30회 이용권", { maxLength: 120 }))}
    <div className="btn-row">
      {field("sessions", "총 횟수 (선택)", text("sessions", "예: 30", { inputMode: "numeric" }))}
      {field("used", "지금까지 쓴 횟수", text("used", "예: 0", { inputMode: "numeric" }))}
    </div>
    {field("price", "계약 금액 (선택)", money("price", "예: 1,500,000"), "모르면 비워 두세요. 추측해서 채우지 않아요.")}
    <div className="btn-row">
      {field("signedOn", "계약일", date("signedOn"))}
      {field("expiresOn", "만료일 (선택)", date("expiresOn", true))}
    </div>
    <h2 className="lbl-s">결제</h2>
    {field("method", "결제 방식", <div className="seg" role="group" aria-label="결제 방식" id="pf-method">
      {METHODS.map((m) => <button key={m.value} type="button" aria-pressed={f.method === m.value} disabled={disabled} onClick={() => { onFocusField?.("method"); set({ ...f, method: m.value }); }}>{m.label}</button>)}</div>)}
    <div className="btn-row">
      {field("amount", "결제 금액", money("amount", "예: 1,500,000"))}
      {field("paidOn", "결제일", date("paidOn"))}
    </div>
    {f.method === "card_installment" && <>
      <div className="btn-row">
        {field("months", "할부 개월 수", text("months", "예: 6", { inputMode: "numeric" }))}
        {field("paidCount", "지금까지 낸 회차", text("paidCount", "예: 2", { inputMode: "numeric" }))}
      </div>
      {field("nextBilling", "다음 청구일 (선택)", date("nextBilling", true, false), "카드 할부 항변 안내에 써요.")}
    </>}
  </>;
}

export function RegisterDone({ passId, title }: { passId: string; title: string }) {
  return <>
    <div className="done-hero"><Face k={SCENE.done} /></div>
    <Lead title={<>약속, 접수했습니다!</>}>{title} 약속을 저장했어요.</Lead>
    <ul className="plain"><li>남은 횟수와 만료일, 청구일을 지켜볼게요.</li><li>가게 소식을 넣어 주시면 이 이용권과 맞춰 봐요.</li><li>알릴 일이 있을 때만 말씀드려요.</li></ul>
    <Link className="btn pri mt-16" href={`/passes/${encodeURIComponent(passId)}`}>등록한 이용권 보기</Link>
    <h2 className="lbl-s">어떻게 챙길까요?</h2>
    <RowLink href={`/passes/${encodeURIComponent(passId)}#options`} title="이 이용권으로 하고 싶은 일" sub="계속 이용, 쉬기, 환불 중에 고를 수 있어요" />
    <RowLink href="/settings#notify" title="알림 받는 방식" sub="하루 알림 수와 조용한 시간" />
    <RowLink href="/register" title="다른 약속 더 등록하기" />
  </>;
}

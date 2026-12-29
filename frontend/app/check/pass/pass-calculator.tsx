"use client";

import Link from "next/link";
import { useState } from "react";
import { request } from "@/lib/api";
import { forecast, type PassInput } from "@/lib/pass-forecast";

const blank: PassInput = { amount: "", total: "", used: "", days: "", weekly: "" };
const example = { amount: "1,200,000", total: "30", used: "18", days: "28", weekly: "1" };
const won = (n: number) => n.toLocaleString("ko-KR") + "원";

export default function PassCalculator() {
  const [values, setValues] = useState(blank);
  const [tracking,setTracking] = useState("idle");
  const [show, setShow] = useState(false);
  const result = show ? forecast(values) : null;
  function field(key: keyof PassInput, label: string) {
    return (
      <label className="block font-semibold">
        {label}
        <input type="text" inputMode="numeric" maxLength={16} autoComplete="off"
          className="mt-1 block w-full min-w-0 rounded-xl border border-slate-400 p-3 text-base"
          value={values[key]} placeholder={"예시 " + example[key]}
          onChange={e => { setShow(false); setValues({ ...values, [key]: e.target.value }); }} />
      </label>
    );
  }
  return (
    <>
      <form className="grid gap-4" onSubmit={e => { e.preventDefault(); setShow(true); }}>
        {field("amount", "실제 결제액 (원)")}
        {field("total", "계약 횟수 (회)")}
        {field("used", "사용 횟수 (회)")}
        <fieldset className="grid min-w-0 gap-3 rounded-2xl bg-slate-50 p-4">
          <legend className="font-bold">소진 예측도 보기 (선택)</legend>
          {field("days", "이용 가능한 남은 일수 (일)")}
          {field("weekly", "평소 일주일에 이용하는 횟수 (회)")}
        </fieldset>
        <button className="btn pri" type="submit">무료로 계산하기</button>
        <div className="flex flex-wrap justify-between gap-3">
          <button type="button" className="link" onClick={() => { setValues(example); setShow(true); }}>예시 값으로 바꿔 보기</button>
          <button type="button" className="link" onClick={() => { setValues(blank); setShow(false); }}>초기화</button>
        </div>
      </form>
      <div aria-live="polite" aria-atomic="true">
        {result && ("error" in result ? <p className="mt-4 text-red-700">{result.error}</p> :
          <section className="mt-5 grid gap-3 rounded-2xl bg-blue-50 p-4 text-slate-900">
            <h2 className="text-xl font-bold">남은 {result.remaining}회 · {won(result.value)}</h2>
            <p>결제액 × 남은 횟수 ÷ 계약 횟수로 계산한 가치예요. 실제 환불액은 공제 조건에 따라 달라져요.</p>
            {result.plan && result.remaining > 0 && <>
              <p className="font-bold">{result.plan.required === null ? "남은 이용일이 없어요. 연장 가능 여부를 확인해 보세요." :
                result.plan.unused ? "지금 속도라면 " + result.plan.unused + "회(" + won(result.plan.atRisk) + ")가 남을 수 있어요." : "지금 속도라면 모두 쓸 수 있어요."}</p>
              {result.plan.required !== null && <p>모두 쓰려면 주 평균 {result.plan.required}회 이상이 필요해요. 일정이 어렵다면 휴회나 연장 조건을 확인하세요.</p>}
              <p className="text-sm">남은 일수 × 주당 횟수 ÷ 7의 소수점 이하는 버려요. 예약 가능일과 휴무일은 반영하지 않았어요.</p>
            </>}
            <Link className="link" href="/register">내 약속에 직접 등록하기</Link>
          </section>)}
      </div>
      <p className="mt-4 text-sm">계산은 이 기기에서만 진행돼요. 입력값은 등록 화면으로 전달되지 않아요.</p>
      <details className="mt-5 text-sm">
        <summary>사용 통계 참여 (선택)</summary>
        <p>오늘 방문과 첫 결제 여부를 같은 계정이나 세션 기준으로 집계해요. 날짜별 가명 식별자와 방문 시각만 기록하며 계산값은 보내지 않아요.</p>
        <button type="button" className="link" disabled={tracking === "done" || tracking === "pending"} onClick={async () => {
          setTracking("pending");
          try {
            await request("/api/analytics/pilot/visit", {method:"POST",headers:{"X-Pilot-Opt-In":"yes"}});
            setTracking("done");
          } catch { setTracking("error"); }
        }}>{tracking === "done" ? "참여 완료" : tracking === "error" ? "참여 실패 · 다시 시도" : "동의하고 오늘 방문 기록하기"}</button>
      </details>
    </>
  );
}

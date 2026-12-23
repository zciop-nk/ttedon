"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ProductShell } from "@/components/product-shell";
import { Chip } from "@/components/td/ui";
import { ApiError, request } from "@/lib/api";
import styles from "./transfer.module.css";

type Review = {
  as_of: string;
  situation: string;
  listing_only: boolean;
  next_step: string; payment_stage:string; registered:boolean|null;
  transferability: { label: string; basis: {text:string}[] };
  remaining: { duration_only:boolean; remaining_sessions: number|null; expires_on: string|null };
  business_status: { label: string; status?: string | null; ok?: boolean; error?:string; demo?: boolean };
  transfer_fee: { amount?: number; percent?: number; note?: string; text?:string };
  refund_note: string;
  warnings: string[];
  drafts: { to:string; text:string }[];
  legal_basis: { title:string; url:string; kind:string; articles:{article:string; article_id:string; text:string}[] }[];
};

const situations = [
  ["normal","거래 조건이나 진행 상황을 확인할래요"], ["refused","센터가 명의 변경을 거절했어요"],
  ["closed","센터에서 폐업을 공지했어요"], ["interrupted","센터가 닫혀 있는데 이유를 몰라요"], ["unreachable","상대방과 연락이 끊겼어요"], ["refund","양도 후 환불받고 싶어요"],
  ["business_transfer","센터 운영자가 바뀌었어요"],
];
const yesNo = [["yes","네"],["no","아니요"],["unknown","아직 몰라요"]];
const truth = (s:string) => !s || s === "unknown" ? null : s === "yes";

export default function Page() {
  return <Suspense><Conversation /></Suspense>;
}

function Conversation() {
  const pass = useSearchParams().get("pass");
  return <ProductShell title="이용권 양도·양수" current="/passes" back="/passes">
    <Guide key={pass} pass={pass} />
  </ProductShell>;
}

type Step = {id:string; title:string; choices?:string[][]; hint?:string; type?:string};

function Guide({pass}:{pass:string|null}) {
  const [answers,setAnswers] = useState<Record<string,string>>({});
  const original=useRef<Record<string,string>>({});
  const [editing,setEditing]=useState(false);
  const [index,setIndex] = useState(0);
  const [result,setResult] = useState<Review>();
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const heading = useRef<HTMLElement>(null);
  useEffect(()=>{
    function expire(){
      pending.current?.abort();
      pending.current=null;
      original.current={}; setBusy(false); setResult(undefined); setEditing(false); setIndex(0); setAnswers({});
      setError("연결이 만료돼 입력 내용을 지웠어요. 처음부터 다시 확인해 주세요.");
    }
    window.addEventListener("session-expired",expire);
    return ()=>{ window.removeEventListener("session-expired",expire); pending.current?.abort(); };
  },[]);
  const buyer = !pass && answers.role === "buyer";
  const succession = answers.situation==="business_transfer";
  useEffect(()=>{ heading.current?.querySelector("h2")?.focus({preventScroll:true}); window.scrollTo({ top:0, behavior:"instant" }); },[index,result]);
  const steps: Step[] = [
    ...pass ? [] : [{id:"role",title:"어느 쪽이세요?",choices:[["seller","내 이용권을 넘겨요"],["buyer","다른 사람의 이용권을 넘겨받아요"]]}],
    {id:"situation",title:"지금 어떤 상황인가요?",choices:situations,
      hint:pass ? "내 약속에 등록한 계약서와 사용 기록을 함께 살펴봐요." : undefined},
    ...succession ? [] : [
      {id:"payment",title:buyer?"판매자에게 얼마를 보냈나요?":"구매자에게 얼마를 받았나요?",
        choices:[["none",buyer?"아직 안 보냈어요":"아직 못 받았어요"],["partial",buyer?"일부만 보냈어요":"일부만 받았어요"],
          ["full",buyer?"전부 보냈어요":"전부 받았어요"],["unknown","아직 몰라요"]]},
      {id:"registered",title:buyer?"센터에 내 이름으로 등록됐나요?":"센터에서 구매자 이름으로 바꿨나요?",
        hint:"바꿔 주겠다는 약속과 실제 변경은 달라요. 센터의 등록 내역을 기준으로 답해 주세요.",choices:yesNo},
      {id:"owner",title:buyer?"판매자가 원래 계약한 회원 본인인가요?":"원래 계약한 회원이 본인이세요?",choices:yesNo},
      ...answers.situation==="refused" || answers.registered==="yes" ? [] : [{id:"consent",title:buyer?"센터에서 내 이름으로 바꿔 주기로 했나요?":"센터에서 다른 사람에게 넘겨도 된다고 했나요?",choices:yesNo}],
    ],
    ...pass ? [] : [
      ...succession ? [] : [
      {id:"source",title:"어떤 자료가 있나요?",choices:[["contract","원래 계약서가 있어요"],["listing","판매글만 있어요"],["none","아직 자료가 없어요"]]},
      ...answers.source === "none" ? [] : [{id:"text",title:answers.source==="listing"?"판매글에 뭐라고 적혀 있나요?":"계약서에 양도 조건이 어떻게 적혀 있나요?",type:"text",hint:"이름, 연락처, 계좌번호를 빼고 양도 조건과 수수료 문장만 붙여 주세요."}],
      ],
      {id:"remaining",title:"몇 회가 남았나요?",type:"number",hint:"횟수 제한이 없다면 기간권을 선택해 주세요."},
      {id:"expiry",title:"언제까지 쓸 수 있나요?",type:"date"},
      {id:"biz",title:"센터 사업자등록번호를 아시나요?",type:"tel",hint:"사업자 상태를 조회할 때만 써요. 휴대폰 번호 대신 사업자등록번호 10자리를 입력해 주세요."},
    ],
    {id:"review", title:"이 내용으로 확인할까요?",hint:"검토 기록을 저장하지 않아요. 송금하거나 명의를 바꾸거나 메시지를 보내지 않아요."},
  ];
  const step = steps[index];
  const value = step.id==="remaining" && answers.remaining==="duration"?"":answers[step.id] ?? "";
  function move(i:number) {
    setIndex(i); setError(""); setResult(undefined);
  }
  function next(answer:string) {
    const nextAnswers = {...answers,[step.id]:answer};
    if (["role","situation","source"].includes(step.id) && answers[step.id]!==answer) {
      for (const s of steps.slice(index+1)) delete nextAnswers[s.id];
      if(step.id==="source") delete nextAnswers.text;
    }
    if(step.id==="registered") delete nextAnswers.consent;
    setAnswers(nextAnswers);
    const canReturn = editing && !["role","situation","source","registered"].includes(step.id);
    original.current={}; setEditing(false);
    move(canReturn ? steps.length-1 : index+1);
  }
  async function review() {
    if(pending.current) return;
    const controller = new AbortController();
    pending.current=controller;
    setBusy(true); setError("");
    try {
      const count = answers.remaining && answers.remaining!=="duration" ? Number(answers.remaining) : null;
      const body = {
        role:buyer?"buyer":"seller", situation:answers.situation, save:false,
        seller_is_contract_member:succession?null:truth(answers.owner),
        payment_stage:succession?null:answers.payment,
        registered:succession?null:truth(answers.registered),
        business_consent_confirmed:succession?null:answers.situation==="refused" ? false : answers.registered==="yes"?null:truth(answers.consent),
        listing_only:!pass && !succession && answers.source==="listing",
        ...(pass ? {pass_id:pass} : {payload:{
          text:succession || answers.source==="none"?"":answers.text, expires_on:answers.expiry || null,
          duration_only:answers.remaining==="duration", remaining_sessions:count,biz_reg_no:answers.biz||null,
        }}),
      };
      const response=await request<Review>("/api/transfer-reviews",{method:"POST",body:JSON.stringify(body),signal:controller.signal});
      if(!controller.signal.aborted) setResult(response);
    } catch(e) {
      if(controller.signal.aborted) return;
      if (e instanceof ApiError && e.status===401) {
        window.dispatchEvent(new Event("session-expired"));
        return;
      }
      setError(e instanceof ApiError && e.status===404 ? "이용권을 찾을 수 없어요. 내 약속에서 다시 선택해 주세요." :
        e instanceof ApiError && e.status===422 ? "입력한 횟수와 만료일을 확인해 주세요." :
        "답변은 그대로 있어요. 연결을 확인하고 아래에서 다시 시도해 주세요.");
    } finally {
      if(pending.current===controller){ pending.current=null; setBusy(false); }
    }
  }
  const invalid = step.type==="text" && /(?:01[016789][ -]?\d{3,4}[ -]?\d{4}|\d{6}-?\d{7}|[\w.+-]+@[\w.-]+\.\w+)/.test(value)
    ? "연락처나 개인 식별 번호로 보이는 부분을 지워 주세요." :
    step.type==="tel" && value && !/^\d{10}$/.test(value) ? "사업자등록번호는 숫자 10자리예요." : "";
  return <section ref={heading} className={styles.guide}>
    <p className={styles.tag}>{!pass && index===0 ? "거래 전후 확인" : succession && index>0 ? "센터 운영자 변경" : buyer?"넘겨받는 분 · 양수인":"넘기는 분 · 양도인"}</p>
    {result ? <Report data={result}/> : <>
      <h2 tabIndex={-1} aria-live="polite">{step.title}</h2>
      {error && step.id!=="review" && <p role="alert">{error}</p>}
      {step.hint && <p className="sub">{step.hint}</p>}
      {step.choices?.map(([key,label])=><button className="btn sec" key={step.id+key} onClick={()=>next(key)}>{label}</button>)}
      {step.type && <form key={step.id} onSubmit={e=>{e.preventDefault();if(!invalid && value.trim())next(value.trim());}}>
        {step.type==="text" ? <textarea aria-label={step.title} rows={5} maxLength={4000} value={value}
          onChange={e=>setAnswers({...answers,[step.id]:e.target.value})}/> :
          <input aria-label={step.title} type={step.type} pattern={step.type==="tel"?"[0-9]{10}":undefined} autoComplete="off" min={step.type==="date"?"1900-01-01":0}
            max={step.type==="date"?"2200-12-31":100000} value={value}
            onChange={e=>setAnswers({...answers,[step.id]:step.type==="tel"?e.target.value.replace(/[\s-]/g,""):e.target.value})}/>}
        {invalid && <p role="alert">{invalid}</p>}
        <button className="btn pri" disabled={!value.trim() || !!invalid}>다음</button>
        {step.id==="remaining" && <button className="btn sec" type="button" onClick={()=>next("duration")}>횟수 제한 없는 기간권이에요</button>}
        <button className="btn sec" type="button" onClick={()=>next("")}>아직 몰라요</button>
      </form>}
      {step.id==="review" && <>
        {steps.slice(0,index).map((s,i)=><button key={s.id} className={styles.answer} disabled={busy} onClick={()=>{original.current=answers;setEditing(true);move(i);}}>
          <small>{s.title} · 수정</small>
          {s.choices?.find(([k])=>k===answers[s.id])?.[1] || (s.id==="remaining" && answers[s.id]?answers.remaining==="duration"?"기간권":answers[s.id]+"회":answers[s.id]) || "미확인"}
        </button>)}
        {error && <p role="alert">{error}</p>}
        <button className="btn pri" onClick={review} disabled={busy}>{busy?"확인하고 있어요":"조건 확인하기"}</button>
      </>}
    </>}
    {(index>0 || result) && <button className="btn sec" disabled={busy} onClick={()=>{if(editing)setAnswers(original.current);setEditing(false);move(editing?steps.length-1:result?index:index-1);}}>{editing?"수정 취소":result?"답변 수정하기":"이전 질문"}</button>}
    {result && <button className="btn sec" onClick={()=>{setAnswers({});move(0);}}>처음부터 다시 확인하기</button>}
  </section>;
}

function Report({data}:{data:Review}) {
  const [notice,setNotice] = useState("");
  const fee = data.transfer_fee;
  const left = data.remaining.remaining_sessions;
  return <>
    <h2 tabIndex={-1}>{data.transferability.label}</h2>
    <p className="sub">{data.next_step}</p>
    {data.situation!=="business_transfer" && <p className={styles.tag}>
      {({none:"입금 전",partial:"일부 입금",full:"전액 입금",unknown:"입금 미확인"} as Record<string,string>)[data.payment_stage]}
      {" · "}{data.registered===true?"명의 변경됨":data.registered===false?"명의 변경 전":"명의 변경 미확인"} (내 답변)
    </p>}
    {data.warnings.length>0 && <ul>{data.warnings.map(w=><li key={w}>{w}</li>)}</ul>}
    <article>
      <h3>{data.situation==="business_transfer"?"기존 이용권":"남은 횟수와 비용"}</h3>
      <p>{data.remaining.duration_only?"기간권":left==null?"횟수 미확인":left+"회 남음"} · {data.remaining.expires_on ? data.remaining.expires_on+"까지":"만료일 미확인"}</p>
      {data.situation!=="business_transfer" && <p>{data.listing_only?"판매글에 적힌 ":""}{fee.amount!=null || fee.percent!=null ? "양도 수수료 · " : ""} {fee.amount!=null ? fee.amount.toLocaleString("ko-KR")+"원" : fee.percent!=null ? fee.percent+"%" : fee.note}</p>}
      {data.business_status.error === "missing_biz_reg_no"
        ? <p className="sub">사업자 상태 · 사업자등록번호를 몰라 확인하지 않았어요</p>
        : <div aria-label="사업자 상태">
          <Chip sm tone={!data.business_status.ok ? "amber" : data.business_status.status === "active" ? "forest" : data.business_status.status === "closed" ? "coral" : "amber"}>
            사업자 상태 · {data.business_status.label ?? "확인하지 못했어요"}
          </Chip>
          <p className="sub">{data.business_status.demo ? "연습용 명부 조회예요. 실제 영업 여부는 국세청에서 확인해 주세요." : "국세청 사업자등록 상태조회 기준이에요."}</p>
        </div>}
      {data.situation!=="business_transfer" && data.transferability.basis.map((b,i)=><blockquote key={i}>{b.text}</blockquote>)}
    </article>
    <h3>환불은 누구에게 물어보나요?</h3><p>{data.refund_note}</p>
    {data.drafts.map(d=><article key={d.to}>
      <h3>{d.to}{d.to==="센터"?"에":"에게"} 물어볼 말</h3><p>{d.text}</p>
      <button aria-label={d.to+" 초안 복사하기"} className="btn sec" onClick={async()=>{
        try { await navigator.clipboard.writeText(d.text); setNotice(d.to+" 초안을 복사했어요. 아직 보내지 않았어요."); }
        catch { setNotice(d.to+" 초안을 직접 선택해 복사해 주세요."); }
      }}>초안 복사하기</button>
    {notice.startsWith(d.to+" ") && <p role="status">{notice}</p>}
    </article>)}
    <h3>참고한 근거 · {data.as_of}</h3>
    {data.legal_basis.some(x=>x.articles.some(a=>a.article_id.startsWith("yoga_pilates_terms:"))) && <p className="sub">요가·필라테스 표준약관은 비교용이에요. 업종과 실제 계약에 따라 적용 여부가 달라요.</p>}
    {!data.legal_basis.length && <p>이 날짜에 맞는 근거를 찾지 못했어요.</p>}
    {data.legal_basis.flatMap(ref=>ref.articles.map(a=><details key={a.article_id}>
      <summary>{ref.title} {a.article}{ref.kind==="summary"?" (요약)":""}</summary>
      <p>{a.text}</p><a href={ref.url} target="_blank" rel="noreferrer">공식 자료 보기 ↗</a>
    </details>))}
  </>;
}

"use client";

import { useState } from "react";
import { request, type Goal } from "@/lib/api";

type Payment = { payment_id:string; plan_id:string; real_payment:boolean; status:string; paid_at:string };

export function WorkAccess({goal,reload}:{goal:Goal & {work_bound?:boolean; work_revoked?:boolean}; reload:()=>void}) {
  const [orders,setOrders] = useState<Payment[]>([]);
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  const path = "/api/goals/"+encodeURIComponent(goal.goal_id)+"/work-grant";
  async function action(mode:"find"|"bind"|"revoke", payment?:Payment) {
    setBusy(true);
    setMessage("");
    try {
      if (mode === "find") {
        const {payments} = await request<{payments:Payment[]}>("/api/billing/payments");
        const available = payments.filter(p => p.plan_id === "work_package" && p.status === "paid" && p.real_payment);
        setOrders(available);
        if (!available.length) setMessage("연결 가능한 실결제 내역이 없어요.");
      } else {
        await request(path, mode === "bind" ? {method:"POST",body:JSON.stringify({payment_id:payment?.payment_id})} : {method:"DELETE"});
        setOrders([]);
        reload();
      }
    } catch {
      setMessage("처리하지 못했어요. 결제 기간, 환불 여부와 다른 사건에 연결했는지 확인해 주세요.");
    } finally { setBusy(false); }
  }
  if (goal.work_revoked) return <p>30일 관리 권한을 철회했어요.</p>;
  if (goal.status === "completed" || goal.status === "cancelled" || (!goal.work_bound && goal.status !== "paused")) return null;
  return <details className="my-3">
    <summary>30일 관리 이용권 {goal.work_bound ? "연결됨" : "연결"}</summary>
    <p>결제 시각부터 30일 동안 이 사건 하나에만 연결돼요. 자동 갱신은 없어요.</p>
    {goal.work_bound ? <>
      <p>철회하면 관리가 멈추고 다시 연결할 수 없어요. 결제 환불은 별도예요.</p>
      <button type="button" disabled={busy} className="btn sec" onClick={() => {
        if (window.confirm("이 사건의 30일 관리를 영구 철회할까요?")) void action("revoke");
      }}>관리 철회</button>
    </> : <>
      <button type="button" disabled={busy} className="btn sec" onClick={() => action("find")}>내 결제 조회</button>
      {orders.map(p => <button key={p.payment_id} type="button" disabled={busy} className="btn sec" onClick={() => {
        if (window.confirm("이 사건에 연결할까요? 다른 사건으로 옮길 수 없어요. 연결 후 직접 다시 이어 가기를 눌러 주세요.")) void action("bind",p);
      }}>{new Date(p.paid_at).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"})} 결제 연결</button>)}
    </>}
    <p role="status">{message}</p>
  </details>;
}

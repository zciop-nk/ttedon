"use client";
// G3 알림함 (v1.5). GET /api/notifications, 열면 POST /read. 서버가 Personal·알림 정책을 통과한 것만 돌려줘요.
// 미루기: POST /api/notifications/{id}/snooze (user_snooze, 7일) · 다시 보기: DELETE …/snooze. 미뤄 둔 목록은 GET /api/notifications/queue.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { TdIcon } from "@/components/td/icon";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Band, RowLink, State } from "@/components/td/flow";
import { Face, Guard, SCENE } from "@/components/td/ui";
import { errorMessage, v15, wave, type Notification } from "@/lib/api";
import { targetHref, untilLabel } from "@/lib/notify";

const KIND: Record<string, string> = { action: "할 일", confirm: "확인할 것" };
const ago = (iso: string) => new Date(iso).toLocaleString("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });
type Snoozed = { notification_id: string; defer_until: string; title?: string; body?: string };
type Data = { items: Notification[]; snoozed: Snoozed[] };

export default function Notifications() {
  const router = useRouter();
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [r, q] = await Promise.all([v15.notifications(signal), wave.snoozed(signal).catch(() => ({ active: [] }))]);
    return { items: r.items, snoozed: q.active.filter((x) => x.reason === "user_snooze") };
  });
  const { busy, run } = useAction();
  const [f, setF] = useState<"all" | "action" | "confirm">("all");
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  async function open(n: Notification) {
    const href = n.route ?? targetHref(n.target);
    if (!n.read) await v15.read(n.notification_id).catch(() => {});
    if (href) router.push(href); else reload();
  }
  const act = (key: string, job: () => Promise<string>) => { setMsg(""); setFail(""); return run(key, async () => {
    try { setMsg(await job()); reload(); } catch (e) { setFail(errorMessage(e)); }
  }); };
  const snooze = (n: Notification) => act(`s-${n.notification_id}`, async () => {
    const r = await wave.snooze(n.notification_id, 7);
    return `${untilLabel(r.defer_until)} 알림함에서 숨겨 둘게요.`;
  });
  const unsnooze = (s: Snoozed) => act(`u-${s.notification_id}`, async () => { await wave.unsnooze(s.notification_id); return "알림함에 다시 보여 드릴게요."; });

  const settings = <Link className="ib" href="/settings#notify" aria-label="알림 설정"><TdIcon name="sliders" /></Link>;
  const visible = data?.items.filter((n) => f === "all" || (f === "confirm") === (n.kind === "confirm")) ?? [];
  return <ProductShell current="/" back="/" title="알림함" action={settings}>
    {msg && <Guard icon="check">{msg}</Guard>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
    {error ? <Failed message={error} onRetry={reload} /> : !data ? <Loading>알림을 불러오고 있어요.</Loading> : <>
      <div className="filters" role="group" aria-label="알림 거르기">
        {([["all", "전체"], ["action", "소식"], ["confirm", "확인할 것"]] as const).map(([v, l]) => <button key={v} type="button" aria-pressed={f === v} onClick={() => setF(v)}>{l}</button>)}
      </div>
      {visible.length ? <div className="mt-8">{visible.map((n) => <article key={n.notification_id} className={`note ${n.read ? "" : "new"}`}>
        <span className="who" aria-hidden="true"><Face k={n.classification === "risk" ? SCENE.error : n.kind === "confirm" ? SCENE.check : SCENE.news} /></span>
        <div className="tx"><button type="button" className="open" onClick={() => open(n)}>
          <span className="cap">{n.classification === "risk" ? "꼭 필요한 알림" : KIND[n.kind] ?? "안내"} · {ago(n.created_at)}{!n.read && <i className="un" aria-label="안 읽음" />}</span>
          <b>{n.title}</b><span className="sub">{n.body}</span></button>
          <div className="do">{n.action_label && <button type="button" className="go" onClick={() => open(n)}>{n.action_label}</button>}
            <button type="button" className="later" disabled={!!busy} aria-label={`${n.title} 7일 미루기`} onClick={() => snooze(n)}>{busy === `s-${n.notification_id}` ? "미루는 중…" : "7일 뒤에"}</button></div></div>
      </article>)}</div> : data.items.length ? <div className="filtered-empty"><p role="status">{f === "confirm" ? "지금 확인할 알림이 없어요." : "이 분류에 새 소식이 없어요."}</p><button type="button" className="btn sec sm" onClick={() => setF("all")}>전체 알림 보기</button></div> : <State face="E11" title="알림이 없어요">꼭 필요한 일이 생기면 여기에 모아 둘게요.</State>}
      {data.snoozed.length > 0 && <>
        <h2 className="lbl-s">미뤄 둔 알림 {data.snoozed.length}개</h2>
        {data.snoozed.map((s) => <div key={s.notification_id} className="rowlink"><span className="t"><b>{s.title ?? "미뤄 둔 알림"}</b><span>{untilLabel(s.defer_until)} 숨겨 둠</span></span>
          <button type="button" className="btn xs sec" disabled={!!busy} onClick={() => unsnooze(s)}>{busy === `u-${s.notification_id}` ? "되돌리는 중…" : "다시 보기"}</button></div>)}
      </>}
      <Band label="더 보기">
        <RowLink href="/records" title={data.items.length ? "왜 알렸는지 보기" : "조용히 지나간 일 보기"} sub="알리지 않은 소식도 기록에 남아 있어요" />
        <RowLink href="/settings#notify" title="알림 받는 방식" sub="하루 알림 수와 조용한 시간" />
      </Band>
    </>}
  </ProductShell>;
}

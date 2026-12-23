"use client";
// M1 기억하는 것 · M2 이용권별 기억 (v1.5). GET·POST·PATCH·DELETE /api/memories.
// 서버는 확인한 기억(active_for_judgment)만 판단에 넘겨요. 지우면 바로 목록·판단에서 빠져요.
import { passTag, placeOf } from "@/lib/today";
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Dropdown } from "@/components/ui";
import { TdIcon } from "@/components/td/icon";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Lead, State } from "@/components/td/flow";
import { Chip, Guard } from "@/components/td/ui";
import { api, ApiError, errorMessage, wave, type Memory } from "@/lib/api";
import { MEMORY_KINDS, kindLabel, scopeLabel, shortDate, splitMemories } from "@/lib/memory";
import type { Pass } from "@/lib/types";

type Data = { items: Memory[]; passes: Pass[] };

export default function MemoryPage() {
  const { data, setData, error, reload } = useServer<Data>(async (signal) => {
    const [items, passes] = await Promise.all([wave.memories(signal), api.passes(signal)]);
    return { items, passes };
  });
  const { busy, run } = useAction();
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [scope, setScope] = useState("global");
  const [kind, setKind] = useState<string>("goal");
  const [content, setContent] = useState("");
  const [confirmNow, setConfirmNow] = useState(true);

  function act(key: string, job: () => Promise<string>) {
    setMsg(""); setFail("");
    return run(key, async () => {
      try { setMsg(await job()); } catch (e) { setFail(errorMessage(e)); }
    });
  }
  const replace = (m: Memory) => setData((d) => d && { ...d, items: d.items.map((x) => x.memory_id === m.memory_id ? m : x) });
  const confirm = (m: Memory, on: boolean) => act(`c-${m.memory_id}`, async () => {
    replace(await wave.confirmMemory(m.memory_id, on));
    return on ? "확인했어요. 이제부터 참고할게요." : "확인을 풀었어요. 이제 참고하지 않아요.";
  });
  const remove = (m: Memory) => act(`d-${m.memory_id}`, async () => {
    try { await wave.deleteMemory(m.memory_id); } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e; // 이미 지워졌으면 목록에서만 빼요
    }
    setData((d) => d && { ...d, items: d.items.filter((x) => x.memory_id !== m.memory_id) });
    return "지웠어요. 이제 참고하지 않아요.";
  });
  const add = () => act("add", async () => {
    const text = content.trim();
    const m = await wave.addMemory({ scope: scope === "global" ? "global" : "pass", ...(scope === "global" ? {} : { pass_id: scope }), kind, content: text, confirmed: confirmNow });
    setData((d) => d && { ...d, items: [m, ...d.items] });
    setContent("");
    return m.active_for_judgment ? "기억했어요. 이제부터 참고할게요." : "적어 뒀어요. 확인해 주시면 참고할게요.";
  });

  const row = (m: Memory, passes: Pass[]) => <div key={m.memory_id} className="mem">
    <div className="tx"><b>{kindLabel(m.kind)} · {m.scope === "pass" ? "이용권별" : "전체 약속"}</b><p>{m.content}</p>
      <span>{scopeLabel(m, passes)} · {shortDate(m.created_at)}에 들음{m.confirmed_at ? ` · ${shortDate(m.confirmed_at)} 확인` : ""}</span>
      <span style={{ display: "flex", gap: 6, marginTop: 8, alignItems: "center", flexWrap: "wrap" }}>
        {m.active_for_judgment ? <Chip tone="forest" sm>참고하는 중</Chip> : <Chip tone="amber" sm>확인 전</Chip>}
        <button type="button" className="btn xs sec" disabled={!!busy} onClick={() => confirm(m, !m.active_for_judgment)}>
          {busy === `c-${m.memory_id}` ? "바꾸는 중…" : m.active_for_judgment ? "확인 풀기" : "맞아요, 확인"}</button>
      </span></div>
    <button type="button" className="ib" aria-label={`${m.content} 지우기`} disabled={!!busy} onClick={() => remove(m)}><TdIcon name="trash" /></button>
  </div>;

  return <ProductShell current="/" back="/settings" title="기억하는 것">
    <Lead title="제가 기억하고 있는 것">직접 확인한 것만 참고해요. 틀린 건 지워 주세요.</Lead>
    {msg && <Guard icon="check">{msg}</Guard>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}
    {error ? <Failed message={error} onRetry={reload} /> : !data ? <Loading>기억을 불러오고 있어요.</Loading> : (() => {
      const { active, pending } = splitMemories(data.items);
      return <>
        {!data.items.length ? <State face="E16" title="아직 기억하는 게 없어요">이용 목표나 말투를 알려 주시면 알림을 고를 때 참고할게요.</State> : <>
          <h2 className="lbl-s">참고하는 기억 {active.length}개</h2>
          {active.length ? <div className="set">{active.map((m) => row(m, data.passes))}</div>
            : <p className="td-empty">아직 확인한 기억이 없어요. 그동안은 기본 규칙대로 챙길게요.</p>}
          {pending.length > 0 && <>
            <h2 className="lbl-s">확인 전 기억 {pending.length}개</h2>
            <div className="set">{pending.map((m) => row(m, data.passes))}</div>
          </>}
        </>}

        <h2 className="lbl-s">새로 기억할 것</h2>
        <div>
          <div className="sj td-dd"><Dropdown label="어디에 쓸까요?" value={scope} disabled={!!busy} onChange={setScope}
            options={[{ value: "global", label: "전체 약속" }, ...data.passes.map((p) => ({ value: p.pass_id, label: placeOf(p), description: passTag(p, data.passes) || undefined }))]} /></div>
          <div className="field mt-12"><label>종류</label><div className="seg" role="group" aria-label="기억 종류">
            {MEMORY_KINDS.map((k) => <button key={k.value} type="button" aria-pressed={kind === k.value} disabled={!!busy} onClick={() => setKind(k.value)}>{k.label}</button>)}</div></div>
          <div className="field mt-12"><label htmlFor="mem-content">내용</label>
            <input id="mem-content" className="inp" maxLength={200} value={content} disabled={!!busy} placeholder="예: A필라테스 남은 수업은 환불받고 싶어요" onChange={(e) => setContent(e.target.value)} /></div>
          <div className="tgl mt-8"><span className="t"><b id="mem-now">맞는 내용이에요</b><span>{confirmNow ? "맞는 내용이에요. 바로 참고해 주세요" : "아직 확인하지 않은 내용으로 적어 둬요"}</span></span>
            <button type="button" role="switch" className="switch" aria-checked={confirmNow} aria-labelledby="mem-now" disabled={!!busy} onClick={() => setConfirmNow((v) => !v)} />
          </div>
          <button type="button" className="btn pri mt-12" disabled={!!busy || !content.trim()} onClick={add}>{busy === "add" ? "기억하는 중…" : "기억해 두기"}</button>
        </div>
      </>;
    })()}
    <p className="help mt-16">기억은 다른 곳에 보내지 않고, 요청서 본문에도 넣지 않아요.</p>
  </ProductShell>;
}

"use client";
/**
 * /passes/[id]/pause — 휴회·연장 (UI03-06, v4.1).
 * 저장된 이용권(PATCH /api/passes/{id}, contract.expires_on)의 만료일을 휴회 기간만큼 미뤄 기록한다.
 * 만료일이 없으면 날짜를 지어내지 않고 이용권 정보 고치기로 안내한다.
 * 미리보기는 /api/award/passes/{id}/deadline-impact(읽기 전용)를 쓰고, 실패해도 저장을 막지 않는다.
 */
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Lead, State } from "@/components/td/flow";
import { DocNote, DocRow } from "@/components/td/v41-doc";
import { Seal } from "@/components/td/v41";
import { Guard, SCENE } from "@/components/td/ui";
import { api, award, errorMessage, wave } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { placeOf } from "@/lib/today";
import { PAUSE_PRESETS, pausedExpiry } from "@/lib/v41-screens";
import type { Pass } from "@/lib/types";

type Impact = { deadlines: { label: string; before_date: string | null; after_date: string | null; changed: boolean }[]; note?: string };

export function PauseClient({ id }: { id: string }) {
  const [pass, setPass] = useState<Pass | null | undefined>(undefined);
  const [loadErr, setLoadErr] = useState("");
  const [reloadTick, setReloadTick] = useState(0);
  const [days, setDays] = useState(28);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    api
      .passes(abort.signal)
      .then((all) => { if (!abort.signal.aborted) { setLoadErr(""); setPass(all.find((p) => p.pass_id === id) ?? null); } })
      .catch((e) => { if (!abort.signal.aborted) setLoadErr(errorMessage(e)); });
    return () => abort.abort();
  }, [id, reloadTick]);

  const current = pass?.contract.expires_on ?? null;
  const next = useMemo(() => pausedExpiry(current, days), [current, days]);

  useEffect(() => {
    if (!pass || !next) return;
    const abort = new AbortController();
    award.deadlineImpact(id, next, abort.signal).then((r) => { if (!abort.signal.aborted) setImpact(r as Impact); }).catch(() => { if (!abort.signal.aborted) setImpact(null); });
    return () => abort.abort();
  }, [id, pass, next]);

  async function save() {
    if (!pass || !next || busy) return;
    setBusy(true);
    setErr("");
    setDone("");
    try {
      const updated = await wave.patchPass(id, { contract: { expires_on: next } }, pass.contract.version ?? 0);
      setPass(updated);
      setDone(`${formatDate(next)}로 만료일을 미뤄 기록했어요.`);
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const shell = (body: React.ReactNode, cta?: React.ReactNode) => (
    <ProductShell current="/passes" back={`/passes/${encodeURIComponent(id)}`} title="휴회·연장" cta={cta}>{body}</ProductShell>
  );

  if (loadErr) return shell(<State face="E14" title="이용권을 불러오지 못했어요" alert action={<button type="button" className="btn pri" onClick={() => setReloadTick((n) => n + 1)}>다시 불러오기</button>}>{loadErr}</State>);
  if (pass === undefined) return shell(<p className="sub" role="status">이용권을 불러오고 있어요.</p>);
  if (pass === null) return shell(<State face="E14" title="이 이용권을 찾지 못했어요" action={<Link className="btn pri" href="/passes">내 약속으로 가기</Link>}>지웠거나 다른 계정의 이용권일 수 있어요.</State>);
  if (!current) {
    return shell(<State face="E14" title="만료일이 적혀 있지 않아요" action={<Link className="btn pri" href={`/passes/${encodeURIComponent(id)}/edit`}>이용권 정보 고치기</Link>}>
      휴회 기간을 더하려면 먼저 이용권 정보에서 만료일을 적어 주세요. 날짜를 지어내지 않았어요.
    </State>);
  }

  const valid = next !== null;
  const changed = impact?.deadlines?.filter((d) => d.changed) ?? [];

  return shell(<>
    <Lead face={SCENE.calm} chip="휴회·연장" tone="forest" title={`${days}일 미뤄 기록할까요?`}>
      {placeOf(pass)} · {pass.contract.product_name}
    </Lead>

    {done && <Guard icon="check">{done}</Guard>}
    {err && <div className="td-err mt-12" role="alert">{err}</div>}

    <section className="v41-sec" aria-label="만료일 미리보기">
      <div className="paper">
        <span className="v41-doc-kicker">만료일 변경 미리보기</span>
        <h2 className="v41-doc-title">{pass.contract.product_name}</h2>
        <p className="v41-doc-no">{placeOf(pass)} · 지금 {pass.contract.version ?? 0}번째 판</p>
        <div className="v41-doc-ledger">
          <DocRow k="지금 만료일" v={formatDate(current)} />
          <DocRow k="미루는 기간" v={`${days}일`} />
          <DocRow k="바뀌는 만료일" v={next ? formatDate(next) : "날짜를 확인해 주세요"} />
        </div>
        <div className="v41-doc-foot">
          <p className="v41-doc-fine">저장하면 이용권의 만료일만 바뀌어요. 결제 금액·횟수·계약 조항은 그대로예요.</p>
          <span className="v41-doc-stamp"><Seal small={formatDate(next ?? current)}>휴회 기록</Seal></span>
        </div>
      </div>
      <DocNote face="E04">업체에 휴회·연장을 신청했는지 먼저 확인해 주세요. 실제 승인 여부와 기간은 센터 약관에 따라요.</DocNote>
    </section>

    <section aria-labelledby="pause-days">
      <h2 className="grp" id="pause-days">얼마 동안 미룰까요?</h2>
      <div className="v41-chips" role="group" aria-label="휴회 기간 고르기">
        {PAUSE_PRESETS.map((p) => (
          <button key={p.days} type="button" className="v41-chip" aria-pressed={days === p.days} disabled={busy} onClick={() => { setDays(p.days); setDone(""); setImpact(null); }}>
            {p.label} <b className="num">{p.days}일</b>
          </button>
        ))}
      </div>
      <p className="help mt-8">기간을 고르면 위 미리보기의 만료일이 바로 바뀌어요.</p>
    </section>

    {changed.length > 0 && (
      <section aria-labelledby="pause-impact">
        <h2 className="grp" id="pause-impact">이렇게 바뀌어요</h2>
        <div className="set">
          {changed.map((d) => (
            <div className="sr2" key={d.label}>
              <span className="tx">
                <b>{d.label}</b>
                <span>{d.before_date ? formatDate(d.before_date) : "미기재"} → {d.after_date ? formatDate(d.after_date) : "미기재"}</span>
              </span>
            </div>
          ))}
        </div>
      </section>
    )}

    <p className="cap mt-16">휴회·연장 기록은 이용권의 만료일을 고치는 일이에요. 업체가 거절할 수 있으니 신청 결과를 꼭 확인해 주세요.</p>
  </>, <>
    <Link className="btn sec" href={`/passes/${encodeURIComponent(id)}`}>돌아가기</Link>
    <button type="button" className="btn pri" disabled={busy || !valid} onClick={save}>{busy ? "저장 중…" : `${days}일 미루기`}</button>
  </>);
}

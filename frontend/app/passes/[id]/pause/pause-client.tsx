"use client";
/**
 * /passes/[id]/pause — 휴회·연장 (F01-07).
 * 예전처럼 만료일만 미는 게 아니라 휴회 상태와 기간 이력을 남긴다(POST /api/passes/{id}/pauses).
 * - 휴회: 시작일부터 days일(양끝 포함) 동안 기간이 멈추고, 그 날수만큼 만료일이 미뤄진다.
 * - 연장: 만료일을 days만큼 늘린다.
 * - 진행 중·예정인 휴회는 중도 종료할 수 있고, 남은 날수만큼 만료일이 되돌아온다.
 */
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Lead, State } from "@/components/td/flow";
import { DocNote, DocRow } from "@/components/td/v41-doc";
import { Chip } from "@/components/td/ui";
import { DateField, todayKst } from "@/components/ui/fields";
import { api, award, errorMessage, passTools } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import { pauseRangeLabel, pauseStatusTone, PAUSE_PRESET_DAYS } from "@/lib/pass-tools";
import { placeOf } from "@/lib/today";
import { pausedExpiry } from "@/lib/v41-screens";
import type { Pass } from "@/lib/types";
import type { PauseState } from "@/lib/pass-tools";

type Impact = { deadlines: { label: string; before_date: string | null; after_date: string | null; changed: boolean }[]; note?: string };

const KIND_LABEL: Record<"pause" | "extension", string> = { pause: "휴회", extension: "연장" };
const PRESET_LABEL: Record<number, string> = { 7: "1주", 14: "2주", 28: "4주", 56: "8주" };

function addDaysIso(iso: string, days: number): string | null {
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return null;
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

export function PauseClient({ id }: { id: string }) {
  const [pass, setPass] = useState<Pass | null | undefined>(undefined);
  const [state, setState] = useState<PauseState | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [reloadTick, setReloadTick] = useState(0);
  const [kind, setKind] = useState<"pause" | "extension">("pause");
  const [days, setDays] = useState(14);
  const [startOn, setStartOn] = useState(todayKst());
  const [note, setNote] = useState("");
  const [impact, setImpact] = useState<Impact | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    Promise.all([api.passes(abort.signal), passTools.pauses(id, abort.signal)])
      .then(([all, st]) => {
        if (abort.signal.aborted) return;
        setLoadErr("");
        setPass(all.find((p) => p.pass_id === id) ?? null);
        setState(st);
      })
      .catch((e) => {
        if (!abort.signal.aborted) setLoadErr(errorMessage(e));
      });
    return () => abort.abort();
  }, [id, reloadTick]);

  const current = pass?.contract.expires_on ?? null;
  const next = useMemo(() => (current && days >= 1 && days <= 365 ? pausedExpiry(current, days) : null), [current, days]);
  const endOn = useMemo(() => (kind === "pause" && startOn ? addDaysIso(startOn, days - 1) : next), [kind, startOn, days, next]);

  useEffect(() => {
    if (!pass || !next) return;
    const abort = new AbortController();
    award
      .deadlineImpact(id, next, abort.signal)
      .then((r) => {
        if (!abort.signal.aborted) setImpact(r as Impact);
      })
      .catch(() => {
        if (!abort.signal.aborted) setImpact(null);
      });
    return () => abort.abort();
  }, [id, pass, next]);

  async function save() {
    if (!pass || !next || busy) return;
    setBusy(true);
    setErr("");
    setDone("");
    try {
      const out = await passTools.createPause(id, {
        kind,
        ...(kind === "pause" ? { starts_on: startOn, days } : { days }),
        ...(note.trim() ? { note: note.trim() } : {}),
        expected_version: pass.contract.version ?? 0,
      });
      setPass(out.pass as Pass);
      setState(out.state);
      setNote("");
      setDone(
        kind === "pause"
          ? `${out.pause.starts_on}부터 ${out.pause.days}일 휴회를 기록했어요. 만료일이 ${formatDate(out.pause.expires_on_after ?? next ?? current)}로 미뤄졌어요.`
          : `${out.pause.days}일 연장을 기록했어요. 만료일이 ${formatDate(out.pause.expires_on_after ?? next ?? current)}로 바뀌었어요.`,
      );
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function endEarly(pauseId: string, pauseEnd: string | null) {
    if (busy) return;
    setBusy(true);
    setErr("");
    setDone("");
    try {
      const out = await passTools.endPause(id, pauseId);
      setPass(out.pass as Pass);
      setState(out.state);
      setDone(
        !out.pause.ended_on
          ? `예정된 휴회를 취소했어요. 미뤘던 ${out.pause.returned_days}일을 되돌려 만료일이 ${formatDate(out.pause.expires_on_after ?? current ?? "")}로 바뀌었어요.`
          : out.pause.returned_days > 0
          ? `휴회를 오늘로 끝냈어요. 남은 ${out.pause.returned_days}일만큼 만료일을 되돌렸어요.`
          : `${pauseEnd ?? "예정일"}에 휴회가 끝난 것으로 기록했어요.`,
      );
    } catch (e) {
      setErr(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const shell = (body: React.ReactNode, cta?: React.ReactNode) => (
    <ProductShell current="/passes" back={`/passes/${encodeURIComponent(id)}`} title="휴회·연장" cta={cta}>
      {body}
    </ProductShell>
  );

  if (loadErr)
    return shell(
      <State face="E14" title="이용권을 불러오지 못했어요" alert action={<button type="button" className="btn pri" onClick={() => setReloadTick((n) => n + 1)}>다시 불러오기</button>}>
        {loadErr}
      </State>,
    );
  if (pass === undefined) return shell(<p className="sub" role="status">이용권을 불러오고 있어요.</p>);
  if (pass === null)
    return shell(
      <State face="E14" title="이 이용권을 찾지 못했어요" action={<Link className="btn pri" href="/passes">내 약속으로 가기</Link>}>
        지웠거나 다른 계정의 이용권일 수 있어요.
      </State>,
    );
  if (!current) {
    return shell(
      <State face="E14" title="만료일이 적혀 있지 않아요" action={<Link className="btn pri" href={`/passes/${encodeURIComponent(id)}/edit`}>이용권 정보 고치기</Link>}>
        휴회·연장을 기록하려면 먼저 이용권 정보에서 만료일을 적어 주세요. 날짜를 지어내지 않았어요.
      </State>,
    );
  }

  const valid = next !== null && (kind === "extension" || !!startOn) && days >= 1 && days <= 365;
  const changed = impact?.deadlines?.filter((d) => d.changed) ?? [];
  const history = state?.history ?? [];

  return shell(
    <>
      {state?.paused && state.current && (
        <div className="guard amber mt-8" role="status">
          <div>
            <b>지금 휴회 중이에요.</b> {state.current.ends_on}까지 기간이 멈춰 있어요.
          </div>
        </div>
      )}
      <Lead face="E04" chip={KIND_LABEL[kind]} tone="forest" title={`${days}일 ${KIND_LABEL[kind]}을 기록할까요?`}>
        {placeOf(pass)} · {pass.contract.product_name}
      </Lead>

      {done && <p className="guard mt-16" role="status">{done}</p>}
      {err && <div className="td-err mt-12" role="alert">{err}</div>}

      <section className="v41-sec" aria-label="만료일 변경 미리보기">
        <div className="paper">
          <span className="v41-doc-kicker">만료일 변경 미리보기</span>
          <h2 className="v41-doc-title">{pass.contract.product_name}</h2>
          <p className="v41-doc-no">{placeOf(pass)} · 지금 {pass.contract.version ?? 0}번째 판</p>
          <div className="v41-doc-ledger">
            <DocRow k="지금 만료일" v={formatDate(current)} />
            {kind === "pause" && <DocRow k="휴회 기간" v={startOn && endOn ? `${startOn} ~ ${endOn}` : `${days}일`} small={`${days}일 (양끝 포함)`} />}
            <DocRow k={kind === "pause" ? "미루는 기간" : "연장하는 기간"} v={`${days}일`} />
            <DocRow k="바뀌는 만료일" v={next ? formatDate(next) : "날짜를 확인해 주세요"} />
          </div>
          <div className="v41-doc-foot">
            <p className="v41-doc-fine">
              저장하면 기록과 함께 이용권 만료일이 바뀌어요. 결제 금액·횟수·계약 조항은 그대로예요.
            </p>
          </div>
        </div>
        <DocNote face="E04">업체에 휴회·연장을 신청했는지 먼저 확인해 주세요. 실제 승인 여부와 기간은 센터 약관에 따라요.</DocNote>
      </section>

      {changed.length > 0 && (
        <section aria-labelledby="pause-impact">
          <h2 className="grp" id="pause-impact">이렇게 바뀌어요</h2>
          <div className="set">
            {changed.map((d) => (
              <div className="sr2" key={d.label}>
                <span className="tx">
                  <b>{d.label}</b>
                  <span>
                    {d.before_date ? formatDate(d.before_date) : "미기재"} → {d.after_date ? formatDate(d.after_date) : "미기재"}
                  </span>
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section aria-labelledby="pause-kind">
        <h2 className="grp" id="pause-kind">어떤 기록을 남길까요?</h2>
        <div className="v41-chips" role="group" aria-label="휴회 또는 연장 고르기">
          {(["pause", "extension"] as const).map((k) => (
            <button key={k} type="button" className="v41-chip" aria-pressed={kind === k} disabled={busy} onClick={() => { setKind(k); setDone(""); }}>
              {KIND_LABEL[k]}
            </button>
          ))}
        </div>
        {kind === "pause" && (
          <DateField
            id="pause-start"
            label="휴회 시작일"
            value={startOn}
            onChange={setStartOn}
            disabled={busy}
            help="시작일부터 고른 날수만큼(양끝 포함) 기간이 멈춰요."
          />
        )}
      </section>

      <section aria-labelledby="pause-days">
        <h2 className="grp" id="pause-days">얼마 동안 할까요?</h2>
        <div className="v41-chips" role="group" aria-label="휴회·연장 기간 고르기">
          {PAUSE_PRESET_DAYS.map((d) => (
            <button key={d} type="button" className="v41-chip" aria-pressed={days === d} disabled={busy} onClick={() => { setDays(d); setDone(""); }}>
              {PRESET_LABEL[d] ?? `${d}일`} <b className="num">{d}일</b>
            </button>
          ))}
        </div>
        <div className="field mt-12">
          <label htmlFor="pause-days-input">직접 적기 (1~365일)</label>
          <input
            id="pause-days-input"
            className="inp"
            type="number"
            inputMode="numeric"
            min={1}
            max={365}
            value={days}
            disabled={busy}
            onChange={(e) => { setDays(Math.max(1, Math.min(365, Number(e.target.value) || 1))); setDone(""); }}
          />
        </div>
        <div className="field mt-12">
          <label htmlFor="pause-note">메모 (선택)</label>
          <input id="pause-note" className="inp" value={note} maxLength={200} placeholder="예: 12월 시설 공사 휴회" disabled={busy} onChange={(e) => setNote(e.target.value)} />
        </div>
      </section>

      <section aria-labelledby="pause-history">
        <h2 className="grp" id="pause-history">휴회·연장 이력 {state ? `${history.length}건` : ""}</h2>
        {history.length === 0 ? (
          <p className="sub">아직 기록한 휴회·연장이 없어요.</p>
        ) : (
          <div className="set">
            {history.map((h) => (
              <div className="sr2" key={h.pause_id}>
                <span className="tx">
                  <b>
                    {h.kind_label} · {pauseRangeLabel(h)}{" "}
                    <Chip tone={pauseStatusTone(h.status)} sm>{h.status_label}</Chip>
                  </b>
                  <span>
                    만료일 {h.expires_on_before ? formatDate(h.expires_on_before) : "—"} → {h.expires_on_after ? formatDate(h.expires_on_after) : "—"}
                    {h.returned_days > 0 ? ` · ${h.returned_days}일 되돌림` : ""}
                  </span>
                  {h.note && <span>{h.note}</span>}
                </span>
                {h.kind === "pause" && (h.status === "active" || h.status === "scheduled") && (
                  <button type="button" className="btn sec sm" disabled={busy} onClick={() => endEarly(h.pause_id, h.ends_on)}>
                    {h.status === "active" ? "오늘 끝내기" : "예정 취소"}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        {state && (
          <p className="cap mt-8">
            {state.pause_days_total > 0 ? `휴회로 미룬 날 ${state.pause_days_total}일` : "휴회 기록 없음"}
            {state.extension_days_total > 0 ? ` · 연장 ${state.extension_days_total}일` : ""}
          </p>
        )}
      </section>

      <p className="cap mt-16">{state?.rule ?? "휴회 기간에는 이용 기간이 흐르지 않아요."} 업체가 거절할 수 있으니 신청 결과를 꼭 확인해 주세요.</p>
    </>,
    <>
      <Link className="btn sec" href={`/passes/${encodeURIComponent(id)}`}>돌아가기</Link>
      <button type="button" className="btn pri" disabled={busy || !valid} onClick={save}>
        {busy ? "저장 중…" : `${days}일 ${KIND_LABEL[kind]} 기록하기`}
      </button>
    </>,
  );
}

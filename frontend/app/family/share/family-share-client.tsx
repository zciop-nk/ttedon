"use client";
/**
 * /family/share — 가족 공유 범위 (UI03-18, v4.1 · 문서형 에디토리얼).
 * GET /api/family/overview · POST /api/family/groups/{id}/shares · PATCH/DELETE /api/family/shares/{id}.
 * 공유 항목은 백엔드 화이트리스트(6개)만 켤 수 있고, 결제·카드·계좌·증빙·차용은 켤 수 없다.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed } from "@/components/td/state";
import { State } from "@/components/td/flow";
import { DocNote, DocRow } from "@/components/td/v41-doc";
import { Seal } from "@/components/td/v41";
import { Guard, SCENE } from "@/components/td/ui";
import { api, errorMessage } from "@/lib/api";
import {
  describeV2Error,
  v2Api,
  type FamilyGroup,
  type FamilyMember,
  type FamilyOverview,
  type FamilyScope,
  type FamilyShare,
  type V2ErrorInfo,
} from "@/lib/v2-api";
import { placeOf } from "@/lib/today";
import {
  FAMILY_DEFAULT_SCOPES,
  FAMILY_NEVER_SHARED,
  FAMILY_SCOPE_OPTIONS,
  canShare,
  permissionLabel,
  scopeLabel,
  toggleScope,
} from "@/lib/v41-screens";
import type { Pass } from "@/lib/types";

type Load =
  | { kind: "loading" }
  | { kind: "ready"; overview: FamilyOverview; passes: Pass[] }
  | { kind: "error"; error: V2ErrorInfo };

const nameOf = (m: FamilyMember) => (m.alias ?? "").trim() || (m.role === "owner" ? "나" : "이름 없음");
const passName = (p: Pass) => `${placeOf(p)} · ${p.contract.product_name}`;

export function FamilyShareClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const [memberId, setMemberId] = useState("");
  const [passId, setPassId] = useState("");
  const [permission, setPermission] = useState<"read_only" | "read_usage">("read_only");
  const [scopes, setScopes] = useState<FamilyScope[]>(FAMILY_DEFAULT_SCOPES);
  const [guardianOk, setGuardianOk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [revoking, setRevoking] = useState<string | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    Promise.all([v2Api.getFamilyOverview({ signal: abort.signal }), api.passes(abort.signal).catch(() => [] as Pass[])])
      .then(([overview, passes]) => { if (!abort.signal.aborted) setState({ kind: "ready", overview, passes }); })
      .catch((e) => {
        if (abort.signal.aborted) return;
        const info = e && typeof e === "object" && "code" in e ? describeV2Error(e) : { status: 0, code: "unknown", title: "가족 정보를 불러오지 못했어요", detail: errorMessage(e), disconnected: false };
        setState({ kind: "error", error: info });
      });
    return () => abort.abort();
  }, [tick]);

  const shell = (body: React.ReactNode) => <ProductShell current="/twin" back="/family/alias" title="가족 공유">{body}</ProductShell>;

  if (state.kind === "loading") return shell(<p className="sub" role="status">가족 공유 정보를 불러오고 있어요.</p>);
  if (state.kind === "error") return shell(<Failed message={`${state.error.title} ${state.error.detail}`.trim()} onRetry={() => { setState({ kind: "loading" }); setTick((n) => n + 1); }} />);

  const { overview, passes } = state;
  const group: FamilyGroup | null = overview.groups[0] ?? null;
  const others = group ? group.members.filter((m) => m.member_id !== group.my_member_id && m.status === "active") : [];
  const activeShares = group ? group.shares.filter((s) => s.status === "active") : [];

  if (!group || others.length === 0) {
    return shell(<>
      <State face={SCENE.greet} title="먼저 가족을 초대해 주세요" action={<Link className="btn pri" href="/family/alias">가족 별칭·초대 관리</Link>}>
        가족 그룹에 다른 구성원이 있어야 공유할 수 있어요. 초대 링크를 만들어 보내면 그 사람이 수락한 뒤 공유를 시작할 수 있어요.
      </State>
      <p className="cap mt-12">공유는 동의한 항목만 보여요. 결제 금액·카드·계좌는 공유하지 않아요.</p>
    </>);
  }

  const selectedMember = others.find((m) => m.member_id === memberId) ?? null;
  const selectedPass = passes.find((p) => p.pass_id === passId) ?? null;
  const minor = selectedMember?.is_minor === true;
  const minorBlocked = minor && selectedMember?.guardian_member_id !== group.my_member_id;
  const effectivePermission = minor ? "read_only" : permission;
  const previewPassName = selectedPass ? passName(selectedPass) : "이용권을 골라 주세요";

  async function createShare() {
    if (!group || busy) return;
    if (!selectedMember) { setFail("공유받을 가족을 골라 주세요."); setMsg(""); return; }
    if (!selectedPass) { setFail("공유할 이용권을 골라 주세요."); setMsg(""); return; }
    if (!canShare(scopes)) { setFail("공유할 항목을 하나 이상 골라 주세요."); setMsg(""); return; }
    if (minorBlocked) { setFail("미성년 가족에게는 보호자만 공유할 수 있어요."); setMsg(""); return; }
    if (minor && !guardianOk) { setFail("보호자 동의를 확인해 주세요."); setMsg(""); return; }
    setBusy(true); setFail(""); setMsg("");
    try {
      const share = await v2Api.createFamilyShare(group.family_id, {
        pass_id: selectedPass.pass_id,
        member_id: selectedMember.member_id,
        permission: effectivePermission,
        scopes,
        ...(minor ? { guardian_consent: true } : {}),
      });
      setState((cur) => cur.kind === "ready" ? { ...cur, overview: { ...cur.overview, groups: cur.overview.groups.map((g) => (g.family_id === group.family_id ? { ...g, shares: [...g.shares, share] } : g)) } } : cur);
      setMsg(`${nameOf(selectedMember)}님에게 ‘${passName(selectedPass)}’을(를) 공유했어요.`);
      setMemberId(""); setPassId(""); setScopes(FAMILY_DEFAULT_SCOPES); setPermission("read_only"); setGuardianOk(false);
    } catch (err) {
      const info = describeV2Error(err);
      setFail(`${info.title}${info.detail ? ` · ${info.detail}` : ""}`);
    } finally { setBusy(false); }
  }

  async function revoke(shareId: string) {
    if (!group || busy) return;
    setBusy(true); setFail(""); setMsg("");
    try {
      const out = await v2Api.revokeFamilyShare(shareId);
      setState((cur) => cur.kind === "ready" ? { ...cur, overview: { ...cur.overview, groups: cur.overview.groups.map((g) => (g.family_id === group.family_id ? { ...g, shares: g.shares.map((s) => (s.share_id === shareId ? { ...s, ...out, status: "revoked" } : s)) } : g)) } } : cur);
      setMsg("공유를 바로 철회했어요. 철회한 공유는 다음 요청부터 바로 막혀요.");
      setRevoking(null);
    } catch (err) {
      const info = describeV2Error(err);
      setFail(`${info.title}${info.detail ? ` · ${info.detail}` : ""}`);
    } finally { setBusy(false); }
  }

  return shell(<>
    {msg && <Guard icon="check">{msg}</Guard>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    <section className="paper" aria-label="공유 범위 미리보기">
      <span className="v41-doc-kicker">가족 공유 범위</span>
      <h2 className="v41-doc-title">{previewPassName}</h2>
      <p className="v41-doc-no">{group.name ?? "우리 가족"} · 받는 사람 {selectedMember ? nameOf(selectedMember) : "고르기 전"} · {permissionLabel(effectivePermission)}</p>
      <div className="v41-doc-ledger">
        {FAMILY_SCOPE_OPTIONS.map((o) => (
          <DocRow key={o.scope} k={o.label} v={scopes.includes(o.scope) ? "공유함" : "공유 안 함"} small={o.hint} />
        ))}
      </div>
      <div className="v41-doc-foot">
        <p className="v41-doc-fine">결제 금액·카드·계좌·증빙·차용 기록·요청서는 고를 수 없어요. 철회하면 바로 차단돼요.</p>
        <span className="v41-doc-stamp"><Seal small="동의 확인">공유 범위</Seal></span>
      </div>
    </section>
    <DocNote face="E04">스위치를 켠 항목만 가족에게 보여요. 결제 금액과 계좌는 처음부터 꺼져 있고 켤 수 없어요.</DocNote>

    <section aria-labelledby="share-pick" className="v41-sec">
      <h2 className="grp" id="share-pick">누구에게 무엇을 공유할까요?</h2>

      <h3 className="lbl-s">받는 사람</h3>
      {others.map((m) => (
        <label key={m.member_id} className="v41-check-row">
          <input type="radio" name="share-member" checked={memberId === m.member_id} disabled={busy} onChange={() => { setMemberId(m.member_id); setGuardianOk(false); setMsg(""); }} />
          <span className="t"><b>{nameOf(m)}</b><span>{m.relationship ? `${m.relationship} · ` : ""}{m.is_minor ? "미성년 · 보호자 동의가 필요해요" : "동의한 항목만 볼 수 있어요"}</span></span>
        </label>
      ))}

      <h3 className="lbl-s">공유할 이용권</h3>
      {passes.length === 0 ? (
        <p className="sub">등록된 이용권이 없어요. 먼저 이용권을 등록해 주세요. <Link className="link" href="/register">약속 등록하기</Link></p>
      ) : (
        passes.map((p) => (
          <label key={p.pass_id} className="v41-check-row">
            <input type="radio" name="share-pass" checked={passId === p.pass_id} disabled={busy} onChange={() => { setPassId(p.pass_id); setGuardianOk(false); setMsg(""); }} />
            <span className="t"><b>{passName(p)}</b><span>{p.contract.expires_on ? `만료 ${p.contract.expires_on}` : "만료일 미기재"}</span></span>
          </label>
        ))
      )}

      <h3 className="lbl-s">권한</h3>
      <div className="seg" role="group" aria-label="공유 권한">
        {(["read_only", "read_usage"] as const).map((p) => (
          <button key={p} type="button" aria-pressed={effectivePermission === p} disabled={busy || (minor && p !== "read_only")} onClick={() => setPermission(p)}>{permissionLabel(p)}</button>
        ))}
      </div>

      <h3 className="lbl-s">공유할 항목</h3>
      {FAMILY_SCOPE_OPTIONS.map((o) => (
        <label key={o.scope} className="v41-check-row">
          <input type="checkbox" checked={scopes.includes(o.scope)} disabled={busy} onChange={() => { setScopes((cur) => toggleScope(cur, o.scope)); setGuardianOk(false); }} />
          <span className="t"><b>{o.label}</b><span>{o.hint}</span></span>
        </label>
      ))}

      <h3 className="lbl-s">절대 공유하지 않는 것</h3>
      {FAMILY_NEVER_SHARED.map((label) => (
        <label key={label} className="v41-check-row" data-off="true">
          <input type="checkbox" checked={false} disabled readOnly />
          <span className="t"><b>{label}</b><span>공유 항목으로 고를 수 없어요</span></span>
        </label>
      ))}

      {minor && (minorBlocked
        ? <div className="td-err mt-16" role="alert">미성년 가족에게는 보호자만 공유할 수 있어요.</div>
        : <label className="v41-check-row mt-16">
          <input type="checkbox" checked={guardianOk} disabled={busy} onChange={(e) => setGuardianOk(e.target.checked)} />
          <span className="t"><b>보호자로서 이 공유에 동의해요</b><span>위에서 고른 이용권과 항목만, 읽기 전용으로 보여 줘요</span></span>
        </label>)}
      <button type="button" className="btn pri mt-16" disabled={busy || !selectedMember || !selectedPass || !canShare(scopes) || minorBlocked || (minor && !guardianOk)} onClick={createShare}>
        {busy ? "공유하는 중…" : selectedMember && selectedPass ? `${nameOf(selectedMember)}님에게 공유하기` : "받는 사람과 이용권을 골라 주세요"}
      </button>
    </section>

    <section aria-labelledby="shares-active" className="v41-sec">
      <div className="v41-sec-head">
        <h2 id="shares-active">지금 공유 중 <span className="v41-sec-right">{activeShares.length}건</span></h2>
      </div>
      {activeShares.length === 0 ? (
        <p className="sub">아직 공유 중인 이용권이 없어요. 위에서 고르면 바로 공유돼요.</p>
      ) : (
        activeShares.map((s: FamilyShare) => {
          const target = group.members.find((m) => m.member_id === s.member_id);
          const p = passes.find((x) => x.pass_id === s.pass_id);
          return (
            <article key={s.share_id} className="v2-listing" style={{ borderBottom: "1px solid var(--line)", padding: "14px 0" }}>
              <div className="row between" style={{ alignItems: "flex-start", gap: 10 }}>
                <div style={{ minWidth: 0 }}>
                  <b style={{ fontSize: 17, fontWeight: 750, display: "block" }}>{p ? passName(p) : s.pass_id}</b>
                  <span className="cap">{target ? nameOf(target) : "구성원"} · {permissionLabel(s.permission)}</span>
                </div>
                {revoking === s.share_id ? (
                  <span className="btn-row" style={{ flex: "none", width: "auto" }}>
                    <button type="button" className="btn sec xs" disabled={busy} onClick={() => setRevoking(null)}>닫기</button>
                    <button type="button" className="btn pri xs" disabled={busy} onClick={() => revoke(s.share_id)}>{busy ? "철회 중…" : "철회하기"}</button>
                  </span>
                ) : (
                  <button type="button" className="btn sec xs" style={{ flex: "none", width: "auto" }} disabled={busy} onClick={() => setRevoking(s.share_id)}>공유 철회</button>
                )}
              </div>
              <p className="cap mt-8">공유 항목: {s.scopes.length ? s.scopes.map(scopeLabel).join(" · ") : "없음"}</p>
              {revoking === s.share_id && <p className="cap mt-8" role="status">철회하면 {target ? nameOf(target) : "상대"}는 바로 이 이용권을 볼 수 없어요.</p>}
            </article>
          );
        })
      )}
      <p className="cap mt-8">공유의 바뀐 범위는 다음 요청부터 바로 적용돼요. 철회는 되돌릴 수 없고, 다시 공유하면 새로 만들어요.</p>
    </section>
  </>);
}

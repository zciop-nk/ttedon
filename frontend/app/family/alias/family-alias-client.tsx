"use client";
/**
 * /family/alias — 가족 별칭 (UI03-17, v4.1).
 * GET /api/family/overview 로 실제 가족 그룹·구성원을 읽고,
 * 별칭은 PUT /api/family/groups/{id}/members/{member_id}/alias 로 저장한다.
 * 그룹 만들기(POST /api/family/groups)와 1회용 초대(POST …/invites)도 실제 API만 쓴다.
 */
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed } from "@/components/td/state";
import { Guard, SCENE } from "@/components/td/ui";
import { State } from "@/components/td/flow";
import { Sticker } from "@/components/td/v41";
import { TdIcon } from "@/components/td/icon";
import { api, errorMessage } from "@/lib/api";
import { describeV2Error, v2Api, type FamilyGroup, type FamilyMember, type FamilyOverview, type V2ErrorInfo } from "@/lib/v2-api";
import type { Pass } from "@/lib/types";

type Load =
  | { kind: "loading" }
  | { kind: "ready"; overview: FamilyOverview; passes: Pass[] }
  | { kind: "error"; error: V2ErrorInfo };

const memberName = (m: FamilyMember) => (m.alias ?? "").trim() || (m.role === "owner" ? "나" : "이름 없음");

export function FamilyAliasClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    Promise.all([v2Api.getFamilyOverview({ signal: abort.signal }), api.passes(abort.signal).catch(() => [] as Pass[])])
      .then(([overview, passes]) => { if (!abort.signal.aborted) setState({ kind: "ready", overview, passes }); })
      .catch((e) => { if (!abort.signal.aborted) setState({ kind: "error", error: e && typeof e === "object" && "code" in e ? describeV2Error(e) : { status: 0, code: "unknown", title: "가족 정보를 불러오지 못했어요", detail: errorMessage(e), disconnected: false } }); });
    return () => abort.abort();
  }, [tick]);

  const shell = (body: React.ReactNode) => <ProductShell current="/twin" back="/twin" title="가족 별칭">{body}</ProductShell>;

  if (state.kind === "loading") return shell(<p className="sub" role="status">가족 정보를 불러오고 있어요.</p>);
  if (state.kind === "error") return shell(<Failed message={`${state.error.title} ${state.error.detail}`.trim()} onRetry={() => { setState({ kind: "loading" }); setTick((n) => n + 1); }} />);

  const { overview } = state;
  const group = overview.groups[0] ?? null;

  function replaceMember(g: FamilyGroup, m: FamilyMember): FamilyGroup {
    return { ...g, members: g.members.map((x) => (x.member_id === m.member_id ? m : x)) };
  }

  return shell(<>
    {msg && <Guard icon="check">{msg}</Guard>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    {!group ? (
      <>
        <div className="v2-row" style={{ marginTop: 4 }}><Sticker tone="lime">가족끼리만 보여요</Sticker></div>
        <State face={SCENE.empty} title="아직 가족 그룹이 없어요">
          가족 그룹을 만들면 동의한 항목만 골라서 공유할 수 있어요. 언제든 바로 철회돼요.
        </State>
        <CreateGroup onDone={(g) => { setMsg(`‘${g.name ?? "우리 가족"}’ 그룹을 만들었어요. 아래에서 초대 링크를 만들 수 있어요.`); setState({ ...state, overview: { ...overview, count: overview.count + 1, groups: [g] } }); }} onFail={setFail} busy={busy} setBusy={setBusy} />
      </>
    ) : (
      <>
        <div className="v2-row" style={{ marginTop: 4 }}>
          <Sticker tone="lime">부르는 이름 정하기</Sticker>
        </div>
        <p className="p mt-8">가족 안에서 부르는 표시 이름이에요. 실제 이름·연락처·계좌는 공유하지 않아요.</p>

        <section aria-labelledby="family-members">
          <div className="v41-sec-head">
            <h2 id="family-members">{group.name ?? "우리 가족"} <span className="v41-sec-right">{group.members.length}명</span></h2>
          </div>
          <div>
            {group.members.map((m) => (
              <EditMember key={`${m.member_id}-${m.alias ?? ""}-${m.relationship ?? ""}`} group={group} member={m} onSaved={(updated) => {
                setState({ ...state, overview: { ...overview, groups: overview.groups.map((g) => (g.family_id === group.family_id ? replaceMember(g, updated) : g)) } });
                setMsg(`${updated.alias ?? "이름"}님을 ‘${updated.alias ?? "이름"}’으로 저장했어요.`);
                setFail("");
              }} onMinor={(updated, revoked) => {
                setMsg(`${memberName(updated)}님을 ${updated.is_minor ? "미성년" : "성인"}으로 저장했어요.${revoked ? ` 보호자 동의가 없던 공유 ${revoked}건은 바로 철회했어요.` : ""}`);
                setFail("");
                setTick((n) => n + 1);
              }} onFail={(text) => { setFail(text); setMsg(""); }} busy={busy} setBusy={setBusy} />
            ))}
          </div>
        </section>

        <div className="mt-16">
          <Link className="rowlink" href="/family/share">
            <span className="t"><b>공유 범위 정하기</b><span>만료일·남은 횟수만 켜고 결제·계좌는 끈 채로 공유해요</span></span>
            <TdIcon name="right" />
          </Link>
        </div>

        {group.role === "owner" && (
          <InviteBox group={group} onFail={setFail} busy={busy} setBusy={setBusy} />
        )}
        {group.role !== "owner" && <p className="cap mt-16">초대 링크는 가족 대표만 만들 수 있어요.</p>}
        <p className="cap mt-12">별칭은 상대가 나를 부르는 이름에도 함께 쓰여요. 언제든 바꿀 수 있어요.</p>
      </>
    )}
  </>);
}

function CreateGroup({ onDone, onFail, busy, setBusy }: { onDone: (g: FamilyGroup) => void; onFail: (s: string) => void; busy: string | null; setBusy: (s: string | null) => void }) {
  const [name, setName] = useState("");
  async function submit(e: FormEvent) {
    e.preventDefault();
    const clean = name.trim();
    if (clean.length < 1 || clean.length > 60) { onFail("가족 이름은 1~60자로 적어 주세요. 예: 우리 가족"); return; }
    if (busy) return;
    setBusy("group"); onFail("");
    try {
      const g = await v2Api.createFamilyGroup(clean);
      setName("");
      onDone(g);
    } catch (err) {
      onFail(`${describeV2Error(err).title} ${describeV2Error(err).detail}`.trim());
    } finally { setBusy(null); }
  }
  return (
    <form className="mt-16" onSubmit={submit} noValidate>
      <div className="field">
        <label htmlFor="family-name">가족 그룹 이름</label>
        <input id="family-name" className="inp" value={name} maxLength={60} placeholder="예: 우리 가족" disabled={busy === "group"} onChange={(e) => setName(e.target.value)} />
        <p className="help">가족끼리 보기에만 쓰는 이름이에요.</p>
      </div>
      <button type="submit" className="btn pri mt-12" disabled={busy === "group"}>{busy === "group" ? "만드는 중…" : "가족 그룹 만들기"}</button>
    </form>
  );
}

function EditMember({ group, member, onSaved, onMinor, onFail, busy, setBusy }: {
  group: FamilyGroup; member: FamilyMember; onSaved: (m: FamilyMember) => void; onMinor: (m: FamilyMember, revoked: number) => void; onFail: (s: string) => void; busy: string | null; setBusy: (s: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [alias, setAlias] = useState(member.alias ?? "");
  const [rel, setRel] = useState(member.relationship ?? "");
  const label = memberName(member);

  async function save() {
    const clean = alias.trim();
    if (clean.length < 1 || clean.length > 30) { onFail("별칭은 1~30자로 적어 주세요."); return; }
    if (busy) return;
    setBusy(`alias-${member.member_id}`); onFail("");
    try {
      const updated = await v2Api.updateFamilyAlias(group.family_id, member.member_id, clean, rel.trim() || null);
      onSaved(updated);
      setOpen(false);
    } catch (err) {
      const info = describeV2Error(err);
      onFail(`${info.title} ${info.detail}`.trim());
    } finally { setBusy(null); }
  }

  async function toggleMinor() {
    if (busy) return;
    setBusy(`minor-${member.member_id}`); onFail("");
    try {
      const updated = await v2Api.setFamilyMinor(group.family_id, member.member_id, !member.is_minor);
      setOpen(false);
      onMinor(updated, updated.revoked_count);
    } catch (err) {
      const info = describeV2Error(err);
      onFail(`${info.title} ${info.detail}`.trim());
    } finally { setBusy(null); }
  }

  return (
    <>
      <button type="button" className="v41-member-row" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className={`v41-avatar ${member.role === "owner" ? "lime" : ""}`} aria-hidden="true">{label.slice(0, 1)}</span>
        <span className="t">
          <b>{label}{member.role === "owner" ? " (대표)" : ""}</b>
          <span>{member.relationship ? `${member.relationship} · ` : ""}{member.alias ? "별칭 있음" : "별칭 없음"}{member.is_minor ? " · 미성년" : ""}</span>
        </span>
        <span className="e">{open ? "닫기" : "바꾸기"}</span>
      </button>
      {open && (
        <div className="mt-8">
          <div className="field">
            <label htmlFor={`alias-${member.member_id}`}>부를 이름 (별칭)</label>
            <input id={`alias-${member.member_id}`} className="inp" value={alias} maxLength={30} placeholder="예: 엄마" disabled={busy !== null} onChange={(e) => setAlias(e.target.value)} />
          </div>
          <div className="field mt-12">
            <label htmlFor={`rel-${member.member_id}`}>관계 (선택)</label>
            <input id={`rel-${member.member_id}`} className="inp" value={rel} maxLength={20} placeholder="예: 가족" disabled={busy !== null} onChange={(e) => setRel(e.target.value)} />
          </div>
          <div className="btn-row mt-12">
            <button type="button" className="btn sec sm" disabled={busy !== null} onClick={() => { setAlias(member.alias ?? ""); setRel(member.relationship ?? ""); setOpen(false); }}>취소</button>
            <button type="button" className="btn pri sm" disabled={busy !== null || !alias.trim()} onClick={save}>{busy === `alias-${member.member_id}` ? "저장 중…" : "별칭 저장"}</button>
          </div>
          {group.role === "owner" && member.role !== "owner" && (
            <div className="mt-16">
              <p className="cap">{member.is_minor
                ? "미성년 가족이에요. 보호자가 동의한 이용권만 볼 수 있고, 이용 기록은 바꿀 수 없어요."
                : "미성년으로 바꾸면 보호자 동의가 없는 공유와 이용 기록 권한이 있는 공유는 바로 철회돼요."}</p>
              <button type="button" className="btn sec sm mt-8" disabled={busy !== null} onClick={toggleMinor}>
                {busy === `minor-${member.member_id}` ? "저장 중…" : member.is_minor ? "성인으로 바꾸기" : "미성년으로 바꾸기"}
              </button>
            </div>
          )}
        </div>
      )}
    </>
  );
}

function InviteBox({ group, onFail, busy, setBusy }: { group: FamilyGroup; onFail: (s: string) => void; busy: string | null; setBusy: (s: string | null) => void }) {
  const [url, setUrl] = useState("");
  const [copied, setCopied] = useState<"idle" | "ok" | "fail">("idle");
  const [expires, setExpires] = useState("");

  async function create() {
    if (busy) return;
    setBusy("invite"); onFail(""); setCopied("idle");
    try {
      const inv = await v2Api.createFamilyInvite(group.family_id);
      const link = `${window.location.origin}/family/invite/${encodeURIComponent(inv.token)}`;
      setUrl(link);
      setExpires(inv.expires_at ? new Date(inv.expires_at).toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul" }) : "");
    } catch (err) {
      const info = describeV2Error(err);
      onFail(`${info.title} ${info.detail}`.trim());
    } finally { setBusy(null); }
  }
  async function copy() {
    if (!url) return;
    try { await navigator.clipboard.writeText(url); setCopied("ok"); } catch { setCopied("fail"); }
  }

  return (
    <section aria-labelledby="family-invite" className="mt-24">
      <h2 className="grp" id="family-invite">가족 초대</h2>
      {!url ? (
        <>
          <p className="sub">1회용 초대 링크를 만들어 가족에게 보내면, 그 사람은 자기 계정으로 들어와 동의한 항목만 볼 수 있어요.</p>
          <button type="button" className="btn sec mt-12" disabled={busy !== null} onClick={create}>{busy === "invite" ? "링크를 만드는 중…" : "초대 링크 만들기"}</button>
        </>
      ) : (
        <>
          <div className="row" style={{ gap: 8 }}>
            <input className="inp" readOnly value={url} aria-label="가족 초대 링크" onFocus={(e) => e.currentTarget.select()} />
            <button type="button" className="btn sec sm" style={{ flex: "none", width: "auto" }} onClick={copy}>{copied === "ok" ? "복사했어요" : "주소 복사"}</button>
          </div>
          {copied === "fail" && <p className="cap mt-8" role="status">주소를 직접 선택해 복사해 주세요.</p>}
          <p className="cap mt-8">한 번만 쓸 수 있어요{expires ? ` · ${expires}까지 열려요` : ""}. 이 링크를 아는 사람만 들어올 수 있어요.</p>
        </>
      )}
    </section>
  );
}

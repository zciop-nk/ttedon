"use client";
/**
 * /family/invite/[token] — 가족 초대 수락 (초대 링크가 이어지는 화면 · v4.1).
 * POST /api/family/invites/{token}/accept 로 실제 합류한 뒤 /family/share 로 보낸다.
 * 만료·이미 쓴 초대는 지어내지 않고 서버 오류를 그대로 안내한다.
 */
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { State } from "@/components/td/flow";
import { Guard, SCENE } from "@/components/td/ui";
import { Sticker } from "@/components/td/v41";
import { describeV2Error, v2Api, type V2ErrorInfo } from "@/lib/v2-api";

export function FamilyInviteClient({ token }: { token: string }) {
  const [alias, setAlias] = useState("");
  const [relationship, setRelationship] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<V2ErrorInfo | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    const clean = alias.trim();
    if (clean.length > 30) { setError({ status: 0, code: "invalid_input", title: "별칭을 다시 확인해 주세요", detail: "별칭은 30자 이하로 적어 주세요.", disconnected: false }); return; }
    setBusy(true);
    setError(null);
    try {
      const out = await v2Api.acceptFamilyInvite(token, { ...(clean ? { alias: clean } : {}), ...(relationship.trim() ? { relationship: relationship.trim() } : {}) });
      setDone(out.family?.name ?? "우리 가족");
    } catch (err) {
      setError(describeV2Error(err));
    } finally { setBusy(false); }
  }

  return (
    <ProductShell current="/twin" back="/twin" title="가족 초대">
      {done ? (
        <State face={SCENE.done} title={`‘${done}’에 함께했어요`} action={<Link className="btn pri" href="/family/share">공유 범위 보기</Link>}>
          이제 가족이 공유한 이용권의 동의한 항목만 볼 수 있어요. 언제든 나갈 수 있어요.
        </State>
      ) : (
        <>
          <div className="v2-row" style={{ marginTop: 4 }}><Sticker tone="lime">초대 링크로 들어왔어요</Sticker></div>
          <p className="p mt-8">초대를 수락하면 가족에게 부를 표시 이름을 정할 수 있어요. 실제 이름·연락처는 적지 않아도 돼요.</p>
          <form className="mt-16" onSubmit={submit} noValidate>
            <div className="field">
              <label htmlFor="inv-alias">부를 이름 (선택)</label>
              <input id="inv-alias" className="inp" value={alias} maxLength={30} placeholder="예: 엄마" disabled={busy} onChange={(e) => setAlias(e.target.value)} />
            </div>
            <div className="field mt-12">
              <label htmlFor="inv-rel">관계 (선택)</label>
              <input id="inv-rel" className="inp" value={relationship} maxLength={20} placeholder="예: 가족" disabled={busy} onChange={(e) => setRelationship(e.target.value)} />
            </div>
            {error && <div className="td-err mt-12" role="alert"><b>{error.title}</b> {error.detail}</div>}
            <button type="submit" className="btn pri mt-16" disabled={busy}>{busy ? "함께하는 중…" : "초대 수락하기"}</button>
          </form>
          <div className="mt-16"><Guard icon="shield">초대는 한 번만 쓸 수 있어요. 이 링크를 다른 사람에게 보내지 마세요.</Guard></div>
        </>
      )}
    </ProductShell>
  );
}

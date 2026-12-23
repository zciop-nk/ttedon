"use client";
// 로그아웃과 내 데이터 지우기, 계정 자체 삭제. 전체 메뉴·나의 떼돈·설정이 같은 확인창을 써요.
// - 로그인한 사람: POST /api/auth/logout. 기록은 계정에 남아요.
// - 로그인하지 않은 사람: 이어 볼 계정이 없어서 나가면 기록이 사라져요. 먼저 알리고 DELETE /api/session.
// - 계정 삭제(로그인한 사람만): DELETE /api/account. 계정·로그인 연결·모든 기록을 서버에서 지워요(되돌릴 수 없음).
import { useRef, useState } from "react";
import { Button, Sheet } from "@/components/ui";
import { deleteAccount, deleteSession, errorMessage, wave, type Me } from "@/lib/api";
import { clearChat } from "@/lib/chat-log";
import { forgetFirstMeet } from "@/lib/first-meet";

export type Leave = "logout" | "reset" | "delete-account" | null;
const WIPE = ["약속", "받은 소식", "요청서·메시지", "처리 기록", "모의 보낸 편지함"];
const ACCOUNT_WIPE = ["계정 정보(이메일·이름)와 Google 로그인 연결", "이용권·차용 약속", "받은 소식·공지",
  "요청서·메시지·처리 기록·증빙", "저장된 기억·알림·연결 토큰"];

export function LeaveSheet({ kind, me, onClose }: { kind: Leave; me: Me | null; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const account = kind === "delete-account";
  const member = !!me?.authenticated, wipe = kind === "reset" || !member || account;
  async function go() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    try {
      if (account) await deleteAccount();
      else if (wipe) await deleteSession();
      else await wave.logout();
      clearChat();
      if (wipe) forgetFirstMeet();
      window.location.replace(kind === "reset" ? "/" : "/login");
    } catch (e) { setError(errorMessage(e)); lock.current = false; setBusy(false); }
  }
  const title = account ? "계정을 삭제할까요?" : kind === "reset" ? "내 데이터를 모두 지울까요?" : member ? "로그아웃할까요?" : "여기까지 하고 나갈까요?";
  const confirmLabel = account ? "계정 삭제" : kind === "reset" ? "모두 지우기" : member ? "로그아웃" : "지우고 나가기";
  return <div className="sj"><Sheet open={kind !== null} title={title} onClose={() => { if (!busy) { setError(""); onClose(); } }}
    footer={<><Button variant="outline" disabled={busy} onClick={onClose}>취소</Button>
      <Button disabled={busy} onClick={go}>{busy ? (wipe ? "지우는 중…" : "로그아웃 중…") : confirmLabel}</Button></>}>
    {account ? <>
      <p><strong>{me?.user?.email ?? "로그인한 계정"}</strong>과 연결된 서버 기록을 모두 지워요. 지운 뒤에는 되돌릴 수 없어요.</p>
      <ul className="product-reset">{ACCOUNT_WIPE.map((x) => <li key={x}>{x}</li>)}</ul>
      <p>Google 연결도 끊고 지워요. 이 기기의 로그인 정보와 대화 기록도 함께 지워져요.</p>
    </> : wipe ? <>
      <p>{kind === "reset" ? "아래 기록을 모두 지워요." : "로그인하지 않고 쓴 기록은 나가면 다시 볼 수 없어요."} 지운 뒤에는 되돌릴 수 없어요.</p>
      <ul className="product-reset">{WIPE.map((x) => <li key={x}>{x}</li>)}</ul>
    </> : <p>등록한 약속과 기록은 계정에 그대로 남아요. 다시 로그인하면 이어서 볼 수 있어요.</p>}
    {error && <p role="alert">{error}</p>}
  </Sheet></div>;
}

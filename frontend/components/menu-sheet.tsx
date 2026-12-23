"use client";
// 전체 메뉴. 아래 메뉴 5개에 없는 화면도 여기서 모두 들어갈 수 있어요.
// <dialog>.showModal()을 써서 초점 가두기·Esc 닫기·뒤 화면 잠금을 브라우저가 맡아요.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { LeaveSheet, type Leave } from "@/components/session-actions";
import { TdIcon } from "@/components/td/icon";
import { wave, v15, type Me } from "@/lib/api";
import { BrandWordmark } from "@/components/td/brand";

export const MENU: { title: string; items: { href: string; icon: string; label: string }[] }[] = [
  { title: "", items: [
    { href: "/", icon: "msg", label: "떼돈과 대화" },
    { href: "/guide", icon: "spark", label: "떼돈이 할 수 있는 일" },
  ] },
  { title: "챙기는 일", items: [
    { href: "/passes", icon: "promise", label: "내 약속" },
    { href: "/notices", icon: "news", label: "받은 소식" },
    { href: "/goals", icon: "flag", label: "맡긴 일" },
    { href: "/refunds", icon: "cal", label: "환불 달력" },
  ] },
  { title: "모아 보기", items: [
    { href: "/results", icon: "file", label: "결과물 보관함" },
    { href: "/records", icon: "record", label: "처리 기록" },
    { href: "/notifications", icon: "bell", label: "알림함" },
  ] },
  { title: "내 정보", items: [
    { href: "/me", icon: "user", label: "나의 떼돈" },
    { href: "/settings", icon: "gear", label: "설정과 연결" },
  ] },
];

export function MenuSheet({ open, onClose, current }: { open: boolean; onClose: () => void; current: string }) {
  const box = useRef<HTMLDialogElement>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [leave, setLeave] = useState<Leave>(null);
  useEffect(() => {
    const d = box.current;
    if (!d) return;
    if (open && !d.open) {
      d.showModal();
      wave.me().then(setMe).catch(() => {});
      v15.profile().then((p) => setName(p.display_name)).catch(() => {});
    } else if (!open && d.open) d.close();
  }, [open]);
  return <>
    <dialog ref={box} className="td td-menu" aria-label="전체 메뉴" onClose={onClose} onClick={(e) => { if (e.target === box.current) onClose(); }}>
      <div className="in">
        <div className="hd"><span className="wordmark"><BrandWordmark /></span>
          <button type="button" className="ib" aria-label="메뉴 닫기" onClick={onClose}><TdIcon name="x" /></button></div>
        <p className="who">{name ? `${name}님` : "아직 이름을 몰라요"}<span>{me?.authenticated ? me.user?.email ?? "로그인했어요" : "로그인하지 않고 쓰는 중"}</span></p>
        <nav aria-label="전체 메뉴">{MENU.map((g) => <section key={g.items[0].href}>{g.title && <h2>{g.title}</h2>}
          {g.items.map((x) => <Link key={x.href} href={x.href} aria-current={current === x.href ? "page" : undefined} onClick={onClose}><TdIcon name={x.icon} />{x.label}</Link>)}</section>)}</nav>
        <div className="ft">
          {me && !me.authenticated && <Link href="/login" onClick={onClose}><TdIcon name="user" />로그인</Link>}
          <button type="button" onClick={() => { onClose(); setLeave("logout"); }}><TdIcon name="logout" />{me?.authenticated ? "로그아웃" : "나가기"}</button>
        </div>
      </div>
    </dialog>
    <LeaveSheet kind={leave} me={me} onClose={() => setLeave(null)} />
  </>;
}

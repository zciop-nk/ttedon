"use client";
// 앱 틀: 위 앱바(전체 메뉴 또는 뒤로) + 아래 메뉴 5개. 넓은 화면에서도 한 칼럼(최대 740px) 가운데에 띄워요.
// 로그아웃·데이터 지우기는 전체 메뉴 · 나의 떼돈 · 설정에 있어요 (components/session-actions).
// v4.1 5탭 IA: 홈 · 내 돈 · 떼돈(가운데 캐릭터 원) · 장터 · 맡긴 일. 가운데 탭은 떼돈과의 대화(/agent)예요.
import Link from "next/link";
import { useEffect, useState, type ReactNode, useSyncExternalStore } from "react";
import { MenuSheet } from "@/components/menu-sheet";
import { BackLink, useTrail } from "@/components/td/back-link";
import { CrayonDefs } from "@/components/td/crayon";
import { BrandWordmark } from "@/components/td/brand";
import { TdIcon } from "@/components/td/icon";
import { Face, SCENE } from "@/components/td/ui";
import { v15 } from "@/lib/api";

const TABS: { href: string; icon: string; label: string; center?: boolean }[] = [
  { href: "/", icon: "home", label: "홈" },
  { href: "/twin", icon: "wallet", label: "내 돈" },
  { href: "/agent", icon: "msg", label: "떼돈", center: true },
  { href: "/market", icon: "stamp", label: "장터" },
  { href: "/goals", icon: "flag", label: "맡긴 일" },
];
/** 메뉴에 없는 화면도 어느 메뉴에 속하는지 표시해요. */
export const tabOf = (p: string) => p === "/" || /^\/(agent|guide)/.test(p) ? "/"
  : /^\/(twin|passes|loans|register|notices|refunds)/.test(p) ? "/twin"
  : /^\/market/.test(p) ? "/market"
  : /^\/goals/.test(p) ? "/goals" : "";
/** 가운데 탭(떼돈 대화)과 전체 메뉴 중 어느 자리인지. /check·/r은 비회원 점검이라 탭에 불이 안 켜져요. */
const activeTab = (p: string) => /^\/(agent|guide)/.test(p) ? "/agent" : tabOf(p);

/** 인터넷이 끊기면 바로 알려요. 적던 내용은 화면에 그대로 있어요. */
const watchNet = (f: () => void) => { window.addEventListener("online", f); window.addEventListener("offline", f); return () => { window.removeEventListener("online", f); window.removeEventListener("offline", f); }; };

/** 손가락·마우스로 누르는 동안에는 초점 테두리를 숨기고, 키보드를 쓰면 바로 다시 보여요 (styles/agent.css). */
function useInputMode() {
  useEffect(() => {
    const root = document.documentElement;
    const point = () => { root.dataset.input = "pointer"; };
    const key = (e: KeyboardEvent) => { if (["Tab", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) delete root.dataset.input; };
    window.addEventListener("pointerdown", point, true); window.addEventListener("keydown", key, true);
    return () => { window.removeEventListener("pointerdown", point, true); window.removeEventListener("keydown", key, true); };
  }, []);
}

type Props = {
  current: string;
  children: ReactNode;
  /** 앱바 제목. 첫 화면은 비우면 워드마크가 나와요. */
  title?: string;
  /** 있으면 뒤로 가기 앱바(하위 화면)가 되고 아래 메뉴는 숨겨요. */
  back?: string;
  /** 아래 고정 버튼 영역 */
  cta?: ReactNode;
  /** 앱바 오른쪽 추가 버튼 */
  action?: ReactNode;
};

export function ProductShell({ current, children, title, back, cta, action }: Props) {
  useTrail();
  const [expired, setExpired] = useState(false);
  const [menu, setMenu] = useState(false);
  const [unread, setUnread] = useState(0);
  const [who, setWho] = useState("");
  useInputMode();
  const online = useSyncExternalStore(watchNet, () => navigator.onLine, () => true);
  useEffect(() => {
    const end = () => { setMenu(false); setExpired(true); };
    window.addEventListener("session-expired", end);
    const abort = new AbortController();
    v15.notifications(abort.signal).then((r) => { if (!abort.signal.aborted) setUnread(r.unread); }).catch(() => {});
    v15.profile(abort.signal).then((p) => { if (!abort.signal.aborted) setWho((p.display_name ?? "").trim().slice(0, 1)); }).catch(() => {});
    return () => { window.removeEventListener("session-expired", end); abort.abort(); };
  }, []);
  const tab = !back;
  const active = activeTab(current);
  return <div className="td td-app">
    <CrayonDefs />
    <a className="td-skip" href="#main-content">본문으로 건너뛰기</a>
    <div className="td-col">
      {back ? <header className="appbar">
        <BackLink href={back} />
        <h1>{title}</h1>
        {action ?? <span style={{ width: 44 }} />}
      </header> : <header className="appbar left">
        <button type="button" className="ib" aria-label="전체 메뉴" aria-haspopup="dialog" onClick={() => setMenu(true)}><TdIcon name="menu" /></button>
        {title ? <h1>{title}</h1> : <h1 className="wordmark"><BrandWordmark /></h1>}
        <span style={{ flex: 1 }} />
        {action}
        <Link className="ib" href="/notifications" aria-label={`알림함${unread ? `, 새 알림 ${unread}개` : ""}`}><TdIcon name="bell" />{unread > 0 && <span className="badge" />}</Link>
        <Link className={who ? "ib avatar" : "ib"} href="/me" aria-label={who ? `내 정보, ${who} 님` : "내 정보"}>{who ? <span aria-hidden="true">{who}</span> : <TdIcon name="user" />}</Link>
      </header>}
      {!online && <p className="offline" role="status">인터넷 연결이 끊겼어요. 적은 내용은 그대로 있어요.</p>}
      <main id="main-content" tabIndex={-1} className={`body ${tab ? "has-tab" : ""} ${cta ? "has-cta" : ""}`}>
        {expired ? <section role="alert" className="state">
          <Face k={SCENE.check} />
          <h2>연결 시간이 지났어요</h2>
          <p>이전 기록을 불러올 수 없어요. 진행 중이던 요청은 자동으로 다시 보내지 않아요.</p>
          <button type="button" className="btn pri mt-16" onClick={() => window.location.replace("/")}>처음부터 다시 시작하기</button>
        </section> : children}
      </main>
      {cta && !expired && <div className={`ctabar ${tab ? "on-tab" : ""}`}>{cta}</div>}
      {tab && <nav className="tabbar" aria-label="주요 메뉴">
        {TABS.map((t) => t.center
          ? <Link key={t.href} href={t.href} className="agent" aria-current={active === t.href ? "page" : undefined} aria-label="떼돈에게 말하기">
            <span className="slot" aria-hidden="true" /><span className="orb" aria-hidden="true"><Face k="E04" /></span><span className="clab">{t.label}</span>
          </Link>
          : <Link key={t.href} href={t.href} aria-current={active === t.href ? "page" : undefined}><TdIcon name={t.icon} /><span>{t.label}</span></Link>)}
      </nav>}
    </div>
    {tab && <MenuSheet open={menu} onClose={() => setMenu(false)} current={current} />}
  </div>;
}

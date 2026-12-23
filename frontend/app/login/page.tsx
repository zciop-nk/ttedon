"use client";
// 로그인 화면 (카카오 · Google). 탭바 없는 첫 화면이라 ProductShell 대신 같은 틀(.td-app · .td-col)만 써요.
// - 어떤 버튼을 실제로 켤지는 GET /api/auth/providers 로 서버에 물어요 (키 값은 오지 않아요).
// - Google: 서버에 GOOGLE_OAUTH_CLIENT_ID·SECRET이 있으면 /api/auth/google/login 으로 보내요.
//   키가 없으면(stub) 실제 계정으로 가지 않고 아직 연결되지 않았다는 시트를 띄워요.
// - 카카오: KAKAO_LOGIN_ENABLED=true 와 KAKAO_REST_API_KEY가 있으면 /api/auth/kakao/login 으로 보내요.
//   꺼져 있으면 같은 시트. 연결 방법은 docs/auth-social-login.md.
// - 어느 쪽이든 "로그인 없이 둘러보기"로 지금처럼 게스트 데모를 그대로 쓸 수 있어요.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Sheet } from "@/components/ui";
import { GoogleLoginButton, KakaoLoginButton } from "@/components/td/social-login";
import { Face, Guard, SCENE } from "@/components/td/ui";
import { authProviders, kakaoLoginUrl, loginUrl, wave, type AuthProviders, type Me } from "@/lib/api";
import { BrandSymbol, BrandWordmark } from "@/components/td/brand";

type Provider = "kakao" | "google";
const NAME: Record<Provider, string> = { kakao: "카카오", google: "Google" };

export default function Login() {
  const [live, setLive] = useState<AuthProviders | null>(null); // 못 읽으면 둘 다 연결 안 됨
  const [me, setMe] = useState<Me | null>(null);
  const [soon, setSoon] = useState<Provider | null>(null);
  const [going, setGoing] = useState<Provider | null>(null);
  const router = useRouter();

  useEffect(() => {
    const abort = new AbortController();
    authProviders(abort.signal).then(setLive).catch(() => { if (!abort.signal.aborted) setLive({ google: false, kakao: false, stub: true }); });
    wave.me(abort.signal).then(setMe).catch(() => {});
    return () => abort.abort();
  }, []);

  function start(p: Provider) {
    if (live?.[p]) { setGoing(p); window.location.assign(p === "kakao" ? kakaoLoginUrl : loginUrl); return; }
    setSoon(p);
  }

  return <div className="td td-app">
    <div className="td-col">
      <main id="main-content" className="body login">
        <div className="lg-top">
          <span className="wordmark lg-wm"><BrandSymbol size={30} /><BrandWordmark /></span>
        </div>

        <div className="lg-hero">
          <span className="lg-ch" aria-hidden="true"><Face k={SCENE.hello} /></span>
          <h1 className="h-xl">떼인 돈 없게, 떼돈.</h1>
          <p className="sub">미리 낸 돈도, 빌려준 돈도<br />약속대로 돌아올 때까지 챙길게요.</p>
        </div>

        {me?.authenticated ? <div className="lg-actions">
          <Guard icon="check">{me.user?.name ?? "계정"}으로 이미 로그인했어요.</Guard>
          <Link className="btn pri" href="/">홈으로 가기</Link>
        </div> : <div className="lg-actions">
          <KakaoLoginButton onClick={() => start("kakao")} busy={going === "kakao"} disabled={!!going} />
          <GoogleLoginButton onClick={() => start("google")} busy={going === "google"} disabled={!!going} />
          <Link className="btn text lg-guest" href="/">로그인 없이 둘러보기</Link>
          <p className="lg-legal">로그인할 때는 이름과 이메일만 받아요.<br />로그인하지 않으면 24시간 뒤 기록이 사라져요.</p>
        </div>}

        <p className="lg-legal-links">
          <Link href="/privacy">개인정보처리방침</Link>
          <span aria-hidden="true">·</span>
          <Link href="/terms">서비스 이용약관</Link>
        </p>
      </main>
    </div>

    <Sheet open={soon !== null} title={soon ? `지금은 ${NAME[soon]}로 로그인할 수 없어요` : ""} onClose={() => setSoon(null)}
      footer={<><Button variant="outline" onClick={() => setSoon(null)}>닫기</Button>
        <Button onClick={() => router.push("/")}>로그인 없이 쓰기</Button></>}>
      <p>이 서비스에 {soon ? NAME[soon] : ""} 계정이 아직 연결되지 않았어요. 로그인하지 않아도 같은 기능을 쓸 수 있어요.</p>
      <p>다만 24시간이 지나면 기록이 사라져요.</p>
    </Sheet>
  </div>;
}

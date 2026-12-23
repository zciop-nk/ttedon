"use client";
// '로그인하고 저장'을 누른 사람이 로그인을 마치고 어느 화면으로 돌아와도 그 점검으로 데려다줘요.
// 이 탭에 저장하려던 점검이 없으면 아무 요청도 하지 않아요. 저장은 /check 화면이 해요.
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { wave } from "@/lib/api";
import { checkHref, readPendingClaim } from "@/lib/check-claim";

export function ResumeCheckClaim() {
  const path = usePathname();
  const router = useRouter();
  useEffect(() => {
    if (path === "/check") return;
    const checkId = readPendingClaim();
    if (!checkId) return;
    const abort = new AbortController();
    wave.me(abort.signal).then((me) => { if (me.authenticated && !abort.signal.aborted) router.replace(checkHref(checkId)); }).catch(() => {});
    return () => abort.abort();
  }, [path, router]);
  return null;
}

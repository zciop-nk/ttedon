"use client";
/**
 * /market/report — 허위 매물 신고 (UI05-11, v4.1).
 * 신고 접수 API가 없어 접수 번호를 지어내지 않는다. 작성 칸은 열어 두되 전송하지 않는다고 밝힌다.
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { Sticker } from "@/components/td/v41";

const KINDS = ["허위 매물이 의심돼요", "연락처를 먼저 요구해요", "실제와 다른 조건을 적었어요", "기타"] as const;

export function MarketReportClient() {
  const listing = useSearchParams().get("listing") ?? "";
  const [kind, setKind] = useState<string>(KINDS[0]);
  const [text, setText] = useState("");
  const [checked, setChecked] = useState(false);
  const [notice, setNotice] = useState("");

  function submit(e: FormEvent) {
    e.preventDefault();
    // 전송 기능이 없으므로 여기서는 안내만 바꾼다. 접수 번호를 만들지 않는다.
    setNotice("신고 접수 기능은 아직 연결되지 않았어요. 보내지 않았어요. 아래 방법을 먼저 확인해 주세요.");
  }

  return (
    <V2Shell tab current="/market" back={listing ? `/market/listings/${encodeURIComponent(listing)}/detail` : "/market"} width="mid" title="허위 매물 신고">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 신고</span>
        <h1 className="v2-h1">허위 매물이라고 느껴졌나요?</h1>
        <p className="v2-lead">신고 전에 확인할 것을 먼저 적어 두면 상황을 정리하기 쉬워요.</p>
      </header>

      <div className="v2-row" style={{ marginBottom: 4 }}>
        <Sticker tone="sun">신고 전에 확인</Sticker>
      </div>

      {listing && <p className="v2-cap">매물 번호 <span className="v2-num">{listing}</span></p>}

      <div className="v2-notice v2-notice--amber v2-mt12" role="note">
        <b>신고 접수 기능은 아직 연결되지 않았어요</b>
        <span>접수 번호를 지어내지 않아요. 급한 피해가 있다면 센터와 경찰(112)·소비자원(1372)에 먼저 알려 주세요.</span>
      </div>

      <form className="v2-form v2-mt16" onSubmit={submit} noValidate>
        <div className="v2-field">
          <label className="v2-label" htmlFor="report-kind">어떤 점이 문제인가요?</label>
          <select id="report-kind" className="v2-select" value={kind} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </div>
        <div className="v2-field">
          <label className="v2-label" htmlFor="report-text">상황 메모 (선택)</label>
          <textarea id="report-text" className="v2-textarea v2-textarea--short" value={text} maxLength={1000} placeholder="예) 판매글에 적힌 남은 횟수와 센터에서 확인한 횟수가 달라요." onChange={(e) => setText(e.target.value)} />
          <p className="v2-help">이름·연락처·계좌처럼 개인정보는 적지 마세요.</p>
        </div>
        <label className="v2-check">
          <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
          <span>허위 신고가 아니며, 사실만 적었어요</span>
        </label>
        {notice && <div className="v2-notice" role="alert">{notice}</div>}
        <div className="v2-form__actions v41-stack">
          <button type="submit" className="v2-btn v2-btn--block" disabled={!checked}>{checked ? "신고 접수 시도하기" : "확인에 체크해 주세요"}</button>
          <Link className="v2-btn v2-btn--outline v2-btn--block" href="/guide">양도 전 확인할 것 보기</Link>
          <Link className="v2-btn v2-btn--outline v2-btn--block" href="/market">장터로 돌아가기</Link>
        </div>
      </form>
    </V2Shell>
  );
}

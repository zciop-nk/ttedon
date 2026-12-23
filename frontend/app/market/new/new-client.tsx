"use client";
/**
 * /market/new — 매물 올리기 (UI05-05). POST /api/market/listings.
 * 공개 동의 체크가 있어야 다른 사람에게 보이고, 없으면 나만 보는 초안으로 저장한다.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { V2Shell } from "@/components/v2";
import { ErrorNotice, useMarketAction } from "@/components/market/market-parts";
import { EMPTY_LISTING, coarseSpot, listingInput, type ListingForm } from "@/lib/listing-form";
import { geoErrorMessage } from "@/lib/market-geo";
import { v2Api } from "@/lib/v2-api";

type TextKey = Exclude<keyof ListingForm, "publish" | "spot">;
const today = () => new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });

export function ListingNewClient() {
  const router = useRouter();
  const { busy, error, run } = useMarketAction();
  const [form, setForm] = useState<ListingForm>(EMPTY_LISTING);
  const [invalid, setInvalid] = useState("");
  const set = (key: TextKey, value: string) => setForm((cur) => ({ ...cur, [key]: value }));

  const [spotNote, setSpotNote] = useState("");
  const [locating, setLocating] = useState(false);

  function addSpot() {
    if (!navigator.geolocation) { setSpotNote("이 브라우저에서는 위치를 쓸 수 없어요. 위치 없이도 올릴 수 있어요."); return; }
    setLocating(true);
    setSpotNote("위치를 확인하고 있어요…");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setForm((cur) => ({ ...cur, spot: coarseSpot(pos.coords.latitude, pos.coords.longitude) }));
        setSpotNote("대략 위치를 넣었어요. ‘내 위치로 찾기’에 이 매물이 나와요.");
        setLocating(false);
      },
      (err) => { setSpotNote(geoErrorMessage(err.code, "위치 없이도 올릴 수 있어요.")); setLocating(false); },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const made = listingInput(form, today());
    if ("invalid" in made) { setInvalid(made.invalid); return; }
    setInvalid("");
    void run(async () => {
      const listing = await v2Api.registerListing(made.body);
      router.push(listing.is_public ? `/market/listings/${encodeURIComponent(listing.listing_id)}/detail` : "/market/deals");
    });
  }

  const input = (key: TextKey, label: string, opts: { number?: boolean; placeholder?: string; max?: number; help?: string } = {}) => (
    <div className="v2-field">
      <label className="v2-label" htmlFor={`new-${key}`}>{label}</label>
      <input
        id={`new-${key}`}
        className="v2-input"
        value={form[key]}
        inputMode={opts.number ? "numeric" : undefined}
        maxLength={opts.max ?? (opts.number ? 10 : 80)}
        placeholder={opts.placeholder}
        disabled={busy}
        onChange={(e) => set(key, opts.number ? e.target.value.replace(/[^\d]/g, "") : e.target.value)}
      />
      {opts.help && <p className="v2-help">{opts.help}</p>}
    </div>
  );

  return (
    <V2Shell tab current="/market" back="/market" width="mid" title="매물 올리기">
      <header className="v2-pagehead">
        <span className="v2-eyebrow">장터 · 매물 올리기</span>
        <h1 className="v2-h1">넘길 이용권을 알려 주세요</h1>
        <p className="v2-lead">모르는 칸은 비워 두세요. 비운 칸에는 장터에서 ‘확인 필요’ 표시가 붙어요.</p>
      </header>

      <form className="v2-form" onSubmit={submit} noValidate>
        <div className="v2-grid2">
          <div className="v2-field">
            <label className="v2-label" htmlFor="new-industry">업종</label>
            <select id="new-industry" className="v2-select" value={form.industry} disabled={busy} onChange={(e) => set("industry", e.target.value)}>
              <option value="">업종 선택</option>
              <option value="헬스">헬스</option>
              <option value="필라테스">필라테스</option>
            </select>
          </div>
          {input("region", "지역 (시·구)", { placeholder: "예: 서울 금천구" })}
        </div>
        <div className="v2-grid2">
          {input("business", "시설 이름 (선택)", { placeholder: "예: ○○필라테스" })}
          {input("branch", "지점 (선택)")}
        </div>
        <div className="v2-field" role="group" aria-labelledby="new-spot-label">
          <span className="v2-label" id="new-spot-label">시설 위치 (선택)</span>
          <div className="v2-row">
            {form.spot ? (
              <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy} onClick={() => { setForm((cur) => ({ ...cur, spot: null })); setSpotNote("위치를 뺐어요."); }}>위치 빼기</button>
            ) : (
              <button type="button" className="v2-btn v2-btn--outline v2-btn--sm" disabled={busy || locating} onClick={addSpot}>지금 시설에 있어요</button>
            )}
          </div>
          <p className="v2-help">시설에 있을 때만 눌러 주세요. 집에서 누르면 집 근처가 공개돼요. 약 1km 단위의 대략 위치만 저장하고 매물에 함께 보여요.</p>
          {spotNote && <p className="v2-help" role="status">{spotNote}</p>}
        </div>
        <div className="v2-grid2">
          {input("remaining", "남은 횟수 (선택)", { number: true })}
          {input("total", "총 횟수 (선택)", { number: true })}
        </div>
        <div className="v2-grid2">
          {input("price", "희망가 (원)", { number: true, placeholder: "예: 300000" })}
          {input("original", "처음 결제한 금액 (선택)", { number: true })}
        </div>
        <div className="v2-grid2">
          <div className="v2-field">
            <label className="v2-label" htmlFor="new-expires">만료일 (선택)</label>
            <input id="new-expires" type="date" className="v2-input" value={form.expires} disabled={busy} onChange={(e) => set("expires", e.target.value)} />
          </div>
          {input("fee", "양도 수수료 (선택)", { number: true, help: "센터에 확인한 금액만 적어요. 없으면 0, 모르면 비워요." })}
        </div>
        <div className="v2-field">
          <label className="v2-label" htmlFor="new-description">판매자 한마디 (선택)</label>
          <textarea id="new-description" className="v2-textarea v2-textarea--short" value={form.description} maxLength={1000} disabled={busy} onChange={(e) => set("description", e.target.value)} />
          <p className="v2-help">이름·전화번호·메신저 아이디는 적지 마세요. 연락은 신청을 수락한 뒤 거래 대화에서 해요.</p>
        </div>

        <label className="v2-check">
          <input type="checkbox" checked={form.publish} disabled={busy} onChange={(e) => setForm((cur) => ({ ...cur, publish: e.target.checked }))} />
          <span>적은 내용을 장터에 공개하고, 조건이 맞는 구매자와 이어 주는 데 동의해요</span>
        </label>
        <p className="v2-help">동의하지 않으면 나만 보는 초안으로 저장돼요. 공개는 ‘내 거래’에서 언제든 멈출 수 있어요. 로그인하지 않으면 이 브라우저의 이용 기간이 끝날 때 매물도 함께 내려가요.</p>

        {invalid && <p className="v2-help v2-errtext" role="alert">{invalid}</p>}
        <ErrorNotice error={error} />
        <div className="v2-form__actions v41-stack">
          <button type="submit" className="v2-btn v2-btn--block" disabled={busy}>{busy ? "저장하는 중…" : form.publish ? "장터에 올리기" : "초안으로 저장하기"}</button>
          <Link className="v2-btn v2-btn--outline v2-btn--block" href="/check/listing">양도 전 점검 먼저 하기</Link>
        </div>
      </form>
    </V2Shell>
  );
}

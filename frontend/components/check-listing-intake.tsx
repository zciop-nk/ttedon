"use client";
/**
 * /check · /check/listing 결과의 외부 매물 입력 정리 (B02).
 * 글·사진·파일에서 뽑은 업체·금액·남은 기간·횟수를 보여 주고, 뽑지 못한 칸은 물어본다.
 * 사용자가 채워 보내면 같은 점검에 그 값을 넣는다(원문은 다시 읽지 않는다).
 */
import { useState, type FormEvent } from "react";
import {
  buildListingInput,
  emptyListingDraft,
  listingAsks,
  listingDraftProblem,
  listingRows,
  transferFeeNote,
  type ListingDraft,
  type ListingKey,
} from "@/lib/check-listing";
import type { CheckListing, CheckListingInput } from "@/lib/v2-api";

const PLACEHOLDER: Record<ListingKey, string> = {
  vendor: "예: 민지 필라테스",
  amount: "예: 150,000원",
  remaining: "예: 잔여 10회 · 2027-01-31까지",
};

export function CheckListingIntake({
  listing,
  busy = false,
  onRecheck,
}: {
  listing: CheckListing;
  busy?: boolean;
  onRecheck: (input: CheckListingInput) => void;
}) {
  const rows = listingRows(listing);
  const asks = listingAsks(listing);
  const feeNote = transferFeeNote(listing);
  const [draft, setDraft] = useState<ListingDraft>(() => emptyListingDraft());
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState(false);
  const [shown, setShown] = useState(listing);
  if (shown !== listing) {
    // 서버가 받은 칸만 비우고, 읽지 못한 칸은 고칠 수 있게 남긴다
    setShown(listing);
    setDraft((d) => ({ ...emptyListingDraft(), amount: listing.override_errors?.amount ? d.amount : "" }));
    setSaved(!listing.override_errors?.amount);
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const msg = listingDraftProblem(draft, listing);
    if (msg) {
      setProblem(msg);
      return;
    }
    setProblem("");
    const input = buildListingInput(draft);
    if (input) onRecheck(input);
  }

  const overrideErrors = Object.values(listing.override_errors ?? {});

  return (
    <section className="v2-sec" aria-labelledby="listing-intake-title">
      <div className="v2-sec__head">
        <h2 className="v2-h3" id="listing-intake-title">매물에서 읽은 내용</h2>
      </div>
      <p className="v2-p">{listing.note || "글에서 찾은 값은 확인이 필요해요. 원문과 대조해 주세요."}</p>

      <div className="v2-mt12" role="group" aria-label="매물에서 뽑은 칸">
        {rows.map((row) => (
          <div key={row.key} className="v2-row" style={{ justifyContent: "space-between", alignItems: "baseline", gap: 8, padding: "6px 0" }} data-listing-row={row.key}>
            <span className="v2-cap" style={{ flex: "none" }}>{row.label}</span>
            <span style={{ flex: 1, textAlign: "right", fontWeight: row.missing ? 400 : 600 }} data-listing-value={row.source}>
              {row.missing ? "아직 없어요" : row.value}
            </span>
            <span className={`v2-badge ${row.missing ? "v2-badge--amber" : "v2-badge--neutral"}`} style={{ flex: "none" }}>
              {row.sourceLabel}
            </span>
          </div>
        ))}
      </div>
      {feeNote && <p className="v2-cap v2-mt8">{feeNote}</p>}

      {listing.link_detected && listing.link_note && (
        <div className="v2-notice v2-notice--amber v2-mt12" role="note">
          <b>바깥 링크는 열지 않았어요</b>
          <span>{listing.link_note}</span>
        </div>
      )}

      {asks.length > 0 && (
        <form className="v2-form v2-mt12" onSubmit={submit} noValidate>
          <p className="v2-p">
            <b>빠진 칸 {asks.length}개</b>를 알려 주시면 점검 결과에 넣어 드려요.
          </p>
          {asks.map((ask) => {
            const key = ask.field as ListingKey;
            if (key !== "vendor" && key !== "amount" && key !== "remaining") return null;
            return (
              <div className="v2-field" key={ask.field}>
                <label className="v2-label" htmlFor={`listing-ask-${ask.field}`}>{ask.question}</label>
                <input
                  id={`listing-ask-${ask.field}`}
                  className="v2-input"
                  value={draft[key]}
                  disabled={busy}
                  inputMode={key === "amount" ? "numeric" : undefined}
                  placeholder={PLACEHOLDER[key]}
                  onChange={(e) => {
                    setDraft({ ...draft, [key]: e.target.value });
                    setProblem("");
                    setSaved(false);
                  }}
                />
                <p className="v2-help">{ask.why}</p>
              </div>
            );
          })}
          {(problem || overrideErrors.length > 0) && (
            <p className="v2-help v2-errtext" role="alert">{problem || overrideErrors[0]}</p>
          )}
          <button type="submit" className="v2-btn v2-btn--outline v2-btn--block" disabled={busy}>
            {busy ? "넣는 중…" : "채운 값 넣기"}
          </button>
          <p className="v2-micro">못 채워도 지금 점검 결과는 그대로 남아 있어요.</p>
        </form>
      )}

      {saved && <p className="v2-cap v2-mt8" role="status">채운 값을 넣었어요. 위 표에서 확인해 주세요.</p>}

      {asks.length === 0 && (
        <p className="v2-cap v2-mt8">빠진 칸이 없어요. 원문과 같은지 한 번만 봐 주세요.</p>
      )}
    </section>
  );
}

"use client";
/**
 * /settings/phone-consents — 전화 업무 동의 관리 (E12).
 * 기존 /api/phone-consents API(POST·GET)와 철회(DELETE /api/phone-consents/{id})에 맞춘 화면.
 * 실제 전화 발신 기능은 없고, 동의와 요약 기록·철회만 남긴다.
 */
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading } from "@/components/td/state";
import { Chip } from "@/components/td/ui";
import { ConfirmSheet } from "@/components/ui/select";
import {
  EMPTY_PHONE_CONSENT_FORM,
  PHONE_CONSENT_MAX,
  phoneConsentPayload,
  phoneConsentStatusLabel,
  phoneConsentSummary,
  recordedAtLabel,
  revokeConfirmText,
  shortHash,
  validatePhoneConsentForm,
  type PhoneConsentForm,
} from "@/lib/phone-consents";
import {
  describeV2Error,
  v2Api,
  type PhoneConsent,
  type PhoneConsentList,
  type V2ErrorInfo,
} from "@/lib/v2-api";

type Load = { kind: "loading" } | { kind: "ready"; data: PhoneConsentList } | { kind: "error"; error: V2ErrorInfo };

export function PhoneConsentsClient() {
  const [state, setState] = useState<Load>({ kind: "loading" });
  const [tick, setTick] = useState(0);
  const [form, setForm] = useState<PhoneConsentForm>(EMPTY_PHONE_CONSENT_FORM);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [fail, setFail] = useState("");
  const [asking, setAsking] = useState<PhoneConsent | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    v2Api.listPhoneConsents({ signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setState({ kind: "ready", data }); })
      .catch((err) => { if (!controller.signal.aborted) setState({ kind: "error", error: describeV2Error(err) }); });
    return () => controller.abort();
  }, [tick]);

  const reload = () => setTick((n) => n + 1);
  const shell = (body: React.ReactNode) => (
    <ProductShell current="/settings" back="/settings" title="전화 업무 동의">{body}</ProductShell>
  );

  async function submit(e: FormEvent) {
    e.preventDefault();
    setMessage(""); setFail("");
    const problem = validatePhoneConsentForm(form);
    if (problem) { setFail(problem); return; }
    if (busy) return;
    setBusy("create");
    try {
      await v2Api.createPhoneConsent(phoneConsentPayload(form));
      setForm(EMPTY_PHONE_CONSENT_FORM);
      setMessage("동의와 요약을 기록했어요. 실제 전화 발신은 하지 않아요.");
      reload();
    } catch (err) {
      const info = describeV2Error(err);
      setFail(`${info.title} ${info.detail}`.trim());
    } finally {
      setBusy(null);
    }
  }

  async function revoke(consent: PhoneConsent) {
    setAsking(null);
    setMessage(""); setFail("");
    if (busy) return;
    setBusy(consent.consent_id);
    try {
      await v2Api.revokePhoneConsent(consent.consent_id);
      setMessage("동의를 철회했어요. 이 동의로는 전화 업무를 진행하지 않아요.");
      reload();
    } catch (err) {
      const info = describeV2Error(err);
      setFail(`${info.title} ${info.detail}`.trim());
    } finally {
      setBusy(null);
    }
  }

  if (state.kind === "loading") return shell(<Loading>전화 업무 동의 기록을 불러오고 있어요.</Loading>);
  if (state.kind === "error") {
    return shell(<Failed message={`${state.error.title} ${state.error.detail}`.trim()} onRetry={() => { setState({ kind: "loading" }); reload(); }} />);
  }

  const list = state.data;
  const summary = phoneConsentSummary(list);
  const rows = list.consents.slice().reverse();

  return shell(<>
    <ConfirmSheet text={asking && revokeConfirmText(asking)} confirmLabel="동의 철회하기" onConfirm={() => asking && void revoke(asking)} onClose={() => setAsking(null)} />
    <div className="guard" role="note">
      <span>지금은 <b>동의와 요약만 기록</b>해요. 아직 실제로 전화를 걸지 않아요.</span>
    </div>

    {message && <div className="guard mt-12" role="status">{message}</div>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    <section aria-labelledby="pc-summary" className="mt-16">
      <h2 className="grp" id="pc-summary">기록한 동의</h2>
      <div className="tgl">
        <span className="t">
          <b>동의 {summary.active}건 · 철회 {summary.revoked}건</b>
          <span>전체 {summary.total}건 · {summary.chainLabel}</span>
        </span>
        <Chip tone={summary.chainValid ? "forest" : "coral"} sm>{summary.chainValid ? "기록 정상" : "확인 필요"}</Chip>
      </div>
      {rows.length === 0 ? (
        <p className="sub mt-8">아직 남긴 동의가 없어요.</p>
      ) : (
        <div className="set mt-8">
          {rows.map((c) => {
            const revoked = Boolean(c.revoked_at);
            return (
              <div className="sr2" key={c.consent_id} data-consent={c.consent_id}>
                <span className="tx">
                  <b>{c.purpose}{c.target_label ? ` · ${c.target_label}` : ""}</b>
                  <span>{c.summary}</span>
                  <span>#{c.seq} · {recordedAtLabel(c.recorded_at)} · 기록 {shortHash(c.audit.hash)}</span>
                  {revoked && (
                    <span>철회 {recordedAtLabel(c.revoked_at)}{c.revocation_reason ? ` · 사유: ${c.revocation_reason}` : ""}</span>
                  )}
                </span>
                <span style={{ textAlign: "right", flex: "none" }}>
                  <Chip tone={revoked ? "line" : "forest"} sm>{phoneConsentStatusLabel(c)}</Chip>
                  {!revoked && (
                    <button
                      type="button"
                      className="btn xs sec"
                      style={{ display: "block", marginTop: 6 }}
                      disabled={busy === c.consent_id}
                      onClick={() => setAsking(c)}
                    >
                      {busy === c.consent_id ? "철회 중…" : "동의 철회"}
                    </button>
                  )}
                </span>
              </div>
            );
          })}
        </div>
      )}
      {list.note && <p className="cap mt-8">{list.note}</p>}
    </section>

    <section aria-labelledby="pc-new" className="mt-16">
      <h2 className="grp" id="pc-new">동의 기록하기</h2>
      <form onSubmit={submit} noValidate>
        <div className="field">
          <label htmlFor="pc-target">전화 대상 (선택)</label>
          <input
            id="pc-target"
            className="inp"
            maxLength={PHONE_CONSENT_MAX.targetLabel}
            value={form.targetLabel}
            disabled={!!busy}
            placeholder="예: A필라테스 연남점"
            onChange={(e) => setForm({ ...form, targetLabel: e.target.value })}
          />
        </div>
        <div className="field mt-12">
          <label htmlFor="pc-purpose">전화 업무 목적</label>
          <input
            id="pc-purpose"
            className="inp"
            maxLength={PHONE_CONSENT_MAX.purpose}
            value={form.purpose}
            disabled={!!busy}
            placeholder="예: 센터 환불 확인"
            onChange={(e) => setForm({ ...form, purpose: e.target.value })}
          />
        </div>
        <div className="field mt-12">
          <label htmlFor="pc-summary">전화로 확인할 내용 요약</label>
          <textarea
            id="pc-summary"
            className="inp"
            rows={3}
            maxLength={PHONE_CONSENT_MAX.summary}
            value={form.summary}
            disabled={!!busy}
            placeholder="예: 환불 일정과 위약금 문의"
            onChange={(e) => setForm({ ...form, summary: e.target.value })}
          />
          <p className="help">요약에는 주민번호·카드번호 같은 민감한 정보를 적지 마세요.</p>
        </div>
        <div className="tgl mt-12">
          <span className="t">
            <b id="pc-consent-l">동의합니다</b>
            <span>이 내용으로 전화 업무를 맡기는 것에 동의해요. 동의 없이는 기록할 수 없어요.</span>
          </span>
          <button
            type="button"
            role="switch"
            className="switch"
            aria-checked={form.consentGiven}
            aria-labelledby="pc-consent-l"
            disabled={!!busy}
            onClick={() => setForm({ ...form, consentGiven: !form.consentGiven })}
          />
        </div>
        <div className="btn-row mt-12">
          <button type="button" className="btn sec sm" disabled={!!busy || JSON.stringify(form) === JSON.stringify(EMPTY_PHONE_CONSENT_FORM)} onClick={() => { setForm(EMPTY_PHONE_CONSENT_FORM); setFail(""); }}>
            비우기
          </button>
          <button type="submit" className="btn pri sm" disabled={!!busy}>
            {busy === "create" ? "기록하는 중…" : "동의 기록하기"}
          </button>
        </div>
      </form>
    </section>

    <div className="mt-16">
      <Link className="rowlink" href="/settings">
        <span className="t"><b>설정으로 돌아가기</b><span>알림·연결·계정 설정</span></span>
      </Link>
    </div>
  </>);
}

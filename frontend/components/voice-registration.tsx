"use client";
/**
 * 설정 > 떼돈 목소리 > 내 목소리 등록 (F11-05).
 * 본인 녹음 파일과 동의를 받아 등록을 신청하고, 상태를 보여 주며, 철회·삭제할 수 있다.
 * 실제 음성 복제·합성 모델은 법무 확인 전이라 부르지 않는다(external_pending).
 */
import { useEffect, useState, type ChangeEvent } from "react";
import { ApiError, errorMessage, wave, type VoiceRegistrationList } from "@/lib/api";
import {
  VOICE_SAMPLE_ACCEPT,
  formatBytes,
  registrationStatusNote,
  registrationSummary,
  voiceRegistrationStatusLabel,
  voiceSubmitProblem,
} from "@/lib/voice-registration";

export function VoiceRegistrationSettings() {
  const [data, setData] = useState<VoiceRegistrationList | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [confirmId, setConfirmId] = useState<string | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    wave
      .voiceRegistrations(abort.signal)
      .then((next) => { if (!abort.signal.aborted) setData(next); })
      .catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
    return () => abort.abort();
  }, []);

  function pick(e: ChangeEvent<HTMLInputElement>) {
    setFile(e.target.files?.[0] ?? null);
    setNote("");
    setError("");
  }

  async function list() {
    setData(await wave.voiceRegistrations());
  }

  async function submit() {
    if (!file || busy) return;
    const problem = voiceSubmitProblem(file, consent);
    if (problem) { setError(problem); return; }
    setBusy("submit");
    setError("");
    setNote("");
    try {
      await wave.registerVoice(file, consent);
      setFile(null);
      setConsent(false);
      setNote("등록 신청을 접수했어요. 지금은 법무 확인 대기 상태이고, 실제 음성 복제는 아직 하지 않아요.");
      await list();
    } catch (e) {
      const detail = e instanceof ApiError && typeof e.data.detail === "string" && e.status === 422 ? e.data.detail : "";
      setError(detail || errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  async function remove(id: string) {
    if (busy) return;
    if (confirmId !== id) { setConfirmId(id); return; }
    setBusy(`del-${id}`);
    setError("");
    setNote("");
    try {
      await wave.deleteVoiceRegistration(id);
      setConfirmId(null);
      setNote("음성 등록과 동의 기록을 지웠어요. 원본 녹음 파일은 저장한 적이 없어요.");
      await list();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  }

  if (error && !data) return <div className="td-err mt-12" role="alert">{error}</div>;
  if (!data) return <p className="sub mt-12" role="status">음성 등록 상태를 불러오고 있어요.</p>;

  const problem = file || consent ? voiceSubmitProblem(file, consent) : "";
  const full = data.registrations.length >= data.max_registrations;

  return (
    <div className="mt-16" data-voice-registration>
      <div className="tgl">
        <span className="t">
          <b id="vr-title">내 목소리 등록</b>
          <span>{data.status_note}</span>
        </span>
        <span className="cap">법무 확인 대기</span>
      </div>

      <div className="field mt-12">
        <label htmlFor="voice-sample">내 목소리 녹음 파일 (wav·mp3·m4a·webm·ogg, 10MB까지)</label>
        <input id="voice-sample" type="file" accept={VOICE_SAMPLE_ACCEPT} disabled={!!busy || full} onChange={pick} />
        {file && <p className="help">{file.name} · {formatBytes(file.size)}</p>}
        <p className="help">원본 파일은 저장하지 않아요. 형식과 길이, 파일 구분값만 남겨요.</p>
      </div>

      <label className="tgl mt-8" style={{ alignItems: "flex-start", gap: 8 }}>
        <input type="checkbox" checked={consent} disabled={!!busy || full} onChange={(e) => { setConsent(e.target.checked); setError(""); }} />
        <span className="t"><span>{data.consent_notice}</span></span>
      </label>

      <div className="btn-row mt-8">
        <button type="button" className="btn pri sm" disabled={!!busy || full || (file || consent ? !!problem : true)} onClick={submit}>
          {busy === "submit" ? "신청하고 있어요…" : "내 목소리 등록 신청"}
        </button>
      </div>
      {problem && (file || consent) && <p className="help err mt-8" role="alert">{problem}</p>}
      {full && <p className="help mt-8">음성 등록은 최대 {data.max_registrations}개까지예요. 쓰지 않는 등록을 먼저 지워 주세요.</p>}
      {note && <p className="help mt-8" role="status">{note}</p>}
      {error && <div className="td-err mt-8" role="alert">{error}</div>}

      {data.registrations.length > 0 && (
        <ul className="mt-12" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {data.registrations.map((r) => (
            <li key={r.registration_id} className="tgl" data-voice-registration-id={r.registration_id}>
              <span className="t">
                <b>{voiceRegistrationStatusLabel(r.status)}</b>
                <span>{registrationSummary(r)}</span>
                <span>{registrationStatusNote(r)}</span>
              </span>
              <button type="button" className="btn xs sec" disabled={!!busy} onClick={() => remove(r.registration_id)}>
                {busy === `del-${r.registration_id}` ? "지우는 중…" : confirmId === r.registration_id ? "정말 삭제할까요?" : "철회·삭제"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

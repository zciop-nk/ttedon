"use client";
// 음성 3단계 목소리 고르기 (V3-03·04·05·06·08) + 4단계 동의·공용 공간 보호 (V4-08·11).
// 설정 화면과 첫 만남(이름 설정 다음)에서 같이 써요. 캐릭터는 떼돈 하나, 고르는 건 목소리만.
// 미리 듣기는 서버가 정해 둔 인사 문장만 읽어요. 소리는 한 번에 하나만 재생해요.
import { useEffect, useRef, useState } from "react";
import { Chip } from "@/components/td/ui";
import { ApiError, errorMessage, wave, type VoicePrefs, type VoicePrefsPatch } from "@/lib/api";
import { audioSrc } from "@/lib/agent";
import { SPEECH_NOTE, speechOutcome } from "@/lib/voice";

export function VoiceSettings({ compact = false, onSaved }: { compact?: boolean; onSaved?: (p: VoicePrefs) => void }) {
  const [prefs, setPrefs] = useState<VoicePrefs | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const previewSeq = useRef(0); // 미리 듣기 연타 시 늦게 도착한 이전 응답이 겹쳐 재생되지 않게

  useEffect(() => {
    const abort = new AbortController();
    wave.voicePrefs(abort.signal).then(setPrefs).catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
    return () => { abort.abort(); previewSeq.current += 1; audio.current?.pause(); audio.current = null; };
  }, []);

  function stopPreview() { previewSeq.current += 1; audio.current?.pause(); audio.current = null; setPlaying(null); }

  async function preview(voice: string) {
    if (playing === voice) return stopPreview();
    stopPreview(); const my = previewSeq.current; setNote(""); setBusy(`pv-${voice}`);
    try {
      const b = await wave.voicePreview(voice);
      if (my !== previewSeq.current) return; // 다른 미리 듣기가 먼저 시작됨 → 이 응답은 버린다
      const out = speechOutcome(b);
      const src = out.kind === "real" ? audioSrc(b.audio_content_type, b.audio_base64) : null;
      if (!src) { setNote(out.kind === "no_key" ? SPEECH_NOTE.no_key + " 아래 '이 기기 목소리'로 들어 볼 수 있어요." : SPEECH_NOTE.fallback); return; }
      const a = new Audio(src);
      audio.current = a;
      a.onended = () => { if (audio.current === a) { audio.current = null; setPlaying(null); } };
      a.onerror = () => { if (audio.current === a) { audio.current = null; setPlaying(null); setNote("재생하지 못했어요."); } };
      await a.play();
      setPlaying(voice);
    } catch (e) {
      if (my !== previewSeq.current) return;
      audio.current = null;
      setNote(e instanceof DOMException ? "브라우저가 재생을 막았어요. 다시 눌러 주세요." : errorMessage(e));
    } finally { if (my === previewSeq.current) setBusy(null); }
  }

  async function save(patch: VoicePrefsPatch, done: string) {
    if (!prefs) return;
    setBusy("save"); setNote(""); setError("");
    try {
      const next = await wave.saveVoicePrefs(patch, prefs.version);
      setPrefs(next); setNote(done); onSaved?.(next);
    } catch (e) {
      if (e instanceof ApiError && e.data.error === "stale" && e.data.latest) {
        setPrefs(e.data.latest as VoicePrefs);
        setError("다른 곳에서 바뀌었어요. 최신 값을 불러왔으니 다시 골라 주세요.");
      } else setError(errorMessage(e));
    } finally { setBusy(null); }
  }

  if (error && !prefs) return <div className="td-err" role="alert">{error}</div>;
  if (!prefs) return <p className="sub" role="status">목소리 설정을 불러오고 있어요.</p>;
  const current = prefs.voices.find((v) => v.voice_id === prefs.voice);

  return <div className="">
    {!compact && <p className="sub">지금 목소리는 <b>{current?.label ?? prefs.voice}</b>이에요. 재생 버튼을 누를 때만 소리가 나요.</p>}
    <div role="radiogroup" aria-label="떼돈 목소리" className="stack mt-12" style={{ gap: 8 }}>
      {prefs.voices.map((v) => {
        const on = v.voice_id === prefs.voice;
        return <div key={v.voice_id} className="tgl">
          <button type="button" role="radio" aria-checked={on} disabled={!!busy} className="tx" style={{ textAlign: "left", flex: 1, minWidth: 0, minHeight: 44 }}
            onClick={() => !on && save({ voice: v.voice_id }, `${v.label} 목소리로 바꿨어요.`)}>
            <b style={{ display: "flex", alignItems: "center", gap: 6 }}>{v.label}{on && <Chip tone="forest" sm>사용 중</Chip>}</b><span className="cap">{v.description}</span>
          </button>
          <button type="button" className="btn xs sec" style={{ flex: "none" }} disabled={busy === `pv-${v.voice_id}`} aria-label={playing === v.voice_id ? `${v.label} 미리 듣기 멈추기` : `${v.label} 미리 듣기`}
            onClick={() => preview(v.voice_id)}>{busy === `pv-${v.voice_id}` ? "불러오는 중…" : playing === v.voice_id ? "멈추기" : "미리 듣기"}</button>
        </div>;
      })}
    </div>
    <div className="tgl mt-8"><span className="t"><b id="pv-l">중요한 일은 먼저 말 걸기</b><span>꼭 필요한 알림만 한 번 말해요. 재생 버튼을 눌러야 소리가 나요.</span></span>
      <button type="button" role="switch" className="switch" aria-checked={prefs.proactive_voice} aria-labelledby="pv-l" disabled={!!busy}
        onClick={() => save({ proactive_voice: !prefs.proactive_voice }, prefs.proactive_voice ? "먼저 말 걸기를 껐어요." : "중요한 일이 생기면 홈에서 먼저 알려 드릴게요.")} /></div>
    <div className="tgl"><span className="t"><b id="pr-l">소리로는 금액·이름 빼고 말하기</b><span>밖에서 돈 얘기가 들리지 않게 켜 두었어요.</span></span>
      <button type="button" role="switch" className="switch" aria-checked={prefs.privacy === "summary"} aria-labelledby="pr-l" disabled={!!busy}
        onClick={() => save({ privacy: prefs.privacy === "summary" ? "full" : "summary" }, prefs.privacy === "summary" ? "금액과 이름도 소리로 읽어요." : "소리로는 금액·이름 없이 건수와 날짜만 말해요.")} /></div>
    {note && <p className="cap mt-8" role="status">{note}</p>}
    {error && <div className="td-err mt-8" role="alert">{error}</div>}
  </div>;
}

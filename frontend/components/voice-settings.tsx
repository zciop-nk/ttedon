"use client";
// 음성 3단계 목소리 고르기 (V3-03·04·05·06·08) + 4단계 동의·공용 공간 보호 (V4-08·11).
// 설정 화면과 첫 만남(이름 설정 다음)에서 같이 써요. 캐릭터는 떼돈 하나, 고르는 건 목소리만.
// 미리 듣기는 서버가 정해 둔 인사 문장만 읽어요. 소리는 한 번에 하나만 재생해요.
import { useEffect, useRef, useState } from "react";
import { Chip } from "@/components/td/ui";
import { ApiError, errorMessage, wave, type VoiceCapabilities, type VoicePrefs, type VoicePrefsPatch } from "@/lib/api";
import { audioSrc } from "@/lib/agent";
import { speechOutcome } from "@/lib/voice";
import { clipReady, playAll, preloadClips, setAudioSession, unlockAudio } from "@/lib/voice-output";
import { clipUrls } from "@/lib/voice-lines";
import { rememberVoice } from "@/lib/voice-play";
import type { PlaybackHandle } from "@/lib/voice-stream";

// 떼돈 목소리를 만들지 못하면 다른 소리로 대신하지 않는다. 네 개를 같은 기기 목소리로 들려주면 고를 수가 없다.
const CANNOT = "지금은 떼돈 목소리를 만들 수 없어요. 네 목소리는 나중에 다시 들어 보세요. 그동안 답변은 이 기기 목소리로 읽어요.";

const PARTLY = "미리 듣기와 인사 같은 정해진 말은 떼돈 목소리로 나와요. 그 밖의 답변은 지금 이 기기 목소리로 읽어요.";
const HELLO = "안녕! 나 떼돈이야. 앞으로 네 돈은 나랑 같이 챙기자."; // 서버 preferences.PREVIEW_SCRIPT와 같은 말

export function VoiceSettings({ compact = false, onSaved }: { compact?: boolean; onSaved?: (p: VoicePrefs) => void }) {
  const [prefs, setPrefs] = useState<VoicePrefs | null>(null);
  const [caps, setCaps] = useState<VoiceCapabilities | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [playing, setPlaying] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const clip = useRef<PlaybackHandle | null>(null);
  const kept = useRef(new Map<string, string[]>()); // 한 번 받은 미리 듣기는 바로 다시 튼다
  const previewSeq = useRef(0); // 미리 듣기 연타 시 늦게 도착한 이전 응답이 겹쳐 재생되지 않게

  useEffect(() => {
    const abort = new AbortController();
    wave.voicePrefs(abort.signal).then(setPrefs).catch((e) => { if (!abort.signal.aborted) setError(errorMessage(e)); });
    wave.voiceCapabilities(abort.signal).then(setCaps).catch(() => {});
    return () => { abort.abort(); previewSeq.current += 1; clip.current?.stop(); clip.current = null; };
  }, []);

  function stopPreview() { previewSeq.current += 1; clip.current?.stop(); clip.current = null; setPlaying(null); setBusy((b) => b?.startsWith("pv-") ? null : b); }

  async function preview(voice: string) {
    unlockAudio(); // 누른 순간에 바로(iOS)
    if (playing === voice) return stopPreview();
    stopPreview(); const my = previewSeq.current; setNote(""); setFailed(null);
    setAudioSession("playback");
    try {
      let src = kept.current.get(voice) ?? null;
      if (!src) {
        setBusy(`pv-${voice}`);
        const made = clipUrls(voice, HELLO);
        if (made) await preloadClips(made);
        if (made?.every(clipReady)) src = made;
        else {
          const b = await wave.voicePreview(voice);
          const one = speechOutcome(b).kind === "real" ? audioSrc(b.audio_content_type, b.audio_base64) : null;
          src = one ? [one] : null;
        }
        if (my !== previewSeq.current) return; // 다른 미리 듣기가 먼저 시작됨 → 이 응답은 버린다
        if (!src) { setFailed(voice); setNote(CANNOT); return; }
        kept.current.set(voice, src);
      }
      const h = playAll(src); clip.current = h;
      void h.started.then(() => { if (my === previewSeq.current) { setBusy(null); setPlaying(voice); } }, () => {});
      await h.promise;
    } catch (e) {
      if (my !== previewSeq.current) return;
      setFailed(voice);
      if (e instanceof DOMException) setNote("브라우저가 재생을 막았어요. 다시 눌러 주세요.");
      else setNote(e instanceof ApiError && e.status === 429 ? "미리 듣기를 많이 해서 잠시 쉬고 있어요. 조금 뒤 다시 눌러 주세요." : e instanceof ApiError && e.status >= 500 ? CANNOT : errorMessage(e));
    } finally { if (my === previewSeq.current) { clip.current = null; setPlaying(null); setBusy(null); } }
  }

  /** 고르면 저장하고, 바로 그 목소리로 들려준다. */
  function choose(voice: string, label: string) {
    void preview(voice);
    if (voice !== prefs?.voice) void save({ voice }, `저장했어요. 이제 대화와 답변을 ${label} 목소리로 말해요.`);
  }

  async function save(patch: VoicePrefsPatch, done: string) {
    if (!prefs) return;
    setSaving(true); setNote(""); setError("");
    try {
      const next = await wave.saveVoicePrefs(patch, prefs.version);
      setPrefs(next); rememberVoice(next.voice); setNote(done); onSaved?.(next);
    } catch (e) {
      if (e instanceof ApiError && e.data.error === "stale" && e.data.latest) {
        setPrefs(e.data.latest as VoicePrefs);
        setError("다른 곳에서 바뀌었어요. 최신 값을 불러왔으니 다시 골라 주세요.");
      } else setError(errorMessage(e));
    } finally { setSaving(false); }
  }

  if (error && !prefs) return <div className="td-err" role="alert">{error}</div>;
  if (!prefs) return <p className="sub" role="status">목소리 설정을 불러오고 있어요.</p>;
  const current = prefs.voices.find((v) => v.voice_id === prefs.voice);

  const real = caps ? caps.provider.name !== "stub" && caps.provider.available : null;

  return <div>
    {!compact && <p className="sub">지금 목소리는 <b>{current?.label ?? prefs.voice}</b>이에요. 고르면 바로 저장하고 같은 문장으로 들려 드려요.</p>}
    {real === false && <p className="cap mt-8" role="status">{PARTLY}</p>}
    <div role="radiogroup" aria-label="떼돈 목소리" className="stack mt-12" style={{ gap: 8 }}>
      {prefs.voices.map((v) => {
        const on = v.voice_id === prefs.voice, loading = busy === `pv-${v.voice_id}`, now = playing === v.voice_id;
        return <div key={v.voice_id} className="tgl" style={now ? { background: "var(--mint-50)", boxShadow: "0 0 0 8px var(--mint-50)" } : undefined}>
          <button type="button" role="radio" aria-checked={on} disabled={saving} className="tx" style={{ textAlign: "left", flex: 1, minWidth: 0, minHeight: 52 }}
            onClick={() => choose(v.voice_id, v.label)}>
            <b style={{ display: "flex", alignItems: "center", gap: 6 }}>{v.label}{on && <Chip tone="forest" sm>사용 중</Chip>}</b><span className="cap">{failed === v.voice_id ? "지금은 들려 드릴 수 없어요" : v.description}</span>
          </button>
          <button type="button" className="btn xs sec" style={{ flex: "none", minHeight: 44, minWidth: 84 }} aria-label={now ? `${v.label} 미리 듣기 멈추기` : `${v.label} 미리 듣기`} aria-busy={loading}
            onClick={() => preview(v.voice_id)}>{loading ? "만드는 중…" : now ? "멈추기" : "미리 듣기"}</button>
        </div>;
      })}
    </div>
    {note && <p className="cap mt-8" role="status">{note}</p>}
    <p className="cap mt-8">네 목소리 모두 AI가 만든 목소리예요. 실제 사람의 목소리를 흉내 내지 않았어요.</p>
    <div className="tgl mt-8"><span className="t"><b id="pv-l">중요한 일은 먼저 말 걸기</b><span>꼭 필요한 알림만 한 번 말해요. 재생 버튼을 눌러야 소리가 나요.</span></span>
      <button type="button" role="switch" className="switch" aria-checked={prefs.proactive_voice} aria-labelledby="pv-l" disabled={saving}
        onClick={() => save({ proactive_voice: !prefs.proactive_voice }, prefs.proactive_voice ? "먼저 말 걸기를 껐어요." : "중요한 일이 생기면 홈에서 먼저 알려 드릴게요.")} /></div>
    <div className="tgl"><span className="t"><b id="pr-l">소리로는 금액·이름 빼고 말하기</b><span>밖에서 돈 얘기가 들리지 않게 켜 두었어요.</span></span>
      <button type="button" role="switch" className="switch" aria-checked={prefs.privacy === "summary"} aria-labelledby="pr-l" disabled={saving}
        onClick={() => save({ privacy: prefs.privacy === "summary" ? "full" : "summary" }, prefs.privacy === "summary" ? "금액과 이름도 소리로 읽어요." : "소리로는 금액·이름 없이 건수와 날짜만 말해요.")} /></div>
    {error && <div className="td-err mt-8" role="alert">{error}</div>}
  </div>;
}

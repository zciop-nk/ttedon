"use client";
// 한 번 말하고 글로 받는 마이크 단추 (온보딩 · 말로 등록하기).
// 누를 때만 마이크를 켜고, 끝나거나 화면을 떠나면 바로 꺼요. 들은 말은 부모가 입력칸에 넣어 사용자가 확인해요.
// 서버 인식(POST /api/voice/transcribe)이 있으면 그걸 쓰고, 없으면 처음부터 브라우저 음성 인식으로 들어요. 둘 다 없으면 글로 안내해요.
import { useEffect, useRef, useState } from "react";
import { TdIcon } from "@/components/td/icon";
import { ApiError, wave } from "@/lib/api";
import { listenOnce, recognitionCtor } from "@/lib/browser-voice";
import { useEars } from "@/lib/use-ears";
import { BROWSER_EARS, MAX_RECORD_S, NO_EARS, SWITCH_EARS, TRANSCRIPT_NOTE, clock, formatFromMime, micErrorMessage, pickRecordingFormat, recognitionErrorMessage, recordingBlocker, sttErrorMessage, transcriptOutcome } from "@/lib/voice";
import { sttFailureAction } from "@/lib/voice-agent";

export type MicState = "idle" | "asking" | "listening" | "thinking";
type Props = { onText: (text: string) => void; onState?: (s: MicState, note: string, seconds: number) => void; disabled?: boolean; big?: boolean };

export function MicInput({ onText, onState, disabled, big }: Props) {
  const [state, setState] = useState<MicState>("idle");
  const [note, setNote] = useState("");
  const [sec, setSec] = useState(0);
  const rec = useRef<MediaRecorder | null>(null), stream = useRef<MediaStream | null>(null), abort = useRef<AbortController | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null), gone = useRef(false), done = useRef<AbortController | null>(null), cb = useRef(onState), ears = useEars();
  useEffect(() => { cb.current = onState; }, [onState]);
  useEffect(() => { cb.current?.(state, note, sec); }, [state, note, sec]);
  const release = () => { if (timer.current) clearInterval(timer.current); timer.current = null; stream.current?.getTracks().forEach((t) => t.stop()); stream.current = null; };
  useEffect(() => { gone.current = false; return () => { gone.current = true; abort.current?.abort(); if (rec.current?.state === "recording") rec.current.stop(); release(); }; }, []);
  const stopWith = (n: string) => { release(); setState("idle"); setNote(n); };

  const tick = (onMax: () => void) => {
    const t0 = Date.now();
    timer.current = setInterval(() => { const n = (Date.now() - t0) / 1000; setSec(n); if (n >= MAX_RECORD_S) onMax(); }, 250);
  };

  async function browser() {
    setState("listening"); setNote(BROWSER_EARS);
    abort.current = new AbortController(); done.current = new AbortController();
    tick(() => done.current?.abort());
    try {
      const t = await listenOnce({ signal: abort.current.signal, done: done.current.signal, onInterim: (x) => { if (!gone.current) setNote(`“${x}”`); } });
      if (gone.current) return;
      if (t) { onText(t); stopWith("들은 말이에요. 틀린 곳은 고친 뒤 보내 주세요."); } else stopWith("말소리를 듣지 못했어요. 다시 누르거나 글로 적어 주세요.");
    } catch (e) {
      if (!gone.current) stopWith(recognitionErrorMessage(e instanceof Error ? e.message : ""));
    }
  }
  async function start() {
    if (state === "listening") { if (rec.current?.state === "recording") rec.current.stop(); else done.current?.abort(); return; }
    if (state !== "idle") return;
    setNote(""); setSec(0);
    if (ears.current === "browser") return void browser();
    if (ears.current === "text") return stopWith(NO_EARS);
    const blocker = recordingBlocker({ secure: window.isSecureContext, hasMedia: !!navigator.mediaDevices?.getUserMedia, hasRecorder: typeof MediaRecorder !== "undefined" });
    const fmt = blocker ? null : pickRecordingFormat((m) => MediaRecorder.isTypeSupported(m));
    if (!fmt) { if (!blocker && recognitionCtor()) return void browser(); return stopWith(blocker ?? "이 브라우저에서는 녹음할 수 없어요. 글로 적어 주세요."); }
    setState("asking");
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (gone.current) { s.getTracks().forEach((t) => t.stop()); return; }
      stream.current = s;
      const r = new MediaRecorder(s, { mimeType: fmt.mime }), chunks: Blob[] = [];
      rec.current = r;
      r.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
      r.onstop = async () => {
        release(); if (gone.current) return;
        const f = formatFromMime(r.mimeType, fmt), blob = new Blob(chunks, { type: f.type });
        if (!blob.size) return stopWith(TRANSCRIPT_NOTE.empty);
        setState("thinking");
        try {
          const out = transcriptOutcome(await wave.transcribe(blob, `voice.${f.ext}`));
          if (gone.current) return;
          if (out.kind === "real") { onText(out.text); return stopWith("들은 말이에요. 틀린 곳은 고친 뒤 보내 주세요."); }
          if (out.kind !== "empty" && recognitionCtor()) { ears.current = "browser"; return stopWith(SWITCH_EARS); }
          stopWith(TRANSCRIPT_NOTE[out.kind]);
        } catch (e) {
          if (gone.current) return;
          if (sttFailureAction(e instanceof ApiError ? e.status : null, 0, !!recognitionCtor()) === "browser") { ears.current = "browser"; return stopWith(SWITCH_EARS); }
          stopWith(sttErrorMessage(e));
        }
      };
      r.start(); setState("listening");
      tick(() => { if (r.state === "recording") r.stop(); });
    } catch (e) { stopWith(micErrorMessage(e)); }
  }
  const on = state === "listening";
  return <>
    <button type="button" className={`mic ${big ? "big" : "ib"} ${on ? "on" : ""}`} disabled={disabled || state === "asking" || state === "thinking"} aria-pressed={on}
      aria-label={on ? "다 말했어요" : "음성으로 말하기"} onClick={start}><TdIcon name={on ? "check" : "mic"} /></button>
    {!onState && (on || state !== "idle" || note) && <p className="mic-note" role="status">{on ? note || `듣고 있어요 ${clock(sec)} · 다 말했으면 한 번 더 눌러 주세요` : state === "asking" ? "마이크를 켜도 될지 묻고 있어요" : state === "thinking" ? "들은 말을 글로 옮기고 있어요" : note}</p>}
  </>;
}

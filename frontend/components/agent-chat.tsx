"use client";
// V3 에이전트 대화 (v1.5). POST /api/agent/chat — 서버는 읽기 도구만 쓰고, 바꾸는 요청은 확인 카드(pending_confirmation)로만 돌려줘요.
// 확인 카드를 실행하는 API는 없어서 이 화면은 절대 대신 실행하지 않고, 직접 할 수 있는 화면으로만 안내해요.
// 외부 발송·결제는 서버가 막아요(blocked). 오늘 브리핑 듣기: POST /api/voice/briefing (키가 없으면 대본 + 짧은 무음).
// 음성으로 말하기: 마이크 녹음 → POST /api/voice/transcribe → 들은 말을 입력칸에서 확인·수정 → 직접 보내기(channel voice) → 답변 읽어 주기.
// 서버에 음성 인식이 없으면 녹음하지 않고 처음부터 브라우저 음성 인식으로 들어요(lib/use-ears).
// 키가 없을 때(stub) 서버가 주는 "안녕하세요"·무음은 인식·재생 성공으로 쓰지 않아요(lib/voice.ts).
// 대화 내용은 서버에 남지 않아요. 이 탭에만 잠깐 남기고(lib/chat-log), 로그아웃하면 지워요.
// 첫 화면(/)과 /agent가 같이 써요. intro는 떼돈이 먼저 건네는 말, passId는 지금 보던 이용권이에요.
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ProductShell } from "@/components/product-shell";
import { TdIcon } from "@/components/td/icon";
import { ChatCards } from "@/components/chat-cards";
import { DelegationConfirm } from "@/components/delegation-confirm";
import { RowLink } from "@/components/td/flow";
import { moodOf, nextAsks } from "@/lib/chat-cards";
import { Chip, Face, Guard, MOOD } from "@/components/td/ui";
import { ApiError, errorMessage, wave, type VoiceBriefing } from "@/lib/api";
import { listenOnce, recognitionCtor } from "@/lib/browser-voice";
import { useEars } from "@/lib/use-ears";
import { clearChat, loadChat, saveChat, type ChatTurn } from "@/lib/chat-log";
import { BROWSER_EARS, MAX_RECORD_S, NO_EARS, SPEECH_NOTE, SWITCH_EARS, TRANSCRIPT_NOTE, clock, formatFromMime, micErrorMessage, pickRecordingFormat, recognitionErrorMessage, recordingBlocker,
  speechOutcome, sttErrorMessage, transcriptOutcome, type RecordingFormat } from "@/lib/voice";
import { BLOCK_LABEL, audioSrc, confirmationScreen } from "@/lib/agent";
import { SaidCard } from "@/components/said-card";
import { VoiceConversation } from "@/components/voice-conversation";
import { playSpeech, stopSpeech } from "@/lib/voice-play";
import { playClip, unlockAudio } from "@/lib/voice-output";
import type { PlaybackHandle } from "@/lib/voice-stream";
import { briefFace, sttFailureAction, turnFace } from "@/lib/voice-agent";
import { friendlyDates } from "@/lib/copy";

type Turn = ChatTurn;
type Rec = "idle" | "asking" | "recording" | "transcribing";
// 서버가 실제로 답하는 질문만 권해요.
const SUGGEST = ["새 알림 있어?", "빌려준 돈은?"];

type Props = { current: string; title?: string; intro: ReactNode; passId?: string; about?: string; first?: string; suggest?: string[];
  /** 첫 화면처럼 읽을 것이 먼저인 곳에서는 입력칸을 누르거나 대화를 시작할 때만 추천 줄을 펼쳐요. */ quiet?: boolean };
export function AgentChat({ current, title, intro, passId, about, first, suggest = SUGGEST, quiet = false }: Props) {
  const [touched, setTouched] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [restored, setRestored] = useState(0); // 이 탭에서 앞서 나눈 대화 수
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const seq = useRef(0);
  const asked = useRef(false);
  const end = useRef<HTMLDivElement>(null);
  // 브리핑 듣기
  const [brief, setBrief] = useState<VoiceBriefing | null>(null);
  const [voice, setVoice] = useState<"idle" | "loading" | "playing" | "error">("idle");
  const [voiceErr, setVoiceErr] = useState("");
  const audio = useRef<PlaybackHandle | null>(null);
  // 음성으로 말하기
  const [rec, setRec] = useState<Rec>("idle");
  const [recNote, setRecNote] = useState<{ text: string; tone: "info" | "warn" | "error" } | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [fromVoice, setFromVoice] = useState(false);
  const ears = useEars();
  const [heard, setHeard] = useState<string | null>(null); // 브라우저 음성 인식으로 듣는 중이면 지금까지 들은 말
  const hearing = useRef<{ done: AbortController; cancel: AbortController } | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chunks = useRef<Blob[]>([]);
  const cancelled = useRef(false);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const composer = useRef<HTMLDivElement>(null);
  const chat = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = composer.current, log = chat.current;
    if (!box || !log) return;
    const size = () => {
      const height = box.getBoundingClientRect().height;
      log.style.paddingBottom = (height + 16) + "px";
      log.style.setProperty("--input-space", (height + 96) + "px");
    };
    const observer = new ResizeObserver(size);
    observer.observe(box);
    size();
    return () => observer.disconnect();
  }, []);
  const inputRef = useRef<HTMLInputElement>(null);
  const [talk, setTalk] = useState(false); // 음성 5단계 연속 대화 패널
  function release() {
    if (timer.current) { clearInterval(timer.current); timer.current = null; }
    stream.current?.getTracks().forEach((t) => t.stop()); stream.current = null;
  }
  // 화면을 떠날 때(언마운트) 마이크·녹음·브라우저 음성 재생까지 모두 멈춘다
  useEffect(() => () => { audio.current?.stop(); audio.current = null; cancelled.current = true; stopSpeech(); hearing.current?.cancel.abort(); if (recorder.current?.state === "recording") recorder.current.stop(); release(); }, []);
  // 첫 렌더 뒤에 앞 대화를 불러와요(서버 렌더와 어긋나지 않게).
  useEffect(() => {
    const t = setTimeout(() => {
      const old = loadChat();
      if (old.length) { seq.current = Math.max(...old.map((x) => x.id)); setTurns((now) => now.length ? now : old); setRestored(old.length); }
      if (first && !asked.current) { asked.current = true; void ask(first); }
    }, 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => { if (turns.length) saveChat(turns); if (turns.length > restored) end.current?.scrollIntoView({ block: "end" }); }, [turns, restored]);
  function forget() { stopAll(); clearChat(); setTurns([]); setRestored(0); }

  async function ask(raw: string, viaVoice = false) {
    const message = raw.trim();
    if (!message || lock.current) return;
    if (viaVoice) unlockAudio(); // 답을 소리로 읽을 거라 보내기를 누른 순간에 연다
    lock.current = true; setBusy(true); setText(""); setFromVoice(false); setRecNote(null);
    const id = ++seq.current;
    setTurns((t) => [...t, { id, me: message, voice: viaVoice }]);
    try {
      const reply = await wave.chat(message.slice(0, 2000), viaVoice ? "voice" : "text", passId);
      setTurns((t) => t.map((x) => x.id === id ? { ...x, reply } : x));
      if (viaVoice && reply.reply) void speakReply(id, friendlyDates(reply.reply));
    } catch (e) {
      setTurns((t) => t.map((x) => x.id === id ? { ...x, error: errorMessage(e) } : x));
    } finally { lock.current = false; setBusy(false); }
  }
  const patchTurn = (id: number, p: Partial<Turn>) => setTurns((all) => all.map((x) => x.id === id ? { ...x, ...p } : x));
  // 재생 중인 소리는 하나만: 브리핑이든 답변이든 새로 틀기 전에 앞의 것을 멈춰요.
  function stopAll() {
    audio.current?.stop(); audio.current = null; stopSpeech();
    setVoice((v) => v === "playing" ? "idle" : v);
    setTurns((all) => all.some((x) => x.speech === "playing") ? all.map((x) => x.speech === "playing" ? { ...x, speech: undefined } : x) : all);
  }
  function stop() { stopAll(); setVoice("idle"); }
  async function speakReply(id: number, script: string) {
    stopAll();
    patchTurn(id, { speech: "loading", speechNote: undefined });
    const out = await playSpeech(script, undefined, () => patchTurn(id, { speech: "playing" }));
    patchTurn(id, { speech: undefined, speechNote: out.note ?? (out.engine === "browser" ? "이 기기의 한국어 목소리로 읽었어요(브라우저 음성)." : undefined) });
  }
  async function listen() {
    unlockAudio(); // 누른 순간에 바로 소리를 연다(iOS)
    if (voice === "loading") return;
    if (voice === "playing") return stop();
    stopAll();
    setVoice("loading"); setVoiceErr("");
    try {
      const b = await wave.voiceBriefing();
      setBrief(b);
      // 키가 없을 때의 짧은 무음은 "읽는 중"으로 보이지 않게 틀지 않아요.
      const src = speechOutcome(b).kind === "real" ? audioSrc(b.audio_content_type, b.audio_base64) : null;
      if (!src) { setVoice("idle"); return; }
      const a = playClip(src);
      audio.current = a;
      void a.started.then(() => { if (audio.current === a) setVoice("playing"); }, () => {});
      await a.promise;
      if (audio.current === a) { audio.current = null; setVoice("idle"); }
    } catch (e) {
      audio.current = null;
      setVoice("error"); setVoiceErr(e instanceof DOMException ? "브라우저가 재생을 막았어요. 다시 눌러 주세요." : errorMessage(e));
    }
  }

  function tick(onMax: () => void) {
    setElapsed(0);
    const started = Date.now();
    timer.current = setInterval(() => {
      const sec = (Date.now() - started) / 1000;
      setElapsed(sec);
      if (sec >= MAX_RECORD_S) onMax();
    }, 250);
  }
  function gotText(t: string) {
    setText(t.slice(0, 2000)); setFromVoice(true);
    setRecNote({ text: "들은 말이에요. 틀린 곳은 고친 뒤 보내기를 눌러 주세요.", tone: "info" });
    setTimeout(() => inputRef.current?.focus(), 0);
  }
  async function hearInBrowser() {
    stopAll();
    const h = { done: new AbortController(), cancel: new AbortController() };
    hearing.current = h; setHeard(""); setRec("recording");
    tick(() => h.done.abort());
    try {
      const t = await listenOnce({ signal: h.cancel.signal, done: h.done.signal, onInterim: setHeard });
      if (h.cancel.signal.aborted) setRecNote({ text: "듣기를 취소했어요.", tone: "info" });
      else if (t) gotText(t);
      else setRecNote({ text: TRANSCRIPT_NOTE.empty, tone: "warn" });
    } catch (e) {
      setRecNote({ text: recognitionErrorMessage(e instanceof Error ? e.message : ""), tone: "error" });
    } finally { hearing.current = null; release(); setHeard(null); setRec("idle"); }
  }
  async function startRec() {
    if (rec !== "idle" || busy) return;
    setRecNote(null);
    if (ears.current === "browser") return void hearInBrowser();
    if (ears.current === "text") return setRecNote({ text: NO_EARS, tone: "warn" });
    const blocker = recordingBlocker({ secure: window.isSecureContext, hasMedia: !!navigator.mediaDevices?.getUserMedia,
      hasRecorder: typeof MediaRecorder !== "undefined" });
    const fmt: RecordingFormat | null = blocker ? null : pickRecordingFormat((m) => MediaRecorder.isTypeSupported(m));
    if (blocker || !fmt) { setRecNote({ text: blocker ?? "이 브라우저에서는 녹음을 읽을 수 없어요. 글로 적어 주세요.", tone: "warn" }); return; }
    stopAll();
    setRec("asking");
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.current = s;
      const r = new MediaRecorder(s, { mimeType: fmt.mime });
      recorder.current = r; chunks.current = []; cancelled.current = false;
      r.ondataavailable = (ev) => { if (ev.data.size) chunks.current.push(ev.data); };
      r.onstop = () => { release(); void upload(formatFromMime(r.mimeType, fmt)); };
      r.start();
      setRec("recording");
      tick(() => { if (r.state === "recording") r.stop(); });
    } catch (e) {
      release(); setRec("idle");
      setRecNote({ text: micErrorMessage(e), tone: "error" });
    }
  }
  function stopRec(cancel = false) {
    if (hearing.current) return (cancel ? hearing.current.cancel : hearing.current.done).abort();
    cancelled.current = cancel;
    if (recorder.current?.state === "recording") recorder.current.stop(); else { release(); setRec("idle"); }
  }
  async function upload(fmt: RecordingFormat) {
    recorder.current = null;
    if (cancelled.current) { setRec("idle"); setRecNote({ text: "녹음을 취소했어요.", tone: "info" }); return; }
    const blob = new Blob(chunks.current, { type: fmt.type }); chunks.current = [];
    if (!blob.size) { setRec("idle"); setRecNote({ text: TRANSCRIPT_NOTE.empty, tone: "warn" }); return; }
    setRec("transcribing");
    try {
      const out = transcriptOutcome(await wave.transcribe(blob, `voice.${fmt.ext}`));
      if (out.kind === "real") gotText(out.text);
      else setRecNote({ text: TRANSCRIPT_NOTE[out.kind], tone: "warn" });
    } catch (e) {
      if (sttFailureAction(e instanceof ApiError ? e.status : null, 0, !!recognitionCtor()) === "browser") { ears.current = "browser"; setRecNote({ text: SWITCH_EARS, tone: "info" }); }
      else setRecNote({ text: sttErrorMessage(e), tone: "error" });
    } finally { setRec("idle"); }
  }

  const listenBtn = <button type="button" className="ib" aria-label={voice === "playing" ? "브리핑 멈추기" : "오늘 브리핑 듣기"} disabled={voice === "loading"} onClick={listen}>
    <TdIcon name={voice === "playing" ? "pause" : "volume"} /></button>;
  return <ProductShell current={current} title={title} action={listenBtn}>
    {intro}
    {turns.length > 0 && <div className="chat-day"><span>{restored ? "앞서 나눈 대화" : "지금 나눈 대화"}</span><button type="button" onClick={forget}>대화 지우기</button></div>}
    <div className="chat" ref={chat}>
      {(brief || voice !== "idle") && <div className="botrow"><span className="av"><Face k={briefFace(voice)} /></span><div className="msg bot">
        <b style={{ display: "block", marginBottom: 4 }}>오늘 브리핑{voice === "playing" ? " · 읽는 중" : voice === "loading" ? " · 만드는 중" : ""}</b>
        {voice === "loading" && !brief ? "브리핑을 만들고 있어요." : brief?.script}
        {brief && voice !== "loading" && (() => { const k = speechOutcome(brief).kind;
          return k === "real" ? null : <span className="cap" role="status" style={{ display: "block", marginTop: 6 }}>{SPEECH_NOTE[k]}</span>; })()}
        {voiceErr && <span className="cap" role="alert" style={{ display: "block", marginTop: 6, color: "var(--red)" }}>{voiceErr}</span>}
        {voice === "playing" && <button type="button" className="btn xs sec mt-8" onClick={stop}>멈추기</button>}
      </div></div>}
      {turns.map((t) => <div key={t.id} style={{ display: "contents" }}>
        <div className="msg me">{t.voice && <span style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12, fontWeight: 700, opacity: .85, marginBottom: 2 }}>
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" /></svg>음성으로 말함</span>}{t.me}</div>
        <div className="botrow"><span className="av"><Face k={t.speech ? turnFace({ speech: t.speech }) : MOOD[moodOf(t.reply, t.error)]} /></span><div className="msg bot">
          {!t.reply && !t.error && <span role="status" className="thinking">내 약속을 살펴보고 있어요</span>}
          {/(양도|양수|넘겨받|명의\s*변경|회원권.*넘기)/.test(t.me) && !/(영업|사업|운영자)/.test(t.me) &&
            <RowLink href="/transfers" title="이용권 양도 조건 확인하기" sub="어느 쪽인지부터 하나씩 물어볼게요" />}
          {t.error && <span role="alert">{t.error}</span>}
          {t.reply && <><div className="answer">{friendlyDates(t.reply.reply).split("\n").map((line, i) =>
              <div key={i} className={/^(근거|출처|다음 행동|기한|금액)\s*[:：]/.test(line) ? "fact" : undefined}>
                {line.split(/(\d[\d,]*원|\d{1,2}월\s*\d{1,2}일|\d{4}-\d{2}-\d{2})/g).map((part, j) =>
                  j % 2 ? <strong key={j}>{part}</strong> : part)}
              </div>)}</div>
            <ChatCards reply={t.reply} />
            {t.reply.reply && <span style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8 }}>
              {t.speech === "playing"
                ? <button type="button" className="btn xs sec" onClick={stop} aria-label="답변 읽기 멈추기"><TdIcon name="pause" /> 멈추기</button>
                : <button type="button" className="btn xs sec" disabled={t.speech === "loading"} aria-label="답변 듣기" onClick={() => speakReply(t.id, friendlyDates(t.reply!.reply))}>
                  <TdIcon name="volume" /> {t.speech === "loading" ? "소리 만드는 중…" : "듣기"}</button>}
              {t.speech === "playing" && <span className="cap" role="status">읽는 중</span>}
            </span>}
            {t.speechNote && <span className="cap" role="status" style={{ display: "block", marginTop: 6 }}>{t.speechNote}</span>}
            {t.reply.blocked && <Guard tone="amber" icon="lock">{BLOCK_LABEL[t.reply.blocked.reason] ?? "이 요청은 실행하지 않아요"}. {t.reply.blocked.detail}</Guard>}
            {t.reply.pending_confirmation && !t.dismissed && (() => {
              const c = t.reply.pending_confirmation, go = confirmationScreen(c.action);
              const isDelegate = c.action === "delegate_task";
              return <div className="rcard mt-12" role="group" aria-label="확인 카드">
                <div className="row" style={{ gap: 6 }}><Chip tone={t.saved ? "forest" : "amber"} sm>{t.saved ? "기록했어요" : "아직 바꾸지 않았어요"}</Chip></div>
                {!t.saved && <p className="sub mt-8">{c.summary}</p>}
                <SaidCard action={c.action} said={t.me} onSaved={() => setTurns((all) => all.map((x) => x.id === t.id ? { ...x, saved: true } : x))} />
                {!t.saved && <p className="cap mt-8">{isDelegate
                  ? "확인을 누르면 맡긴 일로 저장해요. 실제 전화·발송은 하지 않아요."
                  : "제가 대신 바꾸지 않아요. 직접 화면에서 확인하고 정해 주세요."} 이 카드는 {new Date(c.expires_at).toLocaleTimeString("ko-KR", { timeZone: "Asia/Seoul", hour: "numeric", minute: "2-digit" })}까지 유효해요.</p>}
                {isDelegate && <DelegationConfirm card={c} />}
                {!t.saved && <div className="ra mt-12" style={{ display: "flex", gap: 8 }}>
                  {go && <Link className="btn sm sec" href={go.href}>{go.label}</Link>}
                  <button type="button" className="btn sm sec" onClick={() => setTurns((all) => all.map((x) => x.id === t.id ? { ...x, dismissed: true } : x))}>그만두기</button>
                </div>}</div>;
            })()}
            {t.reply.pending_confirmation && t.dismissed && <span className="cap" style={{ display: "block", marginTop: 6 }}>그만뒀어요. 아무것도 바꾸지 않았어요.</span>}
          </>}
        </div></div>
      </div>)}
      <div ref={end} style={{ scrollMarginBottom: "var(--input-space, 240px)" }} />
    </div>
    <div className="composer" ref={composer}>
      {talk && <VoiceConversation onClose={() => setTalk(false)} onTurn={(me, reply) => { stopAll(); const id = ++seq.current; setTurns((t) => [...t, { id, me, voice: true, reply }]); }} />}
      {about && <p className="about"><TdIcon name="ticket" />{about} 이야기를 하고 있어요</p>}
      {!talk && (!quiet || touched || turns.length > 0) && <div className="sugg"><button type="button" className="talk" disabled={busy || rec !== "idle"} onClick={() => { stopAll(); setTalk(true); }}><TdIcon name="mic" />말로 대화하기</button>
        <Link className="clip-link" href="/agent/attach"><TdIcon name="clip" />사진·계약서</Link>
        {(turns.length ? nextAsks(turns.at(-1)?.reply?.intent) : suggest).map((q) => <button key={q} type="button" disabled={busy} onClick={() => ask(q)}>{q}</button>)}</div>}
      {(rec !== "idle" || recNote || busy) && <p className="cap" role={recNote?.tone === "error" ? "alert" : "status"} aria-live="polite"
        style={{ margin: "0 4px 8px", color: recNote?.tone === "error" && rec === "idle" ? "var(--red)" : undefined }}>
        {rec === "asking" ? "마이크 권한을 묻고 있어요. 브라우저 창에서 허용을 눌러 주세요."
          : heard !== null ? heard ? `“${heard}”` : BROWSER_EARS
          : rec === "recording" ? `녹음 중 ${clock(elapsed)} / ${clock(MAX_RECORD_S)} · 다 말했으면 '다 말했어요'를 눌러 주세요.`
          : rec === "transcribing" ? "들은 말을 글자로 바꾸고 있어요…"
          : busy ? "답변을 만들고 있어요…" : recNote?.text}</p>}
      {rec === "recording" ? <div className="box" role="group" aria-label={heard !== null ? "듣는 중" : "녹음 중"}>
        <span style={{ flex: 1, fontSize: 15.5, fontWeight: 700, color: "var(--red)" }}>● {heard !== null ? "듣는 중" : "녹음 중"} {clock(elapsed)}</span>
        <button type="button" className="ib" aria-label={heard !== null ? "듣기 취소" : "녹음 취소"} onClick={() => stopRec(true)}><TdIcon name="x" /></button>
        <button type="button" className="send" aria-label="다 말했어요" onClick={() => stopRec()}><TdIcon name="check" /></button>
      </div> : <form className="box say" onSubmit={(e) => { e.preventDefault(); ask(text, fromVoice); }}>
        <span className="pal" aria-hidden="true"><Face k={MOOD[busy ? "think" : text ? "listen" : "wait"]} /></span>
        <input ref={inputRef} placeholder="떼돈에게 편하게 말해 주세요" maxLength={2000} value={text} disabled={busy || rec !== "idle"} aria-label="메시지" onFocus={() => setTouched(true)}
          onChange={(e) => { setText(e.target.value); if (!e.target.value) setFromVoice(false); }} />
        <button type="button" className="ib" aria-label="음성으로 말하기" disabled={busy || rec !== "idle" || talk} onClick={startRec}
          ><TdIcon name="mic" /></button>
        <button type="submit" className="send" aria-label="보내기" disabled={busy || rec !== "idle" || !text.trim()}><TdIcon name="send" /></button>
      </form>}
    </div>
  </ProductShell>;
}

"use client";
// 음성 5단계 연속 대화 (V5-01~06·08~14). 기술 선정(V5-07): 턴 기반 STT→Agent→TTS 자동 루프.
// Realtime은 키·비용 승인 후 후보로 남기고(docs/voice/VOICE_COMPARISON.md), 이 루프가 실패 시 복구 경로이기도 해요.
// - 마이크는 '대화 시작'을 누른 동안만. 끝내기·오류 시 트랙 정지·분석기·재생기를 모두 정리(마이크 해제)
// - 발화 감지(VAD)로 말 시작·끝을 잡고, 답을 읽는 중에 말을 시작하면 재생·스트림을 멈춰요(끼어들기)
// - 서버가 스트리밍(F04)을 지원하면 문장 델타로 받아 문장별 음성 청크를 큐로 순서대로 재생하고,
//   끊기면 after=N으로 이어받아요. 지원하지 않으면 기존 /api/agent/chat으로 내려가요.
// - 끼어들기·'말 끊기' 시 재생 중 소리를 멈추고 남은 청크는 폐기, 서버에도 취소를 알려요.
// - 승인·발송은 음성으로 하지 않아요. 바꾸는 요청은 서버가 확인 카드만 돌려주고 실행 API가 없어요
// - 화면 한도 5분·20턴·1분 무응답, 서버 한도(세션·서비스 전체)는 따로 강제 → 429면 끝내요
import { useEffect, useRef, useState } from "react";
import { VoiceAvatar } from "@/components/voice-avatar";
import { API_BASE, ApiError, errorMessage, wave, type AgentReply, type VoiceCapabilities } from "@/lib/api";
import { audioSrc } from "@/lib/agent";
import { recognitionCtor, savedBrowserVoice } from "@/lib/browser-voice";
import { characterVoice, playSpeech, stopSpeech } from "@/lib/voice-play";
import { allClipUrls, clipUrls } from "@/lib/voice-lines";
import { Listener, isIOS, isStopOnly, saveTalkOver, separateEcho, talkOverDefault } from "@/lib/voice-listen";
import { clipReady, duck, playClip, preloadClips, resumeAudio, setAudioSession, unlockAudio } from "@/lib/voice-output";
import { afterReply } from "@/lib/voice-avatar";
import { AudioChunkQueue, StreamError, cancelVoiceStream, consumeVoiceStream, streamSupported,
  type StreamDoneEvent } from "@/lib/voice-stream";

import { encodeWavPcm16, formatFromMime, micErrorMessage, pickRecordingFormat, recordingBlocker, transcriptOutcome, TRANSCRIPT_NOTE, type RecordingFormat } from "@/lib/voice";
import { contextual, DEFAULT_VAD, LIMIT_NOTE, MAX_CONSECUTIVE_ERRORS, VOICE_STATE_LABEL, conversationError, conversationLimit, restoreListeningAfterPlayback, rmsOf, sttFailureAction, vadInit, vadStep,
  type AgentVoiceState, type VadState } from "@/lib/voice-agent";

type Props = { onTurn: (me: string, reply: AgentReply) => void; onClose: () => void };
type Ui = { state: (s: AgentVoiceState) => void; note: (n: string) => void; heard: (t: string) => void; partial: (t: string) => void; emotion: (e: string | null) => void; saying: (t: string) => void; engine: (e: "character" | "device") => void; ended: () => void; turn: (me: string, reply: AgentReply) => void };

const WAITING: readonly AgentVoiceState[] = ["understanding", "thinking", "searching"];
const ECHO_TAIL_MS = 800; // 소리가 끝난 뒤에도 인식기가 메아리를 늦게 돌려주는 시간
const QUIET_NOTE_MS = 15_000;
/** 걸린 시간을 브라우저 성능 기록에 남긴다(측정용. 말한 내용은 담지 않는다). */
const mark = (name: string, start: number) => { try { performance.measure(`td-voice:${name}`, { start, end: performance.now() }); } catch { /* 구형 브라우저 */ } };

// 마이크·분석기·녹음기·재생·스트림을 한곳에서 관리하는 엔진 (화면 렌더와 분리)
class ConversationEngine {
  private voice: string | null = null;
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private tick: ReturnType<typeof setInterval> | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private fmt: RecordingFormat | null = null;
  private vad: VadState = vadInit(0);
  private listener: Listener | null = null;
  private talkOver = true; // 말하는 중에도 듣기
  private gen = 0; // 답 하나마다 번호. 끊긴 답이 뒤늦게 상태를 바꾸지 못하게 한다
  private asking = "";
  private said: string[] = []; // 이번 답에서 소리로 읽은 문장(자기 목소리 거르기)
  private quietAt = 0; // 마지막 소리가 끝난 때
  private mixed = false; // 지금 듣는 말에 떼돈 소리가 섞였을 수 있음
  private quietNoted = false;
  private askedAt = 0;
  private heardSound = false;
  private playBlocked = false;
  private emotions = new Map<number, string>();
  private paused = false;
  private queue: AudioChunkQueue | null = null;
  private queueIdle: (() => void) | null = null;
  private streamAbort: AbortController | null = null;
  private streamId: string | null = null;
  private pcm: Float32Array[] = [];
  private partialAt = 0;
  private partialBusy = false;
  private partialOff = false;
  private busy = false;
  private pendingTurn: { blob: Blob; fmt: RecordingFormat } | null = null; // 끼어들기 발화가 재생 중에 끝났을 때 이어서 처리
  private startedAt = 0;
  private lastActivity = 0;
  private turns = 0;
  private errors = 0;
  private discard = false;
  private intentAbort = false; // 말 끊기·끝내기로 끊은 것과 네트워크 오류를 구분한다
  private phase: AgentVoiceState = "idle";
  private mode: "server" | "browser" = "server";
  private history: { me: string; reply: string }[] = []; // 이번 대화 문맥 (기억과 분리, 서버에 저장 안 함)
  constructor(private ui: Ui) {}

  private set(s: AgentVoiceState) {
    this.phase = s; this.ui.state(s);
    if (this.mode !== "browser" || !this.listener) return;
    if (s === "idle" || (!this.talkOver && (s === "speaking" || WAITING.includes(s)))) this.listener.stop();
    else this.listener.start();
  }
  /** 잠깐 보여 줄 얼굴. 그동안에도 듣고 있다. */
  private flash(s: AgentVoiceState, next: AgentVoiceState, ms: number) {
    this.set(s); setTimeout(() => { if (this.phase === s) this.set(next); }, ms);
  }
  private isIdle() { return this.phase === "idle"; }

  private getQueue(): AudioChunkQueue {
    if (!this.queue) {
      this.queue = new AudioChunkQueue((src) => playClip(src), {
        onStart: (i) => {
          if (!this.heardSound) { this.heardSound = true; mark("first-audio", this.askedAt); }
          if (i >= 0 && !this.emotions.has(-2)) { this.emotions.set(-2, ""); mark("first-answer-audio", this.askedAt); }
          this.ui.emotion(this.emotions.get(i) ?? null); this.set("speaking");
        },
        onPlayed: (i) => { if (i < 0 && !this.queue?.queued && this.phase === "speaking") this.set("searching"); }, // 먼저 한 말이 끝났는데 답이 아직이면
        onFailed: (_, e) => { if (e instanceof DOMException && e.name === "NotAllowedError") this.playBlocked = true; },
        onIdle: () => { const f = this.queueIdle; this.queueIdle = null; f?.(); } });
    }
    return this.queue;
  }

  /** 마이크 트랙을 실제로 정지한다 (세션 종료 후 마이크 해제). */
  private releaseMic() {
    if (this.recorder?.state === "recording") { this.discard = true; try { this.recorder.stop(); } catch { /* ignore */ } }
    this.recorder = null; this.chunks = []; this.pcm = [];
    this.stream?.getTracks().forEach((t) => { try { t.stop(); } catch { /* ignore */ } });
    this.stream = null;
    this.fmt = null;
  }

  /** 스트리밍 응답을 멈추고 남은 청크를 폐기한다. 서버에도 취소를 알린다. */
  private interruptStream() {
    this.intentAbort = true; this.gen += 1;
    this.queue?.interrupt();
    const f = this.queueIdle; this.queueIdle = null; f?.();
    this.streamAbort?.abort(); this.streamAbort = null;
    const sid = this.streamId; this.streamId = null;
    if (sid) void cancelVoiceStream(API_BASE, sid);
  }

  cleanup() {
    stopSpeech();
    this.interruptStream();
    this.listener?.stop(); this.listener = null;
    if (this.tick) clearInterval(this.tick);
    this.tick = null;
    this.releaseMic();
    this.closeMeter();
    this.queue?.dispose(); this.queue = null;
   
    this.busy = false;
    this.pendingTurn = null;
  }

  private cleanupServerAudio() {
    if (this.tick) clearInterval(this.tick);
    this.tick = null;
    this.releaseMic();
    this.closeMeter();
    this.queue?.dispose(); this.queue = null;
    this.interruptStream();
    stopSpeech();
   
  }

  end(message?: string) {
    this.mode = "server"; this.cleanup(); this.set("idle"); this.ui.heard(""); this.ui.partial(""); this.ui.saying(""); this.ui.ended(); setAudioSession("auto"); if (message) this.ui.note(message);
  }

  /** 정해 둔 말의 파일을 미리 받아 둔다. 대화 중에는 다 받은 것만 쓴다. */
  async warmClips() {
    this.voice = await characterVoice();
    if (this.voice) await preloadClips(allClipUrls(this.voice));
  }

  /** 이 문장을 미리 만든 소리로 틀 수 있으면 그 파일 주소. */
  private clipFor(text: string): string | null {
    const srcs = clipUrls(this.voice, text);
    return srcs?.length === 1 && clipReady(srcs[0]) ? srcs[0] : null;
  }

  /** 브라우저 음성 인식으로 계속 듣는다. 말하는 중에도 들어서 끼어들면 바로 멈춘다(자기 목소리는 거른다). */
  async startBrowser(talkOver: boolean): Promise<boolean> {
    if (!recognitionCtor()) { this.ui.note("이 브라우저는 음성 인식을 지원하지 않아요. 글로 물어봐 주세요."); return false; }
    this.mode = "browser"; this.talkOver = talkOver; this.intentAbort = false;
    this.startedAt = this.lastActivity = Date.now(); this.turns = 0; this.errors = 0;
    return this.openEars();
  }

  private async openEars(): Promise<boolean> {
    const phone = /Android/.test(navigator.userAgent) || isIOS(navigator.userAgent, navigator.maxTouchPoints);
    if (this.talkOver && !phone && navigator.mediaDevices?.getUserMedia) {
      // 컴퓨터에서는 메아리를 지운 마이크로 끼어드는 소리를 먼저 알아챈다. 휴대폰은 마이크를 둘이 못 써서 인식기만 쓴다
      try { this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
      catch (e) { if (e instanceof DOMException && e.name === "NotAllowedError") { this.end(micErrorMessage(e)); return false; } }
      if (this.mode !== "browser") { this.releaseMic(); return false; } // 허락을 기다리는 사이에 끝냄
      if (this.stream) this.meterMic(this.stream);
    }
    setAudioSession("play-and-record");
    this.listener = new Listener({ onText: (t) => this.onText(t), onUtterance: (t) => this.onUtterance(t), onFatal: (c) => this.onEarsFailed(c) }, this.stream?.getAudioTracks()[0] ?? null);
    let vad = vadInit(performance.now()), lowered = 0;
    const buf = this.analyser ? new Float32Array(new ArrayBuffer(this.analyser.fftSize * 4)) : null;
    this.tick = setInterval(() => {
      const limit = conversationLimit(this.startedAt, this.turns, this.lastActivity, Date.now());
      if (this.phase === "speaking" || WAITING.includes(this.phase)) this.lastActivity = Date.now();
      else if (limit) return this.end(LIMIT_NOTE[limit]);
      else if (!this.quietNoted && Date.now() - this.lastActivity > QUIET_NOTE_MS) { this.quietNoted = true; this.ui.note("아직 듣고 있어요. \"남은 이용권 알려 줘\"처럼 말해 보세요."); }
      if (!buf || !this.analyser) return;
      this.analyser.getFloatTimeDomainData(buf);
      const [next, ev] = vadStep(vad, rmsOf(buf), performance.now(), DEFAULT_VAD, this.phase === "speaking"); vad = next;
      if (ev === "speech_start" && this.phase === "speaking") { duck(true); lowered = Date.now(); } // 말소리 같으면 먼저 줄이고, 글자로 확인되면 멈춘다
      if (lowered && (this.phase !== "speaking" || Date.now() - lowered > 1200)) { duck(false); lowered = 0; }
    }, buf ? 50 : 1000);
    this.flash("welcome", "listening", 900);
    return true;
  }

  private onEarsFailed(code: string) {
    this.end(code === "not-allowed" || code === "service-not-allowed" ? "마이크 권한이 없어요. 브라우저 설정에서 마이크와 음성 인식을 허용해 주세요."
      : code === "network" ? "음성 인식 서버에 닿지 못했어요. 연결을 확인하고 다시 시작해 주세요."
      : "음성 인식이 멈췄어요. 다시 시작하거나 글로 물어봐 주세요.");
  }

  private onText(raw: string) {
    let text = raw;
    if (this.phase === "speaking" || Date.now() - this.quietAt < ECHO_TAIL_MS) {
      this.mixed = true;
      const mine = separateEcho(raw, this.said);
      if (!mine.barge) return; // 떼돈 자신의 소리
      text = mine.text;
    } else if (this.mixed) text = separateEcho(raw, this.said).text || raw;
    this.lastActivity = Date.now(); this.quietNoted = false;
    if (this.phase === "speaking") {
      const t = performance.now();
      this.interruptStream(); stopSpeech(); mark("barge-in-stop", t);
      this.flash("interrupted", "hearing", 700);
    } else if (!WAITING.includes(this.phase) && this.phase !== "interrupted" && this.phase !== "hearing") this.set("hearing");
    this.ui.partial(text);
  }

  private onUtterance(raw: string) {
    const text = this.mixed ? separateEcho(raw, this.said).text : raw;
    this.mixed = false; this.ui.partial("");
    if (this.isIdle() || this.phase === "speaking") return;
    if (!text || isStopOnly(text)) { if (!WAITING.includes(this.phase)) this.set("listening"); return; }
    this.lastActivity = Date.now();
    // 답을 만드는 사이에 말을 덧붙였으면 앞말과 합쳐 다시 묻는다
    const question = WAITING.includes(this.phase) && this.asking ? `${this.asking} ${text}` : text;
    this.interruptStream(); void this.answer(question);
  }

  /** 다른 앱으로 갔을 때. 듣기·말하기를 멈추되 대화 맥락은 남긴다. */
  pause() {
    if (this.isIdle() || this.paused) return;
    this.paused = true;
    this.interruptStream(); stopSpeech(); this.listener?.stop(); this.listener = null;
    if (this.tick) clearInterval(this.tick);
    this.tick = null; this.releaseMic(); this.closeMeter();
    this.ui.partial(""); this.ui.note("화면을 벗어나 잠시 멈췄어요. 돌아오면 이어서 들을게요.");
  }
  async resume() {
    if (!this.paused || this.isIdle()) return;
    this.paused = false; this.lastActivity = Date.now();
    await resumeAudio();
    if (this.isIdle()) return;
    const ok = this.mode === "browser" ? await this.openEars() : await this.openMic();
    if (ok) this.ui.note("");
  }

  private async answer(text: string, again = false) {
    const my = ++this.gen; const alive = () => my === this.gen;
    this.intentAbort = false; this.asking = text; this.askedAt = performance.now();
    this.said = []; this.emotions.clear(); this.heardSound = false; this.playBlocked = false;
    this.ui.heard(text); this.ui.saying(""); this.ui.emotion(null); this.ui.note("");
    this.flash("understanding", "thinking", 350);
    try {
      if (streamSupported()) {
        const outcome = await this.answerStreaming(text, alive);
        if (outcome !== "fallback") return;
      }
      if (alive()) await this.answerPlain(text, alive);
    } catch (e) {
      // 말 끊기·끝내기로 직접 끊은 스트림의 AbortError는 연결 오류가 아니에요(안내·재시도 없음)
      if (!alive() || this.intentAbort || this.isIdle()) return;
      const status = e instanceof StreamError ? e.status : e instanceof ApiError ? e.status : null;
      const { note, retry } = conversationError(status);
      this.errors += 1;
      if (!retry || this.errors > MAX_CONSECUTIVE_ERRORS) return this.end(note);
      this.set("relief");
      // 연결만 끊긴 거면 다시 말하게 하지 않고 같은 질문을 한 번 더 보낸다(읽기 질문이라 두 번 가도 바뀌는 게 없다)
      if (status === null && !again) { this.ui.note("연결이 잠시 끊겼어요. 같은 질문을 다시 보내고 있어요.");
        setTimeout(() => { if (alive() && this.phase === "relief") void this.answer(text, true); }, 1200); return; }
      this.ui.note(note);
      setTimeout(() => { if (alive() && this.phase === "relief") this.set("listening"); }, 900);
    }
  }

  /** 다 읽은 뒤: 확인할 일이면 확인 얼굴, 아니면 잠깐 표정을 보이고 다시 듣는다. */
  private settle(reply: AgentReply, emotion?: string | null) {
    this.quietAt = Date.now(); this.lastActivity = Date.now(); this.quietNoted = false;
    if (this.mixed) { this.mixed = false; this.listener?.reset(); } // 메아리만 듣던 인식기를 비운다
    const face = afterReply(reply, emotion);
    if (face === "check") this.set("check");
    else if (face) this.flash(face, "listening", 1200);
    else this.set("listening");
  }

  /** 기존 비스트리밍 경로(스트림 미지원 브라우저·서버 구버전 fallback). */
  private async answerPlain(text: string, alive: () => boolean) {
    const reply = await wave.chat(contextual(this.history, text), "voice");
    if (!alive()) return;
    this.recordTurn(text, reply);
    if (!reply.reply || this.isIdle()) return;
    await this.readAloud(reply, alive);
  }

  /** 문장별 소리를 못 받은 답을 한 번에 읽는다. 어떤 목소리로 읽는지 화면에 그대로 알린다. */
  private async readAloud(reply: AgentReply, alive: () => boolean) {
    this.said = [reply.reply];
    const out = await playSpeech(reply.reply, reply.pending_confirmation || reply.blocked ? "careful" : "calm",
      (by) => { if (alive()) { this.ui.engine(by === "browser" ? "device" : "character"); this.set("speaking"); } });
    if (!alive() || this.isIdle()) return;
    if (out.note) this.ui.note(out.note);
    if (this.stream || this.mode === "browser") this.settle(reply);
  }

  private recordTurn(text: string, reply: AgentReply) {
    this.ui.turn(text, reply); this.turns += 1; this.errors = 0; this.lastActivity = Date.now();
    this.history = [...this.history, { me: text, reply: reply.reply ?? "" }].slice(-3);
  }

  private waitQueueIdle(signal: AbortSignal): Promise<void> {
    const q = this.getQueue();
    if (q.idle) return Promise.resolve();
    return new Promise<void>((resolve) => {
      let settled = false;
      const done = () => { if (!settled) { settled = true; resolve(); } };
      this.queueIdle = done;
      signal.addEventListener("abort", done, { once: true });
    });
  }

  /** 스트리밍: 문장 델타 + 문장별 오디오 청크 큐 재생. "streamed" | "fallback"(비스트리밍으로). */
  private async answerStreaming(text: string, alive: () => boolean): Promise<"streamed" | "fallback"> {
    const ac = new AbortController(); this.streamAbort = ac;
    this.queue?.dispose(); this.queue = null; // 앞 답의 순번·남은 소리를 이어받지 않는다
    const queue = this.getQueue();
    let gotAudio = false, lastEmotion: string | null = null;
    let doneEv: StreamDoneEvent | null = null;
    let replySoFar = "", serverSpeaks = false;
    try {
      const result = await consumeVoiceStream({
        baseUrl: API_BASE, message: contextual(this.history, text), channel: "voice", signal: ac.signal,
        onEvent: (ev) => {
          if (!alive()) return; // 끊긴 답의 늦은 글·소리는 버린다
          if (ev.event === "start") { this.streamId = ev.stream_id; serverSpeaks = ev.tts; }
          else if (ev.event === "text") {
            if (!replySoFar) mark("first-text", this.askedAt);
            replySoFar = `${replySoFar} ${ev.text}`.trim(); this.said.push(ev.text, ev.spoken ?? "");
            if (ev.emotion) { this.emotions.set(ev.index, ev.emotion); lastEmotion = ev.emotion; }
            this.ui.saying(replySoFar);
            // 정해 둔 말은 서버 소리를 기다리지 않고 바로. 서버가 말하지 못할 때는 목소리가 섞이지 않게 readAloud에 맡긴다
            const clip = serverSpeaks ? this.clipFor(ev.text) : null;
            if (clip && queue.enqueue(ev.index, clip)) { gotAudio = true; this.ui.engine("character"); }
          }
          else if (ev.event === "audio") {
            if (ev.provider === "stub" || !ev.audio_base64) return; // stub 무음은 재생하지 않는다
            const src = (ev.filler && this.clipFor(ev.spoken ?? "")) || audioSrc(ev.content_type, ev.audio_base64);
            if (ev.filler) { this.said.push(ev.spoken ?? ""); this.emotions.set(ev.index, ev.emotion ?? "progress"); }
            if (src && queue.enqueue(ev.index, src) && !ev.filler) { gotAudio = true; this.ui.engine("character"); }
          } else if (ev.event === "done") { doneEv = ev; }
        },
      });
      if (!alive() || result.aborted || ac.signal.aborted || (!this.stream && this.mode === "server") || this.isIdle()) return "streamed";
      if (result.errorEvent) {
        const ev = result.errorEvent;
        if (ev.status === 404 || ev.code === "stream_not_found" || ev.code === "invalid_message" || ev.code === "stream_incomplete") return "fallback";
        throw new StreamError(String(ev.code || "").includes("budget") ? 429 : 502, { error: ev.code, detail: ev.detail, retry_after_s: ev.retry_after_s });
      }
      if (!doneEv) return "fallback";
      const done = doneEv as StreamDoneEvent;
      const reply: AgentReply = {
        reply: done.reply ?? replySoFar,
        intent: done.intent ?? "overview",
        pending_confirmation: (done.pending_confirmation as AgentReply["pending_confirmation"]) ?? null,
        blocked: (done.blocked as AgentReply["blocked"]) ?? null,
        budget: (done.budget as AgentReply["budget"]) ?? { requests_used: 0, requests_limit: 0 },
      };
      this.ui.heard(text);
      this.recordTurn(text, reply);
      if (!reply.reply) { this.set("listening"); return "streamed"; }
      await this.waitQueueIdle(ac.signal); // 먼저 한 말도 다 끝나야 다음 소리를 낸다
      if (!alive() || this.isIdle() || (!this.stream && this.mode === "server")) return "streamed"; // 끼어들기·새 발화 상태를 덮지 않는다
      if (gotAudio) {
        if (this.playBlocked) this.ui.note("브라우저가 소리를 막았어요. 끝내기 뒤 다시 시작을 눌러 주세요.");
        else if (done.tts_failed) this.ui.note("일부 문장은 소리로 읽지 못했어요. 글로 확인해 주세요.");
        if (this.playBlocked || restoreListeningAfterPlayback({ phase: this.phase, intentAbort: this.intentAbort })) this.settle(reply, lastEmotion);
        return "streamed";
      }
      // 서버 TTS가 없거나(stub) 실패한 턴: 글은 이미 받았으니 기기 목소리로 읽고, 그렇다고 알린다
      await this.readAloud(reply, alive);
      return "streamed";
    } finally {
      if (this.streamAbort === ac) this.streamAbort = null;
    }
  }

  /** 말하는 중 끼어들기·'말 끊기': 재생을 멈추고 남은 청크를 폐기한다. */
  interrupt() {
    const wasStreaming = !!this.streamAbort || this.phase === "speaking" || WAITING.includes(this.phase);
    this.interruptStream();
    stopSpeech();
    if (wasStreaming && (this.stream || this.mode === "browser")) { this.quietAt = this.lastActivity = Date.now(); this.mixed = false; this.listener?.reset(); this.flash("interrupted", "listening", 500); }
  }

  async start(): Promise<boolean> {
    const blocker = recordingBlocker({ secure: window.isSecureContext, hasMedia: !!navigator.mediaDevices?.getUserMedia, hasRecorder: typeof MediaRecorder !== "undefined" });
    const fmt = blocker ? null : pickRecordingFormat((m) => MediaRecorder.isTypeSupported(m));
    if (blocker || !fmt) { this.ui.note(blocker ?? "이 브라우저의 녹음 형식은 아직 못 읽어요."); return false; }
    this.fmt = fmt; this.startedAt = this.lastActivity = Date.now(); this.turns = 0; this.errors = 0;
    return this.openMic();
  }

  private meterMic(stream: MediaStream) {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    this.ctx = new Ctx();
    this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 1024;
    this.ctx.createMediaStreamSource(stream).connect(this.analyser);
  }
  private closeMeter() { void this.ctx?.close().catch(() => {}); this.ctx = null; this.analyser = null; }

  private async openMic(): Promise<boolean> {
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      setAudioSession("play-and-record");
      this.meterMic(this.stream);
      this.fmt ??= pickRecordingFormat((m) => MediaRecorder.isTypeSupported(m));
      this.vad = vadInit(performance.now());
      this.pcm = []; this.partialAt = 0; this.partialBusy = false; this.partialOff = false; this.intentAbort = false;
      const buf = new Float32Array(new ArrayBuffer(this.analyser!.fftSize * 4));
      this.tick = setInterval(() => this.onTick(buf), 50);
      this.set("listening");
      return true;
    } catch (e) { this.end(micErrorMessage(e)); return false; }
  }

  private onTick(buf: Float32Array<ArrayBuffer>) {
    if (!this.analyser) return;
    const limit = conversationLimit(this.startedAt, this.turns, this.lastActivity, Date.now());
    if (limit) return this.end(LIMIT_NOTE[limit]);
    this.analyser.getFloatTimeDomainData(buf);
    if (this.phase === "hearing" && this.recorder?.state === "recording") {
      this.pcm.push(new Float32Array(buf));
      if (performance.now() - this.partialAt >= 700) void this.sendPartial();
    }
    const playing = this.phase === "speaking";
    const [next, ev] = vadStep(this.vad, rmsOf(buf), performance.now(), DEFAULT_VAD, playing);
    this.vad = next;
    if (!ev) return;
    if (ev === "speech_start") {
      if (WAITING.includes(this.phase)) return; // 답을 만드는 중에는 새 발화를 받지 않아요
      if (playing) { this.interruptStream(); stopSpeech(); } // 끼어들기: 읽기·남은 청크를 멈춰요
      this.lastActivity = Date.now();
      this.beginRecording(); this.set("hearing");
    } else if (ev === "speech_too_short") {
      if (this.recorder?.state === "recording") { this.discard = true; this.recorder.stop(); }
      this.pcm = [];
      if (this.phase === "hearing") this.set("listening");
    } else if (this.recorder?.state === "recording") {
      this.discard = false; this.recorder.stop(); // speech_end · speech_max → 보내기
    }
  }

  private beginRecording() {
    if (!this.stream || !this.fmt || this.recorder?.state === "recording") return;
    const base = this.fmt;
    const rec = new MediaRecorder(this.stream, { mimeType: base.mime });
    this.recorder = rec; this.chunks = []; this.discard = false; this.pcm = []; this.partialAt = performance.now();
    rec.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
    rec.onstop = () => {
      const fmt = formatFromMime(rec.mimeType, base); const blob = new Blob(this.chunks, { type: fmt.type }); this.chunks = [];
      if (!this.discard && blob.size && this.stream) void this.turn(blob, fmt);
    };
    rec.start();
  }

  /** 발화 중 최근 8초 PCM을 로컬 STT로 보내 부분 전사 텍스트를 보여 준다 (로컬일 때만). */
  private async sendPartial() {
    if (this.partialOff || this.partialBusy || !this.pcm.length || this.mode !== "server") return;
    this.partialAt = performance.now(); this.partialBusy = true;
    const buffers = this.pcm; this.pcm = [];
    try {
      const total = buffers.reduce((n, b) => n + b.length, 0);
      const merged = new Float32Array(total); let off = 0;
      for (const b of buffers) { merged.set(b, off); off += b.length; }
      const rate = this.ctx?.sampleRate ?? 16000;
      const max = Math.floor(rate * 8);
      const part = merged.length > max ? merged.slice(merged.length - max) : merged;
      if (part.length < Math.floor(rate * 0.3)) return;
      const res = await wave.transcribePartial(encodeWavPcm16(part, rate), "partial.wav");
      if (this.phase === "hearing" && res.provider === "local" && res.transcript) this.ui.partial(res.transcript.slice(0, 120));
    } catch (e) {
      // 부분 인식은 덤이에요: 미지원(422)·세션/한도 오류면 이번 세션에서 끄고 기존 발화 단위 전사만 쓴다
      if (e instanceof ApiError && (e.status === 422 || e.status === 403 || e.status === 404 || e.status === 429 || e.status === 503)) this.partialOff = true;
    } finally { this.partialBusy = false; }
  }

  private async turn(blob: Blob, fmt: RecordingFormat) {
    if (this.busy) { this.pendingTurn = { blob, fmt }; return; } // 재생 중 끼어들기 발화 → 끝나고 처리
    this.busy = true; this.set("understanding");
    try {
      const out = transcriptOutcome(await wave.transcribe(blob, `voice.${fmt.ext}`));
      if (this.isIdle()) return; // 전사하는 동안 대화를 끝냈으면 답을 시작하지 않는다
      if (out.kind !== "real") { // 키 없는 시험 모드의 가짜 전사는 대화로 쓰지 않아요
        if (out.kind === "no_key" || out.kind === "fallback") {
          if (recognitionCtor()) { // 서버 STT가 없으면 브라우저 음성 인식으로 이어 가요
            this.cleanupServerAudio(); this.ui.note("서버 음성 인식이 없어 브라우저 음성 인식으로 바꿨어요(음성이 브라우저 서버로 전송될 수 있어요).");
            void this.startBrowser(talkOverDefault()); return;
          }
          return this.end(TRANSCRIPT_NOTE[out.kind]);
        }
        this.set("listening"); this.ui.note(TRANSCRIPT_NOTE[out.kind]); return;
      }
      await this.answer(out.text);
    } catch (e) {
      const status = e instanceof DOMException ? null : e instanceof ApiError ? e.status : null;
      const { note, retry } = conversationError(status);
      this.errors += 1;
      if (sttFailureAction(status, this.errors, !!recognitionCtor()) === "browser") {
        // 서버 STT 실패(502 재시도 2회 뒤·503) → 브라우저 음성 인식(Web Speech)으로 전환
        this.cleanupServerAudio();
        this.ui.note("서버 음성 인식이 안 돼 브라우저 음성 인식으로 바꿨어요(음성이 브라우저 서버로 전송될 수 있어요).");
        void this.startBrowser(talkOverDefault()); return;
      }
      if (!retry || this.errors > MAX_CONSECUTIVE_ERRORS) return this.end(e instanceof ApiError || e instanceof DOMException ? note : errorMessage(e));
      this.ui.note(note); this.set("relief");
      setTimeout(() => { if (this.stream && this.phase === "relief") this.set("listening"); }, 900);
    } finally {
      this.busy = false;
      const next = this.pendingTurn; this.pendingTurn = null;
      if (next && this.stream && !this.isIdle()) void this.turn(next.blob, next.fmt);
    }
  }
}

export function VoiceConversation({ onTurn, onClose }: Props) {
  const [state, setState] = useState<AgentVoiceState>("idle");
  const [active, setActive] = useState(false);
  const [note, setNote] = useState("");
  const [heard, setHeard] = useState("");
  const [partial, setPartial] = useState("");
  const [saying, setSaying] = useState("");
  const [emotion, setEmotion] = useState<string | null>(null);
  const [voiced, setVoiced] = useState<"character" | "device" | null>(null);
  const [caps, setCaps] = useState<VoiceCapabilities | null>(null);
  const [label, setLabel] = useState("");
  const [talkOver, setTalkOver] = useState(true);
  const [ears, setEars] = useState<"server" | "browser">("server");
  const engine = useRef<ConversationEngine | null>(null);
  const turnRef = useRef(onTurn);
  useEffect(() => { turnRef.current = onTurn; }, [onTurn]);
  useEffect(() => {
    // 누르기 전에 미리 알아 둔다. 누른 뒤에 기다리면 iOS가 마이크·소리를 막을 수 있다
    const abort = new AbortController();
    const t = setTimeout(() => setTalkOver(talkOverDefault()), 0);
    wave.voiceCapabilities(abort.signal).then(setCaps).catch(() => {});
    wave.voicePrefs(abort.signal).then((p) => setLabel(p.voices.find((v) => v.voice_id === p.voice)?.label ?? "")).catch(() => {});
    // 화면 이탈(언마운트·pagehide) 시 마이크 트랙·스트림·음성 재생을 모두 멈춘다
    const onPageHide = () => { const e = engine.current; engine.current = null; e?.end("화면을 떠나 대화를 멈췄어요."); };
    const onVisible = () => { if (document.hidden) engine.current?.pause(); else void engine.current?.resume(); };
    window.addEventListener("pagehide", onPageHide);
    document.addEventListener("visibilitychange", onVisible);
    return () => { clearTimeout(t); abort.abort(); window.removeEventListener("pagehide", onPageHide); document.removeEventListener("visibilitychange", onVisible); engine.current?.cleanup(); };
  }, []);

  async function start() {
    unlockAudio(); // 누른 순간에 바로 소리를 연다(iOS)
    setNote(""); setHeard(""); setPartial(""); setSaying(""); setVoiced(null);
    engine.current?.cleanup();
    const e = new ConversationEngine({ state: setState, note: setNote, heard: setHeard, partial: setPartial, emotion: setEmotion, saying: setSaying, engine: setVoiced,
      ended: () => setActive(false), turn: (me, reply) => turnRef.current(me, reply) });
    engine.current = e;
    void e.warmClips();
    // 서버가 들을 수 없으면 실패를 겪지 않고 처음부터 브라우저 인식으로 듣는다
    const browser = savedBrowserVoice().pref === "browser" || (caps !== null && !caps.server_stt && !!recognitionCtor());
    setEars(browser ? "browser" : "server");
    const ok = browser ? await e.startBrowser(talkOver) : await e.start();
    if (ok) setActive(true);
  }
  const end = (message?: string) => { engine.current?.end(message); engine.current = null; setPartial(""); };
  const pickTalkOver = (on: boolean) => { setTalkOver(on); saveTalkOver(on); };
  const busy = state === "speaking" || WAITING.includes(state);

  return <div className="card tight" role="region" aria-label="떼돈과 연속 대화" style={{ marginBottom: 8, padding: 16 }}>
    <div className="row" style={{ gap: 12, alignItems: "center" }}>
      <VoiceAvatar state={state} emotion={emotion} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <b style={{ fontSize: 15 }}>{active ? <><span style={{ color: "var(--red)" }} aria-hidden="true">● </span>대화 중 · 마이크 켜짐</> : "말로 대화하기"}</b>
        <p className="cap" role="status">{active ? (state === "speaking" && !talkOver && ears === "browser" ? "말하는 중이에요. 멈추려면 말 끊기를 눌러 주세요" : VOICE_STATE_LABEL[state]) : "시작을 누르면 말이 끝날 때마다 알아서 답해요. 승인·발송은 음성으로 하지 않아요."}</p>
        {active && partial ? <p className="cap" style={{ marginTop: 2 }}>듣는 중: {partial}</p>
          : heard && active && <p className="cap" style={{ marginTop: 2 }}>들은 말: {heard}</p>}
      </div>
    </div>
    {active && saying && busy && <p className="sub mt-8" style={{ maxHeight: 96, overflowY: "auto" }}>{saying}</p>}
    {active && voiced && <p className="cap mt-8">{voiced === "character" ? `지금 목소리: ${label || "떼돈"} (AI가 만든 목소리)` : "떼돈 목소리를 만들 수 없어 이 기기 목소리로 읽고 있어요."}</p>}
    {note && <p className="cap mt-8" role="alert">{note}</p>}
    {!active && ears === "browser" || !active && caps && !caps.server_stt ? <>
      <label className="ck mt-8" style={{ minHeight: 44 }}><input type="checkbox" checked={talkOver} onChange={(e) => pickTalkOver(e.target.checked)} />
        <span><b>말하는 중에도 듣기</b><span className="cap" style={{ display: "block" }}>끼어들면 바로 멈춰요. 아이폰에서 소리가 작아지면 꺼 주세요.</span></span></label>
      <p className="cap mt-4">말소리는 브라우저 회사(애플·구글 등)의 음성 인식 서버를 거칠 수 있어요.</p></> : null}
    <div className="btn-row mt-12">
      {active && busy && <button type="button" className="btn sec sm" onClick={() => { unlockAudio(); engine.current?.interrupt(); }}>말 끊기</button>}
      {active ? <button type="button" className="btn pri sm" onClick={() => end("대화를 끝냈어요. 마이크를 껐어요.")}>끝내기</button>
        : <><button type="button" className="btn sec sm" onClick={() => { end(); onClose(); }}>닫기</button>
          <button type="button" className="btn pri sm" onClick={start}>대화 시작</button></>}
    </div>
  </div>;
}

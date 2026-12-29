// 음성 3·4·5단계 화면 로직 (순수 함수 — 브라우저 API 없이 테스트).
// - 캐릭터 표정은 장식이 아니라 Agent 상태와 연결 (V4-07)
// - 연속 대화의 발화 감지(VAD)는 마이크 음량(RMS) 상태 기계 (V5-03)
// - 연속 대화는 시간·턴 상한이 있고, 서버 한도(세션·서비스 전체)는 별도로 강제 (V5-14)

export type AgentVoiceState = "idle" | "welcome" | "listening" | "hearing" | "understanding" | "thinking" | "searching" | "speaking" | "interrupted"
  | "caution" | "check" | "progress" | "success" | "relief" | "error";

// 떼돈 캐릭터 표정 24종(components/td/ui FACE)에서 상태별로 하나씩
export const VOICE_FACE: Record<AgentVoiceState, string> = {
  idle: "E16", // 대기 · 응답 대기
  welcome: "E15", // 인사 · 대화 시작
  listening: "E06", // 궁금 · 듣는 중
  hearing: "E06", // 듣는 얼굴 그대로 (말할 때마다 얼굴이 바뀌면 깜빡여 보인다)
  understanding: "E09", // 고민 · 들은 말 정리
  thinking: "E07", // 집중 · 읽는 중
  searching: "E12", // 탐색 · 찾아보는 중
  interrupted: "E08", // 놀람 · 사용자가 끼어듦
  progress: "E17", // 결심 · 맡은 일 진행 중
  speaking: "E04", // 미소 · 이해했어요
  caution: "E13", // 걱정 · 주의 안내
  check: "E14", // 갸웃 · 다시 확인
  success: "E22", // 환호 · 완료
  relief: "E19", // 안도 · 복구 성공
  error: "E14",
};

export const VOICE_STATE_LABEL: Record<AgentVoiceState, string> = {
  idle: "대화를 시작하면 듣기 시작해요",
  welcome: "반가워요. 편하게 말해 주세요",
  listening: "듣고 있어요. 편하게 말해 주세요",
  hearing: "말소리가 들려요",
  understanding: "들은 말을 정리하고 있어요",
  searching: "내 약속에서 찾아보고 있어요",
  interrupted: "멈췄어요. 말씀하세요",
  progress: "맡은 일을 진행하고 있어요",
  thinking: "생각하는 중이에요. 약속을 살펴보고 있어요",
  speaking: "말하는 중이에요. 말을 시작하면 멈출게요",
  caution: "주의할 일이 있어요",
  check: "카드를 보고 직접 눌러 주세요",
  success: "다 됐어요",
  relief: "다시 이어졌어요",
  error: "문제가 생겼어요",
};

export const expressionFace = (expression: string | null | undefined): string =>
  ({ caution: VOICE_FACE.caution, check: VOICE_FACE.check, success: VOICE_FACE.success, relief: VOICE_FACE.relief } as Record<string, string>)[expression ?? ""] ?? VOICE_FACE.speaking;

// 대화 말풍선·브리핑의 캐릭터 표정: 오류·확인 대기·읽는 중(speaking)·준비 중(loading)을 상태에 맞춘다
export type TurnSpeech = "loading" | "playing" | null | undefined;
export function turnFace(t: { error?: string; pending?: boolean; speech?: TurnSpeech }): string {
  if (t.error) return "E14";
  if (t.speech === "playing") return VOICE_FACE.speaking;
  if (t.speech === "loading") return VOICE_FACE.thinking;
  if (t.pending) return "E09";
  return "E07";
}
export function briefFace(voice: "idle" | "loading" | "playing" | "error"): string {
  if (voice === "loading") return VOICE_FACE.thinking;
  if (voice === "playing") return VOICE_FACE.speaking;
  return "E15";
}

// 재생이 끝난 뒤 'listening'으로 돌아갈지. 끼어들기(barge-in)·끝내기로 새 발화가 상태를
// 가져갔거나(phase !== 'speaking') 이미 끊긴 경우(intentAbort)에는 기존 재생 완료가 상태를 덮어쓰지 않는다.
export function restoreListeningAfterPlayback(s: { phase: AgentVoiceState; intentAbort: boolean }): boolean {
  return !s.intentAbort && s.phase === "speaking";
}

// ── VAD ──────────────────────────────────────────────────────────────
export type VadConfig = {
  startRms: number; // 이 이상이면 말소리 후보
  stopRms: number; // 이 아래가 이어지면 침묵
  startMs: number; // 말소리가 이만큼 이어져야 발화 시작
  silenceMs: number; // 침묵이 이만큼 이어지면 발화 끝
  minSpeechMs: number; // 이보다 짧은 발화는 버림(기침·잡음)
  maxSpeechMs: number; // 한 번 발화 최대 길이(서버 업로드 한도와 맞춤)
};
export const DEFAULT_VAD: VadConfig = { startRms: 0.035, stopRms: 0.02, startMs: 120, silenceMs: 900, minSpeechMs: 400, maxSpeechMs: 30_000 };
// 답을 재생하는 동안은 스피커 소리를 말소리로 착각하지 않게 문턱을 높인다(에코 방지, V5-10)
export const BARGE_IN_FACTOR = 2.2;

export type VadState = { phase: "silence" | "maybe" | "speech"; since: number; lastLoud: number; speechStart: number };
export type VadEvent = "speech_start" | "speech_end" | "speech_too_short" | "speech_max" | null;
export const vadInit = (now: number): VadState => ({ phase: "silence", since: now, lastLoud: 0, speechStart: 0 });

/** 음량 한 번을 넣고 (다음 상태, 사건)을 돌려준다. playing=true면 에코 방지 문턱. */
export function vadStep(s: VadState, rms: number, now: number, cfg: VadConfig = DEFAULT_VAD, playing = false): [VadState, VadEvent] {
  const start = cfg.startRms * (playing ? BARGE_IN_FACTOR : 1);
  const loud = rms >= start;
  const quiet = rms < cfg.stopRms * (playing ? BARGE_IN_FACTOR : 1);
  if (s.phase === "silence") return loud ? [{ ...s, phase: "maybe", since: now, lastLoud: now }, null] : [s, null];
  if (s.phase === "maybe") {
    if (!loud) return [{ ...s, phase: "silence", since: now }, null];
    if (now - s.since >= cfg.startMs) return [{ phase: "speech", since: s.since, lastLoud: now, speechStart: s.since }, "speech_start"];
    return [{ ...s, lastLoud: now }, null];
  }
  // speech
  const next = { ...s, lastLoud: quiet ? s.lastLoud : now };
  if (now - s.speechStart >= cfg.maxSpeechMs) return [vadInit(now), "speech_max"];
  if (quiet && now - next.lastLoud >= cfg.silenceMs) {
    const length = next.lastLoud - s.speechStart;
    return [vadInit(now), length >= cfg.minSpeechMs ? "speech_end" : "speech_too_short"];
  }
  return [next, null];
}

export function rmsOf(samples: Float32Array | number[]): number {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

// ── 연속 대화 한도 (화면 쪽. 서버는 세션·서비스 전체 한도를 따로 강제) ──
export const CONVERSATION_LIMITS = { maxMs: 5 * 60_000, maxTurns: 20, idleEndMs: 60_000 };
export type LimitReason = "time" | "turns" | "idle" | null;
export function conversationLimit(startedAt: number, turns: number, lastActivity: number, now: number): LimitReason {
  if (now - startedAt >= CONVERSATION_LIMITS.maxMs) return "time";
  if (turns >= CONVERSATION_LIMITS.maxTurns) return "turns";
  if (now - lastActivity >= CONVERSATION_LIMITS.idleEndMs) return "idle";
  return null;
}
export const LIMIT_NOTE: Record<Exclude<LimitReason, null>, string> = {
  time: "대화가 5분을 넘어 잠시 쉬어요. 다시 시작하면 이어서 들을게요.",
  turns: "이번 대화에서 20번 주고받았어요. 다시 시작하면 이어서 들을게요.",
  idle: "1분 동안 말이 없어 대화를 마쳤어요.",
};

/** 연속 대화 오류 → 안내와 다음 동작. 503(키 없음)·429(한도)는 턴 기반으로도 못 하니 끝낸다. */
export function conversationError(status: number | null): { note: string; retry: boolean } {
  if (status === 429) return { note: "오늘 음성 사용 한도에 도달했어요. 글로 물어봐 주세요.", retry: false };
  if (status === 503) return { note: "음성 기능이 아직 켜지지 않았어요(서버 키 없음). 글로 물어봐 주세요.", retry: false };
  if (status === 401) return { note: "세션이 끝났어요. 새로고침한 뒤 다시 시작해 주세요.", retry: false };
  if (status === 502) return { note: "음성 처리에 실패했어요. 한 번 더 말해 주세요.", retry: true };
  return { note: "연결이 잠시 끊겼어요. 다시 들을게요.", retry: true };
}
export const MAX_CONSECUTIVE_ERRORS = 2;

/** 서버 STT 실패 뒤 다음 동작. 서버 오류 계약(backend/app/voice/errors.py·docs/api.md)을 따른다:
 *  - 502 stt_failed(예: OpenAI 음성 모델 404): MAX_CONSECUTIVE_ERRORS번까지 재시도, 그래도 실패하면
 *    브라우저 음성 인식(Web Speech)으로 전환 → 브라우저 인식도 없으면 기존 종료 안내
 *  - 503 voice_local_unavailable·voice_not_configured: 바로 브라우저 음성 인식으로 전환(없으면 종료 안내)
 *  - 그 밖(429 한도·401 등): 전환하지 않고 기존 conversationError 규칙대로 */
export type SttFailureAction = "browser" | "continue";
export function sttFailureAction(status: number | null, errors: number, canBrowser: boolean): SttFailureAction {
  if (!canBrowser) return "continue";
  if (status === 503) return "browser";
  if (status === 502 && errors > MAX_CONSECUTIVE_ERRORS) return "browser";
  return "continue";
}

/** 이번 대화의 최근 3턴을 짧게 붙여 이전 질문을 이어받게 해요 (서버 기억에는 저장하지 않음). */
export function contextual(history: { me: string; reply: string }[], text: string): string {
  if (!history.length) return text.slice(0, 2000);
  const ctx = history.map((h) => `이전 질문: ${h.me.slice(0, 120)} / 답: ${h.reply.slice(0, 160)}`).join("\n");
  return `${ctx}\n지금 질문: ${text}`.slice(-2000);
}

// 듣기(STT)를 서버가 할지 브라우저가 할지. 서버에 인식 모델이 없으면(server_stt=false) 녹음해서 보내도 503이라
// 처음부터 브라우저 음성 인식을 써요. 둘 다 없으면 "text"(글로 안내).
import { useEffect, useRef } from "react";
import { wave } from "@/lib/api";
import { browserEnv, pickEngines, savedBrowserVoice, type VoiceEngine } from "@/lib/browser-voice";

export function useEars() {
  const ears = useRef<VoiceEngine>("server"); // 아직 모르면 서버 먼저. 503이면 부르는 쪽이 바꿔요
  useEffect(() => {
    const abort = new AbortController();
    wave.voiceCapabilities(abort.signal).then((c) => { ears.current = pickEngines(browserEnv(false, c.server_stt), savedBrowserVoice().pref).listen; }, () => { /* 모르면 그대로 */ });
    return () => abort.abort();
  }, []);
  return ears;
}

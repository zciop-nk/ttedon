"use client";
// 음성 4단계 능동 안내 카드 (V4-01·03·04·07·09·10·11).
// 동의한 사용자에게만, 아직 말하지 않은 중요한 알림 하나. 자동 재생하지 않고 '들어 보기'를 눌러야 소리가 나요
// (브라우저 자동 재생 제한, 앱이 닫혀 있을 때는 아무것도 재생하지 않음). 들었거나 넘기면 다시 말하지 않아요.
import Link from "next/link";
import { useEffect, useState } from "react";
import { Face } from "@/components/td/ui";
import { wave, type ProactiveVoice } from "@/lib/api";
import { playSpeech, stopSpeech } from "@/lib/voice-play";
import { VOICE_FACE, expressionFace } from "@/lib/voice-agent";

export function ProactiveVoiceCard() {
  const [item, setItem] = useState<ProactiveVoice["item"]>(null);
  const [state, setState] = useState<"idle" | "loading" | "playing">("idle");
  const [note, setNote] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    wave.proactiveVoice(abort.signal).then((r) => setItem(r.item)).catch(() => {});
    return () => { abort.abort(); stopSpeech(); };
  }, []);
  if (!item) return null;
  const it = item;

  async function done() { stopSpeech(); setItem(null); await wave.ackProactive(it.notification_id).catch(() => {}); }
  async function play() {
    if (state === "playing") { stopSpeech(); setState("idle"); return; }
    setState("loading"); setNote("");
    void wave.ackProactive(it.notification_id).catch(() => {});  // 한 번 안내했으면 다시 말하지 않아요
    const out = await playSpeech(it.script, it.style, () => setState("playing"));
    setState("idle");
    if (out.note) setNote(out.note); else if (out.engine === "browser") setNote("이 기기의 한국어 목소리로 읽었어요.");
  }
  return <div className="card tight mt-16" role="region" aria-label="떼돈이 먼저 알려 드려요">
    <div className="row" style={{ gap: 10, alignItems: "center" }}>
      <span style={{ width: 52, height: 52, flex: "none" }}><Face k={state === "loading" ? VOICE_FACE.thinking : expressionFace(it.expression)} /></span>
      <div style={{ flex: 1 }}><b style={{ fontSize: 15 }}>먼저 알려 드릴 일이 있어요</b><p className="sub" style={{ marginTop: 2 }}>{it.script}</p></div>
    </div>
    <div className="btn-row mt-12">
      <button type="button" className="btn ghost sm" onClick={done}>괜찮아요</button>
      <button type="button" className="btn sec sm" disabled={state === "loading"} onClick={play}>{state === "loading" ? "불러오는 중…" : state === "playing" ? "멈추기" : "들어 보기"}</button>
    </div>
    <p className="cap mt-8">{it.privacy === "summary" ? "소리로는 금액·이름 없이 말해요." : "금액과 이름도 소리로 읽어요."} <Link href="/settings">설정에서 끄기</Link></p>
    {note && <p className="cap mt-4" role="status">{note}</p>}
  </div>;
}

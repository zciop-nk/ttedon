"use client";
// 말하는 떼돈. 원화만 쓰고(표정 24종 + 원화의 입을 옮긴 입 모양 9장) 실제로 나가는 소리 크기에 맞춰 입을 움직인다.
// - 소리가 시작되면 입이 움직이고, 끝나거나 끊기면 바로 다문다(재생 시간 어림이 아니라 소리 크기를 읽는다)
// - 그림은 미리 받아 겹쳐 두고 보이기만 바꿔 깜빡이지 않는다. 말할 때만 화면을 갱신한다
// - 모션 줄이기를 켜면 입과 몸을 움직이지 않고 표정만 바꾼다
import { useEffect, useRef } from "react";
import { Face } from "@/components/td/ui";
import { VOICE_FACE, type AgentVoiceState } from "@/lib/voice-agent";
import { mouthFor, mouthSrc, talkFace } from "@/lib/voice-avatar";
import { outputLevel } from "@/lib/voice-output";
import styles from "./voice-avatar.module.css";

type Props = { state: AgentVoiceState; emotion?: string | null; size?: number; level?: () => number };
const OPEN = [0, 1, 2] as const;

export function VoiceAvatar({ state, emotion, size = 72, level = outputLevel }: Props) {
  const box = useRef<HTMLSpanElement>(null);
  const talking = state === "speaking";
  const face = talkFace(emotion);

  useEffect(() => { for (const f of ["E04", "E13", "E03"] as const) for (const n of OPEN) { const i = new Image(); i.src = mouthSrc(f, n); } }, []);
  useEffect(() => {
    const el = box.current;
    if (!talking || !el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0, last = 0, mouth: 0 | 1 | 2 = 0, smooth = 0;
    const draw = (now: number) => {
      frame = requestAnimationFrame(draw);
      if (now - last < 40) return; // 초당 25번이면 충분하다
      last = now;
      const v = level();
      smooth = v > smooth ? v : smooth * 0.55 + v * 0.45; // 여는 건 바로, 닫는 건 조금 부드럽게
      const next = mouthFor(smooth, mouth);
      if (next !== mouth) { mouth = next; el.dataset.mouth = String(next); }
      el.style.setProperty("--lift", `${(-Math.min(smooth, 0.16) * 18).toFixed(2)}px`);
    };
    frame = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(frame); el.dataset.mouth = "0"; el.style.removeProperty("--lift"); };
  }, [talking, face, level]);

  return <span ref={box} className={styles.avatar} data-state={state} data-mouth="0" style={{ width: size, height: size }} aria-hidden="true">
    {talking
      // eslint-disable-next-line @next/next/no-img-element
      ? OPEN.map((n) => <img key={`${face}${n}`} src={mouthSrc(face, n)} data-open={n} alt="" draggable={false} />)
      : <Face key={VOICE_FACE[state]} k={VOICE_FACE[state]} />}
  </span>;
}

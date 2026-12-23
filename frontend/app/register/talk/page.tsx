"use client";
// 말로 등록하기. 말하거나 적은 한 문장에서 찾은 값만 칸에 채우고, 확인·저장은 기존 등록 화면에서 해요.
import { useRouter } from "next/navigation";
import { useState } from "react";
import { MicInput, type MicState } from "@/components/mic-input";
import { ProductShell } from "@/components/product-shell";
import { Lead } from "@/components/td/flow";
import { Face, SCENE } from "@/components/td/ui";
import { handTalk, readTalk } from "@/lib/talk";
import { MAX_RECORD_S, clock } from "@/lib/voice";

const EX = ["하린한테 100만 원 1월 25일까지 빌려줬어", "필라테스 30회권 150만 원에 어제 끊었어"];
export default function Talk() {
  const router = useRouter();
  const [text, setText] = useState("");
  const [mic, setMic] = useState<{ s: MicState; note: string; sec: number }>({ s: "idle", note: "", sec: 0 });
  const [error, setError] = useState("");
  function next() {
    const r = readTalk(text, new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" }));
    if (r.kind === "unknown") { setError("이용권인지 빌려준 돈인지 알아듣지 못했어요. 무엇을 등록할지 조금만 더 말해 주세요."); return; }
    if (!handTalk(r)) { setError("이 브라우저에서는 값을 옮기지 못해요. 직접 입력해 주세요."); return; }
    router.push(r.kind === "loan" ? "/loans/new" : "/register/pass");
  }
  const title = mic.s === "listening" ? "듣고 있어요." : mic.s === "thinking" ? "들은 말을 옮기고 있어요." : mic.s === "asking" ? "마이크를 켜도 될까요?" : text ? "이렇게 들었어요." : "말만 해요. 제가 챙길게요.";
  return <ProductShell current="/register" back="/register" title="말로 등록하기"
    cta={<button type="button" className="btn pri" disabled={!text.trim() || mic.s !== "idle"} onClick={next}>칸에 옮겨서 확인하기</button>}>
    <Lead title={title}>{mic.s === "listening" ? `다 말했으면 한 번 더 눌러 주세요 · ${clock(mic.sec)} / ${clock(MAX_RECORD_S)}` : text ? "틀린 곳은 고쳐 주세요. 말하지 않은 칸은 비워 둘게요." : "이용권이나 빌려준 돈을 한 문장으로 말해 주세요."}</Lead>
    <div className={`talk-stage ${mic.s}`}><Face k={mic.s === "listening" ? SCENE.listen : mic.s === "thinking" ? SCENE.think : mic.s === "asking" ? SCENE.check : text ? SCENE.speak : SCENE.greet} />
      <MicInput big onText={(t) => { setText(t); setError(""); }} onState={(s, note, sec) => setMic({ s, note, sec })} /></div>
    <p className="cap center" role="status">{mic.note || (mic.s === "idle" ? "누를 때만 마이크를 켜요" : "")}</p>
    <div className="field mt-16"><label htmlFor="say">들은 말</label>
      <textarea id="say" className="inp" rows={3} maxLength={300} value={text} disabled={mic.s === "thinking"} placeholder="말하기 어려우면 여기에 적어도 돼요" onChange={(e) => { setText(e.target.value); setError(""); }} /></div>
    {error && <p className="help err mt-8" role="alert">{error}</p>}
    {!text && <><h2 className="lbl-s">이렇게 말해 보세요</h2><div className="picks left">{EX.map((x) => <button type="button" key={x} onClick={() => setText(x)}>{x}</button>)}</div></>}
  </ProductShell>;
}

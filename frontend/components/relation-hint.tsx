"use client";
// 호칭을 찾았을 때만 뜨는 관계 추천. 누르기 전에는 아무것도 저장하지 않아요.
import { useState } from "react";
import { guessRelation, type RelationValue } from "@/lib/relation";

const LABEL: Record<RelationValue, string> = { family: "가족이에요", acquaintance: "지인이에요" };

export function RelationHint({ text, disabled, onPick }: { text: string; disabled?: boolean; onPick: (v: RelationValue) => void }) {
  const [skipped, setSkipped] = useState("");
  const g = guessRelation(text);
  if (!g || g.word === skipped) return null;
  return <div className="guard mt-12" role="status"><div>
    <b>‘{g.word}’라는 말이 있어요. {g.choices.length > 1 ? "가족인가요, 지인인가요?" : "가족인가요?"}</b>
    <div className="btn-row mt-8">
      {g.choices.map((c) => <button key={c} type="button" className="btn sec sm" disabled={disabled} onClick={() => onPick(c)}>{LABEL[c]}</button>)}
      <button type="button" className="btn sec sm" disabled={disabled} onClick={() => setSkipped(g.word)}>{g.choices.length > 1 ? "둘 다 아니에요" : "아니에요"}</button>
    </div></div></div>;
}

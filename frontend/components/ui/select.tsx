"use client";
// 라벨이 따로 있는 폼에서 쓰는 선택 목록. 브라우저 기본 <select>는 펼친 목록에 우리 디자인이 안 먹어서 쓰지 않아요.
import { useState } from "react";
import { Button } from "./basics";
import { Dropdown, Sheet, type Option } from "./interactive";

/** 바깥 `<label htmlFor={id}>`와 짝을 이뤄요. label은 화면 읽기 프로그램이 읽는 이름이에요. */
export function Select({ id, label, value, onChange, options, disabled, className = "" }: {
  id: string; label: string; value: string; onChange: (v: string) => void;
  options: readonly (string | Option)[]; disabled?: boolean; className?: string;
}) {
  return <div className={`sj td-dd ${className}`.trim()}>
    <Dropdown id={id} bare label={label} value={value} onChange={onChange} disabled={disabled}
      options={options.map((o) => typeof o === "string" ? { value: o, label: o } : o)} />
  </div>;
}

/** 브라우저 기본 확인창 대신 쓰는 확인 시트. text의 첫 줄은 제목, '· '로 시작하는 줄은 목록이 돼요. */
export function ConfirmSheet({ text, confirmLabel, cancelLabel = "그대로 두기", onConfirm, onClose }: {
  /** null이면 닫힌 상태 */ text: string | null; confirmLabel: string; cancelLabel?: string; onConfirm: () => void; onClose: () => void;
}) {
  // 닫히는 동안 글자가 먼저 사라지지 않게 마지막 문구를 들고 있어요.
  const [last, setLast] = useState(text ?? "");
  if (text !== null && text !== last) setLast(text);
  const [title, ...lines] = last.split("\n").filter(Boolean);
  return <Sheet open={text !== null} title={title} onClose={onClose}
    footer={<><Button variant="outline" onClick={onClose}>{cancelLabel}</Button><Button onClick={onConfirm}>{confirmLabel}</Button></>}>
    <div className="td"><ul className="confirm-lines">{lines.map((l) => <li key={l}>{l.replace(/^·\s*/, "")}</li>)}</ul></div>
  </Sheet>;
}

// 말로 등록하기: 말한 문장에서 확실한 값만 골라 등록 칸에 채워요. 못 찾은 값은 비워 둬요(추측 금지).
// 저장은 항상 사용자가 칸을 확인한 뒤 기존 등록 API로 해요.
import { emptyForm, type PassForm } from "./pass-form.ts";

export type LoanTalkForm = { who: string; amount: string; due: string; interest: "none_explicit" | "unknown"; basis: string };
export type Talk = { kind: "loan"; loan: LoanTalkForm; found: string[] } | { kind: "pass"; pass: PassForm; found: string[] } | { kind: "unknown" };

const HAN: Record<string, number> = { 일: 1, 이: 2, 삼: 3, 사: 4, 오: 5, 육: 6, 칠: 7, 팔: 8, 구: 9 };
/** "삼십" "백오십" "2백" → 숫자. 천 단위까지만. */
function small(s: string): number | null {
  if (/^\d+$/.test(s)) return Number(s);
  let total = 0, n = 0, seen = false;
  for (const m of s.matchAll(/\d+|./g)) {
    const c = m[0], unit = { 십: 10, 백: 100, 천: 1000 }[c];
    if (unit) { total += (n || 1) * unit; n = 0; seen = true; }
    else if (/^\d+$/.test(c)) { n = Number(c); seen = true; } else if (HAN[c]) { n = HAN[c]; seen = true; } else return null;
  }
  return seen ? total + n : null;
}
/** 문장 속 첫 금액(원). "240만 원" "1,500,000원" "백만원" "1억 2천만 원" */
export function wonIn(text: string): number | null {
  const s = text.replace(/,/g, "");
  const big = s.match(/(?:([\d일이삼사오육칠팔구십백천]+)\s*억\s*)?([\d일이삼사오육칠팔구십백천]+)\s*만\s*(?:([\d일이삼사오육칠팔구십백천]+)\s*)?원?/);
  if (big) { const [, eok, man, rest] = big, a = eok ? small(eok) : 0, b = small(man), c = rest ? small(rest) : 0; if (a != null && b != null && c != null) return a * 1e8 + b * 1e4 + c; }
  const bare = s.match(/(\d{4,})\s*원/) ?? s.match(/(?:^|\s)만\s*원/);
  return bare ? (bare[1] ? Number(bare[1]) : 10000) : null;
}
const iso = (y: number, m: number, d: number) => { const t = new Date(Date.UTC(y, m - 1, d)); return t.getUTCMonth() === m - 1 && t.getUTCDate() === d ? t.toISOString().slice(0, 10) : null; };
/** 문장 속 첫 날짜. 연도가 없으면 future에 따라 앞으로 올 날 또는 지난 날로 읽어요. today는 YYYY-MM-DD. */
export function dateIn(text: string, today: string, future = true): string | null {
  const [y, m, d] = today.split("-").map(Number), shift = (n: number) => new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
  const full = text.match(/(\d{4})\s*[년.\-/]\s*(\d{1,2})\s*[월.\-/]\s*(\d{1,2})/);
  if (full) return iso(+full[1], +full[2], +full[3]);
  const md = text.match(/(내년|작년)?\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일/);
  if (md) {
    if (md[1]) return iso(y + (md[1] === "내년" ? 1 : -1), +md[2], +md[3]);
    const here = iso(y, +md[2], +md[3]);
    if (!here) return null;
    return future ? (here >= today ? here : iso(y + 1, +md[2], +md[3])) : (here <= today ? here : iso(y - 1, +md[2], +md[3]));
  }
  if (/그저께|그제/.test(text)) return shift(-2);
  if (/어제/.test(text)) return shift(-1);
  if (/오늘/.test(text)) return shift(0);
  if (/모레/.test(text)) return shift(2);
  if (/내일/.test(text)) return shift(1);
  return null;
}

/** 카톡 글에서 금액·갚는 날. 서로 다른 값이 둘 이상이면 어느 것인지 모르니 비워 둬요. */
export function readChat(raw: string, today: string): { amount: string; due: string } {
  const lines = raw.split(/[\n.!?]+/), only = <T,>(xs: (T | null)[]) => { const s = new Set(xs.filter((x): x is T => x != null)); return s.size === 1 ? [...s][0] : null; };
  const won = only(lines.map(wonIn)), due = only(lines.filter((l) => /까지|갚|돌려/.test(l)).map((l) => dateIn(l, today)));
  return { amount: won ? String(won) : "", due: due ?? "" };
}

export function readTalk(raw: string, today: string): Talk {
  const text = raw.trim().replace(/\s+/g, " ");
  if (!text) return { kind: "unknown" };
  const won = wonIn(text), found: string[] = [];
  if (/빌려\s*(줬|준|주었|줌)|꿔\s*(줬|준|주었)/.test(text)) {
    const who = text.match(/([가-힣A-Za-z0-9]+(?:\s[A-Za-z가-힣])?)\s*(?:한테|에게|께)/)?.[1]?.trim() ?? "";
    const due = dateIn(text.match(/[^,.]*?(?:까지|갚|받기로)/)?.[0] ?? "", today) ?? "", free = /무이자|이자\s*(없|안)/.test(text);
    if (who) found.push("상대"); if (won) found.push("금액"); if (due) found.push("갚기로 한 날"); if (free) found.push("이자");
    return { kind: "loan", found, loan: { who, amount: won ? String(won) : "", due, interest: free ? "none_explicit" : "unknown", basis: "" } };
  }
  const product = text.match(/(\d+)\s*(회|개월|달)\s*(권|짜리|이용권|회원권|수강권)?/), place = text.match(/^(?:나\s|저\s|어제\s|오늘\s)*([가-힣A-Za-z0-9]*(?:필라테스|헬스장|헬스|요가원|요가|짐|학원|PT|수영장|골프|스튜디오))(?:\s*([가-힣]+점))?/i)
    ?? text.match(/([가-힣A-Za-z0-9]*(?:필라테스|헬스장|헬스|요가원|요가|짐|학원|수영장|골프|스튜디오))(?:\s*([가-힣]+점))?/i);
  if (!product && !place && !/이용권|회원권|수강권|등록해|끊었/.test(text)) return { kind: "unknown" };
  const f = emptyForm();
  if (place) { f.name = place[1]; f.branch = place[2] ?? ""; found.push("업체"); }
  if (product) { const month = product[2] !== "회"; f.product = `${product[1]}${month ? "개월" : "회"} 이용권`; if (!month) f.sessions = product[1]; found.push("상품"); }
  if (won) { f.price = String(won); f.amount = String(won); found.push("금액"); }
  const months = text.match(/(\d+)\s*개월\s*할부/);
  if (months) { f.method = "card_installment"; f.months = months[1]; if (product?.[2] !== "회" && product?.[1] === months[1] && text.match(/개월/g)?.length === 1) { f.product = ""; found.splice(found.indexOf("상품"), 1); } }
  else if (/일시불/.test(text)) f.method = "card_lump_sum"; else if (/현금/.test(text)) f.method = "cash"; else if (/계좌|이체/.test(text)) f.method = "bank_transfer";
  if (f.method) found.push("결제 방식");
  const on = dateIn(text, today, false);
  if (on && /(결제|끊|등록|샀|계약)/.test(text)) { f.signedOn = on; f.paidOn = on; found.push("계약일"); }
  return { kind: "pass", pass: f, found };
}

// 등록 화면으로 넘길 값. 주소에 개인정보를 싣지 않으려고 이 탭 저장소로 한 번만 넘겨요.
const KEY = "td.talk.v1";
export function handTalk(t: Talk) { try { window.sessionStorage.setItem(KEY, JSON.stringify(t)); return true; } catch { return false; } }
export function takeTalk<K extends "loan" | "pass">(kind: K): Extract<Talk, { kind: K }> | null {
  try { const t = JSON.parse(window.sessionStorage.getItem(KEY) ?? "null"); if (t?.kind !== kind) return null; window.sessionStorage.removeItem(KEY); return t; } catch { return null; }
}

"use client";
// 문서 읽기: 전체 문서 → 읽은 문장으로 카메라 이동(1.25배, 200ms) → 형광펜 → 쉬운 해설 → 다시 전체 보기.
// - 원문은 사용자가 고른 파일을 이 브라우저에서 그대로 그려요. 서버에는 원본을 남기지 않으니 다시 내려받지 않아요.
// - 위치는 서버가 돌려준 좌표(field_evidence.bbox)만 써요. 좌표가 없으면 형광펜을 만들지 않고 없다고 말해요.
// - 문서는 자르지 않고 한 장 그대로 두고 화면만 움직여요. 전체 보기로 돌아오면 보던 높이 그대로예요.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { TdIcon } from "@/components/td/icon";
import type { Intake } from "@/lib/api";
import { FIELD_TITLE, FIELD_TO_FORM, cameraFor, evidenceSteps, percentBox, uprightBox, splitHighlight } from "@/lib/ocr-compare";
import type { PassForm } from "@/lib/pass-form";

const WHY: Record<string, string> = {
  "business.name": "이 이름으로 온 소식을 내 이용권과 맞춰 봐요.", "business.branch": "같은 가게의 다른 지점 소식과 헷갈리지 않게 해요.",
  "contract.product_name": "무엇을 샀는지 알려 주는 이름이에요.", "contract.total_sessions": "남은 횟수를 셀 때 기준이 돼요.",
  "contract.price": "계약서에 적힌 전체 금액이에요. 1회 값을 나눠 볼 때 써요.", "contract.signed_on": "이날부터 어떤 약관과 법이 적용되는지 봐요.",
  "contract.expires_on": "이날이 가까워지면 미리 알려 드려요.", "payment.method": "할부인지 일시불인지에 따라 요청할 곳이 달라져요.",
  "payment.amount": "실제로 낸 돈이에요. 계약 금액과 다를 수 있어요.", "payment.paid_on": "돈을 낸 날이에요.",
  "payment.installment.months": "몇 번에 나눠 내는지예요. 남은 할부를 셀 때 써요.", "payment.installment.paid_count": "지금까지 낸 횟수예요. 앞으로 낼 돈을 셀 때 빼요.",
  "payment.installment.next_billing_on": "다음 할부금이 빠져나가는 날이에요.", "usage.used_sessions": "이미 쓴 횟수예요. 남은 횟수를 셀 때 빼요.",
};
const calm = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export function DocReader({ file, preview, intake, f, onEdit, jump }: {
  file: File | null; preview: string; intake: Intake; f: PassForm; onEdit: (key: keyof PassForm) => void; jump?: { path: string; n: number } | null }) {
  const pages = useMemo(() => intake.pages ?? [], [intake.pages]);
  const [turns, setTurns] = useState<Record<number, number>>({}); // 돌아간 쪽을 바로 세운 각도
  const steps = useMemo(() => evidenceSteps(intake.field_evidence, pages.map((p) => p.page)).map((s) => {
    const u = uprightBox(s.bbox, s.page_width, s.page_height, turns[s.page] ?? 0); return { ...s, bbox: u.bbox, page_width: u.w, page_height: u.h }; }), [intake.field_evidence, pages, turns]);
  const [at, setAt] = useState<number | null>(null); // null = 전체 보기
  const [page, setPage] = useState(pages[0]?.page ?? 1);
  const [seen, setSeen] = useState<Set<string>>(new Set());
  const [mode, setMode] = useState<"paper" | "text">("paper");
  const [urls, setUrls] = useState<Record<number, string>>({});
  const [bad, setBad] = useState(false);
  const [view, setView] = useState({ w: 0, h: 0, ph: 0 });
  const stage = useRef<HTMLDivElement>(null), sheet = useRef<HTMLDivElement>(null), touched = useRef(false);
  const [scroll, setScroll] = useState(0); // 전체 보기에서 보던 높이
  const step = at == null ? null : steps[at];
  const isPdf = !!file && (file.type === "application/pdf" || /\.pdf$/i.test(file.name));

  // 고른 PDF를 브라우저에서 그려요.
  useEffect(() => {
    if (!file || !isPdf) return;
    let off = false; const made: string[] = [];
    (async () => {
      const pdfjs = await import("pdfjs-dist");
      pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
      const job = pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) });
      const doc = await job.promise;
      for (let n = 1; n <= doc.numPages && !off; n++) {
        const p = await doc.getPage(n);
        // 글자가 원래 바로 서 있는데 쪽만 돌려 저장했으면 세워서 그려요. 글자 방향을 모르면 저장된 그대로 둬요.
        const lines = (await p.getTextContent()).items.flatMap((i) => "transform" in i && i.str.trim() ? [i.transform as number[]] : []);
        const turn = p.rotate && lines.length && lines.filter((t) => t[0] > 0 && Math.abs(t[1]) < .01).length > lines.length / 2 ? p.rotate : 0;
        const rotation = turn ? 0 : p.rotate, base = p.getViewport({ scale: 1, rotation }), vp = p.getViewport({ scale: Math.min(1400 / base.width, 3), rotation });
        if (turn && !off) setTurns((t) => ({ ...t, [n]: turn }));
        const canvas = document.createElement("canvas"); canvas.width = Math.round(vp.width); canvas.height = Math.round(vp.height);
        await p.render({ canvas, viewport: vp }).promise;
        const blob = await new Promise<Blob | null>((r) => canvas.toBlob(r, "image/png"));
        if (off || !blob) break;
        const url = URL.createObjectURL(blob); made.push(url); setUrls((u) => ({ ...u, [n]: url }));
      }
      await job.destroy();
    })().catch(() => { if (!off) { setBad(true); setMode("text"); } });
    return () => { off = true; made.forEach((u) => URL.revokeObjectURL(u)); };
  }, [file, isPdf]);
  const src = isPdf ? urls[page] : preview;

  const measure = useCallback(() => { const s = stage.current, img = s?.querySelector("img"); if (s) setView({ w: s.clientWidth, h: s.clientHeight, ph: img?.offsetHeight ?? 0 }); }, []);
  useEffect(() => { const s = stage.current; if (!s) return; const ob = new ResizeObserver(measure); ob.observe(s); return () => ob.disconnect(); }, [measure, mode]);

  const go = useCallback((i: number | null) => {
    if (i != null) { setScroll(stage.current?.scrollTop ?? 0); setPage(steps[i].page); setSeen((old) => new Set(old).add(steps[i].field)); }
    setAt(i);
  }, [steps]);
  // 문서 전체를 한 번 보여 준 뒤 첫 문장으로 가요. 먼저 만졌거나 모션을 줄인 사람에게는 움직이지 않아요.
  useEffect(() => {
    if (!src || !view.ph || !steps.length || touched.current || jump || calm()) return;
    const t = setTimeout(() => { if (!touched.current) { touched.current = true; go(0); } }, 1200);
    return () => clearTimeout(t);
  }, [src, view.ph, steps, go, jump]);
  // '원문 보기'를 누르고 들어왔을 때
  const last = useRef(0);
  useEffect(() => {
    if (!jump || jump.n === last.current) return;
    last.current = jump.n; touched.current = true;
    const i = steps.findIndex((s) => s.field === jump.path), t = setTimeout(() => go(i < 0 ? null : i), 0);
    return () => clearTimeout(t);
  }, [jump, steps, go]);
  const move = (i: number | null) => { touched.current = true; go(i); };

  const meta = pages.find((p) => p.page === page);
  const cam = step && mode === "paper" ? cameraFor(step.bbox, step.page_width, step.page_height, { ...view, scroll }) : null;
  const mark = (s: typeof steps[number], on: boolean) => { const b = percentBox(s.bbox, s.page_width, s.page_height); return b && <span key={s.field} className={`dr-mark ${on ? "on" : ""}`} style={b} />; };
  const key = step ? FIELD_TO_FORM[step.field] : undefined, line = step ? pages.find((p) => p.page === step.page)?.text.split("\n").find((l) => l.includes(step.matched_text)) : "";
  const changed = !!step && !!key && f[key] !== "" && f[key].replace(/,/g, "") !== String(step.value ?? "").replace(/,/g, "");

  if (!pages.length && !src) return <p className="td-empty">보여 드릴 원문이 없어요. 읽은 값을 직접 확인해 주세요.</p>;
  return <section className="dr" aria-label="계약서 원문 읽기">
    <div className="dr-bar">
      <div className="seg" role="group" aria-label="원문 보는 방법">
        <button type="button" aria-pressed={mode === "paper"} disabled={bad || (!src && !isPdf)} onClick={() => { touched.current = true; setMode("paper"); }}>원본 문서</button>
        <button type="button" aria-pressed={mode === "text"} disabled={!pages.some((p) => p.text)} onClick={() => { touched.current = true; setMode("text"); }}>읽은 글자</button></div>
      {pages.length > 1 && <div className="dr-page" role="group" aria-label="쪽 넘기기">
        <button type="button" className="ib" aria-label="앞 쪽" disabled={page <= 1} onClick={() => { move(null); setPage(page - 1); }}><TdIcon name="back" /></button><span className="num">{page} / {pages.length}</span>
        <button type="button" className="ib" aria-label="다음 쪽" disabled={page >= pages.length} onClick={() => { move(null); setPage(page + 1); }}><TdIcon name="right" /></button></div>}
    </div>
    {!!turns[page] && mode === "paper" && <p className="cap" role="status">돌아가 있던 문서를 바로 세웠어요.</p>}
    {bad && <p className="cap" role="status">원본 모양으로 보여 드릴 수 없어 읽은 글자로 보여 드려요.</p>}
    <div className={`dr-stage ${cam ? "zoom" : ""}`} ref={stage} tabIndex={0} aria-label={`${page}쪽 원문${step ? `, ${FIELD_TITLE[step.field] ?? "읽은 문장"} 위치를 확대했어요` : ", 전체 보기"}`} onPointerDown={() => { touched.current = true; }} data-zoom={cam ? "on" : "off"}>
      {mode === "paper" ? src ? <div className="dr-paper" style={cam ? { transform: `translate(${cam.x}px, ${cam.y}px) scale(${cam.scale})` } : undefined}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={src} alt={`계약서 ${page}쪽 원본`} onLoad={measure} draggable={false} />
        {steps.filter((s) => s.page === page && (s === step || seen.has(s.field))).map((s) => mark(s, s === step))}
      </div> : <p className="dr-wait" role="status">문서를 펼치고 있어요.</p>
        : <pre className="dr-text">{(() => { const t = meta?.text ?? ""; if (!step || step.page !== page) return t; const h = splitHighlight(t, step.char_start, step.char_end); return h.hit ? <>{h.before}<mark>{h.hit}</mark>{h.after}</> : t; })()}</pre>}
    </div>
    <div className="dr-sheet" ref={sheet} aria-live="polite">
      {step ? <>
        <div className="hd"><b>{FIELD_TITLE[step.field] ?? "읽은 내용"}</b><span className="num">{(at ?? 0) + 1} / {steps.length}</span></div>
        <p className="val num">{key && f[key] ? show(step.field, f[key]) : step.matched_text}{changed && <span className="chip forest">내가 고침</span>}</p>
        {line && <p className="org">원문 “{line.trim().slice(0, 80)}”</p>}
        <p className="why">{WHY[step.field] ?? "등록할 때 함께 저장할 내용이에요."}</p>
        {!step.bbox && <p className="cap">문서 어디에 있는지는 찾지 못했어요.</p>}
        <div className="act">
          <button type="button" className="ib" aria-label="이전 문장" disabled={!at} onClick={() => move((at ?? 1) - 1)}><TdIcon name="back" /></button>
          <button type="button" className="btn sec sm" onClick={() => move(null)}>전체 보기</button>
          {key && <button type="button" className="btn sec sm" onClick={() => onEdit(key)}>고치기</button>}
          <button type="button" className="btn soft sm" onClick={() => move(at! + 1 < steps.length ? at! + 1 : null)}>{at! + 1 < steps.length ? "맞아요, 다음" : "다 봤어요"}</button>
        </div>
      </> : <>
        <div className="hd"><b>{seen.size && seen.size >= steps.length ? "읽은 문장을 모두 봤어요" : "원문 전체"}</b>{steps.length > 0 && <span className="num">확인 {seen.size} / {steps.length}</span>}</div>
        <p className="why">{!steps.length ? "읽은 값과 이어진 문장을 찾지 못했어요. 원문을 보고 직접 채워 주세요." : seen.size ? "표시한 곳이 지금까지 확인한 문장이에요." : "떼돈이 읽은 문장을 하나씩 짚어 드릴게요."}</p>
        {steps.length > 0 && <div className="act"><button type="button" className="btn soft sm" onClick={() => move(seen.size && seen.size < steps.length ? steps.findIndex((s) => !seen.has(s.field)) : 0)}>{!seen.size ? "하나씩 보기" : seen.size < steps.length ? "이어서 보기" : "처음부터 다시 보기"}</button></div>}
      </>}
    </div>
  </section>;
}
const METHOD: Record<string, string> = { card_installment: "카드 할부", card_lump_sum: "카드 일시불", bank_transfer: "계좌이체·체크", cash: "현금" };
function show(path: string, v: string) {
  if (path === "payment.method") return METHOD[v] ?? v;
  if (path === "contract.price" || path === "payment.amount") { const n = Number(v.replace(/\D/g, "")); return n ? `${n.toLocaleString("ko-KR")}원` : v; }
  if (/_on$/.test(path)) return v.replaceAll("-", ". ");
  if (/sessions$/.test(path)) return `${v}회`;
  return /months$/.test(path) ? `${v}개월` : /count$/.test(path) ? `${v}회차까지` : v;
}

"use client";

import {
  type InputHTMLAttributes,
  type KeyboardEvent,
  type ReactNode,
  type TextareaHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { Icon, type IconName, Logo } from "./Icon";

/* ---------- Tabs ---------- */
export type TabItem = { value: string; label: ReactNode; count?: number };

/** 밑줄 탭. 탭을 바꿔도 화면을 맨 위로 올리지 않습니다. ←/→·Home/End 키로 이동하고, 초점도 함께 옮깁니다. */
export function Tabs({
  items,
  value,
  onChange,
  label,
  id,
}: {
  items: TabItem[];
  value: string;
  onChange: (v: string) => void;
  label: string;
  /** 넘기면 탭과 TabPanel을 aria로 이어 줍니다. 같은 id를 TabPanel에도 넘기세요. */
  id?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = items.findIndex((t) => t.value === value);
    let n: number;
    if (e.key === "ArrowRight") n = (i + 1) % items.length;
    else if (e.key === "ArrowLeft") n = (i + items.length - 1) % items.length;
    else if (e.key === "Home") n = 0;
    else if (e.key === "End") n = items.length - 1;
    else return;
    e.preventDefault();
    onChange(items[n].value);
    // 선택과 키보드 초점을 같은 탭에 둡니다.
    refs.current[n]?.focus();
  };
  return (
    <div className="sj-tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
      {items.map((t, idx) => (
        <button
          key={t.value}
          ref={(el) => {
            refs.current[idx] = el;
          }}
          type="button"
          role="tab"
          id={id ? `${id}-tab-${t.value}` : undefined}
          aria-controls={id ? `${id}-panel` : undefined}
          aria-selected={t.value === value}
          tabIndex={t.value === value ? 0 : -1}
          onClick={() => onChange(t.value)}
        >
          {t.label}
          {t.count !== undefined && <b>{t.count}</b>}
        </button>
      ))}
    </div>
  );
}

/** Tabs와 짝을 이루는 내용 영역. id·value는 Tabs에 넘긴 것과 같아야 합니다. */
export function TabPanel({ id, value, children }: { id: string; value: string; children: ReactNode }) {
  return (
    <div role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-tab-${value}`} tabIndex={0} className="sj-tabpanel">
      {children}
    </div>
  );
}

/* ---------- DataTable ---------- */
export type Column<T> = { key: string; header: string; width?: number | string; render: (row: T) => ReactNode };

/** 문서형 표. onRowClick을 주면 행을 눌러 열 수 있고, 첫 칸에 숨은 버튼을 둬서 키보드·스크린리더로도 열립니다.
 *  (행 전체에 aria-label을 붙이면 칸 내용을 안 읽어서 이 방식을 씁니다.) 599px 이하에서는 세로로 쌓입니다. */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  rowLabel,
  empty = "아직 기록이 없어요.",
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  rowLabel?: (row: T) => string;
  empty?: string;
}) {
  if (rows.length === 0) return <p className="sj-caption">{empty}</p>;
  return (
    <table className="sj-table">
      <thead>
        <tr>
          {columns.map((c) => (
            <th key={c.key} style={c.width ? { width: c.width } : undefined}>
              {c.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={rowKey(r)} data-href={onRowClick ? "" : undefined} onClick={onRowClick ? () => onRowClick(r) : undefined}>
            {columns.map((c, ci) => (
              <td key={c.key}>
                {ci === 0 && onRowClick && (
                  <button
                    type="button"
                    className="sj-rowbtn"
                    onClick={(e) => {
                      e.stopPropagation();
                      onRowClick(r);
                    }}
                  >
                    {rowLabel ? rowLabel(r) : "열기"}
                  </button>
                )}
                {c.render(r)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ---------- Field ---------- */
export function TextField({
  label,
  error,
  ...rest
}: InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string }) {
  const id = useId();
  return (
    <label className="sj-field" htmlFor={id}>
      <span>{label}</span>
      <input
        id={id}
        className="sj-input"
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-err` : undefined}
        {...rest}
      />
      {error && (
        <div id={`${id}-err`} className="sj-field__error">
          {error}
        </div>
      )}
    </label>
  );
}

export function TextArea({
  label,
  error,
  ...rest
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; error?: string }) {
  const id = useId();
  return (
    <label className="sj-field" htmlFor={id}>
      <span>{label}</span>
      <textarea
        id={id}
        className="sj-textarea"
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-err` : undefined}
        {...rest}
      />
      {error && (
        <div id={`${id}-err`} className="sj-field__error">
          {error}
        </div>
      )}
    </label>
  );
}

/* ---------- Dropdown ---------- */
export type Option = { value: string; label: string; description?: string };

/** 두 줄(이름 + 설명) 선택 목록. 열린 상태도 같은 규격.
 *  ↑/↓·Home/End로 이동, Enter로 선택, Esc·Tab·바깥 클릭으로 닫힘. 닫히면 초점은 버튼으로 돌아갑니다.
 *  아래 공간이 모자라면 위로 열리고, 목록이 길면 안에서 스크롤됩니다. */
export function Dropdown({
  label,
  options,
  value,
  onChange,
  disabled,
  search,
  id,
  bare,
}: {
  label: string;
  options: Option[];
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  /** 찾기 칸. 비우면 고를 게 13개 이상일 때만 나와요. */
  search?: boolean;
  /** 여는 버튼의 id. 바깥 라벨의 htmlFor와 짝을 이뤄요. */
  id?: string;
  /** 라벨이 바깥에 이미 있으면 켜요. 이름은 읽어 주기만 하고 화면에는 그리지 않아요. */
  bare?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [up, setUp] = useState(false);
  const [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const labelId = useId();
  const current = options.find((o) => o.value === value) ?? options[0];
  // 설명이 하나도 없으면 한 줄형: 입력칸과 같은 높이로 맞춥니다.
  const single = options.every((o) => !o.description);
  const searchable = search ?? options.length > 12;
  const shown = searchable && query.trim() ? options.filter((o) => `${o.label} ${o.description ?? ""}`.toLowerCase().includes(query.trim().toLowerCase())) : options;

  const close = (returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) button.current?.focus();
  };

  const toggle = () => {
    if (!open && button.current) {
      // 목록 최대 높이(320px)가 아래에 안 들어가고 위가 더 넓으면 위로 엽니다.
      const r = button.current.getBoundingClientRect();
      // 아래 고정 버튼·메뉴(약 100px)에 가려지는 만큼은 빼고 계산합니다.
      const below = window.innerHeight - r.bottom - 100, need = Math.min(320, options.length * (single ? 48 : 60) + 16);
      setUp(below < need && r.top - 56 > below);
    }
    setQuery("");
    setOpen((o) => !o);
  };

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    (root.current?.querySelector<HTMLInputElement>(".dd-search input") ?? root.current?.querySelector<HTMLButtonElement>("li [aria-selected=true]"))?.focus({ preventScroll: true });
    // 고른 항목이 목록 가운데에 오게. 화면은 그대로 두고 목록만 움직입니다.
    const ul = root.current?.querySelector("ul"), on = ul?.querySelector<HTMLElement>("[aria-selected=true]");
    if (ul && on) ul.scrollTop += on.getBoundingClientRect().top - ul.getBoundingClientRect().top - ul.clientHeight / 2 + on.offsetHeight / 2;
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  // 키 처리는 이 컴포넌트 안에서 끝냅니다. Esc가 바깥 확인창까지 닫지 않도록 전파를 막습니다.
  const onRootKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!open) {
      // 기본 선택 목록처럼 닫힌 상태에서 ↑/↓를 누르면 펼쳐요.
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); toggle(); }
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close(true);
      return;
    }
    if (e.key === "Tab") {
      setOpen(false);
      return;
    }
    const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
    if (!keys.includes(e.key)) return;
    e.preventDefault();
    const btns = Array.from(root.current?.querySelectorAll<HTMLButtonElement>("li button") ?? []);
    if (btns.length === 0) return;
    const i = btns.indexOf(document.activeElement as HTMLButtonElement);
    let n = i;
    if (e.key === "ArrowDown") n = (i + 1) % btns.length;
    else if (e.key === "ArrowUp") n = (i + btns.length - 1) % btns.length;
    else if (e.key === "Home") n = 0;
    else n = btns.length - 1;
    btns[n]?.focus();
  };

  return (
    <div className="sj-field">
      {!bare && <span id={labelId}>{label}</span>}
      <div className="sj-dd" ref={root} data-open={open || undefined} data-up={up || undefined}
        data-single={single || undefined}
        onKeyDown={onRootKey}>
        <button
          ref={button}
          id={id}
          type="button"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={listId}
          aria-label={bare ? `${label}, ${current?.label ?? ""}` : undefined}
          aria-labelledby={bare ? undefined : `${labelId} ${listId}-value`}
          disabled={disabled}
          onClick={toggle}
        >
          <span id={`${listId}-value`}>
            {single ? current?.label : <b>{current?.label}</b>}
            {current?.description && (
              <>
                <br />
                <span className="sj-caption sj-mute">{current.description}</span>
              </>
            )}
          </span>
          <Icon name="chevron-down" />
        </button>
        {open && <div className="dd-menu">
        {searchable && (
          <div className="dd-search"><input type="search" aria-label={`${label} 찾기`} placeholder="찾기" value={query} onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); root.current?.querySelector<HTMLButtonElement>("li button")?.focus(); } }} /></div>
        )}
          <ul role="listbox" id={listId} aria-label={bare ? label : undefined} aria-labelledby={bare ? undefined : labelId}>
            {shown.length === 0 && <li role="presentation" className="dd-empty">찾는 항목이 없어요.</li>}
            {shown.map((o) => (
              <li key={o.value} role="presentation">
                <button
                  type="button"
                  role="option"
                  aria-selected={o.value === value}
                  onClick={() => {
                    onChange(o.value);
                    close(true);
                  }}
                >
                  <span>
                    {o.label}
                    {o.description && <small>{o.description}</small>}
                  </span>
                  <Icon name="check" />
                </button>
              </li>
            ))}
          </ul>
        </div>}
      </div>
    </div>
  );
}

/* ---------- Sheet ---------- */
const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** 실제로 초점을 받을 수 있는 요소만: 숨김·비활성·inert 영역 제외 */
function focusableIn(el: HTMLElement | null): HTMLElement[] {
  if (!el) return [];
  return Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (n) => n.getClientRects().length > 0 && !n.closest("[inert], [aria-hidden='true']"),
  );
}

/** 결정을 받는 대화상자. 599px 이하에서는 아래에서 올라오는 시트. 외부로 나가는 행동은 항상 이걸 거칩니다.
 *  body 바로 아래에 그려서 나머지 화면은 inert(초점·클릭 불가)로 막고, 뒤 화면 스크롤을 잠급니다.
 *  열리면 초점이 창 안에 머물고(Tab 순환·Esc 닫기), 닫히면 연 버튼으로 돌아갑니다.
 *  onClose가 렌더마다 새 함수여도 초점이 다시 잡히지 않도록 열림 상태에만 반응합니다. */
export function Sheet({
  open,
  onClose,
  title,
  children,
  footer,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  // body 바로 아래에 붙일 그릇. 서버 렌더에서는 없습니다(열린 상태로 시작하지 않으므로 문제없음).
  const [host] = useState<HTMLDivElement | null>(() => {
    if (typeof document === "undefined") return null;
    const el = document.createElement("div");
    el.className = "sj";
    return el;
  });
  const titleId = useId();
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open || !host) return;
    document.body.appendChild(host);
    // 창을 연 버튼을 기억했다가 닫힐 때 그 버튼으로 초점을 돌려줍니다.
    const opener = document.activeElement as HTMLElement | null;

    // 배경 비활성화 + 스크롤 잠금
    const others = Array.from(document.body.children).filter(
      (n): n is HTMLElement => n instanceof HTMLElement && n !== host && !n.hasAttribute("inert"),
    );
    others.forEach((n) => n.setAttribute("inert", ""));
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const onKey = (e: globalThis.KeyboardEvent) => {
      // 창 안의 드롭다운 등이 이미 처리한 키는 건드리지 않습니다.
      if (e.defaultPrevented) return;
      if (e.key === "Escape") {
        onCloseRef.current();
        return;
      }
      if (e.key !== "Tab") return;
      // 초점이 창 밖으로 나가지 않게 처음과 끝을 잇습니다.
      const list = focusableIn(ref.current);
      if (list.length === 0) {
        e.preventDefault();
        ref.current?.focus();
        return;
      }
      const first = list[0];
      const last = list[list.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !ref.current?.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !ref.current?.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    (focusableIn(ref.current)[0] ?? ref.current)?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      others.forEach((n) => n.removeAttribute("inert"));
      document.body.style.overflow = prevOverflow;
      host.remove();
      if (opener && document.contains(opener)) opener.focus();
    };
  }, [open, host]);

  if (!open || !host) return null;
  return createPortal(
    <>
      <div
        className="sj-scrim"
        onMouseDown={(e) => {
          if (e.target === e.currentTarget) onCloseRef.current();
        }}
      >
        <div className="sj-sheet" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={ref} tabIndex={-1}>
          <h2 id={titleId} className="sj-title">
            {title}
          </h2>
          <div style={{ marginTop: 6 }}>{children}</div>
          {footer && <div className="sheet-foot" style={{ display: "flex", gap: 8, marginTop: 16 }}>{footer}</div>}
        </div>
      </div>
    </>,
    host,
  );
}

/* ---------- Upload ---------- */
/** 계약서·영수증 올리기. 실제 인식이 없으면 notice로 "미리 입력된 값" 고지를 꼭 넣습니다(리뷰 2번). */
export function Upload({
  onFiles,
  title = "계약서 사진이나 PDF를 올려 주세요",
  hint = "여러 장이면 한 번에 올려도 돼요. 결제 영수증이 있으면 함께 올려 주세요.",
  notice,
}: {
  onFiles: (files: FileList) => void;
  title?: string;
  hint?: string;
  notice?: string;
}) {
  const [over, setOver] = useState(false);
  return (
    <label
      className="sj-drop"
      data-over={over || undefined}
      // 끌어다 놓은 파일을 브라우저가 열어 버리지 않게 막고, 같은 처리로 넘깁니다.
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (e.dataTransfer.files.length) onFiles(e.dataTransfer.files);
      }}
    >
      <input
        type="file"
        accept="image/*,application/pdf"
        multiple
        className="sj-sr"
        onChange={(e) => {
          if (e.target.files?.length) onFiles(e.target.files);
          // 같은 파일을 다시 골라도 onChange가 오도록 비웁니다.
          e.target.value = "";
        }}
      />
      <span className="sj-drop__icon">
        <Icon name="upload" />
      </span>
      <p className="sj-subtitle" style={{ marginTop: 10 }}>
        {title}
      </p>
      <p className="sj-caption" style={{ margin: "2px 0 0" }}>
        {hint}
      </p>
      {notice && (
        <p className="sj-caption" style={{ marginTop: 8, color: "var(--due)", fontWeight: 600 }}>
          {notice}
        </p>
      )}
    </label>
  );
}

/* ---------- AppHeader (머리줄 + 상단 메뉴 + 하단 탭) ---------- */
export type NavItem = { href: string; label: string; icon: IconName };

export const DEFAULT_NAV: NavItem[] = [
  { href: "/", label: "홈", icon: "home" },
  { href: "/passes", label: "내 약속", icon: "ticket" },
  { href: "/notices", label: "받은 소식", icon: "inbox" },
  { href: "/records", label: "처리 기록", icon: "clock" },
];

/** 900px 이상: 머리줄 + 상단 메뉴. 899px 이하: 하단 탭 4개. 현재 메뉴는 current(href)로 지정. */
export function AppHeader({
  userName,
  today,
  current,
  nav = DEFAULT_NAV,
  action,
}: {
  userName: string;
  today: string;
  current: string;
  nav?: NavItem[];
  action?: ReactNode;
}) {
  return (
    <>
      <header className="sj-head">
        <div className="sj-runhead">
          <div>
            <span>
              <b>떼돈</b> · {userName}
            </span>
            <span>{today}</span>
          </div>
        </div>
        <div className="sj-navbar">
          <Link className="sj-brand" href="/">
            <Logo />
            떼돈
          </Link>
          <nav className="sj-nav" aria-label="주 메뉴">
            {nav.map((n) => (
              <Link key={n.href} href={n.href} aria-current={n.href === current ? "page" : undefined}>
                {n.label}
              </Link>
            ))}
          </nav>
          {action && <div style={{ marginLeft: "auto" }}>{action}</div>}
        </div>
      </header>
      <nav className="sj-tabbar" aria-label="하단 메뉴">
        {nav.map((n) => (
          <Link key={n.href} href={n.href} aria-current={n.href === current ? "page" : undefined}>
            <Icon name={n.icon} />
            {n.label}
          </Link>
        ))}
      </nav>
    </>
  );
}

/* ---------- ConsultTable (상담 테이블) ---------- */
export type PaperBlock = { heading?: string; text: string; mark?: number; highlight?: boolean };
export type Paper = { meta: string; metaRight?: string; blocks: PaperBlock[] };
export type Note = { title: string; body: string; warn?: boolean };

/**
 * 상담 테이블: 원문(왼쪽) · 해설(가운데) · 전체 위치(오른쪽).
 * 원문 블록의 mark 번호(1부터)가 notes 순서와 짝입니다.
 * 화면을 넘기지 않고 종이 판이 이동해 활성 문장을 판 높이 28% 지점에 둡니다.
 * 마지막 근거 다음에는 "전체 보기"로 펼치고 onDone을 부릅니다. ←/→ 키 지원.
 */
export function ConsultTable({
  papers,
  notes,
  onDone,
}: {
  papers: Paper[];
  notes: Note[];
  onDone?: () => void;
}) {
  const [step, setStep] = useState(0);
  const [overview, setOverview] = useState(false);
  const cam = useRef<HTMLDivElement>(null);
  const sheet = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const s = sheet.current;
    const c = cam.current;
    if (!s || !c) return;
    if (overview) {
      s.style.transform = "none";
      return;
    }
    const place = () => {
      const el = s.querySelector<HTMLElement>(`[data-mark="${step + 1}"]`);
      if (!el) return;
      const top = el.getBoundingClientRect().top - s.getBoundingClientRect().top;
      const y = Math.max(0, Math.min(top - c.clientHeight * 0.28, s.scrollHeight - c.clientHeight));
      s.style.transform = `translateY(${-y}px)`;
    };
    place();
    // 회전·창 크기 변경·폰트 로딩으로 판 높이가 바뀌면 다시 맞춥니다.
    const ro = new ResizeObserver(place);
    ro.observe(c);
    ro.observe(s);
    return () => ro.disconnect();
  }, [step, overview]);

  const markPage = (n: number) => papers.findIndex((p) => p.blocks.some((b) => b.mark === n));
  const activePage = overview ? -1 : markPage(step + 1);
  const last = step === notes.length - 1;

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("input, textarea")) return;
    if (e.key === "ArrowRight" && !overview) {
      if (last) setOverview(true);
      else setStep(step + 1);
    }
    if (e.key === "ArrowLeft" && !overview && step > 0) setStep(step - 1);
  };

  return (
    <div
      className="sj-ct"
      data-overview={overview || undefined}
      onKeyDown={onKey}
      role="group"
      aria-label="상담 테이블"
    >
      <div className="sj-cam" ref={cam}>
        <div className="sj-cam__sheet" ref={sheet}>
          {papers.map((p) => (
            <div className="sj-paper" key={p.meta + (p.metaRight ?? "")}>
              <div className="sj-paper__meta">
                <span>{p.meta}</span>
                {p.metaRight && <span>{p.metaRight}</span>}
              </div>
              {p.blocks.map((b, i) => (
                <div key={i}>
                  {b.heading && <h4>{b.heading}</h4>}
                  <p
                    style={{ margin: 0 }}
                    data-mark={b.mark}
                    data-active={b.mark === step + 1 || undefined}
                  >
                    {b.mark && (
                      <span className={`sj-mark${notes[b.mark - 1]?.warn ? " sj-mark--warn" : ""}`}>
                        {b.mark}
                      </span>
                    )}
                    {b.highlight ? <span className="sj-hl">{b.text}</span> : b.text}
                  </p>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
      <div className="sj-ct__notes">
        {overview && (
          <div className="sj-note" style={{ borderColor: "var(--brand)", marginBottom: 10 }}>
            <h3>
              <Icon name="check" /> 근거 {notes.length}곳을 모두 확인했어요
            </h3>
            <p>이 근거로 할 일과 요청서를 준비했어요.</p>
          </div>
        )}
        {notes.map((n, i) => (
          <button
            key={n.title}
            type="button"
            className="sj-note"
            aria-pressed={!overview && i === step}
            onClick={() => {
              setOverview(false);
              setStep(i);
            }}
          >
            <h3>
              <span className={`sj-mark${n.warn ? " sj-mark--warn" : ""}`}>{i + 1}</span>
              {n.title}
            </h3>
            <p>{n.body}</p>
          </button>
        ))}
        <div className="sj-ctbar" style={{ display: "flex", gap: 8, marginTop: 12 }}>
          {overview ? (
            <>
              <button
                type="button"
                className="sj-btn sj-btn--secondary"
                onClick={() => {
                  setOverview(false);
                  setStep(0);
                }}
              >
                처음부터
              </button>
              <button type="button" className="sj-btn" style={{ flex: 1 }} onClick={onDone}>
                이해했어요, 할 일 보기
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className="sj-btn sj-btn--secondary"
                disabled={step === 0}
                onClick={() => setStep(step - 1)}
              >
                이전
              </button>
              <button
                type="button"
                className="sj-btn"
                style={{ flex: 1 }}
                onClick={() => (last ? setOverview(true) : setStep(step + 1))}
              >
                {last ? "전체 보기" : `다음 근거 보기 · ${step + 1}/${notes.length}`}
              </button>
            </>
          )}
        </div>
      </div>
      <div className="sj-minimap" aria-hidden>
        <span className="sj-caption sj-mute">전체 위치</span>
        {papers.map((p, i) => (
          <i key={p.meta + i} data-on={i === activePage || undefined} />
        ))}
      </div>
    </div>
  );
}

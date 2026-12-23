"use client";
/**
 * /settings/automation — 자동 수집(받아 적기).
 * 수신 토큰 발급·폐기, iOS 단축어 3스텝 가이드, Android 알림 리스너 준비물·필터 안내,
 * 최근 받은 내용과 사람별 누적 타임라인을 보여 준다. 데이터 원본은 /api/ingest/*.
 * 기록·타임라인 업데이트만 자동이고, 답장·송금은 승인 전에는 아무것도 하지 않는다.
 */
import { useEffect, useState, useSyncExternalStore } from "react";
import { ProductShell } from "@/components/product-shell";
import { Lead } from "@/components/td/flow";
import { Failed, Loading, useAction, useServer } from "@/components/td/state";
import { Bar, Guard, SCENE } from "@/components/td/ui";
import { TdIcon } from "@/components/td/icon";
import { API_BASE, ApiError, errorMessage, wave, type Me } from "@/lib/api";
import {
  ANDROID_BODY_EXAMPLE, ANDROID_CANNOT, ANDROID_FILTER_RULES, ANDROID_READY,
  ENTRY_LABELS, REASON_LABELS, SOURCE_LABELS, categoryBadge, endpointFor, formatWhen, formatWon,
  ingestApi, iosSteps, loanLine, loanProgress, sendTestEvent, shortcutBody, timelineBadge, tokenState, tokenUsage,
  type IngestEvent, type IngestEventResult, type IngestTimeline, type IngestToken, type IngestTokenCreated,
  type IngestTokensResponse,
} from "@/lib/ingest";

type Data = { tokens: IngestTokensResponse; events: IngestEvent[]; timelines: IngestTimeline[]; me: Me | null };
type BodySource = "ios_sms" | "ios_email" | "ios_share";
const BODY_TABS: { value: BodySource; label: string }[] = [
  { value: "ios_sms", label: "문자" }, { value: "ios_email", label: "이메일" }, { value: "ios_share", label: "공유·캡처" },
];
const LIMITS = [20, 50, 100, 200, 500];

function CopyButton({ text, label, onCopied, copied, disabled }: { text: string; label: string; onCopied: (text: string) => void; copied: boolean; disabled?: boolean }) {
  return <button type="button" className="btn xs sec" disabled={disabled} onClick={() => onCopied(text)}>
    <TdIcon name={copied ? "check" : "clip"} />{copied ? "복사했어요" : label}
  </button>;
}

function EventRow({ e }: { e: IngestEvent }) {
  const badge = categoryBadge(e);
  const amount = e.extracted.amount != null ? formatWon(e.extracted.amount) : "";
  const due = e.extracted.due_on ? `기한 ${e.extracted.due_on}` : "";
  return <article className="ig-event" id={`event-${e.event_id}`}>
    <div className="ig-event-top">
      <span className="who">{e.sender_name || "보낸 사람 저장 안 함"}</span>
      <span className="chip sm line">{SOURCE_LABELS[e.source] ?? e.source}</span>
      <span className={`chip sm ${badge.tone}`}>{badge.label}</span>
      <span className="when">{formatWhen(e.occurred_at)}</span>
    </div>
    {e.ignored
      ? <p className="ig-event-text ignored">{REASON_LABELS[e.reason] ?? e.reason} · 보낸 사람과 내용은 저장하지 않았어요.</p>
      : <p className="ig-event-text">{e.masked_text}</p>}
    {!e.ignored && (amount || due) && <p className="ig-event-extra">{[amount, due].filter(Boolean).join(" · ")}</p>}
  </article>;
}

function TimelineCard({ t }: { t: IngestTimeline }) {
  const badge = timelineBadge(t);
  const line = loanLine(t.loan);
  const warn = !!t.loan?.warning;
  const toneOf = (kind: string) => kind === "loan_reask_warning" || kind === "refund_closure" ? "coral" : kind === "pass_payment" ? "forest" : "amber";
  return <article className="ig-tl">
    <div className="ig-tl-head">
      <h3>{t.sender_name}</h3>
      <span className={`chip sm ${badge.tone}`}>{badge.label}</span>
    </div>
    {line && <div className={`ig-tl-loan${warn ? " warn" : ""}`}>
      <p>{line}</p>
      {t.loan && t.loan.principal != null && t.loan.principal > 0 && <>
        <Bar ratio={loanProgress(t.loan)} />
        <small>갚은 돈 {formatWon(t.loan.repaid)} / 원금 {formatWon(t.loan.principal)}</small>
      </>}
    </div>}
    <ol className="ig-entries">
      {t.entries.map((en) => <li key={en.entry_id} id={`entry-${en.entry_id}`} className={`ig-entry${en.kind === "loan_reask_warning" ? " warn" : ""}`}>
        <div className="ig-entry-top">
          <span className={`chip sm ${toneOf(en.kind)}`}>{ENTRY_LABELS[en.kind] ?? en.label ?? en.kind}</span>
          <span className="when">{formatWhen(en.occurred_at)}</span>
        </div>
        <p className="ig-entry-sum">{en.summary}</p>
        {en.evidence && <p className="ig-evidence" title={en.evidence}>“{en.evidence}”</p>}
        {en.follow_up && <p className="ig-wait">{en.follow_up.label}</p>}
        <div className="ig-entry-actions">
          <details>
            <summary>상세 보기</summary>
            <div className="ig-detail">
              {en.evidence && <p><b>근거 원문(가림 처리)</b> · {en.evidence}</p>}
              <p><b>금액</b> · {formatWon(en.amount)}{en.balance_after != null ? ` · 남은 잔액 ${formatWon(en.balance_after)}` : ""}{en.due_on ? ` · 기한 ${en.due_on}` : ""}</p>
              <p><b>승인</b> · {en.auto_executed ? "자동 실행됨" : en.requires_approval ? "답장·송금은 승인 후에만 실행해요. 지금은 기록만 했어요" : "기록만 했어요"}</p>
            </div>
          </details>
          <a className="ig-origin" href={`#event-${en.event_id}`}>원본 기록 →</a>
        </div>
      </li>)}
    </ol>
  </article>;
}

export function AutomationClient() {
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [tokens, events, timelines, me] = await Promise.all([
      ingestApi.tokens(signal), ingestApi.events(signal, 20), ingestApi.timelines(signal), wave.me(signal).catch(() => null),
    ]);
    return { tokens, events: events.events, timelines: timelines.timelines, me };
  });
  const { busy, run } = useAction();
  const [label, setLabel] = useState("");
  const [limit, setLimit] = useState<number | null>(null);
  const [created, setCreated] = useState<IngestTokenCreated | null>(null);
  const [copied, setCopied] = useState("");
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [msg, setMsg] = useState("");
  const [fail, setFail] = useState("");
  const [test, setTest] = useState<IngestEventResult | null>(null);
  const [testFail, setTestFail] = useState("");
  const [bodyTab, setBodyTab] = useState<BodySource>("ios_sms");
  // 서버 렌더에서는 빈 값, 브라우저에서는 화면 주소. 로컬 기본 API 주소면 화면 주소의 /api 프록시를 쓴다.
  const pageOrigin = useSyncExternalStore(() => () => {}, () => window.location.origin, () => "");
  const endpoint = endpointFor(API_BASE, pageOrigin || undefined);

  useEffect(() => {
    if (!copied) return;
    const id = window.setTimeout(() => setCopied(""), 2000);
    return () => window.clearTimeout(id);
  }, [copied]);

  async function copy(text: string, key: string) {
    setFail("");
    try { await navigator.clipboard.writeText(text); setCopied(key); }
    catch { setFail("복사하지 못했어요. 길게 눌러 직접 복사해 주세요."); }
  }

  async function createToken() {
    setMsg(""); setFail(""); setTest(null); setTestFail("");
    await run("create", async () => {
      try {
        const made = await ingestApi.createToken({ label: label.trim() || undefined, daily_limit: limit ?? undefined });
        setCreated(made); setLabel(""); reload();
      } catch (e) {
        // 토큰 수·하루 한도는 서버가 이유와 할 일을 함께 알려 준다
        const limited = e instanceof ApiError && (e.status === 409 || e.status === 429) && typeof e.data.detail === "string";
        setFail(limited ? (e.data.detail as string) : errorMessage(e));
      }
    });
  }

  async function revoke(tokenId: string) {
    setMsg(""); setFail("");
    await run(`revoke-${tokenId}`, async () => {
      try {
        await ingestApi.revokeToken(tokenId);
        setConfirmId(null);
        if (created?.token_id === tokenId) { setCreated(null); setTest(null); }
        setMsg("토큰을 폐기했어요. 이 토큰으로 오는 요청은 바로 거절돼요."); reload();
      } catch (e) { setFail(errorMessage(e)); }
    });
  }

  async function testConnection() {
    if (!created) return;
    setTest(null); setTestFail("");
    await run("test", async () => {
      try {
        const r = await sendTestEvent(created.token, created.token_id);
        setTest(r); reload();
      } catch (e) { setTestFail(errorMessage(e)); }
    });
  }

  if (error) return <ProductShell current="/settings/automation" back="/settings" title="자동 수집"><Failed message={error} onRetry={reload} /></ProductShell>;
  if (!data) return <ProductShell current="/settings/automation" back="/settings" title="자동 수집"><Loading>자동 수집 설정을 불러오고 있어요.</Loading></ProductShell>;

  const tokens = data.tokens.tokens;
  const limitValue = limit ?? data.tokens.default_daily_limit;
  const steps = iosSteps(endpoint);
  const guest = data.me != null && data.me.authenticated === false;

  return <ProductShell current="/settings/automation" back="/settings" title="자동 수집">
    {msg && <Guard icon="check">{msg}</Guard>}
    {fail && <div className="td-err mt-12" role="alert">{fail}</div>}

    <Lead face={SCENE.greet} chip="자동 수집" tone="line" title="떼돈이 놓친 돈 얘기를 대신 받아 적어요">
      문자·이메일·화면 캡처를 iOS 단축어로 보내면 사람별 타임라인에 차곡차곡 쌓여요. 카카오톡은 열지 않고, OS가 허락한 통로로만 받아요.
    </Lead>
    <div className="ig-principles" role="note">
      <p className="ig-rule ok"><b>자동</b>받은 내용 기록 · 1차 분류 · 사람별 타임라인 업데이트</p>
      <p className="ig-rule wait"><b>승인 후에만</b>답장 · 송금 · 상대에게 요청 — 승인 전에는 아무것도 보내지 않아요</p>
    </div>

    <section aria-labelledby="ig-token" className="mt-24">
      <h2 className="grp" id="ig-token">수신 토큰</h2>
      <div className="ig-soft">
        <p>토큰 원문은 만들 때 한 번만 보여요. 서버에는 해시만 남아 나중에 다시 볼 수 없어요.</p>
        {guest && <p>지금은 로그인 전이라 이 브라우저 세션(24시간)에만 남아요. 로그인하면 기기가 바뀌어도 계정에 남아요.</p>}
      </div>

      {created && <div className="ig-reveal" role="status">
        <h3>새 수신 토큰 · {created.label}</h3>
        <p className="ig-note">{created.note}</p>
        <code className="ig-code">{created.token}</code>
        <div className="ig-actions">
          <CopyButton text={created.token} label="토큰 복사" copied={copied === "token"} onCopied={(t) => copy(t, "token")} />
          <button type="button" className="btn xs pri" disabled={!!busy} onClick={testConnection}>{busy === "test" ? "연결 확인 중…" : "이 토큰으로 연결 확인"}</button>
        </div>
        {test && <p className="ig-result" role="status">
          {test.duplicate ? "이미 받은 연결 확인이에요(중복은 한 번만 쌓여요). " : "연결됐어요. "}
          <b>{test.sender_name || "테스트"}</b> · {categoryBadge(test).label} · {test.ignored ? "기록하지 않음" : (test.masked_text ?? "")}
          {test.timeline ? ` · 타임라인 ${test.timeline.entry_count}건` : ""}
        </p>}
        {testFail && <p className="ig-result err" role="alert">{testFail}</p>}
      </div>}

      <div className="ig-form">
        <div className="ig-form-row">
          <div className="field"><label htmlFor="ig-label">이름</label>
            <input id="ig-label" className="inp" maxLength={40} disabled={!!busy} value={label} placeholder="예: 내 아이폰" onChange={(e) => setLabel(e.target.value)} />
          </div>
          <div className="field"><label htmlFor="ig-limit">하루 한도</label>
            <select id="ig-limit" className="inp" disabled={!!busy} value={limitValue} onChange={(e) => setLimit(Number(e.target.value))}>
              {LIMITS.map((n) => <option key={n} value={n}>하루 {n}번</option>)}
            </select>
          </div>
        </div>
        <button type="button" className="btn pri" disabled={!!busy} onClick={createToken}>{busy === "create" ? "토큰 만드는 중…" : "수신 토큰 만들기"}</button>
      </div>

      {tokens.length === 0
        ? <p className="ig-empty">아직 만든 토큰이 없어요. 위에서 토큰을 만들면 단축어에 연결할 수 있어요.</p>
        : <div className="ig-list">{tokens.map((t: IngestToken) => {
          const state = tokenState(t);
          const active = !t.revoked_at;
          return <article key={t.token_id} className={`ig-token${active ? "" : " revoked"}`}>
            <div className="ig-token-top">
              <b>{t.label}</b>
              <span className={`chip sm ${state.tone}`}>{state.label}</span>
            </div>
            <p className="ig-token-meta"><strong>{tokenUsage(t)}</strong> · {t.last_used_at ? `마지막 사용 ${formatWhen(t.last_used_at)}` : "아직 안 씀"}{t.last_source ? ` (${SOURCE_LABELS[t.last_source] ?? t.last_source})` : ""}</p>
            <p className="ig-token-meta">토큰 ID {t.token_id} · 만든 날 {formatWhen(t.created_at)}{t.revoked_at ? ` · 폐기 ${formatWhen(t.revoked_at)}` : ""}</p>
            {active && <div className="ig-actions">
              {confirmId === t.token_id
                ? <><button type="button" className="btn xs pri" disabled={!!busy} onClick={() => revoke(t.token_id)}>{busy === `revoke-${t.token_id}` ? "폐기 중…" : "정말 폐기할까요?"}</button>
                  <button type="button" className="btn xs ghost" disabled={!!busy} onClick={() => setConfirmId(null)}>취소</button></>
                : <button type="button" className="btn xs sec" disabled={!!busy} onClick={() => setConfirmId(t.token_id)}>토큰 폐기</button>}
            </div>}
          </article>;
        })}</div>}
    </section>

    <section aria-labelledby="ig-ios" className="mt-24">
      <h2 className="grp" id="ig-ios">iOS 단축어 3스텝</h2>
      <div className="ig-soft">
        <p>단축어 앱에서 받은 템플릿을 더하고, 트리거를 고르고, 떼돈에 연결해요. 단축어 화면 문구는 iOS 버전에 따라 조금 다를 수 있어요.</p>
      </div>
      {steps.map((s, i) => <div className="ig-step" key={s.no}>
        <div className="ig-step-h"><span className="ig-step-no" aria-hidden="true">{s.no}</span><h3>{s.title}</h3></div>
        <p>{s.summary}</p>
        <ul>{s.lines.map((line) => <li key={line}>{line}</li>)}</ul>
        {i === 0 && <>
          <div className="ig-actions">
            <CopyButton text={endpoint} label="주소 복사" copied={copied === "endpoint"} onCopied={(t) => copy(t, "endpoint")} />
          </div>
          <div className="ig-seg" role="group" aria-label="요청 본문 예시 고르기">
            {BODY_TABS.map((b) => <button key={b.value} type="button" aria-pressed={bodyTab === b.value} onClick={() => setBodyTab(b.value)}>{b.label}</button>)}
          </div>
          <code className="ig-code">{shortcutBody(bodyTab)}</code>
          <div className="ig-actions">
            <CopyButton text={shortcutBody(bodyTab)} label="본문 예시 복사" copied={copied === "body"} onCopied={(t) => copy(t, "body")} />
          </div>
          <p className="ig-tip">sender_name·text에는 단축어 입력의 발신자·본문을, occurred_at에는 현재 날짜를 넣어요. external_id는 메시지마다 다른 값이면 돼요.</p>
        </>}
        <p className="ig-tip">{s.tip}</p>
      </div>)}
    </section>

    <section aria-labelledby="ig-recent" className="mt-24">
      <h2 className="grp" id="ig-recent">최근 받은 내용</h2>
      {data.events.length === 0
        ? <p className="ig-empty">아직 받은 내용이 없어요. 토큰을 만들고 단축어로 문자 하나를 보내 보세요.</p>
        : <div className="ig-list">{data.events.map((e) => <EventRow key={e.event_id} e={e} />)}</div>}
    </section>

    <section aria-labelledby="ig-timeline" className="mt-24">
      <h2 className="grp" id="ig-timeline">사람별 누적 타임라인</h2>
      <div className="ig-soft">
        <p>같은 사람의 차용 후보 → 기한 업데이트 → 부분 상환·잔액 → 재요청 미상환 경고가 한 줄기로 쌓여요. 항목마다 근거 원문 한 줄(가림 처리)을 붙여 둬요.</p>
      </div>
      {data.timelines.length === 0
        ? <p className="ig-empty">아직 쌓인 타임라인이 없어요. ‘50만 원 빌려줄 수 있어?’ 같은 문자를 보내 보세요.</p>
        : data.timelines.map((t) => <TimelineCard key={t.timeline_id} t={t} />)}
    </section>

    <section aria-labelledby="ig-android" className="mt-24">
      <h2 className="grp" id="ig-android">Android 알림 리스너</h2>
      <div className="ig-chip-row">
        <span className="chip sm amber">예정 · 3단계</span>
        <span className="chip sm coral">승인 필요 · Play 심사</span>
      </div>
      <div className="ig-soft">
        <p>Android 알림 리스너 앱은 아직 없어요. 지금은 iOS 단축어로 바로 시작할 수 있고, 수신 주소는 Android와 같아요(source만 android_notification).</p>
      </div>
      <div className="ig-two">
        <div className="ig-sub">
          <h4>준비물</h4>
          <ul>{ANDROID_READY.map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
        <div className="ig-sub">
          <h4>이럴 땐 받지 못해요</h4>
          <ul>{ANDROID_CANNOT.map((x) => <li key={x} className="ig-rule-line no"><span className="mk" aria-hidden="true">✕</span><span>{x}</span></li>)}</ul>
        </div>
      </div>
      <div className="ig-sub mt-12">
        <h4>기기 안 1차 필터</h4>
        <ul>{ANDROID_FILTER_RULES.map((r) => <li key={r.text} className={`ig-rule-line ${r.ok ? "yes" : "no"}`}>
          <span className="mk" aria-hidden="true">{r.ok ? "✓" : "✕"}</span><span>{r.text}</span></li>)}</ul>
      </div>
      <details className="v41-fold">
        <summary>Android가 보낼 요청 본문 예시<span className="chev">보기</span></summary>
        <div className="in">
          <code className="ig-code">{ANDROID_BODY_EXAMPLE}</code>
          <div className="ig-actions"><CopyButton text={ANDROID_BODY_EXAMPLE} label="본문 예시 복사" copied={copied === "android-body"} onCopied={(t) => copy(t, "android-body")} /></div>
        </div>
      </details>
    </section>

    <div className="mt-16"><Guard icon="shield">카카오톡 계정·대화·PC 데이터베이스는 열지 않아요. 기기가 OS가 허락한 통로로 보낸 내용만 받고, 계좌·주민번호는 받지 않아요. 계정이나 세션을 지우면 토큰·기록도 바로 파기해요.</Guard></div>
  </ProductShell>;
}

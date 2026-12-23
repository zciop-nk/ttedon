"use client";
// 가족 통합 최적화 화면(F08-07) — GET /api/family/groups → GET /api/family/groups/{id}/optimization.
// 동의한 항목만 서버가 계산해 내려 주고, 가격·결제 정보는 공유 범위가 아니어서 표시하지 않아요.
import Link from "next/link";
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useServer } from "@/components/td/state";
import { ConfirmSheet } from "@/components/ui/select";
import { ApiError, request } from "@/lib/api";
import {
  connectableFamilySubscriptions,
  familyConnectButtonState,
  familyConnectErrorText,
  type FamilyConnectGate,
  type FamilySubscriptionLite,
} from "@/lib/family-billing";

type FamilyGroup = {
  family_id: string;
  name: string | null;
  role?: string;
  member_count: number;
  my_alias: string | null;
};

type SharedPass = {
  share_id: string;
  pass_id: string;
  member_id: string;
  alias: string;
  business_name: string | null;
  branch: string | null;
  product_name: string | null;
  expires_on: string | null;
  days_left: number | null;
  remaining_sessions: number | null;
};

type FamilyMember = {
  member_id: string;
  alias: string;
  role: string;
  is_minor: boolean;
  shared_pass_count: number;
  remaining_sessions_total: number;
};

type Optimization = {
  family_id: string;
  family_subscription?: unknown;
  consent_only: boolean;
  total_shared_passes: number;
  total_remaining_sessions: number;
  members: FamilyMember[];
  priority_order: SharedPass[];
  suggestions: string[];
  excluded_note: string;
  cost_note: string;
};

type FamilyAlert = { share_id: string; type: string; severity: string; message: string; business_name: string | null; expires_on: string | null };
type FamilyBilling = {
  family_subscription: { subscription_id?: string; plan_name: string | null; monthly_price_krw: number | null; payer_alias: string | null; next_billing_on?: string | null; test_mode?: boolean } | null;
  attribution: { note: string; used_by: { member_id: string; alias: string; used_record_count: number; last_used_at: string | null }[] };
  connect_gate?: FamilyConnectGate;
  real_payment?: boolean;
};

type FamilyView = { family: FamilyGroup; optimization: Optimization; alerts: FamilyAlert[]; billing: FamilyBilling };
type MySubscriptions = { subscriptions: FamilySubscriptionLite[] };
type FamilyData = { views: FamilyView[]; subscriptions: FamilySubscriptionLite[] }; 

function daysLabel(p: SharedPass): string {
  if (p.days_left === null) return "만료일 모름";
  if (p.days_left < 0) return `${Math.abs(p.days_left)}일 전 만료`;
  return `${p.days_left}일 남음`;
}

function FamilyAlerts({ alerts }: { alerts: FamilyAlert[] }) {
  return (
    <>
      <h3 className="lbl-s mt-12">만료와 남은 횟수</h3>
      {alerts.length === 0 ? (
        <p className="sub">공유된 이용권 중 알려 드릴 일정이 없어요.</p>
      ) : (
        <ul>
          {alerts.map((a) => (
            <li key={`${a.share_id}-${a.type}`} className="rowlink">
              <span className="t">
                <b>{a.type === "expired" ? "만료됨" : a.type === "expiring_soon" ? "곧 만료" : a.type === "sessions_low" ? "횟수 얼마 안 남음" : "예정"}</b>
                <span>{a.message}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {alerts.some((a) => a.type !== "scheduled") && <p className="sub">급한 소식은 알림함에도 한 번씩 남겨요.</p>}
    </>
  );
}

function FamilyBillingView({ billing, subscriptions, familyId, onChanged }: { billing: FamilyBilling; subscriptions: FamilySubscriptionLite[]; familyId: string; onChanged: () => void }) {
  const sub = billing.family_subscription;
  const gate = billing.connect_gate;
  const candidates = connectableFamilySubscriptions(subscriptions, sub?.subscription_id ?? null);
  const button = familyConnectButtonState(gate, candidates);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  async function connect() {
    if (button.disabled || !button.subscriptionId || busy) return;
    setNotice("");
    setBusy(true);
    try {
      await request(`/api/family/groups/${encodeURIComponent(familyId)}/billing`, {
        method: "POST",
        body: JSON.stringify({ subscription_id: button.subscriptionId }),
      });
      setNotice("가족 구독을 연결했어요.");
      onChanged();
    } catch (err) {
      setNotice(
        err instanceof ApiError
          ? familyConnectErrorText(err.status, err.data.detail)
          : "가족 구독을 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h3 className="lbl-s mt-12">결제와 이용</h3>
      <p className="sub">
        {sub
          ? `${sub.plan_name ?? "가족 구독"} · ${sub.payer_alias ?? "가족 대표"}님이 결제${sub.test_mode ? " (테스트 결제)" : ""}`
          : "연결된 가족 구독이 없어요."}
      </p>
      <div className="btn-row mt-8">
        <button
          type="button"
          className="btn sec sm"
          disabled={busy || button.disabled}
          aria-describedby={`fb-reason-${familyId}`}
          onClick={() => void connect()}
        >
          {busy ? "연결하는 중…" : button.label}
        </button>
        {button.showUpgradeLink && (
          <Link className="btn pri sm" href="/settings/subscription">
            가족 구독 보기
          </Link>
        )}
      </div>
      <p id={`fb-reason-${familyId}`} className="sub">{button.reason}</p>
      {notice && <p className="sub" role="status">{notice}</p>}
      {billing.attribution.used_by.length === 0 ? (
        <p className="sub">가족이 남긴 이용 기록이 아직 없어요.</p>
      ) : (
        <ul>
          {billing.attribution.used_by.map((u) => (
            <li key={u.member_id} className="rowlink">
              <span className="t"><b>{u.alias}</b><span>이용 기록 {u.used_record_count}번</span></span>
            </li>
          ))}
        </ul>
      )}
      <p className="sub">{billing.attribution.note}</p>
    </>
  );
}

function dissolveConfirmText(name: string | null): string {
  return [
    `'${name || "우리 가족"}' 가족 그룹을 없앨까요?`,
    "",
    "· 공유 중인 이용권은 모두 바로 끊겨요",
    "· 아직 남은 초대 링크는 닫혀요",
    "· 계정과 다른 가족 그룹은 그대로 남아요",
    "· 이미 본 내용은 되돌릴 수 없어요",
  ].join("\n");
}

export function FamilyClient() {
  const { data, error, reload } = useServer<FamilyData>(async (signal) => {
    const groups = await request<{ groups: FamilyGroup[] }>("/api/family/groups", { signal });
    const subs = await request<MySubscriptions>("/api/billing/subscriptions", { signal }).catch(() => ({ subscriptions: [] }));
    const views = await Promise.all(
      groups.groups.map(async (family) => {
        const base = `/api/family/groups/${encodeURIComponent(family.family_id)}`;
        const [optimization, alerts, billing] = await Promise.all([
          request<Optimization>(`${base}/optimization`, { signal }),
          request<{ items: FamilyAlert[] }>(`${base}/alerts`, { signal }),
          request<FamilyBilling>(`${base}/billing`, { signal }),
        ]);
        return { family, optimization, alerts: alerts.items, billing };
      }),
    );
    return { views, subscriptions: subs.subscriptions };
  });

  const [dissolving, setDissolving] = useState<string | null>(null);
  const [dissolveMessage, setDissolveMessage] = useState("");
  const [asking, setAsking] = useState<{ id: string; name: string | null } | null>(null);

  async function dissolveGroup(familyId: string) {
    setAsking(null);
    setDissolving(familyId);
    setDissolveMessage("");
    try {
      await request(`/api/family/groups/${encodeURIComponent(familyId)}`, { method: "DELETE" });
      setDissolveMessage("가족 그룹을 없앴어요. 계정은 그대로 있어요.");
      reload();
    } catch {
      setDissolveMessage("가족 그룹을 없애지 못했어요. 잠시 뒤 다시 시도해 주세요.");
    } finally {
      setDissolving(null);
    }
  }

  return (
    <ProductShell current="/family" back="/" title="가족 통합 최적화">
      {error ? (
        <Failed message={error} onRetry={reload} />
      ) : !data ? (
        <Loading>가족 이용권을 모으고 있어요.</Loading>
      ) : data.views.length === 0 ? (
        <div className="mt-12">
          <p role="status">아직 가족 그룹이 없어요. 직접 만들거나, 가족 대표에게 초대 링크를 받아 주세요.</p>
          <Link className="btn sec sm mt-8" href="/family/alias">
            가족 만들기
          </Link>
        </div>
      ) : (
        data.views.map(({ family, optimization, alerts, billing }) => (
          <section key={family.family_id} className="mt-8">
            <h2 className="lbl-s">
              {family.name || "우리 가족"} · 구성원 {family.member_count}명
            </h2>
            <p className="sub">
              공유된 이용권 {optimization.total_shared_passes}개 · 남은 횟수 합계{" "}
              {optimization.total_remaining_sessions}회
            </p>
            <FamilyAlerts alerts={alerts} />
            {optimization.suggestions.length > 0 && <h3 className="lbl-s mt-12">이렇게 해 보세요</h3>}
            {optimization.suggestions.length > 0 && (
              <ul className="mt-8">
                {optimization.suggestions.map((s) => (
                  <li key={s} className="rowlink">
                    <span className="t">{s}</span>
                  </li>
                ))}
              </ul>
            )}
            {optimization.priority_order.length > 0 && (
              <>
                <h3 className="lbl-s mt-12">먼저 쓸 이용권</h3>
                <ul>
                  {optimization.priority_order.map((p) => (
                    <li key={p.share_id} className="rowlink">
                      <span className="t">
                        <b>{p.business_name || p.product_name || "이용권"}</b>
                        <span>
                          {p.alias} · 남은 {p.remaining_sessions ?? "—"}회 · {daysLabel(p)}
                        </span>
                      </span>
                    </li>
                  ))}
                </ul>
              </>
            )}
            <h3 className="lbl-s mt-12">구성원</h3>
            <ul>
              {optimization.members.map((m) => (
                <li key={m.member_id} className="rowlink">
                  <span className="t">
                    <b>
                      {m.alias}
                      {m.is_minor ? " (미성년)" : ""}
                    </b>
                    <span>
                      공유 {m.shared_pass_count}개 · 남은 {m.remaining_sessions_total}회
                    </span>
                  </span>
                </li>
              ))}
            </ul>
            <FamilyBillingView billing={billing} subscriptions={data.subscriptions} familyId={family.family_id} onChanged={reload} />
            <p className="sub mt-12">{optimization.excluded_note}</p>
            <p className="sub">{optimization.cost_note}</p>
            {family.role === "owner" && (
              <div className="mt-12">
                <button
                  type="button"
                  className="btn sec sm"
                  disabled={dissolving === family.family_id}
                  onClick={() => setAsking({ id: family.family_id, name: family.name })}
                >
                  {dissolving === family.family_id ? "없애는 중…" : "가족 그룹 없애기"}
                </button>
                <p className="sub">
                  계정을 지우지 않고 가족 그룹만 없앨 수 있어요. 공유와 초대 링크는 바로 닫혀요.
                </p>
              </div>
            )}
          </section>
        ))
      )}
      {dissolveMessage && (
        <p className="sub mt-12" role="status">
          {dissolveMessage}
        </p>
      )}
      <ConfirmSheet text={asking && dissolveConfirmText(asking.name)} confirmLabel="없애기"
        onConfirm={() => asking && void dissolveGroup(asking.id)} onClose={() => setAsking(null)} />
    </ProductShell>
  );
}

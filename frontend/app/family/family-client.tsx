"use client";
// 가족 통합 최적화 화면(F08-07) — GET /api/family/groups → GET /api/family/groups/{id}/optimization.
// 동의한 항목만 서버가 계산해 내려 주고, 가격·결제 정보는 공유 범위가 아니어서 표시하지 않아요.
import Link from "next/link";
import { ProductShell } from "@/components/product-shell";
import { Failed, Loading, useServer } from "@/components/td/state";
import { request } from "@/lib/api";

type FamilyGroup = {
  family_id: string;
  name: string | null;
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

type FamilyView = { family: FamilyGroup; optimization: Optimization };

function daysLabel(p: SharedPass): string {
  if (p.days_left === null) return "만료일 미확인";
  if (p.days_left < 0) return `${Math.abs(p.days_left)}일 전 만료`;
  return `${p.days_left}일 남음`;
}

export function FamilyClient() {
  const { data, error, reload } = useServer<FamilyView[]>(async (signal) => {
    const groups = await request<{ groups: FamilyGroup[] }>("/api/family/groups", { signal });
    return Promise.all(
      groups.groups.map(async (family) => ({
        family,
        optimization: await request<Optimization>(
          `/api/family/groups/${encodeURIComponent(family.family_id)}/optimization`,
          { signal },
        ),
      })),
    );
  });

  return (
    <ProductShell current="/family" back="/" title="가족 통합 최적화">
      {error ? (
        <Failed message={error} onRetry={reload} />
      ) : !data ? (
        <Loading>가족 이용권을 모으고 있어요.</Loading>
      ) : data.length === 0 ? (
        <div className="mt-12">
          <p role="status">아직 가족 그룹이 없어요. 가족 대표가 만든 뒤 초대 링크를 받아 주세요.</p>
          <Link className="btn sec sm mt-8" href="/settings">
            설정으로 가기
          </Link>
        </div>
      ) : (
        data.map(({ family, optimization }) => (
          <section key={family.family_id} className="mt-8">
            <h2 className="lbl-s">
              {family.name || "우리 가족"} · 구성원 {family.member_count}명
            </h2>
            <p className="sub">
              공유된 이용권 {optimization.total_shared_passes}개 · 남은 횟수 합계{" "}
              {optimization.total_remaining_sessions}회
            </p>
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
            <p className="sub mt-12">{optimization.excluded_note}</p>
            <p className="sub">{optimization.cost_note}</p>
          </section>
        ))
      )}
    </ProductShell>
  );
}

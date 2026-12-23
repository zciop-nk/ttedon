/**
 * 생활 변화 시나리오 패널의 결정형 도우미 (F02-04 · E2-10-0045 60일 · E2-09-0027 90일 비교).
 *
 * - 선택지 kind·label·계수는 backend/app/twin/extensions.py 의 LIFE_CHANGES 와 1:1로 맞춘다.
 *   (서버에 생활 변화 종류를 더하면 여기에도 같은 kind·label·factor 를 더한다)
 * - 계산(30/60/90일 손실)은 서버 POST /api/twin/life-scenarios 가 하고, 여기서는
 *   고르기 규칙(최대 5개)·미리보기 계수 곱·결과 문구만 만든다. 숫자를 지어내지 않는다.
 */
import type { LifeScenarioComparison } from "./v2-api.ts";
import { formatKrw } from "./v2-format.ts";

export type LifeChangeOption = {
  kind: string;
  label: string;
  /** 주당 이용 가능 횟수에 곱하는 기본 가정값 (서버 LIFE_CHANGES.weekly_factor) */
  factor: number;
  why: string;
};

/** 백엔드 LifeScenariosIn.changes max_length=5 (extensions.MAX_CHANGES) */
export const MAX_LIFE_CHANGES = 5;

/** 화면에 보여 주는 순서. 서버 LIFE_CHANGES 와 같은 11종이며 kind·label·factor 가 서로 같다. */
export const LIFE_CHANGE_OPTIONS: LifeChangeOption[] = [
  { kind: "job_change", label: "이직·취업", factor: 0.7, why: "주간 시간이 줄어든다고 가정" },
  { kind: "relocation", label: "이사", factor: 0.8, why: "이동 거리가 늘어난다고 가정" },
  { kind: "injury", label: "부상·질병", factor: 0.3, why: "당분간 운동이 어렵다고 가정" },
  { kind: "childbirth", label: "출산", factor: 0.4, why: "당분간 운동이 어렵다고 가정" },
  { kind: "business_trip", label: "출장", factor: 0.5, why: "자리를 비우는 날이 많다고 가정" },
  { kind: "childcare", label: "육아·돌봄", factor: 0.6, why: "돌봄 시간이 늘어난다고 가정" },
  { kind: "semester_start", label: "학기 시작", factor: 0.8, why: "평일 시간이 줄어든다고 가정" },
  { kind: "vacation", label: "방학·휴가", factor: 1.3, why: "시간이 늘어난다고 가정" },
  { kind: "remote_work", label: "재택 전환", factor: 1.3, why: "가는 시간이 줄어든다고 가정" },
  { kind: "retirement", label: "퇴사·퇴직", factor: 1.4, why: "낮 시간이 열린다고 가정" },
  { kind: "income_drop", label: "소득 감소", factor: 0.8, why: "지출을 줄인다고 가정" },
];

export function lifeOption(kind: string): LifeChangeOption | null {
  return LIFE_CHANGE_OPTIONS.find((o) => o.kind === kind) ?? null;
}

export function lifeOptionLabel(kind: string): string {
  return lifeOption(kind)?.label ?? kind;
}

export type ToggleLifeChangeResult = {
  selected: string[];
  /** 이미 5개를 골라 새 변화를 더하지 못했을 때 true */
  limitReached: boolean;
};

/**
 * 생활 변화 고르기/빼기. 선택 순서와 무관하게 LIFE_CHANGE_OPTIONS 순서로 돌려준다.
 * 모르는 kind 는 무시하고, 5개를 꽉 채운 뒤 새로 더하려 하면 그대로 두고 limitReached=true.
 */
export function toggleLifeChange(selected: string[], kind: string): ToggleLifeChangeResult {
  if (!lifeOption(kind)) return { selected, limitReached: false };
  if (selected.includes(kind)) {
    return { selected: selected.filter((k) => k !== kind), limitReached: false };
  }
  if (selected.length >= MAX_LIFE_CHANGES) {
    return { selected, limitReached: true };
  }
  const next = new Set([...selected, kind]);
  return {
    selected: LIFE_CHANGE_OPTIONS.map((o) => o.kind).filter((k) => next.has(k)),
    limitReached: false,
  };
}

/**
 * 골라 둔 계수들의 곱을 화면에 미리 보여 줄 때만 쓰는 값. 서버도 같은 방식으로 곱해
 * combined_weekly_factor(4자리 반올림)를 돌려주며, 결과 카드의 숫자는 서버 응답만 쓴다.
 */
export function previewCombinedFactor(selected: string[]): number {
  let factor = 1;
  for (const kind of selected) {
    const option = lifeOption(kind);
    if (option) factor *= option.factor;
  }
  return Math.round(factor * 10000) / 10000;
}

/** 비율을 읽기 쉬운 퍼센트로. 0.7 → "70%", 0.168 → "16.8%" */
export function lifePercent(factor: number): string {
  return `${Math.round(factor * 1000) / 10}%`;
}

/** 고른 변화를 하나씩 적용했을 때 평소 이용 횟수의 몇 %가 되는지. 앞 단계에서 남은 횟수에 다음 비율이 적용돼요. */
export function lifeSteps(selected: string[]): { kind: string; label: string; percent: string }[] {
  return selected
    .filter((kind) => lifeOption(kind))
    .map((kind, i, kinds) => ({
      kind,
      label: lifeOptionLabel(kind),
      percent: lifePercent(previewCombinedFactor(kinds.slice(0, i + 1))),
    }));
}

export type LifeDelta = {
  /** 화면 색 구분용: due(더 나올 수 있음) · good(덜 나올 수 있음) · same(차이 없음) · none(계산 못 함) */
  tone: "due" | "good" | "same" | "none";
  headline: string;
  /** 소멸 예상 횟수 차이. 0이거나 모르면 null */
  sessions: string | null;
};

/** 비교 1건의 차이(delta)를 그대로 문장으로 바꾼다. null 을 0원으로 바꾸지 않는다. */
export function describeLifeDelta(comparison: LifeScenarioComparison): LifeDelta {
  const won = comparison.delta_unused_expiry_value_krw;
  const diff = comparison.delta_unused_sessions;
  const sessions =
    diff === null || diff === 0 ? null : `${diff > 0 ? "+" : "-"}${Math.round(Math.abs(diff) * 100) / 100}회`;
  if (won === null || comparison.direction === null) {
    return { tone: "none", headline: "계산할 수 없어요", sessions: null };
  }
  if (comparison.direction === "more_loss") {
    return { tone: "due", headline: `${formatKrw(Math.abs(won))} 더 나올 수 있어요`, sessions };
  }
  if (comparison.direction === "less_loss") {
    return { tone: "good", headline: `${formatKrw(Math.abs(won))} 덜 나올 수 있어요`, sessions };
  }
  return { tone: "same", headline: "차이 없어요", sessions: null };
}

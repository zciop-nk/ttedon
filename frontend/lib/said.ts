// 말로 전한 기록을 카드에 채우기(순수 함수). 확실한 값만 채우고, 저장은 사용자가 눌렀을 때만 한다.
import type { Pass } from "./types.ts";

const COUNT: Record<string, number> = { 한: 1, 두: 2, 세: 3, 네: 4, 다섯: 5, 여섯: 6, 일곱: 7, 여덟: 8, 아홉: 9, 열: 10 };
/** "두 번 썼어" → 2. 횟수를 말하지 않았으면 1("다녀왔어"). */
export function timesIn(text: string): number {
  const m = text.match(/(\d{1,2}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:번|회)(?!권)/);
  return m ? COUNT[m[1]] ?? Number(m[1]) : 1;
}

const bare = (s: string | null | undefined) => (s ?? "").replace(/\s/g, "").toLowerCase();
export type UsePass = Pick<Pass, "pass_id" | "business" | "contract" | "usage">;
/** 말한 이용권 후보. 업체·상품 이름의 낱말이 들어 있으면 그것만, 없으면 횟수가 있는 이용권 전부. */
export function passesFor<T extends UsePass>(text: string, passes: readonly T[]): T[] {
  const said = bare(text);
  const usable = passes.filter((p) => { const total = p.contract.total_sessions, used = p.usage.used_sessions; return total != null && used != null && used < total; });
  const named = usable.filter((p) => ["필라테스", "헬스", "요가", "PT", "피티", "수영", "골프", "학원", "짐"].some((w) => said.includes(bare(w)) && bare(`${p.business.name}${p.contract.product_name}`).includes(bare(w)))
    || (bare(p.business.name).length > 1 && said.includes(bare(p.business.name))));
  return named.length ? named : usable;
}

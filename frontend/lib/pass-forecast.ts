export type PassInput = { amount: string; total: string; used: string; days: string; weekly: string };

function integer(value: string, max: number) {
  const s = value.trim();
  return /^\d+$/.test(s) && Number(s) <= max ? Number(s) : NaN;
}

export function forecast(input: PassInput) {
  const raw = input.amount.trim();
  const amount = integer(/^\d{1,3}(,\d{3})+$/.test(raw) ? raw.replace(/,/g, "") : raw, 1_000_000_000);
  const total = integer(input.total, 10000);
  const used = integer(input.used, 10000);
  if (!(amount > 0)) return { error: "실제 결제액을 1원부터 10억원까지 정수로 입력해 주세요." };
  if (!(total > 0)) return { error: "계약 횟수는 1~10,000회로 입력해 주세요." };
  if (!(used >= 0 && used <= total)) return { error: "사용 횟수는 0부터 계약 횟수까지 입력해 주세요." };
  const remaining = total - used;
  const value = Math.round(amount * remaining / total);
  if (!input.days.trim() && !input.weekly.trim()) return { remaining, value, plan: null };
  const days = integer(input.days, 3650);
  const weekly = integer(input.weekly, 100);
  if (!(days >= 0 && weekly >= 0)) return { error: "예측하려면 남은 일수(0~3,650)와 주당 횟수(0~100)를 모두 정수로 입력해 주세요." };
  const unused = Math.max(0, remaining - Math.floor(days * weekly / 7));
  return { remaining, value, plan: {
    unused, atRisk: Math.round(amount * unused / total),
    required: days ? Math.ceil(remaining * 7 / days * 10) / 10 : null,
  }};
}

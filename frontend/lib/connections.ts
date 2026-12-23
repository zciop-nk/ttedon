// 연결 상태 표시 — 기능별(메일·캘린더·드라이브) 읽기 전용 동의 여부. 화면 문구는 여기서만 만든다.
// 응답: GET /api/connectors/status (scopes = 실제로 동의받은 범위), GET /api/law/status

export type Capability = "gmail" | "calendar" | "drive";

export const CAPABILITY_META: Record<Capability, { label: string; scope: string; use: string; never: string }> = {
  gmail: { label: "메일", scope: "gmail.readonly", use: "업체 공지 메일을 찾아 확인할 공지로 올려요", never: "메일을 보내거나 지우지 않아요" },
  calendar: { label: "캘린더", scope: "calendar.readonly", use: "기한과 겹치는 일정을 보여 줘요", never: "일정을 만들거나 바꾸지 않아요 (제안만)" },
  drive: { label: "드라이브", scope: "drive.readonly", use: "직접 고른 계약서·영수증만 가져와요", never: "드라이브 전체를 훑거나 파일을 바꾸지 않아요" },
};

export type ConnRow = { capability: Capability; granted: boolean; label: string; use: string; never: string };

export function capabilityRows(scopes: string[] | undefined, connected: boolean): ConnRow[] {
  const got = new Set((scopes ?? []).map((s) => s.split("/").pop() ?? s));
  return (Object.keys(CAPABILITY_META) as Capability[]).map((c) => {
    const m = CAPABILITY_META[c];
    return { capability: c, granted: connected && got.has(m.scope), label: m.label, use: m.use, never: m.never };
  });
}

export function connectHref(apiBase: string, c: Capability): string {
  return `${apiBase}/api/connectors/google/connect?capability=${c}`;
}

export type LawStatus = { configured: boolean; priority_laws: string[]; corpus_laws: string[] };

export function lawLine(s: LawStatus | null): string {
  if (s == null) return "상태를 불러오지 못했어요";
  return s.configured
    ? "국가법령정보센터에서 최신 법을 확인해요. 안 되면 저장해 둔 법령을 쓰고 표시해 드려요"
    : `확인해 둔 법령 사본 ${s.corpus_laws.length}개를 써요 · 실시간 조회는 연결되어 있지 않아요`;
}

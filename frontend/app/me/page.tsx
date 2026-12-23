"use client";
// 나의 떼돈. 이름·기억·목소리·알림·연결·로그아웃을 한곳에서 찾아요. 값을 바꾸는 화면은 설정·기억 화면 그대로예요.
import { useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { LeaveSheet, type Leave } from "@/components/session-actions";
import { Failed, Loading, useServer } from "@/components/td/state";
import { RowLink } from "@/components/td/flow";
import { Face, SCENE } from "@/components/td/ui";
import { api, wave, type ConnectorStatus, type Me, type Memory, type NotificationSettings, type PersonalProfile, type VoicePrefs } from "@/lib/api";
import { limitLabel, quietLabel } from "@/lib/settings";
import { splitMemories } from "@/lib/memory";
import type { Pass } from "@/lib/types";

type Data = { p: PersonalProfile; me: Me | null; mem: Memory[]; eff: NotificationSettings | null; voice: VoicePrefs | null; conn: ConnectorStatus | null; passes: Pass[] };

export default function MyPage() {
  const { data, error, reload } = useServer<Data>(async (signal) => {
    const [p, me, mem, eff, voice, conn, passes] = await Promise.all([wave.personal(signal), wave.me(signal).catch(() => null), wave.memories(signal).catch(() => [] as Memory[]),
      wave.notificationSettings(signal).catch(() => null), wave.voicePrefs(signal).catch(() => null), wave.connectors(signal).catch(() => null), api.passes(signal).catch(() => [] as Pass[])]);
    return { p, me, mem, eff, voice, conn, passes };
  });
  const [leave, setLeave] = useState<Leave>(null);
  const shell = (b: React.ReactNode) => <ProductShell current="/me" title="나의 떼돈">{b}</ProductShell>;
  if (error) return shell(<Failed message={error} onRetry={reload} />);
  if (!data) return shell(<Loading>불러오고 있어요.</Loading>);
  const { active, pending } = splitMemories(data.mem), member = !!data.me?.authenticated;
  const voice = data.voice?.voices.find((v) => v.voice_id === data.voice?.voice)?.label;
  const linked = data.conn?.connectors.filter((c) => c.connected).length ?? 0;
  const sample = !member && data.passes.some((p) => /^사용자 [A-Z]$/.test(p.member?.display_name ?? ""));
  return shell(<>
    <section className="mine"><div><h2>{data.p.display_name ? `${data.p.display_name}님` : "아직 이름을 몰라요"}</h2>
      <p>{member ? data.me?.user?.email ?? "로그인했어요" : "로그인하지 않고 쓰는 중"}</p></div><Face k={data.p.display_name ? SCENE.greet : SCENE.check} /></section>
    {!member && <div className="guard mt-8"><div>{sample && <><b>지금 보이는 약속은 가상 자료예요.</b> 실제 가게나 사람과 관계없어요.<br /></>}24시간이 지나면 기록이 사라져요.</div></div>}

    <h2 className="lbl-s">떼돈이 나를 챙기는 방식</h2>
    <RowLink href="/settings" title="부를 이름" end={data.p.display_name ?? "정하기"} />
    <RowLink href="/memory" title="기억하는 것" sub="직접 확인한 것만 참고해요" end={active.length || pending.length ? `${active.length}개${pending.length ? ` · 확인 전 ${pending.length}` : ""}` : "없음"} />
    <RowLink href="/settings#notify" title="알림" sub={data.eff ? `조용한 시간 ${quietLabel(data.eff.effective.quiet_hours)}` : undefined} end={data.eff ? limitLabel(data.eff.effective.daily_notification_limit) : undefined} />
    <RowLink href="/settings#voice" title="떼돈 목소리" sub="들어 보기를 누를 때만 소리가 나요" end={voice} />
    <RowLink href="/settings#link" title="연결한 서비스" sub="메일과 일정은 읽기만 해요" end={linked ? `${linked}개` : "없음"} />

    <h2 className="lbl-s">모아 보기</h2>
    <RowLink href="/results" title="결과물 보관함" sub="요청서, 보낼 말, 계약서" />
    <RowLink href="/records" title="처리 기록" sub="떼돈이 한 일을 시간순으로" />
    <RowLink href="/notifications" title="알림함" />
    <RowLink href="/guide" title="떼돈이 할 수 있는 일" />

    <h2 className="lbl-s">계정</h2>
    {!member && <RowLink href="/login" title="로그인" sub="다른 기기에서도 이어서 볼 수 있어요" />}
    <RowLink onClick={() => setLeave("logout")} title={member ? "로그아웃" : "나가기"} sub={member ? "기록은 계정에 그대로 남아요" : "지금까지의 기록을 지우고 처음 화면으로 가요"} />
    <RowLink onClick={() => setLeave("reset")} title={<span className="danger">내 데이터 모두 지우기</span>} />
    <LeaveSheet kind={leave} me={data.me} onClose={() => setLeave(null)} />
  </>);
}

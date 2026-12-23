"use client";
// 떼돈에게. 첫 화면과 같은 대화예요. 약속 화면에서 들어오면(?pass=) 그 이용권 이야기를 이어서 해요.
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AgentChat } from "@/components/agent-chat";
import { ActiveGoals } from "@/components/active-goals";
import { Lead, RowLink } from "@/components/td/flow";
import { SCENE } from "@/components/td/ui";
import { api } from "@/lib/api";
import { placeOf } from "@/lib/today";

export default function Page() { return <Suspense><Agent /></Suspense>; }

function Agent() {
  const passId = useSearchParams().get("pass") ?? undefined;
  const [about, setAbout] = useState("");
  useEffect(() => {
    if (!passId) return;
    const ac = new AbortController();
    api.passes(ac.signal).then((all) => { const p = all.find((x) => x.pass_id === passId); if (p) setAbout(placeOf(p)); }).catch(() => {});
    return () => ac.abort();
  }, [passId]);
  return <AgentChat key={passId ?? "all"} current="/agent" title="떼돈" passId={passId} about={about || undefined}
    suggest={passId ? ["몇 번 남았어?", "만료일 언제야?"] : undefined}
    intro={<><Lead face={SCENE.speak} title="무엇을 챙겨 드릴까요?">약속을 읽고 답해 드려요. 바꾸거나 보내는 건 항상 직접 정하세요.</Lead>
      {!passId && <><RowLink href="/guide" title="떼돈이 할 수 있는 일" sub="맡길 수 있는 일과 직접 해야 하는 일" />
      <RowLink href="/transfers" title="이용권을 넘기거나 넘겨받고 싶어요" sub="계약 조건을 살펴보고 물어볼 말을 준비해요" /></>}
      <ActiveGoals /></>} />;
}

"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { request } from "@/lib/api";
import { destination, detail, labels, type Dashboard } from "@/lib/money-agenda";

function Agenda() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    request<Dashboard>("/api/personal/money-dashboard", { signal: ctl.signal })
      .then(body => { if (!ctl.signal.aborted) setData(body); })
      .catch(() => { if (!ctl.signal.aborted) setFailed(true); });
    return () => ctl.abort();
  }, [attempt]);

  if (failed) return <button type="button" className="btn sec" onClick={() => {
    setFailed(false);
    retry(n => n + 1);
  }}>확인할 일 다시 불러오기</button>;
  if (!data) return <p role="status">확인할 일을 모으고 있어요.</p>;
  const { items } = data.agenda;
  const { projected_unused_value: forecast, projection_unknown_count: unknown } = data.summary;
  return <>
    <p className="sub">{data.as_of} 기준 · 확인할 일 {items.length}건</p>
    {forecast > 0 && <p>지금 속도로 이용하면 만료 때 약 {forecast.toLocaleString("ko-KR")}원어치가 남을 수 있어요.</p>}
    {unknown > 0 && <p className="help">예측하기 어려운 이용권 {unknown}개는 예상액에서 제외했어요.</p>}
    <ol>{items.map((item, index) => (
      <li key={[item.source, item.id, item.kind].join(":")}>
        <Link className="rowlink" href={destination(item)}>
          <span>{index + 1}. {labels[item.kind]}<br /><small>{detail(item)}</small></span>
        </Link>
      </li>
    ))}</ol>
  </>;
}

export function MoneyAgenda() {
  const [open, setOpen] = useState(false);
  return <details className="fold" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>내 돈 확인할 일과 예상 미사용 금액</summary>
    {open && <Agenda />}
  </details>;
}

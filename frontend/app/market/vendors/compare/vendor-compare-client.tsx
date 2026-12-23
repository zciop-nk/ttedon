"use client";
/**
 * /market/vendors/compare — 업체 비교 (F03-07).
 * GET /api/market/vendors/compare?industry=... 또는 ?vendor_ids=a&vendor_ids=b.
 * 같은 업종 업체만 나란히 비교하고, 가격 표본이 3건 미만인 업체는 순위를 매기지 않아요.
 */
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ProductShell } from "@/components/product-shell";
import { State } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { errorMessage, passTools, request } from "@/lib/api";
import { vendorMetricText, vendorTitle, type VendorCompare } from "@/lib/pass-tools";

type VendorRow = {
  vendor_id: string;
  name: string;
  branch: string | null;
  industry: string;
  region: string;
  district: string;
  neighborhood: string | null;
  business_status_label: string;
};

const MAX_PICK = 4;

export function VendorCompareClient() {
  const [vendors, setVendors] = useState<VendorRow[] | null>(null);
  const [industry, setIndustry] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [data, setData] = useState<VendorCompare | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [loadErr, setLoadErr] = useState("");

  const runCompare = useCallback(async (params: { industry?: string; vendor_ids?: string[] }) => {
    setBusy(true);
    setErr("");
    try {
      const r = await passTools.compareVendors(params);
      setData(r);
    } catch (e) {
      setErr(errorMessage(e));
      setData(null);
    } finally {
      setBusy(false);
    }
  }, []);

  const loadVendors = useCallback(() => {
    request<{ count: number; items: VendorRow[] }>("/api/market/vendors")
      .then((r) => {
        setLoadErr("");
        setVendors(r.items);
        const first = r.items[0]?.industry ?? "";
        if (first) {
          setIndustry(first);
          void runCompare({ industry: first });
        }
      })
      .catch((e) => setLoadErr(errorMessage(e)));
  }, [runCompare]);

  useEffect(() => {
    loadVendors();
  }, [loadVendors]);

  const sameIndustry = (vendors ?? []).filter((v) => v.industry === industry);
  const toggle = (id: string) => {
    setPicked((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : cur.length >= MAX_PICK ? cur : [...cur, id]));
  };

  const industries = Array.from(new Set((vendors ?? []).map((v) => v.industry)));

  return (
    <ProductShell current="/market" back="/market" title="업체 비교">
      <p className="p mt-8">
        같은 업종 업체를 나란히 놓고 가격 표본·양도 매물·내 이용권을 비교해요. 가격 표본이 3건 미만인 업체는 중앙값만 보여 주고 순위를 매기지 않아요.
      </p>

      {loadErr && (
        <State face="E14" title="업체 목록을 불러오지 못했어요" alert action={<button type="button" className="btn pri" onClick={loadVendors}>다시 불러오기</button>}>
          {loadErr}
        </State>
      )}
      {vendors === null && !loadErr && <p className="sub mt-12" role="status">업체 목록을 불러오고 있어요.</p>}
      {vendors !== null && vendors.length === 0 && (
        <State face="E10" title="비교할 업체가 아직 없어요" action={<Link className="btn pri" href="/market/prices">가격·업체 남기러 가기</Link>}>
          먼저 업체 마스터에 같은 업종 업체를 등록하면 여기서 나란히 비교할 수 있어요.
        </State>
      )}

      {vendors !== null && vendors.length > 0 && (
        <>
          <section className="mt-16" aria-labelledby="vc-industry">
            <h2 className="grp" id="vc-industry">업종 고르기</h2>
            <div className="v41-chips" role="group" aria-label="비교할 업종">
              {industries.map((x) => (
                <button key={x} type="button" className="v41-chip" aria-pressed={industry === x} disabled={busy} onClick={() => { setPicked([]); setIndustry(x); void runCompare({ industry: x }); }}>
                  {x} <b className="num">{vendors.filter((v) => v.industry === x).length}</b>
                </button>
              ))}
            </div>
          </section>

          <section className="mt-16" aria-labelledby="vc-pick">
            <h2 className="grp" id="vc-pick">{industry} 업체 중에서 고르기</h2>
            <p className="help">최대 {MAX_PICK}개 업체까지 고를 수 있어요. 고르지 않으면 같은 업종 전체(최대 8개)를 비교해요.</p>
            <div className="pt-vendor-pick" role="group" aria-label="비교할 업체 고르기">
              {sameIndustry.map((v) => (
                <label key={v.vendor_id} className="pt-vendor-check">
                  <input
                    type="checkbox"
                    checked={picked.includes(v.vendor_id)}
                    disabled={busy || (!picked.includes(v.vendor_id) && picked.length >= MAX_PICK)}
                    onChange={() => toggle(v.vendor_id)}
                  />
                  <span className="t">
                    <b>{vendorTitle(v)}</b>
                    <span>
                      {v.district} {v.neighborhood ?? ""} · {v.business_status_label}
                    </span>
                  </span>
                </label>
              ))}
            </div>
            <div className="btn-row mt-12">
              <button
                type="button"
                className="btn pri"
                disabled={busy || picked.length < 1}
                onClick={() => runCompare({ vendor_ids: picked })}
              >
                {busy ? "비교하는 중…" : `고른 업체 ${picked.length}개 비교하기`}
              </button>
              <button type="button" className="btn sec" disabled={busy} onClick={() => runCompare({ industry })}>
                같은 업종 전체 비교
              </button>
            </div>
          </section>
        </>
      )}

      {err && <div className="td-err mt-12" role="alert">{err}</div>}

      {data && (
        <section className="mt-24" aria-labelledby="vc-result">
          <h2 className="grp" id="vc-result">
            {data.industry} 업체 {data.count}곳 비교
          </h2>
          {data.count === 0 ? (
            <p className="sub">이 업종에 등록된 업체가 없어요.</p>
          ) : (
            <>
              {data.summary.highlights.length > 0 && (
                <ul className="pt-highlights" aria-label="비교 요약">
                  {data.summary.highlights.map((h) => (
                    <li key={h}>{h}</li>
                  ))}
                </ul>
              )}
              <div className="pt-cmp-wrap mt-12">
                <table className="pt-cmp">
                  <caption className="cap">기준일 {data.as_of} · {data.note}</caption>
                  <thead>
                    <tr>
                      <th scope="col">비교 항목</th>
                      {data.vendors.map((v) => (
                        <th scope="col" key={v.vendor_id}>
                          <span className="pt-cmp-name">{vendorTitle(v)}</span>
                          <span className="pt-cmp-badges">
                            <Chip tone={v.rankable ? "forest" : "line"} sm>
                              {v.rankable ? "가격 순위 가능" : "표본 부족"}
                            </Chip>
                          </span>
                          <span className="pt-cmp-sub">
                            {v.district} {v.neighborhood ?? ""}
                          </span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.criteria.map((c) => (
                      <tr key={c.key}>
                        <th scope="row">{c.label}</th>
                        {data.vendors.map((v) => (
                          <td key={v.vendor_id}>{vendorMetricText(v, c.key)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="stack mt-16">
                {data.vendors.map((v) => (
                  <div className="paper" key={v.vendor_id}>
                    <span className="v41-doc-kicker">{v.industry} · {v.district}</span>
                    <h3 className="v41-doc-title">{vendorTitle(v)}</h3>
                    <div className="v41-doc-ledger">
                      <div className="v41-doc-row">
                        <span className="k">사업자 상태</span>
                        <span className="v">{v.business_status_label}{v.business_status_checked ? "" : " (확인 안 됨)"}</span>
                      </div>
                      <div className="v41-doc-row">
                        <span className="k">가격 표본</span>
                        <span className="v">
                          {v.price.count}건
                          <small>
                            공개 {v.price.public_sample_count} · 검증 제보 {v.price.verified_report_count}
                            {v.price.latest_observed_on ? ` · 최근 ${v.price.latest_observed_on}` : ""}
                          </small>
                        </span>
                      </div>
                      <div className="v41-doc-row">
                        <span className="k">양도 매물</span>
                        <span className="v">
                          {v.transfer.listing_count}건
                          {v.transfer.lowest_price != null && <small>가장 싼 매물 {v.transfer.lowest_price.toLocaleString("ko-KR")}원</small>}
                        </span>
                      </div>
                      <div className="v41-doc-row">
                        <span className="k">내 이용권</span>
                        <span className="v">
                          {v.my_pass_count}장
                          {v.my_passes[0] && <small>{v.my_passes[0].product_name} · 남은 {v.my_passes[0].remaining_sessions ?? "?"}회</small>}
                        </span>
                      </div>
                    </div>
                    {v.badges.length > 0 && (
                      <p className="pt-badges">
                        {v.badges.map((b) => (
                          <Chip key={b} tone="" sm>{b}</Chip>
                        ))}
                      </p>
                    )}
                    {v.my_passes[0] && (
                      <Link className="link" href={`/passes/${encodeURIComponent(v.my_passes[0].pass_id)}`}>
                        내 이용권 보기
                      </Link>
                    )}
                  </div>
                ))}
              </div>
              <p className="cap mt-12">{data.note}</p>
            </>
          )}
        </section>
      )}
    </ProductShell>
  );
}

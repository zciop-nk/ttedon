"use client";
/**
 * /evidence — 증빙 검색(F09-06) + 증빙 묶음(F04-08 · F09-07).
 * GET /api/evidence-items/search?q=... · POST /api/evidence-bundles → GET .../download.
 * 원본 파일은 저장하지 않고 마스킹 원문·요약에서 찾아요.
 */
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { EvidenceBundleButton } from "@/components/evidence-bundle-button";
import { ProductShell } from "@/components/product-shell";
import { EvidenceCard, Fold, State } from "@/components/td/flow";
import { Chip } from "@/components/td/ui";
import { api, errorMessage, passTools } from "@/lib/api";
import { formatDate } from "@/lib/copy";
import {
  bundleSummary,
  highlightParts,
  safeDownloadName,
  type EvidenceBundle,
  type EvidenceSearchResult,
} from "@/lib/pass-tools";
import { downloadFile } from "@/lib/plan-price";
import { placeOf } from "@/lib/today";
import type { Pass } from "@/lib/types";

const KINDS: [string, string][] = [
  ["", "모든 종류"],
  ["contract", "계약서"],
  ["receipt", "영수증"],
  ["sms", "문자"],
  ["notice", "공지"],
  ["usage_record", "이용 기록"],
];

export function EvidenceClient() {
  const [passes, setPasses] = useState<Pass[]>([]);
  const [q, setQ] = useState("");
  const [passFilter, setPassFilter] = useState("");
  const [kind, setKind] = useState("");
  const [result, setResult] = useState<EvidenceSearchResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [bundles, setBundles] = useState<EvidenceBundle[]>([]);
  const [bundlePass, setBundlePass] = useState("");
  const [bundleBusy, setBundleBusy] = useState(false);
  const [bundleMsg, setBundleMsg] = useState("");
  const [bundleErr, setBundleErr] = useState("");
  const [bundleTick, setBundleTick] = useState(0);

  useEffect(() => {
    const ac = new AbortController();
    api
      .passes(ac.signal)
      .then((all) => {
        if (!ac.signal.aborted) setPasses(all);
      })
      .catch(() => {});
    return () => ac.abort();
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    passTools
      .bundles(passFilter ? { pass_id: passFilter } : {}, ac.signal)
      .then((r) => {
        if (!ac.signal.aborted) setBundles(r.items);
      })
      .catch(() => {});
    return () => ac.abort();
  }, [passFilter, bundleTick]);

  async function search(e?: FormEvent) {
    e?.preventDefault();
    if (busy) return;
    if (!q.trim()) {
      setErr("찾을 키워드를 입력해 주세요.");
      setResult(null);
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const r = await passTools.searchEvidence({
        q: q.trim(),
        ...(passFilter ? { pass_id: passFilter } : {}),
        ...(kind ? { kind } : {}),
      });
      setResult(r);
    } catch (e2) {
      setErr(errorMessage(e2));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  async function bundlePassEvidence() {
    if (!bundlePass || bundleBusy) return;
    setBundleBusy(true);
    setBundleMsg("");
    setBundleErr("");
    try {
      const b = await passTools.createBundle({ pass_id: bundlePass });
      await downloadFile(passTools.bundleDownloadPath(b.bundle_id), safeDownloadName(b.filename));
      setBundleMsg(
        b.item_count > 0
          ? `증빙 ${b.item_count}개를 ZIP으로 묶어 내려받았어요.`
          : "이 이용권에 연결된 증빙이 아직 없어 요약만 담긴 ZIP을 내려받았어요.",
      );
      setBundleTick((n) => n + 1);
    } catch (e2) {
      setBundleErr(errorMessage(e2));
    } finally {
      setBundleBusy(false);
    }
  }

  async function downloadBundle(b: EvidenceBundle) {
    setBundleErr("");
    try {
      await downloadFile(passTools.bundleDownloadPath(b.bundle_id), safeDownloadName(b.filename));
    } catch (e2) {
      setBundleErr(errorMessage(e2));
    }
  }

  const passName = (id: string | null) => {
    const p = passes.find((x) => x.pass_id === id);
    return p ? placeOf(p) : id ?? "연결 안 된 증빙";
  };

  return (
    <ProductShell current="/passes" back="/passes" title="증빙 검색·묶음">
      <p className="p mt-8">
        증빙에 저장된 원문에서 키워드를 찾아요. 이용권이나 사건의 증빙은 ZIP 한 파일로 묶어 내려받을 수 있어요.
      </p>

      <form className="pt-search mt-16" onSubmit={search} role="search">
        <div className="field">
          <label htmlFor="ev-q">키워드</label>
          <div className="pt-search-row">
            <input
              id="ev-q"
              className="inp"
              value={q}
              maxLength={200}
              placeholder="예: 위약금, 환불, 2,400,000"
              onChange={(e) => setQ(e.target.value)}
            />
            <button type="submit" className="btn pri" disabled={busy}>
              {busy ? "찾는 중…" : "찾기"}
            </button>
          </div>
          <p className="help">여러 단어는 띄어 써서 모두 들어 있는 증빙만 찾아요. 띄어쓰기가 달라도 찾아요.</p>
        </div>
        <div className="pt-search-filters">
          <div className="field">
            <label htmlFor="ev-pass">이용권</label>
            <select id="ev-pass" className="inp" value={passFilter} onChange={(e) => setPassFilter(e.target.value)}>
              <option value="">모든 이용권</option>
              {passes.map((p) => (
                <option key={p.pass_id} value={p.pass_id}>
                  {placeOf(p)} · {p.contract.product_name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="ev-kind">증빙 종류</label>
            <select id="ev-kind" className="inp" value={kind} onChange={(e) => setKind(e.target.value)}>
              {KINDS.map(([v, label]) => (
                <option key={v} value={v}>
                  {label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </form>

      {err && <div className="td-err mt-12" role="alert">{err}</div>}

      {result && (
        <section className="mt-20" aria-labelledby="ev-result-title">
          <h2 className="grp" id="ev-result-title">
            &lsquo;{result.query}&rsquo; 검색 결과 {result.total}건
          </h2>
          {result.items.length === 0 ? (
            <p className="sub">이 키워드가 들어간 증빙을 찾지 못했어요. 다른 말로 찾아보거나 이용권 필터를 풀어 보세요.</p>
          ) : (
            <>
              <p className="cap">{result.note}</p>
              <div className="stack mt-12">
                {result.items.map((hit) => (
                  <EvidenceCard
                    key={hit.evidence_id}
                    source={`${hit.kind_label}${hit.filename ? ` · ${hit.filename}` : ""}`}
                    where={hit.created_at ? formatDate(hit.created_at.slice(0, 10)) : undefined}
                    status={<Chip tone="forest" sm>{hit.text_source_label}</Chip>}
                  >
                    <p className="p mt-8">
                      {hit.linked_pass ? (
                        <Link className="link" href={`/passes/${encodeURIComponent(hit.linked_pass.pass_id)}`}>
                          {hit.linked_pass.place} · {hit.linked_pass.product_name}
                        </Link>
                      ) : (
                        passName(hit.pass_id)
                      )}
                      {hit.status_label ? ` · ${hit.status_label}` : ""}
                    </p>
                    <p className="cap mt-4">
                      걸린 곳: {hit.matched_in.join(" · ")} · 걸린 횟수 {hit.match_count}회
                      {hit.business_name ? ` · ${hit.business_name}` : ""}
                    </p>
                    {hit.snippets.map((s, i) => (
                      <blockquote key={i} className="pt-snippet">
                        {highlightParts(s.text, s.highlights).map((part, j) =>
                          part.hit ? <mark key={j}>{part.text}</mark> : <span key={j}>{part.text}</span>,
                        )}
                      </blockquote>
                    ))}
                    {hit.snippets.length === 0 && (
                      <p className="cap mt-4">원문이 아니라 {hit.matched_in.join("·")}에서 찾았어요.</p>
                    )}
                    <div className="btn-row mt-12">
                      {hit.pass_id && (
                        <Link className="btn sec sm" href={`/passes/${encodeURIComponent(hit.pass_id)}`}>
                          이용권 보기
                        </Link>
                      )}
                      <EvidenceBundleButton
                        evidenceIds={[hit.evidence_id]}
                        label="이 증빙 ZIP으로 받기"
                      />
                    </div>
                  </EvidenceCard>
                ))}
              </div>
              <div className="mt-16">
                <EvidenceBundleButton
                  evidenceIds={result.items.map((x) => x.evidence_id)}
                  label={`검색 결과 ${result.items.length}개 ZIP으로 묶기`}
                  className="btn sec"
                />
              </div>
            </>
          )}
        </section>
      )}

      {!result && !busy && (
        <State face="E12" title="증빙 원문에서 찾아보세요">
          계약서·영수증·문자·공지에 적힌 말을 키워드로 찾아요. 찾은 증빙은 ZIP으로 묶어 바로 내려받을 수 있어요.
        </State>
      )}

      <section className="mt-24" aria-labelledby="ev-bundle-title">
        <h2 className="grp" id="ev-bundle-title">증빙 묶음 받기</h2>
        <Fold title="이용권 증빙을 ZIP 한 파일로" sub="마스킹 원문·요약과 목록을 함께 담아요" open>
          <div className="field">
            <label htmlFor="ev-bundle-pass">묶을 이용권</label>
            <select id="ev-bundle-pass" className="inp" value={bundlePass} onChange={(e) => setBundlePass(e.target.value)}>
              <option value="">이용권을 골라 주세요</option>
              {passes.map((p) => (
                <option key={p.pass_id} value={p.pass_id}>
                  {placeOf(p)} · {p.contract.product_name}
                </option>
              ))}
            </select>
          </div>
          <button type="button" className="btn pri mt-12" disabled={!bundlePass || bundleBusy} onClick={bundlePassEvidence}>
            {bundleBusy ? "묶는 중…" : "이용권 증빙 ZIP으로 받기"}
          </button>
          {bundleMsg && <p className="guard mt-12" role="status">{bundleMsg}</p>}
          {bundleErr && <div className="td-err mt-12" role="alert">{bundleErr}</div>}
          <p className="cap mt-8">
            떼돈은 원본 사진·PDF 파일을 저장하지 않아요. 저장된 마스킹 원문과 요약, 증빙 목록(manifest)을 ZIP에 담아요.
          </p>
        </Fold>

        <h3 className="lbl-s mt-16">최근 묶음 {bundles.length}건</h3>
        {bundles.length === 0 ? (
          <p className="sub">아직 받은 증빙 묶음이 없어요.</p>
        ) : (
          <div className="set">
            {bundles.map((b) => (
              <div className="sr2" key={b.bundle_id}>
                <span className="tx">
                  <b>{b.title}</b>
                  <span>{bundleSummary(b)}</span>
                </span>
                <button type="button" className="btn sec sm" onClick={() => downloadBundle(b)}>
                  ZIP 다시 받기
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </ProductShell>
  );
}

"""로컬 리랭커 전후 비교 — 같은 코퍼스·질문·필터로 BM25 단독 vs BM25 + 로컬 리랭킹.

- 유료 API 호출 0원: BM25 색인만 쓴다(``embedder=None``). Dense·Hybrid는 키가 있을 때
  ``--with-dense`` 같은 별도 실험이 필요하고 이 스크립트 범위 밖이다.
- 리랭커: ``app.rag.reranker.LocalLexicalReranker`` (유료 호출 없음, 결정적).
- 지표: Hit@1·Hit@3·Hit@5, MRR@5, 근거 출처 일치율@3, 무근거 질문 오반환율,
  질의 지연 p50·p95 ms, dev/holdout 나눠 보기, 실패 사례.
- 가중치는 dev 분할에서만 고르고(``app.rag.reranker.DEFAULT_WEIGHTS``) holdout으로 따로 확인한다.

    # 저장소 루트에서 — 키 불필요, 비용 0
    uv run --project backend python eval/experiments/rag_rerank_eval.py --tag local-rerank-v1
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hit_at_3 as H  # noqa: E402

KMAX = 5


def _sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=H.ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def build(rerank: bool):
    sys.path.insert(0, str(H.ROOT / "backend"))
    from app.rag.tools import build_searcher

    searcher = build_searcher(H.CORPUS, embedder=None, rerank=rerank)
    return searcher


def citation_match(row_ids: list[str], gold: list[str]) -> bool:
    docs = {g.split(":", 1)[0] for g in gold}
    return any(r.split(":", 1)[0] in docs for r in row_ids[:3])


def run_config(name: str, rerank: bool, questions: list[dict], corpus: dict) -> dict:
    try:
        searcher = build(rerank)
    except Exception as e:  # noqa: BLE001
        return {"status": "not_measured", "reason": f"색인 실패 {type(e).__name__}: {e}"}
    try:  # 워밍업: 1차 호출의 캐시·JIT 성향을 지연 측정에서 뺀다
        searcher.search("폐업 환급", k=KMAX, mode="bm25", as_of="2026-12-18")
    except Exception:  # noqa: BLE001
        pass
    lat: list[float] = []
    per_q: list[dict] = []
    for q in questions:
        f = q["filters"]
        t0 = time.perf_counter()
        try:
            resp = searcher.search(
                q["question"],
                k=KMAX,
                mode="bm25",
                kinds=f.get("kinds"),
                applies_to=f.get("applies_to"),
                as_of=f.get("as_of"),
            )
        except Exception as e:  # noqa: BLE001 — 한 문항 실패는 설정 전체 미측정
            return {"status": "not_measured", "reason": f"{type(e).__name__}: {e}"}
        lat.append((time.perf_counter() - t0) * 1000)
        ids = [r["id"] for r in resp.rows]
        as_of = f.get("as_of")
        present = H.gold_in_corpus(q["gold"], corpus, as_of) if q["answerable"] else []
        per_q.append(
            {
                "id": q["id"],
                "split": q["split"],
                "answerable": q["answerable"],
                "present": present,
                "rank": H.first_hit_rank(ids, present) if present else None,
                "cite": citation_match(ids, present) if present else None,
                "retrieved": ids,
                "has_rerank_score": any("rerank_score" in r for r in resp.rows),
            }
        )

    def summarize(rows: list[dict]) -> dict:
        scored = [p for p in rows if p["answerable"] and p["present"]]
        noans = [p for p in rows if not p["answerable"]]
        n = len(scored) or 1

        def hit(k: int) -> float:
            return round(sum(1 for p in scored if p["rank"] and p["rank"] <= k) / n, 4)

        return {
            "hit@1": hit(1),
            "hit@3": hit(3),
            "hit@5": hit(5),
            "mrr@5": round(
                sum(1 / p["rank"] for p in scored if p["rank"] and p["rank"] <= 5) / n, 4
            ),
            "citation_match@3": round(sum(1 for p in scored if p["cite"]) / n, 4),
            "no_evidence_wrong_return_rate": (
                round(sum(1 for p in noans if p["retrieved"]) / len(noans), 4) if noans else None
            ),
            "n_scored": len(scored),
            "misses": [p["id"] for p in scored if p["rank"] is None],
        }

    lat_sorted = sorted(lat)
    return {
        "status": "measured",
        "reranked": any(p["has_rerank_score"] for p in per_q),
        "k": KMAX,
        "all": summarize(per_q),
        "dev": summarize([p for p in per_q if p["split"] == "dev"]),
        "holdout": summarize([p for p in per_q if p["split"] == "holdout"]),
        "latency_ms_p50": round(statistics.median(lat), 2) if lat else None,
        "latency_ms_p95": (
            round(lat_sorted[int(0.95 * (len(lat_sorted) - 1))], 2) if lat else None
        ),
        "per_question": [
            {k: p[k] for k in ("id", "split", "answerable", "rank", "retrieved")} for p in per_q
        ],
    }


def to_md(res: dict) -> str:
    head = (
        f"- 커밋 `{res['git_sha']}` · {res['run_at']} · 질문 {res['n_questions']} · "
        f"분할 {res['split']} · k={KMAX}"
    )
    lines = [
        f"# RAG 로컬 리랭커 비교 — {res['tag']}",
        "",
        head,
        "- 같은 코퍼스·질문·필터·정답 매칭. BM25만(유료 임베딩 호출 0원).",
        "- 미측정은 숫자를 채우지 않음",
        "",
        "| 설정 | 상태 | 리랭킹 | Hit@1 | Hit@3 | Hit@5 | MRR@5 | 출처일치@3 "
        "| 무근거 오반환 | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, r in res["configs"].items():
        if r["status"] != "measured":
            lines.append(f"| {name} | 미측정: {r['reason'][:60]} |" + " — |" * 8)
            continue
        s = r["all"]
        reranked = "예" if r["reranked"] else "아니오"
        lines.append(
            f"| {name} | 측정 | {reranked} | {s['hit@1']} | {s['hit@3']} | "
            f"{s['hit@5']} | {s['mrr@5']} | {s['citation_match@3']} | "
            f"{s['no_evidence_wrong_return_rate']} | {r['latency_ms_p50']} | "
            f"{r['latency_ms_p95']} |"
        )
    lines += [
        "",
        "## 나눠 보기",
        "",
        "| 설정 | split | Hit@1 | Hit@3 | MRR@5 | 채점 문항 | 실패 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, r in res["configs"].items():
        if r["status"] != "measured":
            continue
        for split in ("dev", "holdout"):
            s = r[split]
            lines.append(
                f"| {name} | {split} | {s['hit@1']} | {s['hit@3']} | {s['mrr@5']} | "
                f"{s['n_scored']} | {', '.join(s['misses']) or '-'} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
    ap.add_argument("--tag", default="latest")
    args = ap.parse_args()
    data = H.load_questions()
    corpus = H.load_corpus()
    qs = [q for q in data["questions"] if args.split == "all" or q["split"] == args.split]
    res = {
        "tag": args.tag,
        "git_sha": _sha(),
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": args.split,
        "n_questions": len(qs),
        "configs": {
            "bm25_no_rerank": run_config("bm25_no_rerank", False, qs, corpus),
            "bm25_local_rerank": run_config("bm25_local_rerank", True, qs, corpus),
        },
    }
    out = H.RESULTS / datetime.now().strftime("%Y-%m-%d")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"rag_rerank_{args.tag}.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / f"rag_rerank_{args.tag}.md").write_text(to_md(res), encoding="utf-8")
    print(to_md(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

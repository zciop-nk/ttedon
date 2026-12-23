"""로컬 리랭커(app/rag/reranker.py) 단위·회귀 테스트 (유료 API 호출 0원)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app.rag.index import build_index
from app.rag.ingest import chunk_corpus, load_corpus
from app.rag.reranker import DEFAULT_WEIGHTS, LocalLexicalReranker, Reranker
from app.rag.search import HybridSearcher
from app.rag.tools import build_searcher

FIX = Path(__file__).parent / "fixtures" / "rag"
ROOT = Path(__file__).resolve().parents[2]
AFTER = "2026-12-18"
DATASET = ROOT / "eval" / "datasets" / "retrieval_questions.json"
CORPUS = ROOT / "data" / "sources"


@pytest.fixture(scope="module")
def chunks():
    return chunk_corpus(load_corpus(FIX), max_chars=150)


@pytest.fixture(scope="module")
def index(chunks):
    return build_index(chunks)


@pytest.fixture(scope="module")
def reranked(index):
    return HybridSearcher(index, reranker=LocalLexicalReranker(index))


def test_local_reranker_satisfies_protocol_and_has_dev_weights():
    assert isinstance(LocalLexicalReranker(), Reranker)
    assert set(DEFAULT_WEIGHTS) == {"prior", "coverage", "term_freq", "header", "bigram"}


def test_reranker_orders_by_match_and_is_deterministic(index):
    rr = LocalLexicalReranker(index)
    rows = [
        {"id": "a", "text": "관계없는 안내 문장이다.", "title": "안내", "score": 5.0, "rank": 1},
        {
            "id": "b",
            "text": "사업자가 폐업하여 남은 금액을 환급한다.",
            "title": "폐업 환급",
            "score": 3.0,
            "rank": 2,
        },
        {
            "id": "c",
            "text": "폐업 시 환급 기준은 다음과 같다.",
            "title": "표준약관",
            "score": 1.0,
            "rank": 3,
        },
    ]
    first = rr.rerank("폐업 환급", rows)
    second = rr.rerank("폐업 환급", rows)
    assert first == second  # 결정적
    assert [i for i, _ in first][0] == 1  # 질의어를 가장 잘 담은 행이 앞으로
    scores = [s for _, s in first]
    assert scores == sorted(scores, reverse=True)
    # 후보 밖의 행을 새로 만들지 않는다
    assert sorted(i for i, _ in first) == [0, 1, 2]


def test_reranker_tie_breaks_by_first_stage_order():
    rr = LocalLexicalReranker()
    rows = [
        {"id": "x", "text": "같은 문장", "score": 2.0, "rank": 1},
        {"id": "y", "text": "같은 문장", "score": 2.0, "rank": 2},
    ]
    assert [i for i, _ in rr.rerank("문장", rows)] == [0, 1]


def test_reranker_hands_concentrated_match_into_rerank_score_without_touching_score(
    reranked, index, chunks
):
    query = "센터가 폐업했어요 환급"
    resp = reranked.search(query, k=3, mode="bm25", as_of=AFTER)
    assert resp.rows
    # 리랭킹 점수가 붙고 rank는 1..k, 점수는 내림차순
    assert all("rerank_score" in r for r in resp.rows)
    assert [r["rank"] for r in resp.rows] == list(range(1, len(resp.rows) + 1))
    rr_scores = [r["rerank_score"] for r in resp.rows]
    assert rr_scores == sorted(rr_scores, reverse=True)

    # 행의 score는 1차 BM25 점수 그대로 (근거 게이트 하한이 쓰는 눈금)
    allowed = reranked.candidates(as_of=date.fromisoformat(AFTER))
    raw = dict(index.bm25.scores("센터가 폐업했어요 환급", allowed))
    for row in resp.rows:
        assert row["score"] == round(raw[row["id"]], 6)


def test_rerank_flag_off_keeps_first_stage_rows_and_no_rerank_score(chunks):
    index = build_index(chunks)
    plain = HybridSearcher(index).search("폐업 환급", k=3, mode="bm25", as_of=AFTER)
    assert plain.rows and all("rerank_score" not in r for r in plain.rows)


def test_reranker_failure_falls_back_to_first_stage_order(index):
    class Broken:
        name = "broken"

        def rerank(self, query, rows):
            raise RuntimeError("upstream down")

    s = HybridSearcher(index, reranker=Broken())
    resp = s.search("폐업 환급", k=3, mode="bm25", as_of=AFTER)
    plain = HybridSearcher(index).search("폐업 환급", k=3, mode="bm25", as_of=AFTER)
    assert [r["id"] for r in resp.rows] == [r["id"] for r in plain.rows]
    assert any("리랭킹 실패" in n for n in resp.notes)


def test_partial_rerank_result_keeps_remaining_candidates(index):
    class TopOne:
        name = "top-one"

        def rerank(self, query, rows):
            return [(len(rows) - 1, 9.0)]  # 마지막 후보 하나만 반환

    s = HybridSearcher(index, reranker=TopOne())
    resp = s.search("폐업 환급", k=3, mode="bm25", as_of=AFTER)
    assert len(resp.rows) == 3
    assert resp.rows[0]["rerank_score"] == 9.0  # 반환한 후보가 맨 앞
    assert len({r["id"] for r in resp.rows}) == 3  # 빠진 후보는 원래 순서대로 뒤에 붙는다


def test_build_searcher_toggles_local_reranker():
    assert build_searcher(FIX, embedder=None, rerank=False).reranker is None
    assert isinstance(
        build_searcher(FIX, embedder=None, rerank=True).reranker, LocalLexicalReranker
    )


@pytest.mark.skipif(not DATASET.exists() or not CORPUS.exists(), reason="평가 데이터/코퍼스 없음")
def test_real_corpus_bm25_rerank_has_no_quality_regression():
    """고정 40문항(dev 25·holdout 15)에서 리랭커가 BM25 품질을 떨어뜨리지 않는다.

    수치는 eval/experiments/rag_rerank_eval.py 결과의 회귀 가드다(순서·점수 결정적).
    """
    data = json.loads(DATASET.read_text(encoding="utf-8"))
    base = build_searcher(CORPUS, embedder=None, rerank=False)
    rrk = build_searcher(CORPUS, embedder=None, rerank=True)

    corpus = {}
    for f in sorted(CORPUS.rglob("*.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and "articles" in doc:
            for art in doc["articles"]:
                corpus[art["article_id"]] = doc.get("source_id")

    def matches(row_id: str, gold: str) -> bool:
        if gold.endswith(":"):
            return row_id.startswith(gold)
        rid = row_id.split("#", 1)[0]
        return rid == gold or rid.startswith(gold + "-") or gold.startswith(rid + "-")

    def score(searcher) -> tuple[int, int]:
        hits1 = hits3 = 0
        for q in data["questions"]:
            if not q["answerable"]:
                continue
            f = q["filters"]
            gold = [g for g in q["gold"] if any(matches(cid, g) for cid in corpus)]
            if not gold:
                continue
            resp = searcher.search(
                q["question"],
                k=3,
                mode="bm25",
                kinds=f.get("kinds"),
                applies_to=f.get("applies_to"),
                as_of=f.get("as_of"),
            )
            ids = [r["id"] for r in resp.rows]
            if any(matches(rid, g) for rid in ids[:1] for g in gold):
                hits1 += 1
            if any(matches(rid, g) for rid in ids[:3] for g in gold):
                hits3 += 1
        return hits1, hits3

    base_h1, base_h3 = score(base)
    rrk_h1, rrk_h3 = score(rrk)
    assert rrk_h3 >= base_h3
    assert rrk_h1 >= base_h1


def test_build_searcher_default_is_first_stage_order_without_reranker():
    """기본값은 리랭커 OFF — 2.3 E2-06-0065 회귀(리랭커 기본 ON)를 되돌린다."""
    assert build_searcher(FIX, embedder=None).reranker is None


@pytest.mark.skipif(not CORPUS.exists(), reason="평가 코퍼스 없음")
def test_e2_06_0065_gold_in_top3_with_default_searcher():
    """E2-06-0065 회귀 가드: '할부금 지급 거절을 서면으로 하면 언제부터 효력이 생기나요?'

    기본 검색기(build_searcher 기본값)로 상위 3건 안에 gold installment_act:art16-p4가 있어야 한다.
    리랭커를 기본으로 켰을 때는 이 조항이 5위로 밀려 FAIL이었다.
    """
    from app.rag.evidence_gate import DEFAULT_POLICY

    searcher = build_searcher(CORPUS, embedder=None)
    resp = searcher.search(
        "할부금 지급 거절을 서면으로 하면 언제부터 효력이 생기나요?",
        3,
        mode="bm25",
        applies_to=["pass"],
        as_of="2026-12-18",
        evidence_policy=DEFAULT_POLICY,
    )
    ids = [r["id"] for r in resp.rows]
    assert len(ids) == 3
    assert "installment_act:art16-p4" in ids

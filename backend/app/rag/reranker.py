"""검색 후보 재정렬 (로컬·무료 기본 구현, 유료 API 0원).

1차 검색(BM25·Dense·Hybrid)이 넓게 모은 후보(기본 30개) 안에서, 질의에 더 잘 맞는 순서로
다시 정렬한다. 기본 구현 ``LocalLexicalReranker``는 외부 호출·과금 없이 결정적으로 동작하는
경량 어휘 리랭커다.

점수 구성
1. ``prior``      — 1차 검색 점수를 후보 최고점으로 정규화 (검색기가 이미 잘 찾은 것을 크게
                    뒤엎지 않기 위한 바탕)
2. ``coverage``   — 질의 토큰의 IDF 가중 겹침 (질의 내용어를 얼마나 담았는가)
3. ``term_freq``  — 겹친 토큰의 빈도 포화(``min(tf, 3)/3``)
4. ``header``     — 제목·조항·제목줄(표제)에 겹친 질의 토큰
5. ``bigram``     — 질의의 연속 토큰 짝(bigram)이 조문 안에도 연달아 나오는 비율

- 검색기가 준 후보 밖의 조항을 새로 만들지 않는다(재정렬만 한다).
- 반환 점수는 순서를 정하는 데만 쓰고, 행의 ``score``(1차 검색 점수)는 바꾸지 않는다.
  근거 게이트의 점수 하한이 그 눈금을 쓰기 때문이다.
- 가중치는 ``eval/datasets/retrieval_questions.json``의 **dev 분할에서만** 고르고 holdout
  분할로 따로 확인했다 (``eval/experiments/rag_rerank_eval.py``). 길이 벌점은 dev에서
  이득이 없어 넣지 않았다.

다른 리랭커로 교체하려면 ``rerank(query, rows)`` 메서드를 가진 객체를
``HybridSearcher(reranker=...)``에 넘기면 된다. 외부 cross-encoder·Cohere Rerank 같은 유료
구현은 그 객체 안에서 ``service_budget`` 비용 가드를 붙이면 된다 — 이 모듈은 0원이다.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from .index import RuleIndex, tokenize, tokenize_query

# dev 분할(25문항, 채점 가능 20문항)에서 고른 가중치. holdout(15문항)으로 따로 확인.
DEFAULT_WEIGHTS = {
    "prior": 1.0,
    "coverage": 0.4,
    "term_freq": 0.3,
    "header": 0.3,
    "bigram": 0.3,
}


@runtime_checkable
class Reranker(Protocol):
    """후보 행을 질의에 맞는 순서로 다시 정렬하는 인터페이스.

    ``rows``는 검색기가 만든 후보 행(``id``·``text``·``title``·``article``·``score``·``rank``
    등)이고, 반환은 ``(rows 안의 원래 인덱스, 점수)`` 목록이다. 점수 높은 순이어야 한다.
    반환은 입력을 바꾸지 않는다.
    """

    name: str

    def rerank(self, query: str, rows: Sequence[Mapping[str, Any]]) -> list[tuple[int, float]]: ...


@dataclass(frozen=True)
class _RowFeatures:
    tf: Counter
    tokens: frozenset[str]
    header: frozenset[str]
    bigrams: frozenset[tuple[str, str]]
    length: int


@dataclass(frozen=True)
class _QueryFeatures:
    terms: tuple[str, ...]  # 중복 제거한 질의 토큰
    weights: tuple[float, ...]  # terms와 같은 순서의 IDF 가중치
    total_weight: float
    pairs: tuple[tuple[str, str], ...]  # 질의 연속 토큰(bigram)


def _row_text(row: Mapping[str, Any]) -> str:
    return " ".join(str(row.get(k) or "") for k in ("title", "article", "heading", "text")).strip()


def _header_text(row: Mapping[str, Any]) -> str:
    return " ".join(str(row.get(k) or "") for k in ("title", "article", "heading")).strip()


class LocalLexicalReranker:
    """로컬 어휘 리랭커 — IDF 가중 토큰 겹침 + 표제 일치 + 연속 토큰(bigram) + 1차 점수.

    ``index``가 있으면 조항 전체(``heading`` 포함)를 미리 형태소 분석해 두고 IDF도 그 색인의
    ``BM25Index.idf``를 쓴다(같은 눈금). 없으면 행의 ``title·article·heading·text``만 보고
    IDF 없이 토큰 수로 가중한다.
    """

    name = "local-lexical-v1"

    def __init__(
        self,
        index: RuleIndex | None = None,
        *,
        weights: Mapping[str, float] | None = None,
    ) -> None:
        self.index = index
        self.weights = {**DEFAULT_WEIGHTS, **dict(weights or {})}
        self._idf: Mapping[str, float] = index.bm25.idf if index is not None else {}
        self._avgdl = index.bm25.avgdl if index is not None else 0.0
        self._features: dict[str, _RowFeatures] = {}
        if index is not None:
            for cid, chunk in index.chunks.items():
                self._features[cid] = self._build_features(
                    {
                        "title": chunk.title,
                        "article": chunk.article,
                        "heading": chunk.heading,
                        "text": chunk.text,
                    },
                    cid,
                )

    @staticmethod
    def _build_features(row: Mapping[str, Any], key: str | None = None) -> _RowFeatures:
        tokens = tokenize(_row_text(row))
        return _RowFeatures(
            tf=Counter(tokens),
            tokens=frozenset(tokens),
            header=frozenset(tokenize(_header_text(row))),
            bigrams=frozenset(zip(tokens, tokens[1:], strict=False)),
            length=len(tokens),
        )

    def _features_for(self, row: Mapping[str, Any]) -> _RowFeatures:
        cid = str(row.get("id") or "")
        hit = self._features.get(cid)
        if hit is None and self.index is not None and cid in self.index.chunks:
            chunk = self.index.chunks[cid]
            hit = self._build_features(
                {
                    "title": chunk.title,
                    "article": chunk.article,
                    "heading": chunk.heading,
                    "text": chunk.text,
                },
                cid,
            )
        if hit is None:
            hit = self._build_features(row)
        if cid:
            self._features.setdefault(cid, hit)
        return hit

    def _token_weight(self, token: str) -> float:
        """IDF 가중치. 색인 어휘 밖 토큰은 0 (검색기가 못 찾는 말은 점수에 넣지 않는다)."""
        if self._idf:
            return float(self._idf.get(token, 0.0))
        return 1.0

    def _query_features(self, query: str) -> _QueryFeatures:
        q_tokens = tokenize_query(query)
        terms = tuple(dict.fromkeys(q_tokens))
        weights = tuple(self._token_weight(t) for t in terms)
        return _QueryFeatures(
            terms=terms,
            weights=weights,
            total_weight=sum(weights),
            pairs=tuple(zip(q_tokens, q_tokens[1:], strict=False)),
        )

    def _score_with(
        self, q: _QueryFeatures, row: Mapping[str, Any], *, max_score: float = 0.0
    ) -> float:
        f = self._features_for(row)
        if q.total_weight <= 0:
            coverage = term_freq = header = 0.0
        else:
            matched = [(t, w) for t, w in zip(q.terms, q.weights, strict=True) if t in f.tokens]
            coverage = sum(w for _, w in matched) / q.total_weight
            term_freq = sum(w * min(f.tf[t], 3) / 3.0 for t, w in matched) / q.total_weight
            header = (
                sum(w for t, w in zip(q.terms, q.weights, strict=True) if t in f.header)
                / q.total_weight
            )

        bigram = sum(1 for pair in q.pairs if pair in f.bigrams) / len(q.pairs) if q.pairs else 0.0

        raw = float(row.get("score") or 0.0)
        prior = raw / max_score if max_score > 0 and raw > 0 else 0.0

        w = self.weights
        return (
            w["prior"] * prior
            + w["coverage"] * coverage
            + w["term_freq"] * term_freq
            + w["header"] * header
            + w["bigram"] * bigram
        )

    def score(self, query: str, row: Mapping[str, Any], *, max_score: float = 0.0) -> float:
        """행 하나의 재정렬 점수. 클수록 앞에 둔다."""
        return self._score_with(self._query_features(query), row, max_score=max_score)

    def rerank(self, query: str, rows: Sequence[Mapping[str, Any]]) -> list[tuple[int, float]]:
        if not rows:
            return []
        q = self._query_features(query)
        # 1차 검색 점수를 후보 최고점으로 정규화한다. 점수가 모두 0 이하이면 prior는 0.
        max_score = max(float(r.get("score") or 0.0) for r in rows)
        if max_score <= 0:
            max_score = 0.0
        scored = [(i, self._score_with(q, row, max_score=max_score)) for i, row in enumerate(rows)]
        # 점수가 같으면 1차 순위(원래 인덱스)를 지킨다 — 결정적.
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored


__all__ = ["DEFAULT_WEIGHTS", "LocalLexicalReranker", "Reranker"]

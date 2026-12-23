"""검색: BM25 / Dense / Hybrid(RRF) + 필터(kinds · applies_to · as_of) + 선택 로컬 리랭킹.

필터를 먼저 적용하고 그 안에서 순위를 매긴다
(효력 없는 조항이 상위를 차지해 k개를 다 먹는 일이 없게).

결과 행 (검색 결과 계약, 네 브랜치 공통):
    {"id", "text", "document_id", "article", "title", "kind", "version", "effective_from",
     "effective_until", "repealed", "url", "claims", "applies_to", "score", "rank"}
→ PR #20 ``from_search_results``와 ``common.Citation``으로 바로 바뀐다 (tools.py).

리랭커(``reranker``)를 붙이면 후보(최대 candidate_pool개)를 재정렬한 뒤 상위 k개를 고르고,
그 행들에는 정렬에 쓴 ``rerank_score``가 붙는다. ``score``는 1차 검색 점수 그대로다
(근거 게이트 하한이 그 눈금을 쓴다).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from .evidence_gate import EvidencePolicy, gate_rows, note_for
from .index import RuleIndex
from .ingest import Chunk
from .query_expand import expand_query
from .reranker import Reranker

Mode = Literal["bm25", "dense", "hybrid"]
MODES = ("bm25", "dense", "hybrid")
RRF_K = 60
KST = ZoneInfo("Asia/Seoul")

ROW_FIELDS = (
    "id",
    "text",
    "document_id",
    "article",
    "title",
    "kind",
    "version",
    "effective_from",
    "effective_until",
    "repealed",
    "url",
    "claims",
    "applies_to",
    "score",
    "rank",
)


class DenseUnavailable(RuntimeError):
    """mode="dense"를 요청했는데 임베딩을 쓸 수 없음. 이유가 메시지에 들어간다."""


@dataclass
class SearchResponse:
    rows: list[dict]
    mode_requested: str
    mode_used: str
    as_of: str
    dense_available: bool
    notes: list[str] = field(default_factory=list)
    # 검색 단계 근거 게이트 감사 기록. 정책을 쓰지 않은 검색이면 None.
    # rows는 게이트를 통과한 후보일 뿐, 최종 판단 근거(채택 인용)가 아니다.
    gate: dict | None = None

    def as_dict(self) -> dict:
        return {
            "results": self.rows,
            "mode_requested": self.mode_requested,
            "mode_used": self.mode_used,
            "as_of": self.as_of,
            "dense_available": self.dense_available,
            "notes": self.notes,
            "evidence_gate": self.gate,
        }


def today_kst() -> date:
    return datetime.now(KST).date()


def parse_as_of(as_of: date | str | None) -> date:
    """None이면 오늘(한국 시간). 문자열은 'YYYY-MM-DD'만."""
    if as_of is None:
        return today_kst()
    if isinstance(as_of, datetime):
        return as_of.astimezone(KST).date() if as_of.tzinfo else as_of.date()
    if isinstance(as_of, date):
        return as_of
    if isinstance(as_of, str):
        try:
            return date.fromisoformat(as_of.strip())
        except ValueError as e:
            raise ValueError(f"as_of는 'YYYY-MM-DD' 형식이어야 함: {as_of!r}") from e
    raise ValueError(f"as_of 형식 오류: {as_of!r}")


def _as_set(value: str | Iterable[str] | None) -> set[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    s = {v for v in value if v}
    return s or None


def matches_filters(
    c: Chunk, *, as_of: date, kinds: set[str] | None, applies_to: set[str] | None
) -> bool:
    """- as_of: 시작일 ≤ as_of < 종료일, 폐지 아님 (PR #20 Evidence.in_force와 같은 규칙)
    - kinds: 문서 종류(law / standard_terms / …) 중 하나
    - applies_to: 조항의 applies_to와 하나라도 겹쳐야 함. 표시가 없는 조항은 걸러진다
      (근거 검증이 agreement_type ∈ applies_to를 요구하므로, 표시 없는 조항은 어차피 인용 불가)
    """
    if not c.in_force(as_of):
        return False
    if kinds is not None and c.kind not in kinds:
        return False
    return applies_to is None or bool(applies_to & set(c.applies_to))


# 하이브리드 RRF에서 BM25 순위 가중치(Dense는 1). dev 분할에서만 골랐다
# (eval/experiments/rag_hybrid_tune.py, docs/pm/runs/1222/rag-tune/). 법령 용어가 정확히 겹치는
# BM25 쪽을 더 믿고, Dense는 표현이 다른 질문을 보완한다.
HYBRID_BM25_WEIGHT = 2.0


def rrf(
    rankings: Sequence[Sequence[str]],
    k: int = RRF_K,
    weights: Sequence[float] | None = None,
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion: score(d) = Σ w_i / (k + rank_i(d)), rank는 1부터, w 기본 1."""
    scores: dict[str, float] = {}
    for i, ranking in enumerate(rankings):
        w = 1.0 if weights is None else weights[i]
        for r, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + w / (k + r)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def to_row(c: Chunk, score: float, rank: int) -> dict:
    return {
        "id": c.id,
        "text": c.text,
        "document_id": c.document_id,
        "article": c.article,
        "title": c.title,
        "kind": c.kind,
        "version": c.version,
        "effective_from": c.effective_from,
        "effective_until": c.effective_until,
        "repealed": c.repealed,
        "url": c.url,
        "claims": list(c.claims),
        "applies_to": list(c.applies_to),
        # 계약 밖 선택 필드: 근거 검증의 충돌 검사(contradicts)에 쓴다
        "contradicts": list(c.contradicts),
        "score": round(float(score), 6),
        "rank": rank,
    }


class HybridSearcher:
    def __init__(
        self,
        index: RuleIndex,
        *,
        candidate_pool: int = 30,
        reranker: Reranker | None = None,
    ):
        self.index = index
        self.candidate_pool = candidate_pool
        self.reranker = reranker

    def candidates(self, *, as_of: date, kinds=None, applies_to=None) -> set[str]:
        k, a = _as_set(kinds), _as_set(applies_to)
        return {
            cid
            for cid, c in self.index.chunks.items()
            if matches_filters(c, as_of=as_of, kinds=k, applies_to=a)
        }

    def _dense(self, query: str, allowed: set[str], n: int) -> list[tuple[str, float]]:
        vec = self.index.embedder.embed_query(query)
        return self.index.store.query(vec, n, allowed)

    def search(
        self,
        query: str,
        k: int = 3,
        *,
        mode: Mode = "hybrid",
        kinds: str | Iterable[str] | None = None,
        applies_to: str | Iterable[str] | None = None,
        as_of: date | str | None = None,
        evidence_policy: EvidencePolicy | None = None,
    ) -> SearchResponse:
        if mode not in MODES:
            raise ValueError(f"mode는 {MODES} 중 하나: {mode!r}")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query가 비어 있음")
        if type(k) is not int or k < 1:
            raise ValueError("k는 1 이상의 정수")
        day = parse_as_of(as_of)
        allowed = self.candidates(as_of=day, kinds=kinds, applies_to=applies_to)
        notes: list[str] = []
        used: str = mode
        dense_ok = self.index.dense_available

        if mode == "dense" and not dense_ok:
            raise DenseUnavailable(self.index.dense_reason)
        if mode == "hybrid" and not dense_ok:
            used = "bm25"
            notes.append(self.index.dense_reason)

        pool = max(self.candidate_pool, k * 4)
        # 일상어→법령 용어 확장 토큰을 덧붙인다. BM25와 하이브리드의 Dense 질의에 쓰고,
        # 근거 게이트의 질의 커버리지도 같은 확장 질의로 잰다(원문으로 재면 확장으로 찾은
        # 조항을 게이트가 도로 버린다). dense 단독 모드는 원문 질의 그대로.
        bm25_query = expand_query(query)
        bm25_hits = self.index.bm25.scores(bm25_query, allowed)[:pool] if used != "dense" else []
        dense_hits: list[tuple[str, float]] = []
        if used in ("dense", "hybrid"):
            try:
                dense_q = bm25_query if used == "hybrid" else query
                dense_hits = self._dense(dense_q, allowed, pool)
            except Exception as e:
                if mode == "dense":
                    raise DenseUnavailable(f"질의 임베딩 실패 ({type(e).__name__})") from e
                used = "bm25"
                notes.append(f"질의 임베딩 실패 ({type(e).__name__}) — 이번 검색은 BM25만")

        if used == "bm25":
            ranked = bm25_hits
        elif used == "dense":
            ranked = dense_hits
        else:
            ranked = rrf(
                [[c for c, _ in bm25_hits], [c for c, _ in dense_hits]],
                weights=(HYBRID_BM25_WEIGHT, 1.0),
            )

        rows: list[dict] = []
        if self.reranker is not None and ranked:
            rows = self._rerank_rows(bm25_query if used != "dense" else query, ranked, k, notes)
        else:
            rows = [
                to_row(self.index.chunks[cid], score, r)
                for r, (cid, score) in enumerate(ranked[:k], start=1)
            ]
        gate: dict | None = None
        if evidence_policy is not None:
            rows, gate = gate_rows(
                bm25_query, rows, self.index, mode_used=used, policy=evidence_policy
            )
            note = note_for(gate)
            if note:
                notes.append(note)
        if not rows and gate is None:
            notes.append("조건에 맞는 조항 없음 (필터·시점을 확인)")
        return SearchResponse(rows, mode, used, day.isoformat(), dense_ok, notes, gate)

    def _rerank_rows(
        self,
        query: str,
        ranked: Sequence[tuple[str, float]],
        k: int,
        notes: list[str],
    ) -> list[dict]:
        """1차 후보(최대 candidate_pool개)를 리랭커로 다시 정렬해 상위 k행을 만든다.

        리랭커가 실패하면 검색을 깨지 않고 1차 순서를 그대로 쓴다(사유는 notes에 남김).
        리랭커가 일부만 돌려주면 빠진 후보는 원래 순서대로 뒤에 붙인다.
        """
        candidates = [
            to_row(self.index.chunks[cid], score, r)
            for r, (cid, score) in enumerate(ranked, start=1)
        ]
        try:
            order = list(self.reranker.rerank(query, candidates))
        except Exception as e:  # noqa: BLE001 — 리랭커 장애가 검색 자체를 막지 않는다
            notes.append(f"리랭킹 실패 ({type(e).__name__}) — 1차 검색 순서 유지")
            return candidates[:k]
        ordered: list[tuple[int, float]] = []
        seen: set[int] = set()
        for item in order:
            try:
                idx, rscore = int(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if 0 <= idx < len(candidates) and idx not in seen:
                seen.add(idx)
                ordered.append((idx, rscore))
        ordered.extend((i, 0.0) for i in range(len(candidates)) if i not in seen)
        rows: list[dict] = []
        for new_rank, (idx, rscore) in enumerate(ordered[:k], start=1):
            row = {**candidates[idx], "rank": new_rank, "rerank_score": round(rscore, 6)}
            rows.append(row)
        return rows

    def read(self, article_id: str, *, as_of: date | str | None = None) -> dict:
        """조항 원문 읽기. 청크 ID(예: "x#p2")나 원래 조항 ID(나뉜 청크 전부) 모두 받는다.
        ``as_of``를 주면 효력 여부를 ``in_force``로 알려 준다 (효력 없는 조항도 숨기지 않음)."""
        if not isinstance(article_id, str) or not article_id.strip():
            raise ValueError("article_id가 비어 있음")
        chunks = self.index.chunks
        hits = (
            [chunks[article_id]]
            if article_id in chunks
            else [c for c in chunks.values() if c.parent_article_id == article_id]
        )
        out: dict = {"article_id": article_id, "found": bool(hits)}
        out["results"] = [to_row(c, 1.0, i) for i, c in enumerate(hits, start=1)]
        if as_of is not None:
            day = parse_as_of(as_of)
            out["as_of"] = day.isoformat()
            out["in_force"] = bool(hits) and all(c.in_force(day) for c in hits)
        return out

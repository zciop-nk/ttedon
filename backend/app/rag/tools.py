"""에이전트 도구와 변환 함수.

- ``search_rules`` / ``read_source``: LangChain 도구
  (기본 색인 = RAG_SOURCES_DIR, 처음 부를 때 만든다)
- ``build_tools(searcher)``: 다른 색인(테스트·평가용)으로 같은 도구를 만든다
- ``to_citation(row, quote)``: 검색 행 → ``common.Citation`` (writer 입력 citations)
- ``to_grounding_rows(rows)``: 검색 행 → PR #20 ``from_search_results`` 입력
"""

import hashlib
import threading
from pathlib import Path

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.schemas.common import Citation

from .evidence_gate import DEFAULT_POLICY, EvidencePolicy
from .index import build_index, openai_embedder_from_env
from .ingest import chunk_corpus, load_corpus
from .reranker import LocalLexicalReranker
from .search import HybridSearcher

GROUNDING_FIELDS = ("id", "text", "document_id", "version", "effective_from")
GROUNDING_OPTIONAL = ("effective_until", "repealed", "claims", "contradicts", "applies_to")

_lock = threading.Lock()
_default: HybridSearcher | None = None


def build_searcher(
    root: Path | None = None,
    *,
    embedder="env",
    settings=None,
    rerank: bool = False,
) -> HybridSearcher:
    """코퍼스 폴더 → 검색기. ``embedder="env"``면 OPENAI_API_KEY가 있을 때만 Dense를 켠다.
    ``embedder=None``이면 BM25만. 그 밖의 값은 LangChain Embeddings로 보고 그대로 쓴다.

    ``rerank=False``(기본)면 1차 검색(BM25·Dense·Hybrid) 순서를 그대로 쓴다. ``rerank=True``면
    검색 점수가 아니라 로컬 어휘 리랭커(유료 API 0원, ``app.rag.reranker.LocalLexicalReranker``)로
    상위 후보를 다시 정렬한다. 기본값을 끈 이유: 기본 ON으로 켠 뒤 평가 2.3 E2-06-0065
    (할부금 지급 거절 서면 효력 — gold ``installment_act:art16-p4``)가 top-3 밖(5위)으로
    밀려 2.0 PASS → FAIL 회귀가 났다. 같은 평가셋 rag_search 49/50(리랭킹 ON) vs 50/50(OFF).
    리랭킹이 유리한 질의일 때만 호출부가 명시적으로 켠다.
    """
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    root = Path(root) if root is not None else settings.rag_sources_dir
    chunks = chunk_corpus(load_corpus(root))
    if embedder == "env":
        status = openai_embedder_from_env(settings)
        index = build_index(chunks, embedder=status.embedder, embedder_reason=status.reason)
    elif embedder is None:
        index = build_index(chunks)
    else:
        index = build_index(chunks, embedder=embedder, embedder_reason="")
    index.meta["root"] = str(root)
    reranker = LocalLexicalReranker(index) if rerank else None
    return HybridSearcher(index, reranker=reranker)


def get_default_searcher() -> HybridSearcher:
    global _default
    with _lock:
        if _default is None:
            _default = build_searcher()
        return _default


def set_default_searcher(searcher: HybridSearcher | None) -> None:
    """테스트·앱 시작 시 교체용. None이면 다음 호출 때 다시 만든다."""
    global _default
    with _lock:
        _default = searcher


# --- 도구 ------------------------------------------------------------------------------


class SearchRulesArgs(BaseModel):
    query: str = Field(description="찾을 내용. 예: '센터 폐업 시 남은 할부금 지급 거절'")
    k: int = Field(default=3, ge=1, le=10, description="돌려받을 조항 수")
    kinds: list[str] | None = Field(
        default=None, description="문서 종류 제한. 예: ['law', 'standard_terms']"
    )
    applies_to: list[str] | None = Field(
        default=None, description="약속 종류 제한. 예: ['pilates']. 표시 없는 조항은 빠진다"
    )
    as_of: str | None = Field(
        default=None, description="이 날짜(YYYY-MM-DD)에 효력 있는 조항만. 없으면 오늘(KST)"
    )


class ReadSourceArgs(BaseModel):
    article_id: str = Field(description="search_rules 결과의 id")
    as_of: str | None = Field(default=None, description="효력 여부를 확인할 날짜(YYYY-MM-DD)")


SEARCH_DESC = (
    "법령·표준약관·분쟁해결기준·안내문에서 근거 조항을 찾는다 (형태소 BM25 + 임베딩 Hybrid). "
    "결과 results의 각 행: id, text(원문 그대로), document_id, article, version, "
    "시행일, claims 등. evidence_gate에는 검색 단계 게이트가 남긴 후보·제외 기록이 있다. "
    "results는 검색 후보일 뿐 최종 판단 근거가 아니다 — 인용은 원문 대조·주장 일치 "
    "검증을 통과해야 한다. "
    "인용할 때는 text 안의 문장을 고치지 말고 그대로 쓴다."
)
READ_DESC = "search_rules가 돌려준 id로 조항 원문 전체와 효력 여부를 읽는다."


def build_tools(
    searcher: HybridSearcher | None = None,
    *,
    mode: str = "hybrid",
    evidence_policy: EvidencePolicy | None = DEFAULT_POLICY,
):
    """``searcher``가 None이면 기본 색인(처음 부를 때 만든다)을 쓴다.

    ``evidence_policy``가 기본값이면 검색 단계 근거 게이트를 적용한다(지원 범위 밖 질의·
    낮은 점수·낮은 질의 커버리지를 results에서 뺀다). None이면 원본 검색 결과 그대로.
    """

    def _s() -> HybridSearcher:
        return searcher if searcher is not None else get_default_searcher()

    def search_rules(query, k=3, kinds=None, applies_to=None, as_of=None) -> dict:
        return (
            _s()
            .search(
                query,
                k,
                mode=mode,
                kinds=kinds,
                applies_to=applies_to,
                as_of=as_of,
                evidence_policy=evidence_policy,
            )
            .as_dict()
        )

    def read_source(article_id, as_of=None) -> dict:
        return _s().read(article_id, as_of=as_of)

    return [
        StructuredTool.from_function(
            search_rules, name="search_rules", description=SEARCH_DESC, args_schema=SearchRulesArgs
        ),
        StructuredTool.from_function(
            read_source, name="read_source", description=READ_DESC, args_schema=ReadSourceArgs
        ),
    ]


search_rules, read_source = build_tools()


# --- 변환 ------------------------------------------------------------------------------


def citation_id_for(row: dict, quote: str) -> str:
    """같은 조항·같은 문장이면 같은 ID.
    writer가 입력에 없는 ID를 쓰면 거부하므로 결정적이어야 한다."""
    h = hashlib.sha1(quote.encode("utf-8")).hexdigest()[:8]
    return f"{row['id']}~{h}"


def to_citation(row: dict, quote: str, *, citation_id: str | None = None) -> Citation:
    """검색 행 + 원문 속 문장 → Citation. 문장이 원문에 그대로 없으면 ValueError (고치지 않음)."""
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote가 비어 있음")
    text = row.get("text")
    if not isinstance(text, str) or quote not in text:
        raise ValueError(f"quote가 조항 {row.get('id')!r} 원문에 그대로 없음")
    for f in ("id", "document_id", "article"):
        if not row.get(f):
            raise ValueError(f"행에 {f} 없음")
    return Citation(
        citation_id=citation_id or citation_id_for(row, quote),
        source_id=row["document_id"],
        article=row["article"],
        quote=quote,
        source_version=row.get("version") or None,
    )


def to_grounding_rows(rows) -> list[dict]:
    """PR #20 ``from_search_results``가 읽는 필드만 남긴다 (목록은 list로, 날짜는 문자열 그대로).
    검색 응답 dict(``{"results": [...]}``)를 넣어도 된다."""
    if isinstance(rows, dict) and "results" in rows:
        rows = rows["results"]
    out = []
    for row in rows or ():
        g = {f: row.get(f) for f in GROUNDING_FIELDS}
        g["effective_until"] = row.get("effective_until") or None
        g["repealed"] = bool(row.get("repealed", False))
        for key in ("claims", "contradicts", "applies_to"):
            g[key] = list(row.get(key) or [])
        out.append(g)
    return out

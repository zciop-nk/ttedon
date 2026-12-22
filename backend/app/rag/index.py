"""색인: Kiwi 형태소 BM25 + Dense 벡터 저장소.

- ``VectorStore``는 인터페이스다. 지금은 ``InMemoryVectorStore``(코사인)만 있고, Postgres가
  준비되면 같은 메서드(add / query / __len__)를 가진 pgvector 구현으로 갈아끼운다.
- 임베딩은 langchain-openai ``OpenAIEmbeddings``(모델은 OPENAI_EMBEDDING_MODEL).
  OPENAI_API_KEY가 없거나 임베딩 호출이 실패하면 Dense는 "사용 불가"로 표시되고 BM25만 쓴다.
  가짜 임베딩으로 대신하지 않는다.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Protocol, runtime_checkable

from .ingest import Chunk

# --- 형태소 토큰화 ---------------------------------------------------------------------

# 버리는 품사: 조사(J), 어미(E), 접미사(XS), 문장부호·기호(SF SP SS SE SO SW), 의존명사(NNB)
_DROP_PREFIX = ("J", "E", "XS")
_DROP_TAGS = {"SF", "SP", "SS", "SSO", "SSC", "SE", "SO", "SW", "NNB", "XPN"}
_ARTICLE_REF = re.compile(r"제\s*(\d+)\s*(조(?:의\s*\d+)?|항|호)")


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi

    return Kiwi()


def tokenize(text: str) -> list[str]:
    """내용어 형태소 + 조항 참조 토큰("제16조", "제2항")."""
    tokens = []
    for t in _kiwi().tokenize(text or ""):
        if t.tag.startswith(_DROP_PREFIX) or t.tag in _DROP_TAGS:
            continue
        # 동사·형용사는 원형 어간으로 ("폐업하면"/"폐업한" → 폐업 / 하 는 XSV라 이미 빠짐)
        tokens.append(t.form.lower())
    for m in _ARTICLE_REF.finditer(text or ""):
        tokens.append("제" + m.group(1) + re.sub(r"\s+", "", m.group(2)))
    return tokens


# 검색 질의에서만 빼는 기능어 — 형태소로는 남지만 색인 변별력이 낮거나 뜻이 갈리는 말 (12/22)
# 만: '50만원'의 금액 단위 조각, 안: '안에'와 부정 '안'이 섞임,
# 때: 시점 의존명사, 받·되: '받다·되다' 경동사. 색인(tokenize)은 그대로 두고 질의에서만 뺀다.
QUERY_STOPWORDS = frozenset({"만", "안", "때", "받", "되"})


def tokenize_query(text: str) -> list[str]:
    """검색 질의용 토큰. 색인 형태소에서 QUERY_STOPWORDS만 뺀다."""
    return [t for t in tokenize(text) if t not in QUERY_STOPWORDS]


class BM25Index:
    """Okapi BM25 (k1=1.5, b=0.75). 문서 수가 수백 개라 순수 파이썬으로 충분하다."""

    def __init__(self, ids: Sequence[str], texts: Sequence[str], k1: float = 1.5, b: float = 0.75):
        self.ids = list(ids)
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(t)) for t in texts]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avgdl = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(self.ids)
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}

    def scores(self, query: str, allowed: set[str] | None = None) -> list[tuple[str, float]]:
        """점수가 0보다 큰 문서만, 높은 순."""
        q = tokenize_query(query)
        out = []
        for i, cid in enumerate(self.ids):
            if allowed is not None and cid not in allowed:
                continue
            tf, dl, s = self.tfs[i], self.lens[i], 0.0
            for w in q:
                f = tf.get(w)
                if not f:
                    continue
                denom = f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1))
                s += self.idf[w] * f * (self.k1 + 1) / denom
            if s > 0:
                out.append((cid, s))
        out.sort(key=lambda x: (-x[1], x[0]))
        return out


# --- 벡터 저장소 -------------------------------------------------------------------------


@runtime_checkable
class VectorStore(Protocol):
    """pgvector로 바꿀 때 지킬 인터페이스."""

    def add(self, ids: Sequence[str], vectors: Sequence[Sequence[float]]) -> None: ...

    def query(
        self, vector: Sequence[float], k: int, allowed: set[str] | None = None
    ) -> list[tuple[str, float]]:
        """(id, 코사인 유사도) 높은 순. ``allowed``가 있으면 그 안에서만."""
        ...

    def __len__(self) -> int: ...


class InMemoryVectorStore:
    def __init__(self) -> None:
        self._vecs: dict[str, tuple[list[float], float]] = {}

    def add(self, ids, vectors) -> None:
        if len(ids) != len(vectors):
            raise ValueError("ids와 vectors 길이가 다름")
        for cid, v in zip(ids, vectors, strict=True):
            v = [float(x) for x in v]
            self._vecs[cid] = (v, math.sqrt(sum(x * x for x in v)) or 1.0)

    def query(self, vector, k, allowed=None):
        q = [float(x) for x in vector]
        qn = math.sqrt(sum(x * x for x in q)) or 1.0
        out = []
        for cid, (v, vn) in self._vecs.items():
            if allowed is not None and cid not in allowed:
                continue
            out.append((cid, sum(a * b for a, b in zip(q, v, strict=False)) / (qn * vn)))
        out.sort(key=lambda x: (-x[1], x[0]))
        return out[:k]

    def __len__(self) -> int:
        return len(self._vecs)


# --- 임베딩 (OpenAI) + 사용량 ----------------------------------------------------------

# 비용 추정용 참고 단가 (USD / 1M tokens). 실제 청구는 OpenAI 사용량 화면 기준
PRICE_PER_M = {"text-embedding-3-small": 0.02, "text-embedding-3-large": 0.13}


@dataclass
class EmbeddingUsage:
    model: str
    tokens: int = 0
    calls: int = 0
    last_tokens: int = 0

    @property
    def est_cost_usd(self) -> float:
        return self.tokens * PRICE_PER_M.get(self.model, 0.13) / 1_000_000


def _count_tokens(texts: Iterable[str]) -> int:
    texts = list(texts)
    try:
        import tiktoken

        enc = tiktoken.get_encoding("cl100k_base")
        return sum(len(enc.encode(t)) for t in texts)
    except Exception:  # 인코딩 파일을 못 받는 환경: 한국어 기준 보수적 추정(글자 수)
        return sum(len(t) for t in texts)


class MeteredEmbeddings:
    """LangChain Embeddings 감싸기: 호출 토큰 수를 센다 (PR #20 metered_call의 last_tokens)."""

    def __init__(self, inner, model: str):
        self.inner = inner
        self.usage = EmbeddingUsage(model)

    def _meter(self, texts):
        n = _count_tokens(texts)
        self.usage.tokens += n
        self.usage.calls += 1
        self.usage.last_tokens = n

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        from app.usage.service_budget import usage_hook

        usage_hook(None, "embedding_calls")
        out = self.inner.embed_documents(texts)
        self._meter(texts)
        return out

    def embed_query(self, text: str) -> list[float]:
        from app.usage.service_budget import usage_hook

        usage_hook(None, "embedding_calls")
        out = self.inner.embed_query(text)
        self._meter([text])
        return out


@dataclass(frozen=True)
class EmbedderStatus:
    embedder: object | None
    reason: str  # 사용 불가 이유, 쓸 수 있으면 ""


def openai_embedder_from_env(settings=None) -> EmbedderStatus:
    """키가 있으면 OpenAIEmbeddings, 없으면 None + 이유. 키 값은 어디에도 출력하지 않는다."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    if not settings.openai_api_key:
        return EmbedderStatus(None, "OPENAI_API_KEY 없음 — Dense 사용 불가, BM25만 동작")
    from langchain_openai import OpenAIEmbeddings

    model = settings.openai_embedding_model
    inner = OpenAIEmbeddings(model=model, api_key=settings.openai_api_key)
    return EmbedderStatus(MeteredEmbeddings(inner, model), "")


# --- 색인 묶음 ---------------------------------------------------------------------------


@dataclass
class RuleIndex:
    chunks: dict[str, Chunk]
    bm25: BM25Index
    store: VectorStore | None = None
    embedder: object | None = None
    dense_reason: str = "임베딩 미설정"  # Dense를 못 쓰는 이유. 쓸 수 있으면 ""
    meta: dict = field(default_factory=dict)

    @property
    def dense_available(self) -> bool:
        return self.store is not None and self.embedder is not None and not self.dense_reason

    @property
    def usage(self) -> EmbeddingUsage | None:
        return getattr(self.embedder, "usage", None)


def build_index(
    chunks: Sequence[Chunk],
    *,
    embedder: object | None = None,
    embedder_reason: str = "임베딩 미설정 — Dense 사용 불가, BM25만 동작",
    store: VectorStore | None = None,
    batch_size: int = 64,
) -> RuleIndex:
    """BM25는 항상 만든다. ``embedder``가 있으면 전 청크를 임베딩해 ``store``에 넣는다.
    임베딩이 실패하면 예외를 삼키지 않고 이유를 남긴 채 Dense만 끈다."""
    by_id = {c.id: c for c in chunks}
    if len(by_id) != len(chunks):
        raise ValueError("청크 ID 중복")
    bm25 = BM25Index([c.id for c in chunks], [_index_text(c) for c in chunks])
    idx = RuleIndex(by_id, bm25, dense_reason=embedder_reason)
    if embedder is None:
        return idx
    store = store if store is not None else InMemoryVectorStore()
    try:
        ids = [c.id for c in chunks]
        for s in range(0, len(ids), batch_size):
            part = chunks[s : s + batch_size]
            vecs = embedder.embed_documents([_index_text(c) for c in part])
            store.add([c.id for c in part], vecs)
    except Exception as e:  # 네트워크·키 오류: Dense만 끄고 BM25는 계속
        idx.dense_reason = f"임베딩 실패 ({type(e).__name__}) — Dense 사용 불가, BM25만 동작"
        return idx
    idx.store, idx.embedder, idx.dense_reason = store, embedder, ""
    return idx


def _index_text(c: Chunk) -> str:
    """검색용 글: 문서 제목·조항·제목줄을 앞에 붙인다 (반환하는 text는 원문 그대로)."""
    return " ".join(x for x in (c.title, c.article, c.heading, c.text) if x)

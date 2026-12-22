"""검색 단계 근거 게이트 — 검색 후보 중 '사용 가능한 근거'만 남긴다.

검색 결과(후보)와 최종 판단 근거(채택된 인용)는 다른 단계다. 이 모듈은 그중
**검색 단계**만 다룬다. 여기서 남은 행도 판단 근거가 되려면
``app.verify.decision_grounding``(인용 원문·주장 일치·충돌 검사)를 통과해야 한다.

게이트 규칙(``EvidencePolicy``):
1. 지원 범위 밖 질의 — 세금·개인 연락처/위치 추적·운동 효과·서식 취향은 이 서비스가
   다루는 근거(선결제 이용권·개인 차용의 법령·표준약관·분쟁해결기준)가 아니다.
   질의의 요구 자체가 범위 밖이면 점수와 무관하게 빈 목록으로 돌려준다
   (docs/data/review/RAG_40문항_근거검토.md 2장의 제안).
2. 점수 하한 — 모드별 하한(BM25·Dense·Hybrid RRF는 눈금이 달라 따로 둔다).
3. 질의 용어 커버리지 — 질의 내용어의 IDF 가중치 중 상위 행이 실제로 포함한 비율.
   "필라테스"처럼 흔한 말만 겹친 행이 근거로 올라오는 것을 막는다.

임계값은 ``eval/datasets/retrieval_questions.json``의 **dev 분할에서만** 정하고
(``eval/experiments/rag_threshold_calibration.py``), holdout 분할은 동결한 정책으로
따로 검증한다(``eval/experiments/holdout_validate_rag.py``). dev 문항이 25개로 작아
임계값 자체를 품질 보증으로 발표하지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from .index import RuleIndex, tokenize, tokenize_query

POLICY_VERSION = "rag-evidence-gate-v1"

# 지원 범위 밖 질의 분류. 제품이 다루는 범위(선결제 이용권·개인 차용의 계약·환급·기한)가
# 아닌 요구를 이름 붙여 빈 근거로 돌려준다. 질문 문항을 그대로 베끼지 않고 요구 종류로 묶는다.
OUT_OF_SCOPE: dict[str, re.Pattern[str]] = {
    "tax": re.compile(
        r"연말\s*정산|소득\s*공제|종합\s*소득세|소득세|법인세|부가\s*가치세|부가세|재산세|"
        r"세금|세무|과세|절세|세액"
    ),
    "personal_trace": re.compile(
        r"연락처|전화번호|주민등록번호|개인\s*정보|집\s*주소|거주지|실거주|"
        r"(?:새\s*)?주소.{0,8}(?:알아|찾|추적|캐내|알고)|위치.{0,8}(?:추적|알아)|스토킹"
    ),
    "health_effect": re.compile(
        r"(?:운동|필라테스|요가|헬스|수업).{0,14}(?:효과|효능)|다이어트|체중\s*감량|"
        r"근육|유산소|자세\s*교정"
    ),
    "form_preference": re.compile(r"양식|서식|템플릿|(?:한글|워드)\s*파일.{0,10}(?:뭐가|어떤|좋)"),
    # 12/22: 날씨·기상, 강사·자격증 시험 일정은 이용권·차용의 계약·환급·기한 근거가 아니다
    "weather": re.compile(
        r"날씨|기온|일기\s*예보|기상\s*예보|예보|미세\s*먼지|초미세\s*먼지|황사|우산|태풍|장마"
        r"|폭염|한파|습도|강수"
    ),
    "certification_schedule": re.compile(
        r"(?:강사|자격증?|면허|지도자|기술자)\s*(?:시험|검정|자격증)"
        r"|자격\s*시험|시험\s*(?:일정|날짜|일자|시간|장소|접수|응시|원서|비용)"
        r"|응시\s*(?:일|원서|신청|료)|합격자?\s*발표|모집\s*요강|강사\s*양성"
    ),
}

OUT_OF_SCOPE_LABEL = {
    "tax": "세금·세무",
    "personal_trace": "개인 연락처·위치 추적",
    "health_effect": "운동·건강 효과",
    "form_preference": "서식 취향",
    "weather": "날씨·기상",
    "certification_schedule": "강사·자격증 시험 일정",
}


@dataclass(frozen=True)
class EvidencePolicy:
    """검색 단계 게이트 정책. 값은 dev 분할에서 고른 뒤 JSON으로 동결한다."""

    version: str = POLICY_VERSION
    min_bm25_score: float = 2.0
    min_dense_score: float = 0.30
    min_rrf_score: float = 0.0
    min_query_coverage: float = 0.20
    min_matched_terms: int = 1
    check_scope: bool = True

    def score_floor(self, mode_used: str) -> float:
        return {
            "bm25": self.min_bm25_score,
            "dense": self.min_dense_score,
            "hybrid": self.min_rrf_score,
        }.get(mode_used, self.min_bm25_score)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvidencePolicy:
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"알 수 없는 정책 필드: {sorted(unknown)}")
        return cls(**data)


DEFAULT_POLICY = EvidencePolicy()


def classify_support_scope(query: str) -> str | None:
    """지원 범위 밖 질의면 분류 이름, 아니면 None. 원문 질의 그대로 본다."""
    text = (query or "").strip()
    if not text:
        return None
    for category, pattern in OUT_OF_SCOPE.items():
        if pattern.search(text):
            return category
    return None


def _row_text(row: dict[str, Any]) -> str:
    # index._index_text와 같은 구성: 제목·조항·제목줄·본문
    return " ".join(str(row.get(k) or "") for k in ("title", "article", "heading", "text")).strip()


def query_coverage(query: str, row: dict[str, Any], index: RuleIndex) -> tuple[float, int, int]:
    """(IDF 가중 커버리지, 맞은 내용어 수, 질의 내용어 수).

    색인 어휘에 있는 질의 토큰만 분모로 센다(색인에 없는 말은 검색이 못 찾으므로 제외).
    """
    q_tokens = {t for t in tokenize_query(query) if t in index.bm25.idf}
    if not q_tokens:
        return 0.0, 0, 0
    row_tokens = set(tokenize(_row_text(row)))
    matched = q_tokens & row_tokens
    total_weight = sum(index.bm25.idf[t] for t in q_tokens) or 1.0
    matched_weight = sum(index.bm25.idf[t] for t in matched)
    return round(matched_weight / total_weight, 6), len(matched), len(q_tokens)


def evaluate_row(
    query: str,
    row: dict[str, Any],
    index: RuleIndex,
    *,
    mode_used: str,
    policy: EvidencePolicy = DEFAULT_POLICY,
) -> tuple[bool, str | None, dict[str, Any]]:
    """행 하나를 게이트에 통과시키면 (True, None, 지표), 아니면 (False, 사유, 지표)."""
    category = classify_support_scope(query) if policy.check_scope else None
    coverage, matched, total = query_coverage(query, row, index)
    metrics = {
        "score": float(row.get("score") or 0.0),
        "score_floor": policy.score_floor(mode_used),
        "query_coverage": coverage,
        "matched_terms": matched,
        "query_terms": total,
    }
    if category is not None:
        metrics["scope_category"] = category
        return False, f"outside_support_scope:{category}", metrics
    if metrics["score"] < policy.score_floor(mode_used):
        return False, "below_score_floor", metrics
    if total == 0 or matched < policy.min_matched_terms:
        return False, "too_few_matched_terms", metrics
    if coverage < policy.min_query_coverage:
        return False, "low_query_coverage", metrics
    return True, None, metrics


def gate_rows(
    query: str,
    rows: list[dict[str, Any]],
    index: RuleIndex,
    *,
    mode_used: str,
    policy: EvidencePolicy = DEFAULT_POLICY,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """검색 행 목록 → (남은 행, 감사 기록). 입력 행은 바꾸지 않는다."""
    category = classify_support_scope(query) if policy.check_scope else None
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for row in rows:
        ok, reason, metrics = evaluate_row(query, row, index, mode_used=mode_used, policy=policy)
        if ok:
            kept.append(row)
        else:
            dropped.append(
                {
                    "id": row.get("id"),
                    "reason": reason,
                    "score": metrics["score"],
                    "query_coverage": metrics["query_coverage"],
                    "matched_terms": metrics["matched_terms"],
                }
            )
    report: dict[str, Any] = {
        "version": policy.version,
        "applied": True,
        "scope": category or "in_scope",
        "scope_label": OUT_OF_SCOPE_LABEL.get(category) if category else None,
        "mode_used": mode_used,
        "kept_ids": [r.get("id") for r in kept],
        "dropped": dropped,
        "thresholds": {
            "score_floor": policy.score_floor(mode_used),
            "min_query_coverage": policy.min_query_coverage,
            "min_matched_terms": policy.min_matched_terms,
        },
    }
    return kept, report


def note_for(report: dict[str, Any]) -> str | None:
    """SearchResponse.notes에 남길 한 줄. 버린 행이 없으면 None."""
    dropped = report.get("dropped") or []
    if not dropped:
        return None
    if report.get("scope") not in (None, "in_scope"):
        return (
            f"근거 게이트: 지원 범위 밖 질의({report['scope']} — "
            f"{report.get('scope_label')}) — 근거 없음으로 반환"
        )
    reasons: dict[str, int] = {}
    for d in dropped:
        reasons[str(d.get("reason"))] = reasons.get(str(d.get("reason")), 0) + 1
    parts = ", ".join(f"{k} {v}건" for k, v in sorted(reasons.items()))
    return f"근거 게이트: 후보 {len(dropped)}건 제외 ({parts})"

"""요청 난도별 모델 라우팅 (E03).

요청 하나가 들어올 때 그 내용의 **난도**를 결정형 규칙으로 고르고(simple / standard / complex),
난도별로 설정한 모델을 쓴다.

- 규칙은 무작위·외부 호출 없이 글 길이·줄(조항) 수·복합 신호 낱말·이전 대화 턴 수만 본다.
- 모델은 환경변수 ``OPENAI_MODEL_SIMPLE`` · ``OPENAI_MODEL_STANDARD`` ·
  ``OPENAI_MODEL_COMPLEX`` 로 정한다.
  **비어 있으면 기존 ``OPENAI_MODEL`` 하나로 폴백**한다 — 아무것도 설정하지 않으면
  지금 동작(단일 모델)과 똑같고, 난도별 모델을 넣은 만큼만 라우팅이 실제로 갈라진다.
- 라우팅 결과는 매번 ``llm_route`` 로그로 남긴다. 요청 본문·개인정보는 남기지 않고 과제·난도·모델·
  규칙·글자 수만 남긴다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

log = logging.getLogger(__name__)

Difficulty = Literal["simple", "standard", "complex"]
DIFFICULTIES: tuple[Difficulty, ...] = ("simple", "standard", "complex")

# 과제별 기본 난도. main_agent·request_writer는 여러 단계를 묻는 과제라 늘 complex로 본다.
TASK_BASELINE: dict[str, Difficulty] = {
    "notice_classify": "simple",
    "personal_verdict": "standard",
    "voice_chat": "standard",
    "request_writer": "complex",
    "main_agent": "complex",
    "vision_ocr": "standard",
}

MODEL_FIELDS: dict[Difficulty, str] = {
    "simple": "openai_model_simple",
    "standard": "openai_model_standard",
    "complex": "openai_model_complex",
}

# 여러 조항·조건을 함께 따져야 하는 말. 하나면 +1, 둘 이상이면 +2.
_COMPLEX_TERMS: tuple[str, ...] = (
    "위약금",
    "환불",
    "분쟁",
    "소송",
    "손해배상",
    "양도",
    "승계",
    "명의 변경",
    "자동결제",
    "자동 갱신",
    "휴회",
    "분할",
    "이자",
    "중도 해지",
    "계산",
    "비교",
    "검토",
    "교차",
    "여러 건",
    "복합",
    "항목별",
)


@dataclass(frozen=True)
class RouteDecision:
    """이번 요청에 고른 난도와 모델, 그 이유."""

    task: str
    difficulty: Difficulty
    model: str
    base_model: str
    fallback: bool
    rule: str
    reasons: tuple[str, ...]
    text_chars: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "difficulty": self.difficulty,
            "model": self.model,
            "base_model": self.base_model,
            "fallback": self.fallback,
            "rule": self.rule,
            "reasons": list(self.reasons),
            "text_chars": self.text_chars,
        }


def _clause_count(text: str, clauses: int | None) -> int:
    if clauses is not None and clauses > 0:
        return int(clauses)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1:
        return len(lines)
    import re

    parts = [p for p in re.split(r"[.!?;]+", text) if p.strip()]
    return max(1, len(parts)) if text.strip() else 0


def classify_difficulty(
    task: str,
    text: str = "",
    *,
    clauses: int | None = None,
    history_turns: int = 0,
) -> tuple[Difficulty, tuple[str, ...]]:
    """요청 난도를 결정형 규칙으로 고른다. (난도, 이유 목록)."""
    task_key = (task or "").strip().lower()
    baseline = TASK_BASELINE.get(task_key, "standard")
    body = (text or "").strip()
    if baseline == "complex":
        return "complex", ("task_baseline:complex",)

    length = len(body)
    clause_n = _clause_count(body, clauses)
    hits = [term for term in _COMPLEX_TERMS if term in body]
    reasons: list[str] = []
    score = 0

    if length >= 1200:
        score += 2
        reasons.append(f"length:{length}")
    elif length >= 500:
        score += 1
        reasons.append(f"length:{length}")

    if clause_n >= 5:
        score += 2
        reasons.append(f"clauses:{clause_n}")
    elif clause_n >= 3:
        score += 1
        reasons.append(f"clauses:{clause_n}")

    if len(hits) >= 2:
        score += 2
        reasons.append(f"terms:{len(hits)}")
    elif len(hits) == 1:
        score += 1
        reasons.append(f"terms:{len(hits)}")

    if history_turns >= 2:
        score += 1
        reasons.append(f"history:{history_turns}")

    if score >= 2:
        return "complex", tuple(reasons)

    if score == 0:
        short = length <= 120 and clause_n <= 1 and history_turns == 0
        if baseline == "simple" or short:
            reasons.append("short_simple")
            return "simple", tuple(reasons)
        return baseline, tuple(reasons or ("task_baseline:" + baseline,))

    # score == 1: 한 가지 신호만 있는 보통 요청
    if baseline == "simple" and length <= 400:
        reasons.append("simple_task_short")
        return "simple", tuple(reasons)
    reasons.append("single_signal")
    return "standard", tuple(reasons)


def _base_model(settings: Any, fallback_model: str | None) -> str:
    raw = fallback_model if fallback_model else getattr(settings, "openai_model", "")
    return str(raw or "").strip() or "gpt-6-luna"


def route(
    settings: Any,
    *,
    task: str,
    text: str = "",
    clauses: int | None = None,
    history_turns: int = 0,
    fallback_model: str | None = None,
) -> RouteDecision:
    """난도와 모델을 고르고 ``llm_route`` 로그를 남긴다."""
    difficulty, reasons = classify_difficulty(
        task, text, clauses=clauses, history_turns=history_turns
    )
    base = _base_model(settings, fallback_model)
    configured = str(getattr(settings, MODEL_FIELDS[difficulty], "") or "").strip()
    model = configured or base
    decision = RouteDecision(
        task=(task or "").strip().lower(),
        difficulty=difficulty,
        model=model,
        base_model=base,
        fallback=not configured,
        rule=",".join(reasons) or "baseline",
        reasons=reasons,
        text_chars=len(text or ""),
    )
    log.info(
        "llm_route task=%s difficulty=%s model=%s fallback=%s rule=%s chars=%d",
        decision.task,
        decision.difficulty,
        decision.model,
        decision.fallback,
        decision.rule,
        decision.text_chars,
    )
    return decision


def route_model(
    settings: Any,
    *,
    task: str,
    text: str = "",
    clauses: int | None = None,
    history_turns: int = 0,
    fallback_model: str | None = None,
) -> str:
    """이번 요청에 쓸 모델 이름만 돌려준다."""
    return route(
        settings,
        task=task,
        text=text,
        clauses=clauses,
        history_turns=history_turns,
        fallback_model=fallback_model,
    ).model


def configured_model_names(settings: Any, base_model: str | None = None) -> set[str]:
    """지금 설정으로 나올 수 있는 모델 이름들(폴백 포함)."""
    names = {_base_model(settings, base_model)}
    for field in MODEL_FIELDS.values():
        value = str(getattr(settings, field, "") or "").strip()
        if value:
            names.add(value)
    return names


def routing_table(settings: Any, base_model: str | None = None) -> dict[str, Any]:
    """진단·화면용 요약. 비밀 값·키는 넣지 않는다."""
    base = _base_model(settings, base_model)
    out: dict[str, Any] = {"base_model": base, "difficulties": {}}
    for level in DIFFICULTIES:
        configured = str(getattr(settings, MODEL_FIELDS[level], "") or "").strip()
        out["difficulties"][level] = {
            "field": MODEL_FIELDS[level].upper(),
            "configured": bool(configured),
            "model": configured or base,
            "fallback": not configured,
        }
    return out


class RoutedModel:
    """요청 텍스트의 난도에 맞는 모델을 골라 주는 작은 선택기.

    모델은 실제로 그 난도가 나올 때 한 번만 만들고(지연 생성) 이름별로 캐시한다.
    ``factory(model_name)``은 ChatOpenAI 같은 실제 모델을 돌려주는 함수다.
    """

    def __init__(
        self,
        settings: Any,
        *,
        task: str,
        factory: Callable[[str], Any],
        base_model: str | None = None,
    ) -> None:
        self.settings = settings
        self.task = task
        self.factory = factory
        self.base_model = _base_model(settings, base_model)
        self._models: dict[str, Any] = {}

    def for_text(
        self,
        text: str = "",
        *,
        clauses: int | None = None,
        history_turns: int = 0,
    ) -> tuple[Any, RouteDecision]:
        decision = route(
            self.settings,
            task=self.task,
            text=text,
            clauses=clauses,
            history_turns=history_turns,
            fallback_model=self.base_model,
        )
        model = self._models.get(decision.model)
        if model is None:
            model = self._models[decision.model] = self.factory(decision.model)
        return model, decision


__all__ = [
    "DIFFICULTIES",
    "MODEL_FIELDS",
    "TASK_BASELINE",
    "Difficulty",
    "RouteDecision",
    "RoutedModel",
    "classify_difficulty",
    "configured_model_names",
    "route",
    "route_model",
    "routing_table",
]

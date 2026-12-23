"""음성 대화의 GPT-6 Luna 응답 경로 (읽기 전용 · 규칙 응답 안전 폴백).

- ``run_chat``은 의도 파악과 읽기 도구 호출(passes·refunds·loans·notifications·goals·cases)을
  기존 규칙대로 끝낸 뒤, 이 모듈이 켜져 있을 때만 그 읽기 전용 자료를 컨텍스트로 넣어
  Luna(``OPENAI_MODEL``, 기본 ``gpt-6-luna``)에게 자연스러운 한국어 답변 문장을 묻는다.
- **바꾸지 않는다**: 이 모듈은 도구를 실행하지 않고, 발송·결제·승인·등록을 하지 않는다.
  모델이 "보냈어요/승인했어요"처럼 실행을 주장하면 답변을 버리고 규칙 응답으로 내려간다.
- 켜짐 정책: ``VOICE_LLM_ENABLED=auto|true|false``
    * ``auto``(기본): ``OPENAI_API_KEY``가 있고 ``VOICE_PROVIDER != stub``이면 Luna
    * ``true``: ``OPENAI_API_KEY``가 있으면 Luna (없으면 규칙 응답)
    * ``false``: 항상 규칙 응답 (유료 호출 없음)
- 실패·타임아웃·429·예산 초과·빈 답·같은 답 반복은 모두 규칙 응답으로 조용히 폴백한다.
  대화가 예외로 끊기지 않는다.
- LangSmith: ``LANGSMITH_TRACING=true`` + ``LANGSMITH_API_KEY``가 있으면
  ``LANGSMITH_PROJECT``(기본 ``ttedon-v2``)
  프로젝트로 ``voice_luna_chat`` Run이 남는다(모델명은 metadata, 토큰·답변은 Run 출력).
- ``temperature``는 보내지 않는다 (#113: gpt-6-luna는 temperature=0을 400으로 거절).
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from typing import Any

LLM_TIMEOUT_S = 15.0
HISTORY_KIND = "voice_chat_history"
HISTORY_DOC = "recent"
HISTORY_MAX_TURNS = 3
HISTORY_TEXT_MAX = 500
CONTEXT_JSON_MAX = 6000
MAX_REPLY_CHARS = 600

JSON_P_OPEN = "<사용자_자료>"
JSON_P_CLOSE = "</사용자_자료>"
HISTORY_P_OPEN = "<최근_대화>"
HISTORY_P_CLOSE = "</최근_대화>"

SYSTEM_PROMPT = (
    "너는 '떼돈' — 선결제 이용권·환불·차용금·맡긴 일을 챙기는 한국어 음성 비서다.\n"
    "규칙:\n"
    "1. 아래 " + JSON_P_OPEN + " 안의 사실만으로 대답한다. 자료에 없는 금액·날짜·횟수·계약 조건은 "
    "지어내지 말고 '확인된 자료가 없어요'라고 말한다.\n"
    "2. 답은 소리로 읽으니 짧고 자연스러운 한국어 1~3문장으로 말한다. 필요할 때만 항목을 나눈다.\n"
    "3. 너는 아무것도 바꾸거나 보내지 않는다. 메일·문자 발송, 결제·송금·이체, 승인·등록·취소를 "
    "실행하지 않았으므로 '보냈어요·승인했어요·결제했어요'처럼 실행했다고 말하지 않는다. "
    "그런 요청은 '확인 카드에서 직접 확인해 주세요'라고 안내만 한다.\n"
    "4. "
    + HISTORY_P_OPEN
    + "의 이전 대화를 이어받되, 이전 답변과 같은 문장을 그대로 반복하지 않는다. "
    "같은 질문을 다시 받으면 다른 표현으로 핵심만 다시 말한다.\n"
    "5. 확실하지 않으면 추측하지 말고 확인이 필요하다고 말한다.\n"
    "6. 숫자·날짜·이름은 자료에 있는 값을 그대로 쓴다.\n"
)

RETRY_REMINDER = (
    "직전 답변이 이전 답변과 같은 문장이었다. 같은 문장을 반복하지 말고 "
    "다른 표현으로 핵심만 다시 말해라."
)

# 외부 발송·금전 실행을 "했다"고 주장하는 문장. 규칙 응답으로 내려간다.
_UNSAFE_CLAIM = re.compile(
    r"(보냈어요|보냈습니다|보냈어|발송했|전송했|승인했|승인됐|결제했|결제됐|송금했|이체했|충전했|"
    r"주문했|예약했|등록했|취소했|삭제했|처리했어요|처리했습니다)"
)
_NORMALIZE = re.compile(r"[\s\.,!?~…'\"“”‘’(){}\[\]:;·-]+")

_CONTEXTUAL_LINE = re.compile(r"^이전 질문:\s*(.*?)\s*/\s*답:\s*(.*)$")
_QUESTION_LINE = re.compile(r"^지금 질문:\s*(.*)$")

LLM_ENABLED_CHOICES = ("auto", "true", "false")
READ_INTENTS = ("overview", "passes", "cases", "notifications", "loans", "goals")


@dataclass
class LunaOutcome:
    """이번 응답에 Luna를 썼는지, 왜 안 썼는지(또는 폴백했는지)를 정직하게 남긴다."""

    used: bool = False
    fallback: bool = False
    reason: str = "disabled"
    model: str = ""
    text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    attempts: int = 0
    traced: bool = False
    repeat_guard: bool = False
    unsafe_claim: bool = False

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out.pop("text", None)  # 답변 본문은 reply에 이미 있다
        return out


# ---------------- 켜짐 정책 ----------------


def _choice(settings: Any) -> str:
    raw = str(getattr(settings, "voice_llm_enabled", "auto") or "auto").strip().lower()
    return raw if raw in LLM_ENABLED_CHOICES else "auto"


def decision(settings: Any) -> tuple[bool, str]:
    """(Luna를 부를 수 있는가, 이유). 키·스위치·provider 정책을 한 곳에서 판정한다."""
    choice = _choice(settings)
    if choice == "false":
        return False, "disabled"
    key = str(getattr(settings, "openai_api_key", "") or "").strip()
    if not key:
        return False, "no_api_key"
    provider = str(getattr(settings, "voice_provider", "auto") or "auto").strip().lower()
    if choice == "auto" and provider == "stub":
        return False, "provider_stub"
    return True, "ok"


def model_name(settings: Any) -> str:
    return str(getattr(settings, "openai_model", "gpt-6-luna") or "gpt-6-luna")


def tracing_enabled(settings: Any) -> bool:
    return bool(
        getattr(settings, "langsmith_tracing", False)
        and str(getattr(settings, "langsmith_api_key", "") or "").strip()
    )


def _export_tracing_env(settings: Any) -> None:
    """main.py와 같은 규칙: 추적 켜짐 + 키가 있으면 LangSmith SDK 환경변수를 채운다(덮지 않음)."""
    if not tracing_enabled(settings):
        return
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", str(settings.langsmith_api_key))
    os.environ.setdefault(
        "LANGSMITH_PROJECT", str(getattr(settings, "langsmith_project", "ttedon-v2"))
    )


def _chat_openai_class():
    from langchain_openai import ChatOpenAI

    return ChatOpenAI


def make_chat_model(settings: Any, model: str | None = None) -> Any:
    """Luna 채팅 모델. temperature는 절대 넘기지 않는다 (#113: temperature=0 → 400).

    ``model``을 주면 E03 라우팅이 고른 모델을 쓴다. 없으면 기존 OPENAI_MODEL.
    """
    from app.usage.service_budget import service_callbacks

    _export_tracing_env(settings)
    cls = _chat_openai_class()
    return cls(
        model=model or model_name(settings),
        api_key=str(settings.openai_api_key),
        timeout=LLM_TIMEOUT_S,
        max_retries=0,
        callbacks=service_callbacks(),
    )


# ---------------- 대화 문맥 ----------------


def split_inline_context(message: str) -> tuple[str, list[dict[str, str]]]:
    """화면이 붙여 보낸 ``이전 질문: … / 답: …`` + ``지금 질문: …``을 나눈다.

    프런트(``frontend/lib/voice-agent.ts`` ``contextual``)는 최근 3턴을 한 메시지에 붙인다.
    의도 판정과 답변은 **지금 질문**만으로 해야 이전 답변의 낱말(예: '승인')이
    이번 턴의 의도를 바꾸지 않는다.
    """
    text = (message or "").strip()
    if "지금 질문:" not in text:
        return text, []
    question = ""
    history: list[dict[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        q = _QUESTION_LINE.match(line)
        if q:
            question = q.group(1).strip()
            continue
        h = _CONTEXTUAL_LINE.match(line)
        if h:
            history.append({"role": "user", "text": h.group(1).strip()[:HISTORY_TEXT_MAX]})
            history.append({"role": "assistant", "text": h.group(2).strip()[:HISTORY_TEXT_MAX]})
    return (question or text), history[-HISTORY_MAX_TURNS * 2 :]


def _clean_history(items: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        role = str(it.get("role") or "")
        text = str(it.get("text") or "").strip()
        if role in ("user", "assistant") and text:
            out.append({"role": role, "text": text[:HISTORY_TEXT_MAX]})
    return out[-HISTORY_MAX_TURNS * 2 :]


def load_history(store: Any) -> list[dict[str, str]]:
    """세션 저장소에 남긴 최근 대화(최대 3턴). 없거나 깨졌으면 빈 목록."""
    try:
        hit = store.get_doc(HISTORY_KIND, HISTORY_DOC)
    except Exception:  # noqa: BLE001
        return []
    if hit is None:
        return []
    body = hit[1] if isinstance(hit, tuple) else hit
    try:
        return _clean_history((body or {}).get("items"))
    except Exception:  # noqa: BLE001
        return []


def append_history(store: Any, question: str, reply: str) -> list[dict[str, str]]:
    """이번 턴을 저장한다. 답변·질문은 짧게 자르고 최근 3턴만 남긴다."""
    q = (question or "").strip()[:HISTORY_TEXT_MAX]
    a = (reply or "").strip()[:HISTORY_TEXT_MAX]
    if not q or not a:
        return load_history(store)
    items = load_history(store)
    items.extend([{"role": "user", "text": q}, {"role": "assistant", "text": a}])
    items = items[-HISTORY_MAX_TURNS * 2 :]
    body = {"items": items, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        with store.lock:
            store.put_doc(HISTORY_KIND, HISTORY_DOC, body)
    except Exception:  # noqa: BLE001 — 기록 실패가 대화를 막지 않는다
        return items
    return items


def clear_history(store: Any) -> None:
    try:
        with store.lock:
            if hasattr(store, "delete_doc"):
                store.delete_doc(HISTORY_KIND, HISTORY_DOC)
            else:  # 저장소에 삭제가 없으면 빈 목록으로 덮는다
                store.put_doc(HISTORY_KIND, HISTORY_DOC, {"items": []})
    except Exception:  # noqa: BLE001
        pass


# ---------------- 프롬프트 ----------------


def _context_json(context: dict[str, Any]) -> str:
    try:
        raw = json.dumps(context, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raw = "{}"
    if len(raw) > CONTEXT_JSON_MAX:
        raw = raw[:CONTEXT_JSON_MAX] + "…(생략)"
    return raw


def _history_text(history: list[dict[str, str]]) -> str:
    lines = []
    for it in history[-HISTORY_MAX_TURNS * 2 :]:
        who = "사용자" if it.get("role") == "user" else "떼돈"
        lines.append(f"{who}: {str(it.get('text') or '')[:HISTORY_TEXT_MAX]}")
    return "\n".join(lines) or "(이전 대화 없음)"


def build_messages(
    question: str,
    *,
    context: dict[str, Any],
    history: list[dict[str, str]],
    intent: str = "overview",
) -> list[tuple[str, str]]:
    human = (
        f"의도: {intent}\n"
        f"{JSON_P_OPEN}\n{_context_json(context)}\n{JSON_P_CLOSE}\n"
        f"{HISTORY_P_OPEN}\n{_history_text(history)}\n{HISTORY_P_CLOSE}\n"
        f"지금 질문: {question.strip()[:2000]}"
    )
    return [("system", SYSTEM_PROMPT), ("human", human)]


def _trace_config(settings: Any, model: str, *, channel: str, intent: str) -> dict[str, Any]:
    return {
        "run_name": "voice_luna_chat",
        "tags": ["voice", "luna_chat", "agent_chat"],
        "metadata": {
            "model": model,
            "model_provider": "openai",
            "project": str(getattr(settings, "langsmith_project", "ttedon-v2")),
            "channel": channel,
            "intent": intent,
            "temperature_sent": False,
        },
    }


# ---------------- 응답 처리 ----------------


def _norm(text: str) -> str:
    return _NORMALIZE.sub("", (text or "").lower())


def is_unsafe_claim(text: str) -> bool:
    return bool(_UNSAFE_CLAIM.search(text or ""))


def _text_of(resp: Any) -> str:
    content = resp.get("content") if isinstance(resp, dict) else getattr(resp, "content", None)
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):  # 구조화 블록 응답
        bits: list[str] = []
        for part in content:
            if isinstance(part, str):
                bits.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                bits.append(part["text"])
        return "".join(bits).strip()
    return str(content).strip()


def _usage_of(resp: Any) -> tuple[int, int, int]:
    usage = None
    if isinstance(resp, dict):
        usage = resp.get("usage_metadata") or (resp.get("response_metadata") or {}).get(
            "token_usage"
        )
    else:
        usage = getattr(resp, "usage_metadata", None) or (
            getattr(resp, "response_metadata", None) or {}
        ).get("token_usage")
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    completion = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or 0) or (prompt + completion)
    return prompt, completion, total


def _error_code(exc: Exception) -> str:
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    text = f"{name} {exc}".lower()
    if name == "ServiceBudgetExceeded" or "service_budget" in text:
        return "service_budget"
    if status == 429 or "rate limit" in text or "ratelimit" in text or "too many" in text:
        return "rate_limited"
    if isinstance(exc, TimeoutError) or status == 408 or "timed out" in text or "timeout" in text:
        return "timeout"
    if status:
        return f"http_{status}"
    return f"error:{name}"


def complete(
    *,
    settings: Any,
    question: str,
    intent: str,
    context: dict[str, Any],
    history: list[dict[str, str]],
    channel: str = "text",
    runnable: Any = None,
) -> LunaOutcome:
    """Luna에게 답변 문장을 묻는다. 어떤 실패도 예외로 올리지 않고 fallback 결과로 돌려준다.

    ``runnable``은 테스트·주입용(기본은 ``make_chat_model``). 반환 ``LunaOutcome.used``가 False면
    호출자(``assistant.run_chat``)는 기존 규칙 응답을 그대로 쓴다.
    """
    # E03: 질문 길이·복합 신호·이전 대화 턴으로 난도를 고르고 그 난도의 모델을 쓴다
    # (미설정 시 OPENAI_MODEL).
    from app.llm_routing import route

    decision = route(
        settings,
        task="voice_chat",
        text=question or "",
        history_turns=len(history) // 2 if history else 0,
        fallback_model=model_name(settings),
    )
    model = decision.model
    traced = tracing_enabled(settings)
    base = LunaOutcome(model=model, traced=traced)
    started = time.monotonic()

    def _done(**kw: Any) -> LunaOutcome:
        base.latency_ms = int((time.monotonic() - started) * 1000)
        for k, v in kw.items():
            setattr(base, k, v)
        return base

    if runnable is None:
        try:
            if decision.model != model_name(settings):
                runnable = make_chat_model(settings, model=decision.model)
            else:
                runnable = make_chat_model(settings)  # 기존 호출 모양 그대로(테스트 대역 호환)
        except Exception as e:  # noqa: BLE001 — 모델 생성 실패도 규칙 응답으로 내려간다
            return _done(used=False, fallback=True, reason=_error_code(e))

    messages = build_messages(question, context=context, history=history, intent=intent)
    config = _trace_config(settings, model, channel=channel, intent=intent)
    prev = {_norm(it.get("text") or "") for it in history if it.get("role") == "assistant"}
    prev.discard("")
    text = ""
    prompt_t = completion_t = total_t = 0
    repeat_guard = False
    attempts = 0

    for attempt in (1, 2):
        attempts = attempt
        payload = messages if attempt == 1 else [*messages, ("system", RETRY_REMINDER)]
        try:
            resp = runnable.invoke(payload, config=config)
        except Exception as e:  # noqa: BLE001 — 타임아웃·429·예산 초과·네트워크 오류 → 규칙 응답
            return _done(
                used=False,
                fallback=True,
                reason=_error_code(e),
                attempts=attempts,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                total_tokens=total_t,
                repeat_guard=repeat_guard,
            )
        prompt_t, completion_t, total_t = _usage_of(resp)
        text = _text_of(resp)[:MAX_REPLY_CHARS].strip()
        if not text:
            if attempt == 1:
                continue
            return _done(
                used=False,
                fallback=True,
                reason="empty_reply",
                attempts=attempts,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                total_tokens=total_t,
            )
        if is_unsafe_claim(text):
            return _done(
                used=False,
                fallback=True,
                reason="unsafe_claim",
                attempts=attempts,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                total_tokens=total_t,
                unsafe_claim=True,
            )
        if _norm(text) in prev:
            repeat_guard = True
            if attempt == 1:
                continue  # 같은 답 → 다른 표현으로 한 번 더 묻는다
            return _done(
                used=False,
                fallback=True,
                reason="repeated_answer",
                attempts=attempts,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                total_tokens=total_t,
                repeat_guard=True,
            )
        return _done(
            used=True,
            fallback=False,
            reason="ok" if attempt == 1 else "ok_after_retry",
            text=text,
            attempts=attempts,
            prompt_tokens=prompt_t,
            completion_tokens=completion_t,
            total_tokens=total_t,
            repeat_guard=repeat_guard,
        )

    return _done(
        used=False,
        fallback=True,
        reason="empty_reply",
        attempts=attempts,
        prompt_tokens=prompt_t,
        completion_tokens=completion_t,
        total_tokens=total_t,
    )

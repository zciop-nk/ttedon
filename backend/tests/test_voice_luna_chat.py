"""음성 대화 GPT-6 Luna 경로 (app/voice/luna.py · assistant.run_chat) — 가짜 모델로 경로·정책 검증.

실제 유료 API 호출은 하지 않는다(키 없음 → mock/fake runnable). 검증:
- VOICE_LLM_ENABLED auto|true|false 정책 (무키·stub에서 절대 깨지지 않음)
- 이용권·환불·차용·알림·공지 사건·맡긴 일 읽기 전용 컨텍스트 주입
- 이전 대화(history) 유지 · 같은 답 반복 방지 · 근거 없음 지시
- 승인·발송·결제·등록은 모델을 부르지 않음 (V5-13) · 실행 주장 답변 차단
- 실패·타임아웃·429·예산 초과·빈 답 → 규칙 응답 폴백
- temperature 없음 · LangSmith trace config (run_name·metadata·model)
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.approval.store import InMemoryStore
from app.config import Settings
from app.usage.service_budget import ServiceBudgetExceeded
from app.voice import assistant, luna
from tests.test_flow import user


def _settings(**kw) -> Settings:
    base = {"openai_api_key": "sk-test-key", "voice_provider": "auto", "voice_llm_enabled": "auto"}
    return Settings(_env_file=None, **{**base, **kw})


def _store() -> InMemoryStore:
    store = InMemoryStore()
    for p in (user("pass-a"), user("pass-b")):
        store.passes[p.pass_id] = p
    return store


class FakeRunnable:
    """ChatOpenAI 대신: 받은 메시지·config를 기록하고 정해진 답을 돌려준다."""

    def __init__(self, replies, usage=None, exc=None):
        self.replies = list(replies)
        self.usage = usage or {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
        self.exc = exc
        self.calls: list[dict] = []

    def invoke(self, messages, config=None):
        self.calls.append({"messages": messages, "config": config})
        if self.exc is not None:
            raise self.exc
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return SimpleNamespace(content=text, usage_metadata=self.usage)


def _wire(monkeypatch, runnable) -> None:
    monkeypatch.setattr(luna, "make_chat_model", lambda settings: runnable)


# ---------------- 켜짐 정책 ----------------


def test_decision_policy_auto_true_false():
    assert luna.decision(_settings()) == (True, "ok")
    assert luna.decision(_settings(openai_api_key="")) == (False, "no_api_key")
    assert luna.decision(_settings(voice_provider="stub")) == (False, "provider_stub")
    assert luna.decision(_settings(voice_provider="local")) == (True, "ok")
    assert luna.decision(_settings(voice_llm_enabled="false")) == (False, "disabled")
    assert luna.decision(_settings(voice_llm_enabled="true", voice_provider="stub")) == (True, "ok")
    assert luna.decision(_settings(voice_llm_enabled="true", openai_api_key="")) == (
        False,
        "no_api_key",
    )


def test_make_chat_model_has_no_temperature_and_uses_luna_defaults(monkeypatch):
    captured: dict = {}

    class Capture:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(luna, "_chat_openai_class", lambda: Capture)
    luna.make_chat_model(_settings(openai_model="gpt-6-luna"))
    assert "temperature" not in captured  # #113: temperature=0은 400으로 거절
    assert captured["model"] == "gpt-6-luna"
    assert captured["api_key"] == "sk-test-key"
    assert captured["max_retries"] == 0 and captured["timeout"] == luna.LLM_TIMEOUT_S
    assert callable(captured["callbacks"]) is False and len(captured["callbacks"]) == 1


def test_make_chat_model_exports_langsmith_env_only_when_key_and_tracing(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr(luna, "_chat_openai_class", lambda: Capture)
    for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    luna.make_chat_model(_settings(langsmith_tracing=False, langsmith_api_key="lsv2-test"))
    assert "LANGSMITH_TRACING" not in __import__("os").environ

    luna.make_chat_model(_settings(langsmith_tracing=True, langsmith_api_key="lsv2-test"))
    import os

    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_API_KEY"] == "lsv2-test"
    assert os.environ["LANGSMITH_PROJECT"] == "ttedon-v2"


# ---------------- Luna 성공 경로 ----------------


def test_run_chat_uses_luna_reply_with_readonly_context(monkeypatch):
    fake = FakeRunnable(["A필라테스 연남점 20회 이용권이 32회 남았어요."])
    _wire(monkeypatch, fake)
    settings = _settings(langsmith_tracing=True, langsmith_api_key="lsv2-test")
    store = _store()
    resp = assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=settings)

    assert resp["intent"] == "passes"
    assert resp["reply"] == "A필라테스 연남점 20회 이용권이 32회 남았어요."
    assert resp["llm"]["used"] is True and resp["llm"]["fallback"] is False
    assert resp["llm"]["reason"] == "ok" and resp["llm"]["model"] == "gpt-6-luna"
    assert resp["llm"]["total_tokens"] == 150 and resp["llm"]["prompt_tokens"] == 120
    assert resp["llm"]["traced"] is True and resp["llm"]["attempts"] == 1
    assert resp["pending_confirmation"] is None and resp["blocked"] is None

    # 읽기 전용 컨텍스트: 이용권·환불·차용·알림·공지 사건·맡긴 일 + 지금 질문
    human = fake.calls[0]["messages"][1][1]
    assert "<사용자_자료>" in human and "지금 질문: 내 이용권 남은 횟수 알려줘" in human
    body = human.split("<사용자_자료>\n", 1)[1].split("\n</사용자_자료>", 1)[0]
    ctx = json.loads(body)
    assert {"now", "passes", "refunds", "loans", "notifications", "goals", "cases"} <= set(ctx)
    assert len(ctx["passes"]) == 2 and ctx["refunds"] == []
    assert "A필라테스" in body and "32" in body
    tools = {c["tool"] for c in resp["tool_calls"]}
    assert {"passes", "refunds", "loans", "notifications", "goals", "cases"} <= tools
    assert "refunds" in resp["data"]

    # 프롬프트 규칙: 근거만·추측 금지·실행 주장 금지·반복 금지
    system = fake.calls[0]["messages"][0][1]
    for phrase in (
        "지어내지 말고",
        "확인 카드에서 직접 확인해 주세요",
        "반복하지 않는다",
        "추측하지 말고",
    ):
        assert phrase in system

    # LangSmith trace config
    cfg = fake.calls[0]["config"]
    assert cfg["run_name"] == "voice_luna_chat"
    assert "voice" in cfg["tags"] and "luna_chat" in cfg["tags"]
    assert cfg["metadata"]["model"] == "gpt-6-luna"
    assert cfg["metadata"]["project"] == "ttedon-v2"
    assert cfg["metadata"]["temperature_sent"] is False


def test_run_chat_without_key_keeps_rule_reply_and_never_calls_model(monkeypatch):
    fake = FakeRunnable(["절대 쓰이면 안 돼요"])
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(
        store, "내 이용권 남은 횟수 알려줘", settings=_settings(openai_api_key="")
    )
    assert fake.calls == []
    assert resp["llm"]["used"] is False and resp["llm"]["fallback"] is False
    assert resp["llm"]["reason"] == "no_api_key"
    assert "32회" in resp["reply"]  # 기존 규칙 응답 그대로


def test_run_chat_false_switch_never_calls_model(monkeypatch):
    fake = FakeRunnable(["쓰이면 안 돼요"])
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(
        store, "내 이용권 남은 횟수 알려줘", settings=_settings(voice_llm_enabled="false")
    )
    assert fake.calls == [] and resp["llm"]["reason"] == "disabled"
    assert "32회" in resp["reply"]


def test_auto_with_stub_voice_provider_skips_luna(monkeypatch):
    fake = FakeRunnable(["쓰이면 안 돼요"])
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(
        store, "내 이용권 남은 횟수 알려줘", settings=_settings(voice_provider="stub")
    )
    assert fake.calls == [] and resp["llm"]["reason"] == "provider_stub"


# ---------------- history · 반복 방지 ----------------


def test_history_is_kept_across_turns_and_sent_to_luna(monkeypatch):
    fake = FakeRunnable(["첫 답변이에요.", "두 번째 답변이에요."])
    _wire(monkeypatch, fake)
    store = _store()
    s = _settings()
    first = assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=s)
    assert first["reply"] == "첫 답변이에요."
    hist = luna.load_history(store)
    assert [h["text"] for h in hist] == ["내 이용권 남은 횟수 알려줘", "첫 답변이에요."]

    second = assistant.run_chat(store, "오늘 알림 알려줘", settings=s)
    assert second["reply"] == "두 번째 답변이에요."
    human2 = fake.calls[1]["messages"][1][1]
    assert "사용자: 내 이용권 남은 횟수 알려줘" in human2
    assert "떼돈: 첫 답변이에요." in human2
    assert "지금 질문: 오늘 알림 알려줘" in human2
    assert len(luna.load_history(store)) == 4
    # 최근 3턴(6개)만 남긴다
    for i in range(5):
        luna.append_history(store, f"질문 {i}", f"답 {i}")
    assert len(luna.load_history(store)) == luna.HISTORY_MAX_TURNS * 2


def test_inline_context_from_frontend_is_split_so_previous_answer_does_not_change_intent(
    monkeypatch,
):
    """연속 대화: 이전 답변에 '승인'이 있어도 이번 질문의 의도는 바뀌지 않는다."""
    fake = FakeRunnable(["승인을 기다리는 단계가 있어요.", "이용권이 32회 남았어요."])
    _wire(monkeypatch, fake)
    store = InMemoryStore()  # 서버 history 없이 화면이 붙인 문맥만
    store.passes["pass-a"] = user("pass-a")
    blurry = (
        "이전 질문: 맡긴 일 어디까지 했어 / 답: 승인을 기다리는 단계가 있어요.\n"
        "지금 질문: 내 이용권 남은 횟수 알려줘"
    )
    resp = assistant.run_chat(store, blurry, settings=_settings())
    assert resp["intent"] == "passes"
    assert resp["pending_confirmation"] is None
    assert resp["tool_calls"][0]["tool"] == "passes"
    human = fake.calls[0]["messages"][1][1]
    assert "지금 질문: 내 이용권 남은 횟수 알려줘" in human
    assert "사용자: 맡긴 일 어디까지 했어" in human and "떼돈: 승인을 기다리는" in human
    # 질문 본문에 '승인'이 있어도 확인 카드를 만들지 않는다
    assert luna.split_inline_context("이용권 등록해 줘") == ("이용권 등록해 줘", [])


def test_repeated_answer_is_retried_then_falls_back_to_rule_reply(monkeypatch):
    fake = FakeRunnable(["A필라테스 연남점 20회 이용권이 32회 남았어요."])
    _wire(monkeypatch, fake)
    store = _store()
    s = _settings()
    first = assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=s)
    assert first["llm"]["used"] is True and first["reply"].startswith("A필라테스")
    second = assistant.run_chat(store, "다시 말해 줘 내 이용권", settings=s)
    assert second["intent"] == "passes"
    # 같은 답 → 한 번 더 묻고(attempts=2) → 그래도 같으면 규칙 응답으로 폴백
    assert len(fake.calls) == 3
    assert second["llm"]["used"] is False and second["llm"]["fallback"] is True
    assert second["llm"]["reason"] == "repeated_answer"
    assert second["llm"]["repeat_guard"] is True and second["llm"]["attempts"] == 2
    assert second["reply"] != first["reply"] and "32회" in second["reply"]
    # 재시도 때 반복 금지 지시가 붙는다
    retry_msgs = fake.calls[2]["messages"]
    assert retry_msgs[-1] == ("system", luna.RETRY_REMINDER)


def test_repeated_first_try_then_different_answer_is_used(monkeypatch):
    fake = FakeRunnable(
        [
            "이용권이 32회 남았어요.",
            "이용권이 32회 남았어요.",  # 두 번째 턴 첫 시도: 이전 답 반복
            "다시 말하면 32회 남은 이용권이에요.",
        ]
    )
    _wire(monkeypatch, fake)
    store = _store()
    s = _settings()
    assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=s)
    second = assistant.run_chat(store, "그거 몇 회 남았지?", settings=s)
    assert second["llm"]["used"] is True and second["llm"]["reason"] == "ok_after_retry"
    assert second["llm"]["attempts"] == 2 and second["llm"]["repeat_guard"] is True
    assert "다시 말하면" in second["reply"]


# ---------------- V5-13 가드 · 실행 주장 차단 ----------------


@pytest.mark.parametrize(
    ("message", "expect_pending", "expect_blocked"),
    [
        ("메일 보내 줘", None, "external_send_blocked"),
        ("엄마한테 문자 발송해 줘", None, "external_send_blocked"),
        ("카드로 결제해 줘", None, "payment_blocked"),
        ("친구한테 10만원 송금해 줘", None, "payment_blocked"),
        ("이용권 등록해 줘", True, None),
        ("요청서 승인해 줘", True, None),
    ],
)
def test_guarded_intents_never_call_luna(monkeypatch, message, expect_pending, expect_blocked):
    fake = FakeRunnable(["절대 쓰이면 안 돼요"])
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(store, message, settings=_settings())
    assert fake.calls == []
    assert resp["llm"]["used"] is False and resp["llm"]["reason"] == "guarded_intent"
    if expect_blocked:
        assert resp["blocked"] and resp["blocked"]["reason"] == expect_blocked
        assert resp["pending_confirmation"] is None
    if expect_pending:
        assert (
            resp["pending_confirmation"] and resp["pending_confirmation"]["requires_confirmation"]
        )
        assert resp["blocked"] is None
    assert store.list_outbox() == []


def test_unsafe_execution_claim_is_rejected_and_rule_reply_used(monkeypatch):
    fake = FakeRunnable(["메일로 요청서 보냈어요. 확인해 주세요."])
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(store, "최근 사건 어떻게 됐어?", settings=_settings())
    assert resp["llm"]["used"] is False and resp["llm"]["fallback"] is True
    assert resp["llm"]["reason"] == "unsafe_claim" and resp["llm"]["unsafe_claim"] is True
    assert "보냈어요" not in resp["reply"]
    assert resp["reply"] == "아직 처리한 사건이 없어요."


def test_luna_cannot_commit_actions_through_tool_calls(monkeypatch):
    fake = FakeRunnable(["남은 이용권은 32회예요."])
    _wire(monkeypatch, fake)
    store = _store()
    before = store.list_outbox()
    resp = assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=_settings())
    assert resp["llm"]["used"] is True
    assert store.list_outbox() == before
    assert all(
        c["tool"] in {"passes", "refunds", "loans", "notifications", "goals", "cases"}
        for c in resp["tool_calls"]
    )  # 읽기 도구만


# ---------------- 실패 · 폴백 ----------------


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (TimeoutError("timed out"), "timeout"),
        (RuntimeError("boom"), "error:RuntimeError"),
        (ServiceBudgetExceeded("llm_calls", 2000, 2000), "service_budget"),
    ],
)
def test_luna_failure_falls_back_to_rule_reply(monkeypatch, exc, reason):
    fake = FakeRunnable(["쓰이지 않아요"], exc=exc)
    _wire(monkeypatch, fake)
    store = _store()
    resp = assistant.run_chat(store, "내 이용권 남은 횟수 알려줘", settings=_settings())
    assert resp["llm"]["used"] is False and resp["llm"]["fallback"] is True
    assert resp["llm"]["reason"] == reason
    assert "32회" in resp["reply"]  # 규칙 응답으로 대화가 이어진다


def test_luna_429_falls_back_as_rate_limited(monkeypatch):
    class Http429(Exception):
        status_code = 429

    fake = FakeRunnable(["쓰이지 않아요"], exc=Http429("rate limit"))
    _wire(monkeypatch, fake)
    resp = assistant.run_chat(_store(), "오늘 알림 알려줘", settings=_settings())
    assert resp["llm"]["fallback"] is True and resp["llm"]["reason"] == "rate_limited"


def test_luna_empty_reply_falls_back(monkeypatch):
    fake = FakeRunnable(["", ""])
    _wire(monkeypatch, fake)
    resp = assistant.run_chat(_store(), "오늘 알림 알려줘", settings=_settings())
    assert resp["llm"]["fallback"] is True and resp["llm"]["reason"] == "empty_reply"
    assert resp["llm"]["attempts"] == 2


def test_briefing_intent_keeps_deterministic_script(monkeypatch):
    fake = FakeRunnable(["브리핑을 바꾼 문장"])
    _wire(monkeypatch, fake)
    resp = assistant.run_chat(_store(), "오늘 브리핑 들려줘", settings=_settings())
    assert resp["intent"] == "briefing" and fake.calls == []
    assert resp["llm"]["reason"] == "briefing_script"
    assert resp["briefing"]["script"] == resp["reply"]


# ---------------- API · 스트림 응답에 llm 기록 ----------------


def test_api_chat_and_stream_include_llm_metadata(client, monkeypatch):
    from app.config import get_settings

    fake = FakeRunnable(["확인할 알림은 1건이에요."])
    _wire(monkeypatch, fake)
    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-test-key", raising=False)
    monkeypatch.setattr(get_settings(), "voice_llm_enabled", "auto", raising=False)
    monkeypatch.setattr(get_settings(), "voice_provider", "auto", raising=False)

    r = client.post("/api/agent/chat", json={"message": "새 알림 있어?", "channel": "voice"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == "확인할 알림은 1건이에요."
    assert body["llm"]["used"] is True and body["llm"]["model"] == "gpt-6-luna"
    assert body["llm"]["total_tokens"] == 150

    from app.voice import streaming

    raw = "".join(
        streaming.generate_sync(
            streaming.StreamHub(),
            InMemoryStore(),
            SimpleNamespace(name="stub"),
            get_settings(),
            message="오늘 알림 알려줘",
            channel="voice",
            pass_id=None,
        )
    )
    done = [e for e in streaming.parse_sse(raw) if e.get("event") == "done"][0]
    assert done["llm"]["used"] is True
    assert done["reply"] == "확인할 알림은 1건이에요."

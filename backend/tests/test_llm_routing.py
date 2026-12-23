"""E03 모델 라우팅 — 결정형 난도 규칙 · env 설정 · 폴백 · 로그 · 실제 모델 선택 연결.

유료 API 호출은 하지 않는다(가짜 ChatOpenAI·runnable).
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

from app import llm_routing
from app.graph import classify
from app.graph.personal_step import consult
from app.llm_routing import (
    RoutedModel,
    classify_difficulty,
    configured_model_names,
    route,
    route_model,
    routing_table,
)
from app.schemas import NoticeType
from app.voice import luna


def _settings(**kw) -> SimpleNamespace:
    base = {
        "openai_model": "gpt-6-luna",
        "openai_model_simple": "",
        "openai_model_standard": "",
        "openai_model_complex": "",
    }
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------- 결정형 난도 규칙 ----------------


def test_short_focused_request_is_simple():
    level, reasons = classify_difficulty("voice_chat", "오늘 알림 있어?")
    assert level == "simple"
    assert "short_simple" in reasons
    # 공지 분류는 기본이 simple이라 짧은 공지는 규칙만으로 simple
    assert classify_difficulty("notice_classify", "12월 15일부로 운영을 종료합니다.")[0] == "simple"


def test_medium_request_without_complex_signals_is_standard():
    text = "가" * 200
    level, _reasons = classify_difficulty("voice_chat", text)
    assert level == "standard"


def test_complex_when_many_terms_clauses_length_or_history():
    # 복합 신호 낱말 2개 이상
    assert classify_difficulty("voice_chat", "환불과 양도가 같이 가능한지 알려줘")[0] == "complex"
    # 5줄(조항) 이상
    lines = "\n".join(f"제{i}조 안내 문장입니다" for i in range(1, 6))
    assert classify_difficulty("notice_classify", lines)[0] == "complex"
    # 긴 글
    assert classify_difficulty("voice_chat", "가" * 1300)[0] == "complex"
    # 이전 대화 2턴 + 다른 신호 하나
    assert (
        classify_difficulty("voice_chat", "환불 얘기 이어서 해줘", history_turns=2)[0] == "complex"
    )


def test_multi_step_tasks_are_always_complex():
    assert classify_difficulty("main_agent", "짧음")[0] == "complex"
    assert classify_difficulty("request_writer", "")[0] == "complex"


def test_classification_is_deterministic():
    a = classify_difficulty("personal_verdict", "환불 양도 조건 검토", clauses=3)
    b = classify_difficulty("personal_verdict", "환불 양도 조건 검토", clauses=3)
    assert a == b


# ---------------- env 설정 · 폴백 · 로그 ----------------


def test_unset_difficulty_models_fall_back_to_single_openai_model(caplog):
    s = _settings(openai_model="gpt-6-luna")
    with caplog.at_level(logging.INFO, logger="app.llm_routing"):
        for task, text, expected in (
            ("voice_chat", "오늘 알림 있어?", "simple"),
            ("voice_chat", "가" * 200, "standard"),
            ("request_writer", "요청서 작성", "complex"),
        ):
            d = route(s, task=task, text=text)
            assert d.difficulty == expected
            assert d.model == "gpt-6-luna"
            assert d.fallback is True
            assert d.base_model == "gpt-6-luna"
    assert "llm_route" in caplog.text


def test_difficulty_specific_models_are_used_when_configured():
    s = _settings(
        openai_model="base-model",
        openai_model_simple="cheap-simple",
        openai_model_standard="mid-standard",
        openai_model_complex="big-complex",
    )
    simple = route(s, task="voice_chat", text="오늘 알림 있어?")
    standard = route(s, task="voice_chat", text="가" * 200)
    complex_ = route(s, task="request_writer", text="여러 조항을 비교해 요청서를 써 주세요")
    assert (simple.difficulty, simple.model, simple.fallback) == ("simple", "cheap-simple", False)
    assert (standard.difficulty, standard.model) == ("standard", "mid-standard")
    assert (complex_.difficulty, complex_.model) == ("complex", "big-complex")
    assert route_model(s, task="voice_chat", text="오늘 알림 있어?") == "cheap-simple"


def test_partial_config_falls_back_only_for_unset_levels():
    s = _settings(openai_model="base-model", openai_model_complex="big-only")
    assert route(s, task="voice_chat", text="오늘 알림 있어?").model == "base-model"
    assert route(s, task="voice_chat", text="오늘 알림 있어?").fallback is True
    assert route(s, task="request_writer", text="x").model == "big-only"
    assert route(s, task="request_writer", text="x").fallback is False


def test_route_log_has_decision_but_not_request_text(caplog):
    s = _settings(openai_model_simple="cheap-simple")
    secret_text = "내 비밀 문장 12345"
    with caplog.at_level(logging.INFO, logger="app.llm_routing"):
        route(s, task="voice_chat", text=secret_text)
    line = next(r.message for r in caplog.records if "llm_route" in r.message)
    assert "task=voice_chat" in line and "difficulty=simple" in line
    assert "model=cheap-simple" in line and "fallback=False" in line
    assert secret_text not in caplog.text


def test_routing_table_and_configured_names():
    s = _settings(openai_model="base", openai_model_simple="cheap")
    assert configured_model_names(s) == {"base", "cheap"}
    table = routing_table(s)
    assert table["base_model"] == "base"
    assert table["difficulties"]["simple"] == {
        "field": "OPENAI_MODEL_SIMPLE",
        "configured": True,
        "model": "cheap",
        "fallback": False,
    }
    assert table["difficulties"]["complex"]["fallback"] is True
    assert "openai_api_key" not in table


# ---------------- 실제 모델 선택 연결 ----------------


class _FakeStructured:
    def __init__(self, model, seen):
        self.model = model
        self.seen = seen

    async def ainvoke(self, messages, config=None):
        self.seen.append(self.model)
        return {
            "notice_type": "closure",
            "is_official": True,
            "evidence_quote": "운영을 종료합니다",
        }


def test_notice_classifier_uses_routed_model_per_difficulty(monkeypatch):
    seen: list[str] = []

    class FakeChat:
        def __init__(self, *, model, **kwargs):
            self.model = model
            self.kwargs = kwargs

        def with_structured_output(self, schema):
            return _FakeStructured(self.model, seen)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", FakeChat)
    s = _settings(
        openai_model="base",
        openai_model_simple="cheap",
        openai_model_standard="mid",
        openai_model_complex="big",
    )
    clf = classify.make_classifier("placeholder-key", "base", settings=s)

    short = "12월 15일부로 운영을 종료합니다."
    long = "환불과 양도 조건을 함께 확인합니다.\n" + "가" * 50 + "\n운영을 종료합니다."
    asyncio.run(clf(short))
    asyncio.run(clf(long))
    assert seen == ["cheap", "big"]

    # 설정 없이 만든 기존 분류기는 그대로 한 모델
    seen.clear()
    plain = classify.make_classifier("placeholder-key", "base")
    asyncio.run(plain(short))
    asyncio.run(plain(long))
    assert seen == ["base", "base"]


def test_classifier_without_specific_models_falls_back_to_base(monkeypatch):
    seen: list[str] = []

    class FakeChat:
        def __init__(self, *, model, **kwargs):
            self.model = model

        def with_structured_output(self, schema):
            return _FakeStructured(self.model, seen)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", FakeChat)
    clf = classify.make_classifier("placeholder-key", "base", settings=_settings())
    asyncio.run(clf("12월 15일부로 운영을 종료합니다."))
    asyncio.run(clf("환불과 양도 조건을 함께 확인합니다.\n운영을 종료합니다."))
    assert seen == ["base", "base"]


def test_routed_model_factory_is_lazy_and_cached():
    created: list[str] = []

    def factory(name: str):
        created.append(name)
        return SimpleNamespace(name=name)

    s = _settings(openai_model="base", openai_model_simple="cheap", openai_model_complex="big")
    routed = RoutedModel(s, task="voice_chat", factory=factory, base_model="base")
    assert created == []  # 시작할 때 모든 모델을 만들지 않는다
    m1, d1 = routed.for_text("오늘 알림 있어?")
    m2, d2 = routed.for_text("오늘도 알림 있어?")
    m3, d3 = routed.for_text("환불과 양도 조건을 비교해 줘")
    assert (m1.name, d1.difficulty) == ("cheap", "simple")
    assert m1 is m2 and created.count("cheap") == 1
    assert (m3.name, d3.difficulty) == ("big", "complex")
    assert created == ["cheap", "big"]


def test_personal_consult_uses_routed_model_for_notice_text(monkeypatch):
    inp = SimpleNamespace(text="환불과 양도가 함께 있는 공지입니다.")
    sentinel = object()
    decision = SimpleNamespace(model="big", difficulty="complex")

    class Picker:
        def __init__(self):
            self.texts: list[str] = []

        def for_text(self, text: str):
            self.texts.append(text)
            return sentinel, decision

    picker = Picker()
    received: list = []

    class Result:
        def model_dump(self):
            return {"plan": {"decision": "SILENT", "reason": "not_relevant"}, "failure": None}

    def fake_decide(i, model):
        received.append(model)
        return Result()

    monkeypatch.setattr("app.graph.personal_step.decide_notice", fake_decide)
    verdict = asyncio.run(consult(picker, inp, notice_type=NoticeType.OTHER))
    assert received == [sentinel]
    assert picker.texts == [inp.text]
    assert "모델 big (complex)" in verdict.note


def test_luna_complete_routes_question_to_difficulty_model(monkeypatch):
    seen_models: list[str] = []

    class FakeRunnable:
        def invoke(self, messages, config=None):
            return SimpleNamespace(
                content="오늘은 새 알림이 없어요.",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

    def fake_make(settings, model=None):
        seen_models.append(model or luna.model_name(settings))
        return FakeRunnable()

    monkeypatch.setattr(luna, "make_chat_model", fake_make)
    s = _settings(
        openai_api_key="placeholder",
        voice_provider="auto",
        voice_llm_enabled="auto",
        openai_model="base",
        openai_model_simple="cheap",
        openai_model_complex="big",
    )
    short = luna.complete(
        settings=s, question="오늘 알림 있어?", intent="overview", context={}, history=[]
    )
    complex_ = luna.complete(
        settings=s,
        question="환불과 양도 조건을 비교해서 알려줘",
        intent="overview",
        context={},
        history=[],
    )
    assert short.used is True and short.model == "cheap"
    assert complex_.used is True and complex_.model == "big"
    assert seen_models == ["cheap", "big"]


def test_luna_complete_without_specific_models_keeps_single_model(monkeypatch):
    seen_models: list[str] = []

    class FakeRunnable:
        def invoke(self, messages, config=None):
            return SimpleNamespace(
                content="오늘은 새 알림이 없어요.",
                usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            )

    def fake_make(settings):  # 기존 테스트 대역처럼 한 인자만 받는다
        seen_models.append(luna.model_name(settings))
        return FakeRunnable()

    monkeypatch.setattr(luna, "make_chat_model", fake_make)
    s = _settings(
        openai_api_key="placeholder",
        voice_provider="auto",
        voice_llm_enabled="auto",
        openai_model="base",
    )
    out = luna.complete(
        settings=s, question="오늘 알림 있어?", intent="overview", context={}, history=[]
    )
    assert out.used is True and out.model == "base"
    assert seen_models == ["base"]


def test_route_decision_as_dict_is_json_friendly():
    d = route(_settings(openai_model_simple="cheap"), task="voice_chat", text="안녕")
    out = d.as_dict()
    assert out["difficulty"] == "simple" and out["model"] == "cheap"
    assert isinstance(out["reasons"], list)
    assert llm_routing.MODEL_FIELDS["complex"] == "openai_model_complex"

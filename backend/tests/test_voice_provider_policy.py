"""VOICE_PROVIDER 무료 기본/폴백 정책 (2026-12-22).

학교(학원) OpenAI 키는 음성 모델(gpt-4o-mini-tts·transcribe 등)이 404다.
그래서 기본 ``VOICE_PROVIDER=auto``는 **로컬 오픈소스(faster-whisper + MeloTTS)가 설치돼 있으면**
OpenAI 키 유무와 상관없이 무료 로컬을 먼저 고르고, 없을 때만 OpenAI → stub 순서로 내려간다.
(화면은 서버가 502·503을 주면 브라우저 Web Speech로 내려간다 —
``frontend/lib/voice-agent.ts`` ``sttFailureAction``)
"""

import pytest

from app.config import Settings
from app.voice import provider as vp
from app.voice.local_provider import LocalVoiceProvider
from app.voice.provider import (
    OpenAIVoiceProvider,
    StubVoiceProvider,
    VoiceProviderError,
    make_voice_provider,
)


def _settings(**kw) -> Settings:
    base = {"openai_api_key": "", "voice_provider": "auto"}
    return Settings(**{**base, **kw})


def test_auto_prefers_local_when_packages_installed_even_with_openai_key(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: True)
    p = make_voice_provider(_settings(openai_api_key="sk-test-key", voice_provider="auto"))
    assert isinstance(p, LocalVoiceProvider) and p.name == "local"


def test_auto_uses_local_settings_for_model_and_device(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: True)
    p = make_voice_provider(_settings(voice_local_stt_model="base", voice_local_device="cpu"))
    assert isinstance(p, LocalVoiceProvider)
    assert p._stt.model_name == "base" and p._stt.device == "cpu"


def test_auto_falls_back_to_openai_then_stub_when_local_missing(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: False)
    # 기본 VOICE_ALLOW_PAID_FALLBACK=false → auto는 키가 있어도 유료 OpenAI를 자동 선택하지 않는다
    with_key = make_voice_provider(_settings(openai_api_key="sk-test-key"))
    assert isinstance(with_key, StubVoiceProvider)
    assert isinstance(make_voice_provider(_settings(openai_api_key="")), StubVoiceProvider)
    # 명시적으로 허용한 경우에만 예전 local→OpenAI→stub 정책을 쓴다
    opted_in = make_voice_provider(
        _settings(openai_api_key="sk-test-key", voice_allow_paid_fallback=True)
    )
    assert isinstance(opted_in, OpenAIVoiceProvider)


def test_explicit_choices_are_not_changed(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: True)
    assert isinstance(
        make_voice_provider(_settings(voice_provider="stub", openai_api_key="sk-x")),
        StubVoiceProvider,
    )
    assert isinstance(
        make_voice_provider(_settings(voice_provider="openai", openai_api_key="sk-x")),
        OpenAIVoiceProvider,
    )
    assert isinstance(make_voice_provider(_settings(voice_provider="local")), LocalVoiceProvider)


def test_local_available_checks_both_adapters(monkeypatch):
    from app.voice import adapters as ad

    monkeypatch.setattr(ad.FasterWhisperAdapter, "is_installed", classmethod(lambda cls: True))
    monkeypatch.setattr(ad.MeloTTSAdapter, "is_installed", classmethod(lambda cls: False))
    assert vp._local_available() is False  # 한쪽만 있으면 auto는 local을 고르지 않는다
    monkeypatch.setattr(ad.MeloTTSAdapter, "is_installed", classmethod(lambda cls: True))
    assert vp._local_available() is True


@pytest.mark.parametrize(("device", "expected"), [("cpu", "int8"), ("cuda", "float16")])
def test_local_provider_compute_type_follows_device(device, expected):
    p = LocalVoiceProvider(device=device)
    assert p.compute_type == expected and p._stt.compute_type == expected


def test_local_without_packages_still_answers_503_and_keeps_fallback_error(monkeypatch):
    """local인데 패키지가 없으면 가짜 전사 대신 503 voice_local_unavailable (화면이 브라우저로)."""
    from app.voice import adapters as ad

    monkeypatch.setattr(ad.FasterWhisperAdapter, "is_installed", classmethod(lambda cls: False))
    monkeypatch.setattr(ad.MeloTTSAdapter, "is_installed", classmethod(lambda cls: False))
    p = LocalVoiceProvider()
    with pytest.raises(VoiceProviderError) as stt:
        p.transcribe(b"RIFF", "audio/wav", "a.wav")
    assert stt.value.code == "stt_unavailable"
    with pytest.raises(VoiceProviderError) as tts:
        p.synthesize("안녕하세요")
    assert tts.value.code == "tts_unavailable"

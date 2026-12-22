"""독립 음성 서버 Provider(RemoteVoiceProvider · FallbackChainProvider) 계약.

- remote → local → stub 순서, 유료 OpenAI 음성 API 자동 전환 0건
- 프리셋 매핑(백엔드 STYLE/instructions → calm·warm·urgent·thinking), 스트림 NDJSON, 오류 매핑
- 백엔드 API(/api/voice/*)가 remote provider로 실제 오디오·전사를 돌려주는지
"""

from __future__ import annotations

import base64
import io
import json
import urllib.error

import pytest

from app.config import Settings
from app.main import app
from app.voice import provider as vp
from app.voice import streaming
from app.voice.capabilities import voice_capabilities
from app.voice.local_provider import LocalVoiceProvider
from app.voice.preferences import STYLES
from app.voice.provider import (
    OpenAIVoiceProvider,
    SpeechResult,
    StubVoiceProvider,
    TranscriptionResult,
    VoiceProviderError,
    make_voice_provider,
)
from app.voice.remote_provider import (
    FallbackChainProvider,
    RemoteVoiceProvider,
    RemoteVoiceProviderError,
)
from app.voice.streaming import StreamHub
from tests._voice_server_helpers import speech_wav
from tests.test_voice_streaming import _events, _stream

AUDIO = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 16 + b"data" + b"\x01\x02" * 40


class FakeResponse:
    def __init__(self, body: bytes, *, lines: list[bytes] | None = None) -> None:
        self.body = body
        self.lines = lines

    def read(self, _n: int = -1) -> bytes:
        return self.body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def __iter__(self):
        return iter(self.lines if self.lines is not None else self.body.splitlines(keepends=True))


def http_error(url: str, status: int, payload: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url, status, "err", hdrs=None, fp=io.BytesIO(json.dumps(payload).encode("utf-8"))
    )


class Recorder:
    """opener 대역 — 요청을 기록하고 정해진 응답/오류를 돌려준다."""

    def __init__(
        self,
        *,
        body: bytes | dict | None = None,
        error: Exception | None = None,
        lines: list[bytes] | None = None,
    ) -> None:
        self.body = body
        self.error = error
        self.lines = lines
        self.requests: list[dict] = []

    def __call__(self, req, timeout=None):
        self.requests.append(
            {
                "url": req.full_url,
                "headers": {k.lower(): v for k, v in req.header_items()},
                "data": req.data,
                "method": req.get_method(),
                "timeout": timeout,
            }
        )
        if self.error is not None:
            raise self.error
        if isinstance(self.body, dict):
            raw = json.dumps(self.body).encode("utf-8")
        else:
            raw = self.body or b""
        return FakeResponse(raw, lines=self.lines)


def _settings(**kw) -> Settings:
    base = {
        "openai_api_key": "",
        "voice_provider": "auto",
        "voice_server_url": "",
        "voice_server_token": "",
        "voice_profile_default": "calm",
        "openvoice_enabled": "auto",
    }
    return Settings(_env_file=None, **{**base, **kw})


def _synth_body(**kw) -> dict:
    return {
        "audio_base64": base64.b64encode(AUDIO).decode("ascii"),
        "content_type": "audio/wav",
        "provider": "voice_server",
        "engine": "melotts+openvoice",
        "duration_s": 0.4,
        "warning": None,
        **kw,
    }


# ── 정책: remote · auto 체인 ────────────────────────────────────────────────


def test_explicit_remote_uses_voice_server_or_stub_when_url_missing():
    p = make_voice_provider(
        _settings(
            voice_provider="remote",
            voice_server_url="https://voice.example/",
            voice_server_token="tok",
            voice_server_timeout_s=12,
        )
    )
    assert isinstance(p, RemoteVoiceProvider) and p.name == "remote"
    assert p.base_url == "https://voice.example" and p.token == "tok" and p.timeout_s == 12.0
    assert isinstance(make_voice_provider(_settings(voice_provider="remote")), StubVoiceProvider)


def test_auto_with_voice_server_url_is_remote_then_local_then_stub_and_never_openai(monkeypatch):
    def _boom(*a, **k):  # OpenAI 생성자가 불리면 실패 = 유료 자동 전환 금지
        raise AssertionError("auto+VOICE_SERVER_URL must never construct OpenAIVoiceProvider")

    monkeypatch.setattr(vp, "OpenAIVoiceProvider", _boom)
    monkeypatch.setattr(vp, "_local_available", lambda: True)
    p = make_voice_provider(
        _settings(
            voice_provider="auto",
            openai_api_key="sk-test-key",
            voice_server_url="https://voice.example",
        )
    )
    assert isinstance(p, FallbackChainProvider) and p.name == "remote"
    assert p.chain == ["remote", "local", "stub"]
    assert isinstance(p.providers[1][1], LocalVoiceProvider)
    assert isinstance(p.providers[2][1], StubVoiceProvider)

    monkeypatch.setattr(vp, "_local_available", lambda: False)
    p2 = make_voice_provider(
        _settings(
            voice_provider="auto",
            openai_api_key="sk-test-key",
            voice_server_url="https://voice.example",
        )
    )
    assert p2.chain == ["remote", "stub"]


def test_auto_without_voice_server_url_prevents_paid_fallback_by_default(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: False)
    # 기본값은 유료 자동 전환 금지 → 키가 있어도 stub
    p = make_voice_provider(_settings(openai_api_key="sk-test-key", voice_server_url=""))
    assert isinstance(p, StubVoiceProvider)
    # 명시적으로 허용하면 기존 OpenAI 폴백
    opted = make_voice_provider(
        _settings(openai_api_key="sk-test-key", voice_server_url="", voice_allow_paid_fallback=True)
    )
    assert isinstance(opted, OpenAIVoiceProvider)
    monkeypatch.setattr(vp, "_local_available", lambda: True)
    assert isinstance(make_voice_provider(_settings(voice_server_url="")), LocalVoiceProvider)


# ── RemoteVoiceProvider 요청/응답 ────────────────────────────────────────────


def test_remote_synthesize_sends_profile_and_bearer_token_without_leaking_token_in_url():
    rec = Recorder(body=_synth_body())
    p = RemoteVoiceProvider("https://voice.example/", token="s3cret", opener=rec)
    res = p.synthesize("안녕하세요, 떼돈이에요.", voice="alloy", instructions=STYLES["relief"])
    assert isinstance(res, SpeechResult)
    assert res.provider == "remote" and res.content_type == "audio/wav" and res.audio == AUDIO
    assert res.warning is None
    req = rec.requests[0]
    assert req["url"] == "https://voice.example/v1/synthesize"
    assert req["headers"]["authorization"] == "Bearer s3cret"
    assert "s3cret" not in req["url"]
    payload = json.loads(req["data"].decode("utf-8"))
    assert payload["text"] == "안녕하세요, 떼돈이에요."
    assert payload["profile"] == "warm"  # relief → reassuring(warm)
    assert payload["voice"] == "alloy" and payload["openvoice"] == "auto"


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"voice": "urgent"}, "urgent"),
        ({"voice": "thinking"}, "thinking"),
        ({"profile": "reassuring"}, "warm"),
        ({"instructions": STYLES["careful"]}, "urgent"),
        ({"instructions": STYLES["bright"]}, "warm"),
        ({"instructions": STYLES["calm"]}, "calm"),
        ({"voice": "alloy"}, "calm"),  # 기본 profile_default
    ],
)
def test_remote_profile_mapping_from_voice_instructions_and_profile(kwargs, expected):
    rec = Recorder(body=_synth_body())
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    p.synthesize("문장", **kwargs)
    assert json.loads(rec.requests[0]["data"].decode())["profile"] == expected


def test_remote_profile_default_comes_from_settings():
    rec = Recorder(body=_synth_body())
    p = RemoteVoiceProvider("https://voice.example", profile_default="thinking", opener=rec)
    p.synthesize("문장", voice="alloy", instructions="모르는 지시문")
    assert json.loads(rec.requests[0]["data"].decode())["profile"] == "thinking"


def test_remote_synthesize_surfaces_server_warning_on_openvoice_fallback():
    rec = Recorder(
        body=_synth_body(engine="melotts", warning="openvoice_fallback:melotts (timeout)")
    )
    res = RemoteVoiceProvider("https://voice.example", opener=rec).synthesize("문장")
    assert res.warning == "openvoice_fallback:melotts (timeout)"


def test_remote_transcribe_sends_multipart_and_reads_vad_skip():
    rec = Recorder(
        body={
            "transcript": "이용권 기한이 사흘 남았어요",
            "duration_s": 1.1,
            "language": "ko",
            "skipped_stt": False,
            "vad": {"speech": True, "backend": "silero_vad"},
        }
    )
    p = RemoteVoiceProvider("https://voice.example", token="t0k", opener=rec)
    wav = speech_wav(0.5)
    res = p.transcribe(wav, "audio/wav", "voice.wav", language="ko")
    assert isinstance(res, TranscriptionResult)
    assert res.provider == "remote" and res.transcript == "이용권 기한이 사흘 남았어요"
    assert res.duration_s == 1.1 and res.language == "ko"
    req = rec.requests[0]
    assert req["url"] == "https://voice.example/v1/transcribe"
    assert req["headers"]["content-type"].startswith("multipart/form-data; boundary=")
    assert req["headers"]["authorization"] == "Bearer t0k"
    assert (
        wav[:40] in req["data"]
        and b'name="language"' in req["data"]
        and b"\r\nko\r\n" in req["data"]
    )

    skipped = Recorder(
        body={"transcript": "", "duration_s": 0.6, "skipped_stt": True, "language": None}
    )
    res2 = RemoteVoiceProvider("https://voice.example", opener=skipped).transcribe(
        wav, "audio/wav", "voice.wav"
    )
    assert res2.transcript == "" and res2.language is None


@pytest.mark.parametrize(
    ("status", "code", "cause_part"),
    [
        (401, "unauthorized", "voice_server_401:unauthorized"),
        (429, "voice_server_busy", "voice_server_429:voice_server_busy"),
        (503, "warming_up", "voice_server_503:warming_up"),
        (504, "voice_server_timeout", "voice_server_504:voice_server_timeout"),
        (502, "tts_failed", "voice_server_502:tts_failed"),
    ],
)
def test_remote_http_errors_become_provider_error_with_status_and_remote_code(
    status, code, cause_part
):
    rec = Recorder(error=http_error("https://voice.example/v1/synthesize", status, {"error": code}))
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    with pytest.raises(RemoteVoiceProviderError) as e:
        p.synthesize("안녕")
    assert isinstance(e.value, VoiceProviderError)
    assert e.value.code == "tts_failed" and cause_part in e.value.cause
    assert e.value.status_code == status and e.value.remote_error == code


def test_remote_transcribe_http_error_uses_stt_failed_code():
    rec = Recorder(
        error=http_error("https://voice.example/v1/transcribe", 503, {"error": "warming_up"})
    )
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    with pytest.raises(RemoteVoiceProviderError) as e:
        p.transcribe(speech_wav(0.3), "audio/wav", "a.wav")
    assert e.value.code == "stt_failed" and "voice_server_503:warming_up" in e.value.cause


def test_remote_unreachable_and_bad_payload_map_to_provider_error():
    down = Recorder(error=urllib.error.URLError("connection refused"))
    with pytest.raises(RemoteVoiceProviderError) as e:
        RemoteVoiceProvider("https://voice.example", opener=down).synthesize("안녕")
    assert e.value.cause.startswith("voice_server_unreachable:")

    bad = Recorder(error=TimeoutError("timed out"))
    with pytest.raises(RemoteVoiceProviderError) as e2:
        RemoteVoiceProvider("https://voice.example", opener=bad).transcribe(
            b"RIFF", "audio/wav", "a.wav"
        )
    assert e2.value.cause == "voice_server_unreachable:TimeoutError"

    empty_audio = Recorder(body={"audio_base64": "", "content_type": "audio/wav"})
    with pytest.raises(RemoteVoiceProviderError) as e3:
        RemoteVoiceProvider("https://voice.example", opener=empty_audio).synthesize("안녕")
    assert "audio_base64" in e3.value.cause


def test_remote_stream_synthesize_reads_ndjson_events():
    events = [
        {"type": "meta", "voice_profile": {"key": "warm", "speed": 0.95}, "chunks": 2},
        {"type": "audio_chunk", "index": 0, "audio_base64": base64.b64encode(AUDIO).decode()},
        {"type": "done", "audio_chunks": 1, "engine": "melotts"},
    ]
    lines = [json.dumps(ev, ensure_ascii=False).encode("utf-8") + b"\n" for ev in events]
    rec = Recorder(lines=lines)
    p = RemoteVoiceProvider("https://voice.example", token="t", opener=rec)
    got = list(p.stream_synthesize("문장 하나. 문장 둘.", voice="alloy", profile="warm"))
    assert [e["type"] for e in got] == ["meta", "audio_chunk", "done"]
    req = rec.requests[0]
    assert req["url"] == "https://voice.example/v1/synthesize/stream"
    assert req["headers"]["accept"] == "application/x-ndjson"
    assert json.loads(req["data"].decode())["profile"] == "warm"


def test_remote_failure_never_touches_paid_openai_audio_endpoints():
    rec = Recorder(error=urllib.error.URLError("down"))
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    with pytest.raises(VoiceProviderError):
        p.synthesize("안녕")
    with pytest.raises(VoiceProviderError):
        p.transcribe(speech_wav(0.3), "audio/wav", "a.wav")
    urls = [r["url"] for r in rec.requests]
    assert urls == ["https://voice.example/v1/synthesize", "https://voice.example/v1/transcribe"]
    assert not any("api.openai.com" in u for u in urls)


# ── FallbackChainProvider: remote → local → stub ─────────────────────────────


class BoomProvider:
    def __init__(self, code: str = "stt_failed", name: str = "remote") -> None:
        self.name = name
        self.code = code

    def transcribe(self, *a, **k):
        raise VoiceProviderError(self.code, "voice_server_503:warming_up")

    def synthesize(self, *a, **k):
        raise VoiceProviderError("tts_failed", "voice_server_503:warming_up")


class LocalFake:
    name = "local"

    def __init__(self, *, audio: bytes = b"RIFF-local", fail: bool = False) -> None:
        self.audio = audio
        self.fail = fail
        self.calls: list[str] = []

    def transcribe(self, *a, **k):
        self.calls.append("transcribe")
        if self.fail:
            raise VoiceProviderError("stt_failed", "local boom")
        return TranscriptionResult(transcript="로컬 전사", duration_s=0.4, provider="local")

    def synthesize(self, text, **k):
        self.calls.append("synthesize")
        if self.fail:
            raise VoiceProviderError("tts_failed", "local boom")
        return SpeechResult(audio=self.audio, content_type="audio/wav", provider="local")


def test_fallback_chain_goes_remote_then_local_and_annotates_warning():
    local = LocalFake()
    chain = FallbackChainProvider(
        [("remote", BoomProvider()), ("local", local), ("stub", StubVoiceProvider())]
    )
    res = chain.synthesize("안녕하세요")
    assert res.provider == "local" and res.audio == b"RIFF-local"
    assert res.warning.startswith("fallback:local (from remote:tts_failed)")
    assert chain.last_errors[0]["provider"] == "remote" and local.calls == ["synthesize"]

    tr = chain.transcribe(speech_wav(0.3), "audio/wav", "a.wav")
    assert tr.provider == "local" and tr.transcript == "로컬 전사"
    assert tr.warning.startswith("fallback:local (from remote:stt_failed)")


def test_fallback_chain_ends_at_stub_marker_for_browser_then_text():
    chain = FallbackChainProvider(
        [("remote", BoomProvider()), ("local", LocalFake(fail=True)), ("stub", StubVoiceProvider())]
    )
    res = chain.synthesize("안녕하세요")
    assert res.provider == "stub" and res.audio  # 화면은 provider=stub → 브라우저 TTS → 글
    assert res.warning.startswith("fallback:stub (from remote:tts_failed, local:tts_failed)")

    tr = chain.transcribe(speech_wav(0.3), "audio/wav", "a.wav", family="wav")
    assert tr.provider == "stub" and tr.transcript == "안녕하세요"
    assert tr.warning.startswith("fallback:stub")
    assert [e["provider"] for e in chain.last_errors] == ["remote", "local"]


def test_fallback_chain_without_stub_raises_after_all_fail():
    chain = FallbackChainProvider([("remote", BoomProvider()), ("local", LocalFake(fail=True))])
    with pytest.raises(VoiceProviderError) as e:
        chain.synthesize("안녕")
    assert e.value.code == "tts_failed" and "fallback_chain_exhausted:remote,local" in e.value.cause


# ── capabilities + 백엔드 API 관통 ──────────────────────────────────────────


def test_capabilities_describe_remote_provider_chain_and_recovery_order(monkeypatch):
    monkeypatch.setattr(vp, "_local_available", lambda: False)
    settings = _settings(
        voice_provider="auto",
        voice_server_url="https://voice.example",
        openvoice_enabled="auto",
        voice_profile_default="calm",
    )
    p = make_voice_provider(settings)
    caps = voice_capabilities(p, settings)
    prov = caps["provider"]
    assert prov["name"] == "remote" and prov["server_audio"] is True and prov["available"] is True
    assert prov["chain"] == ["remote", "stub"]
    assert prov["browser_knows_server_url"] is False
    assert caps["fallback_plan"] == ["server", "browser", "text"]
    assert caps["audio_recovery_chain"] == ["openvoice_v2", "melotts", "browser_tts", "text"]
    assert [x["key"] for x in caps["voice_profiles"]] == ["calm", "warm", "urgent", "thinking"]
    assert caps["openvoice"]["enabled"] == "auto"


@pytest.fixture
def _fresh_hub(monkeypatch):
    hub = StreamHub()
    monkeypatch.setattr(streaming, "HUB", hub)
    yield hub
    hub.clear()


def test_voice_api_transcribe_briefing_preview_with_remote_provider(client, monkeypatch):
    """백엔드 /api/voice/* 가 RemoteVoiceProvider로 실제 오디오를 돌려준다(가짜 HTTP)."""
    rec = Recorder(
        body={
            "transcript": "세일 상품권 남은 횟수 알려 줘",
            "duration_s": 0.9,
            "language": "ko",
            "skipped_stt": False,
        }
    )
    transcribe_provider = RemoteVoiceProvider("https://voice.example", opener=rec)
    before = app.state.voice_provider

    # 전사: VAD 게이트를 끄고 remote 호출(stub와 달리 remote는 무음 여부를 서버 VAD가 판단)
    monkeypatch.setattr(app.state, "voice_provider", transcribe_provider)
    monkeypatch.setattr("app.api.voice.get_settings", lambda: _settings())
    from app.voice import vad

    monkeypatch.setattr(vad, "gate", lambda *a, **k: None)
    try:
        r = client.post(
            "/api/voice/transcribe",
            files={"file": ("voice.wav", speech_wav(0.5), "audio/wav")},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert (
            body["provider"] == "remote" and body["transcript"] == "세일 상품권 남은 횟수 알려 줘"
        )
    finally:
        app.state.voice_provider = before

    # 합성: 브리핑 오디오 + 미리듣기
    synth_rec = Recorder(body=_synth_body())
    synth_provider = RemoteVoiceProvider("https://voice.example", opener=synth_rec)
    app.state.voice_provider = synth_provider
    try:
        r = client.post("/api/voice/briefing", json={"include_audio": True})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["provider"] == "remote" and body["audio_content_type"] == "audio/wav"
        assert base64.b64decode(body["audio_base64"]) == AUDIO
        r2 = client.post("/api/voice/preview", json={"voice": "alloy", "style": "careful"})
        assert r2.status_code == 200, r2.text
        assert r2.json()["provider"] == "remote"
        sent = [json.loads(x["data"].decode()) for x in synth_rec.requests]
        assert sent[0]["profile"] in {"calm", "warm", "urgent", "thinking"}
        assert sent[-1]["profile"] == "urgent"  # preview style=careful → urgent
    finally:
        app.state.voice_provider = before


def test_agent_chat_stream_with_remote_provider_emits_audio_chunks(client, monkeypatch, _fresh_hub):
    rec = Recorder(body=_synth_body())
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    before = app.state.voice_provider
    app.state.voice_provider = p
    try:
        r = _stream(client, "오늘 브리핑해 줘")
        assert r.status_code == 200, r.text
        ev = _events(r)
        assert ev[0]["provider"] == "remote" and ev[0]["tts"] is True
        audios = [e for e in ev if e["event"] == "audio"]
        assert audios and all(a["provider"] == "remote" for a in audios)
        assert base64.b64decode(audios[0]["audio_base64"]) == AUDIO
        done = ev[-1]
        assert (
            done["event"] == "done" and done["tts"] is True and done["audio_chunks"] == len(audios)
        )
        assert all(req["url"] == "https://voice.example/v1/synthesize" for req in rec.requests)
    finally:
        app.state.voice_provider = before


def test_voice_api_remote_server_down_is_502_with_browser_then_text_recovery(client, monkeypatch):
    """remote가 죽으면 502 tts_failed · recover=[retry, browser_voice, text] · 유료 호출 0건."""
    rec = Recorder(error=urllib.error.URLError("connection refused"))
    p = RemoteVoiceProvider("https://voice.example", opener=rec)
    before = app.state.voice_provider
    app.state.voice_provider = p
    try:
        r = client.post("/api/voice/briefing", json={"include_audio": True})
        assert r.status_code == 502
        body = r.json()
        assert body["error"] == "tts_failed" and body["recover"] == [
            "retry",
            "browser_voice",
            "text",
        ]
        r2 = client.post(
            "/api/voice/transcribe", files={"file": ("voice.wav", speech_wav(0.4), "audio/wav")}
        )
        assert r2.status_code == 502 and r2.json()["error"] == "stt_failed"
        assert r2.json()["recover"] == ["retry", "browser_voice", "text"]
    finally:
        app.state.voice_provider = before
    assert rec.requests and all(
        req["url"].startswith("https://voice.example/") for req in rec.requests
    )
    assert not any("api.openai.com" in req["url"] for req in rec.requests)

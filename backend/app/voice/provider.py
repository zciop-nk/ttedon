"""음성 STT·TTS provider 어댑터 (Wave 4 / 07).

- ``STTProvider`` / ``TTSProvider``: 갈아 끼울 수 있는 인터페이스
- ``OpenAIVoiceProvider``: OPENAI_API_KEY가 있을 때 OpenAI 오디오 API를 쓴다
  (전사: /v1/audio/transcriptions, 합성: /v1/audio/speech). 실패하면 ``VoiceProviderError``.
  가짜 전사("안녕하세요")나 무음으로 대체하지 않는다 — 실패를 성공처럼 보이게 하지 않기 위해
- ``StubVoiceProvider``: 키가 없을 때 로컬·테스트용. 운영(https)에서는 API가 503으로 막는다.
  외부 패키지 없이 표준 라이브러리만 쓴다.
  업로드 바이트에 ``STUBTEXT:<문장>``이 있으면 그 문장을 전사 결과로 돌려주고,
  TTS는 짧은 무음 WAV를 만든다
"""

from __future__ import annotations

import http.client
import json
import re
import secrets
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from app.usage.service_budget import SERVICE_BUDGET
from app.voice import audio

STUB_TEXT_MARKER = re.compile(r"STUBTEXT:([^\x00\r\n]+)")
DEFAULT_STUB_TRANSCRIPT = "안녕하세요"


class VoiceProviderError(Exception):
    """실제 STT·TTS 호출 실패. code는 stt_failed | tts_failed (API가 502로 돌려준다)."""

    def __init__(self, code: str, cause: str) -> None:
        super().__init__(f"{code}: {cause}")
        self.code, self.cause = code, cause


# 네트워크·HTTP 오류(HTTPError는 URLError), 끊긴 연결(OSError), 깨진 응답
_CALL_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    OSError,
    http.client.HTTPException,
    KeyError,
    ValueError,
)


@dataclass
class TranscriptionResult:
    transcript: str
    duration_s: float
    provider: str
    language: str | None = None
    warning: str | None = None


@dataclass
class SpeechResult:
    audio: bytes
    content_type: str
    provider: str
    duration_s: float = 0.0
    warning: str | None = None


class STTProvider(ABC):
    name = "stt"

    @abstractmethod
    def transcribe(
        self,
        data: bytes,
        content_type: str,
        filename: str,
        *,
        family: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult: ...


class TTSProvider(ABC):
    name = "tts"

    @abstractmethod
    def synthesize(
        self, text: str, *, voice: str | None = None, instructions: str | None = None
    ) -> SpeechResult: ...


class StubVoiceProvider(STTProvider, TTSProvider):
    """로컬·테스트용 STT·TTS. 네트워크를 쓰지 않고 결정적이다."""

    name = "stub"

    def transcribe(
        self,
        data: bytes,
        content_type: str,
        filename: str,
        *,
        family: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        text = data.decode("utf-8", errors="ignore")
        hit = STUB_TEXT_MARKER.search(text)
        transcript = hit.group(1).strip() if hit else DEFAULT_STUB_TRANSCRIPT
        fmt = family or audio.sniff_family(data) or "wav"
        duration = audio.estimate_duration_s(data, fmt, transcript)
        return TranscriptionResult(
            transcript=transcript,
            duration_s=duration,
            provider=self.name,
            language=language or "ko",
        )

    def synthesize(
        self, text: str, *, voice: str | None = None, instructions: str | None = None
    ) -> SpeechResult:
        spoken = (text or "").strip()
        duration = round(min(max(len(spoken) * 0.06, 0.1), 3.0), 2)
        return SpeechResult(
            audio=audio.make_silence_wav(duration),
            content_type="audio/wav",
            provider=self.name,
            duration_s=duration,
        )


class OpenAIVoiceProvider(STTProvider, TTSProvider):
    """OpenAI 오디오 API. 호출이 실패하면 VoiceProviderError (stub으로 대체하지 않음)."""

    name = "openai"
    stt_endpoint = "https://api.openai.com/v1/audio/transcriptions"
    tts_endpoint = "https://api.openai.com/v1/audio/speech"

    def __init__(
        self,
        api_key: str,
        *,
        stt_model: str = "gpt-4o-mini-transcribe",
        tts_model: str = "gpt-4o-mini-tts",
        voice: str = "alloy",
        timeout_s: float = 60.0,
        opener: Any = None,
    ) -> None:
        self.api_key = api_key
        self.stt_model = stt_model
        self.tts_model = tts_model
        self.voice = voice
        self.timeout_s = timeout_s
        self._open = opener or urllib.request.urlopen

    @staticmethod
    def _safe_filename(filename: str) -> str:
        cleaned = re.sub(r'[\r\n"\\]', "_", filename or "audio.wav").strip()
        return cleaned[:120] or "audio.wav"

    def _transcribe_openai(
        self, data: bytes, content_type: str, filename: str, language: str | None
    ) -> str:
        boundary = f"----kchvoice{secrets.token_hex(8)}"
        parts: list[bytes] = []
        safe_name = self._safe_filename(filename)
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode()
            + data
            + b"\r\n"
        )
        fields = [("model", self.stt_model), ("response_format", "json")]
        if language:
            fields.append(("language", language))
        for key, value in fields:
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
                ).encode()
            )
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            self.stt_endpoint,
            data=b"".join(parts),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        with self._open(req, timeout=self.timeout_s) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            raise ValueError("transcript missing")
        return payload["text"].strip()

    def transcribe(
        self,
        data: bytes,
        content_type: str,
        filename: str,
        *,
        family: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        fmt = family or audio.sniff_family(data) or "wav"
        SERVICE_BUDGET.charge("voice_calls")  # 서비스 전체 하루 한도 (넘으면 429)
        try:
            text = self._transcribe_openai(data, content_type, filename, language)
        except _CALL_ERRORS as e:
            raise VoiceProviderError("stt_failed", type(e).__name__) from e
        return TranscriptionResult(
            transcript=text,
            duration_s=audio.estimate_duration_s(data, fmt, text),
            provider=self.name,
            language=language,
        )

    def synthesize(
        self, text: str, *, voice: str | None = None, instructions: str | None = None
    ) -> SpeechResult:
        SERVICE_BUDGET.charge("voice_calls")  # 서비스 전체 하루 한도 (넘으면 429)
        payload = {
            "model": self.tts_model,
            "voice": voice or self.voice,
            "input": (text or "")[:4096],
            "response_format": "mp3",
        }
        if instructions:  # 서버 목록(preferences.STYLES)에서 온 문장만
            payload["instructions"] = instructions[:500]
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.tts_endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._open(req, timeout=self.timeout_s) as resp:  # noqa: S310
                data = resp.read()
            if not data:
                raise ValueError("empty audio")
        except _CALL_ERRORS as e:
            raise VoiceProviderError("tts_failed", type(e).__name__) from e
        return SpeechResult(
            audio=data,
            content_type="audio/mpeg",
            provider=self.name,
            duration_s=audio.estimate_duration_s(data, "mp3", text),
        )


def speak(
    provider: Any, text: str, *, voice: str | None, instructions: str | None, emotion: str | None
) -> SpeechResult:
    """합성 한 곳. 감정을 아는 엔진에만 emotion을 넘긴다(다른 provider 계약은 그대로)."""
    if getattr(provider, "supports_emotion", False):
        return provider.synthesize(text, voice=voice, instructions=instructions, emotion=emotion)
    return provider.synthesize(text, voice=voice, instructions=instructions)


def _make_local(settings: Any) -> STTProvider & TTSProvider:
    from .local_provider import LocalVoiceProvider

    return LocalVoiceProvider(
        stt_model=getattr(settings, "voice_local_stt_model", "small"),
        device=getattr(settings, "voice_local_device", "cpu"),
        openvoice_enabled=getattr(settings, "openvoice_enabled", "auto"),
        profile_default=getattr(settings, "voice_profile_default", "calm"),
    )


def _local_available() -> bool:
    """로컬 STT·TTS 패키지(faster-whisper + MeloTTS)가 둘 다 설치돼 있는지 (모델 다운로드 전)."""
    from .local_provider import LocalVoiceProvider

    return all(LocalVoiceProvider.available().values())


def _voice_server_configured(settings: Any) -> bool:
    return bool(str(getattr(settings, "voice_server_url", "") or "").strip())


def _character_ready(settings: Any) -> bool:
    """캐릭터 목소리 모델 폴더가 갖춰졌는지 (내려받기는 하지 않는다)."""
    from .character_provider import ready

    return ready(getattr(settings, "voice_character_model_dir", ""))


def _make_character(settings: Any):
    from .character_provider import make_character_provider

    return make_character_provider(settings)


def _make_remote(settings: Any, *, chain: bool):
    """독립 음성 서버 Provider. ``chain=True``면 remote → local(설치됨) → stub.

    유료 OpenAI Provider는 절대 체인에 넣지 않는다.
    """
    from .remote_provider import FallbackChainProvider, RemoteVoiceProvider

    primary = RemoteVoiceProvider(
        str(getattr(settings, "voice_server_url", "") or "").strip(),
        token=str(getattr(settings, "voice_server_token", "") or ""),
        timeout_s=float(getattr(settings, "voice_server_timeout_s", 60.0)),
        profile_default=str(getattr(settings, "voice_profile_default", "calm") or "calm"),
        openvoice_enabled=str(getattr(settings, "openvoice_enabled", "auto") or "auto"),
        api_mode=str(getattr(settings, "voice_server_api", "auto") or "auto"),
    )
    if not chain:
        return primary
    providers: list[tuple[str, Any]] = [("remote", primary)]
    if _character_ready(settings):
        character = _make_character(settings)
        providers.append((character.name, character))
    if _local_available():
        providers.append(("local", _make_local(settings)))
    providers.append(("stub", StubVoiceProvider()))
    return FallbackChainProvider(providers)


def make_voice_provider(settings: Any) -> STTProvider & TTSProvider:
    """VOICE_PROVIDER 정책(무료 기본 → 유료 → stub).

    - ``auto``(기본): **VOICE_SERVER_URL이 있으면 remote → local(설치됨) → stub**
      (독립 음성 서버 우선, 유료 OpenAI 자동 전환 없음).
      URL이 없으면 로컬 오픈소스(faster-whisper+MeloTTS가 둘 다 설치됨) → stub.
      OpenAI 키가 있어도 ``VOICE_ALLOW_PAID_FALLBACK=true``가 아니면
      유료 OpenAI를 자동 선택하지 않는다(기본 false → stub, 운영 API는 503 voice_not_configured).
      학교(학원) 키처럼 음성 모델이 404인 키여도, 로컬 패키지가 있으면 무료 로컬을 먼저 쓴다.
      그 앞에 캐릭터 모델 폴더(VOICE_CHARACTER_MODEL_DIR)가 갖춰져 있으면 캐릭터 목소리를 쓴다.
    - ``supertonic``: 캐릭터 목소리 4종(CPU·무료). 모델이 없으면 503 voice_local_unavailable
    - ``local``: 오픈소스 로컬만(패키지가 없으면 503 voice_local_unavailable → 화면은 브라우저 음성)
    - ``remote``: 독립 음성 서버만(URL이 없으면 stub; 운영에서는 503 voice_not_configured).
      실패하면 VoiceProviderError → 502 → 화면은 브라우저 TTS → 글.
    - ``openai``: OpenAI 오디오 API(키가 없으면 stub; 운영에서는 503 voice_not_configured)
    - ``stub``: 로컬·테스트용
    """
    choice = getattr(settings, "voice_provider", "auto") or "auto"
    if choice == "local":
        return _make_local(settings)
    if choice == "stub":
        return StubVoiceProvider()
    if choice == "remote":
        if not _voice_server_configured(settings):
            return StubVoiceProvider()
        return _make_remote(settings, chain=False)
    if choice == "auto" and _voice_server_configured(settings):
        return _make_remote(settings, chain=True)
    if choice == "supertonic" or (choice == "auto" and _character_ready(settings)):
        return _make_character(settings)
    if choice == "auto" and _local_available():
        return _make_local(settings)
    key = getattr(settings, "openai_api_key", "") or ""
    # 유료 폴백은 명시적 선택(VOICE_PROVIDER=openai) 또는 VOICE_ALLOW_PAID_FALLBACK=true일 때만.
    # 기본 false면 auto에서 무료(서버·로컬)가 없어도 OpenAIVoiceProvider를 자동 선택하지 않는다.
    allow_paid = choice == "openai" or bool(getattr(settings, "voice_allow_paid_fallback", False))
    if key and allow_paid:
        return OpenAIVoiceProvider(
            key,
            stt_model=getattr(settings, "voice_stt_model", "gpt-4o-mini-transcribe"),
            tts_model=getattr(settings, "voice_tts_model", "gpt-4o-mini-tts"),
            voice=getattr(settings, "voice_tts_voice", "alloy"),
            timeout_s=float(getattr(settings, "voice_timeout_s", 60.0)),
        )
    return StubVoiceProvider()

"""음성 provider·어댑터·fallback·VAD 능력 요약 (읽기 전용).

재생 순서(``frontend/lib/voice-play.ts``와 같은 약속):
1. ``server`` — 서버 provider(OpenAI 또는 로컬 오픈소스)가 실제 오디오를 줌
2. ``browser`` — 브라우저 Web Speech(stt: SpeechRecognition, tts: speechSynthesis). 0원,
   단 STT는 브라우저 업체 서버(예: Chrome→Google)를 거칠 수 있다
3. ``text`` — 둘 다 없으면 글로만

서버가 키 없음·503·502여도 화면은 자동으로 ``browser``로 내려간다. 자동 재생은 없다.
이 모듈은 그 판단에 필요한 상태를 한 곳에 모아 ``GET /api/voice/capabilities``로 내보낸다.
"""

from __future__ import annotations

from typing import Any

from .adapters import SileroVadAdapter, adapter_catalog
from .errors import error_contract
from .profiles import catalog as voice_profile_catalog
from .streaming import SERVER_AUDIO
from .vad import VadConfig, gate_mode, silero_enabled

FALLBACK_ORDER = ("server", "browser", "text")
# 소리 복구 순서(서버 쪽): OpenVoice V2 실패 → MeloTTS 원본 → (서버 실패 시) 브라우저 TTS → 글
AUDIO_RECOVERY_CHAIN = ("openvoice_v2", "melotts", "browser_tts", "text")


def _provider_state(provider: Any, settings: Any) -> dict[str, Any]:
    name = getattr(provider, "name", "stub")
    info: dict[str, Any] = {
        "name": name,
        "server_audio": name in SERVER_AUDIO,
    }
    if name == "local":
        ready = provider.available()
        info["available"] = all(ready.values())
        info["missing"] = [k for k, ok in ready.items() if not ok]
        info["adapters"] = (
            provider.adapters() if hasattr(provider, "adapters") else adapter_catalog()
        )
    elif name == "remote":
        configured_fn = getattr(provider, "configured", None)
        configured = bool(configured_fn()) if callable(configured_fn) else True
        chain = list(getattr(provider, "chain", ["remote"]))
        info["available"] = configured
        info["missing"] = [] if configured else ["VOICE_SERVER_URL 없음"]
        info["chain"] = chain
        info["fallback_note"] = " → ".join(chain) + " (유료 OpenAI 음성 API로 자동 전환하지 않음)"
        info["timeout_s"] = getattr(provider, "timeout_s", None)
        info["profile_default"] = getattr(provider, "profile_default", None)
        info["openvoice_enabled"] = getattr(provider, "openvoice_enabled", None)
        info["endpoints"] = [
            "POST /v1/transcribe",
            "POST /v1/synthesize",
            "POST /v1/synthesize/stream",
            "POST /v1/voices/reference",
            "GET /health/ready",
        ]
        info["browser_knows_server_url"] = False
    elif name in ("supertonic", "pocket"):
        ready = provider.available()
        info["available"] = ready["tts"]
        info["missing"] = [k for k, ok in ready.items() if not ok]
        info["engine"] = provider.engine_info()
    elif name == "openai":
        info["available"] = True
        info["missing"] = []
    else:
        info["available"] = False
        info["missing"] = ["OPENAI_API_KEY 없음 (stub)"]
        info["stub"] = True
    return info


def voice_capabilities(provider: Any, settings: Any) -> dict[str, Any]:
    state = _provider_state(provider, settings)
    # 서버가 실제 오디오를 줄 수 있으면 server가 첫 순서, 아니면 browser부터
    if state.get("server_audio") and state.get("available"):
        plan = list(FALLBACK_ORDER)
    else:
        plan = ["browser", "text"]
    ready = provider.available() if hasattr(provider, "available") else {}
    return {
        "provider": state,
        "paid_fallback_allowed": bool(getattr(settings, "voice_allow_paid_fallback", False)),
        "paid_fallback_note": (
            "유료 OpenAI 음성 자동 전환 허용(VOICE_ALLOW_PAID_FALLBACK=true)"
            if getattr(settings, "voice_allow_paid_fallback", False)
            else "유료 OpenAI 음성 자동 전환 금지(VOICE_PROVIDER=openai 명시 시에만)"
        ),
        # 화면이 듣기 경로를 처음부터 고르게 한다(실패를 세 번 겪고 바꾸지 않게)
        "server_stt": bool(
            state.get("available") and state.get("server_audio") and ready.get("stt", True)
        ),
        "fallback_plan": plan,
        "fallback_order": list(FALLBACK_ORDER),
        "audio_recovery_chain": list(AUDIO_RECOVERY_CHAIN),
        "voice_profiles": voice_profile_catalog(),
        "voice_profile_default": str(getattr(settings, "voice_profile_default", "calm") or "calm"),
        "openvoice": {
            "enabled": str(getattr(settings, "openvoice_enabled", "auto") or "auto"),
            "note": "실패·타임아웃 시 MeloTTS 원본으로 자동 폴백(유료 OpenAI 자동 전환 없음)",
        },
        "browser_fallback": {
            "stt": "Web Speech SpeechRecognition (브라우저 업체 서버를 거칠 수 있음)",
            "tts": "speechSynthesis (OS 한국어 목소리)",
            "autoplay": False,
            "note": "서버가 503·502·키 없음이면 화면이 자동으로 브라우저 음성으로 내려간다",
        },
        "adapters": adapter_catalog(),
        "vad": {
            **VadConfig().as_dict(),
            "mode": "silero_vad+energy_rms_wav"
            if silero_enabled() and SileroVadAdapter.is_installed()
            else "energy_rms_wav",
            "silero": SileroVadAdapter.status().as_dict(),
            "fallback": "energy_rms_wav",
            "whisper_vad_filter": True,
            "browser_vad": "frontend/lib/voice-agent.ts 음량 상태 기계",
            "gate": {
                "mode": gate_mode(str(getattr(settings, "voice_vad_gate", "auto") or "auto")),
                "endpoint": "POST /api/voice/transcribe",
                "auto": "Silero가 실제로 판정할 때만 게이트(미설치·실패 시 그대로 통과)",
                "true": "analyze_auto 판정으로 게이트(Silero 없으면 음량 RMS)",
                "false": "게이트 끔",
                "non_wav": "pass_through",
                "no_speech": "transcript='' + vad 기록, stt 호출 없음, 음성 한도 차감 없음",
            },
        },
        "limits": {
            "max_upload_bytes": int(getattr(settings, "voice_max_upload_bytes", 10 * 1024 * 1024)),
            "max_requests_per_hour": int(getattr(settings, "voice_max_requests_per_hour", 60)),
            "stream_max_chunks": 6,
            "stream_max_chars": 600,
            "stream_ttl_s": 600,
        },
        "streaming": {
            "text": "sentence_delta_sse",
            "audio": "per_sentence_chunk_queue",
            "resume": "GET /api/agent/chat/stream/{stream_id}?after=N",
            "cancel": "POST /api/agent/chat/stream/{stream_id}/cancel",
        },
        "partial_stt": {
            "endpoint": "POST /api/voice/transcribe/partial",
            "providers": ["local"],
            "browser_interim": "Web Speech interimResults (듣는 중 표시)",
            "note": "유료 호출을 늘리지 않기 위해 로컬 faster-whisper일 때만 부분 전사",
        },
        "error_contract": error_contract(),
    }

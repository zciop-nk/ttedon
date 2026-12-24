"""음성 에이전트 API (Wave 4 / 07).

- POST /api/voice/transcribe   오디오 업로드 → 텍스트 (STT)
- POST /api/voice/briefing     오늘/이번 주 브리핑 · 알림 요약 대본 + TTS 오디오
- POST /api/agent/chat         자연어 질의 → 읽기 도구(passes·cases·notifications) + 확인 카드

실패를 성공처럼 보이지 않게 한다.
- 실제 STT·TTS 호출 실패 → 502 stt_failed / tts_failed (가짜 전사·무음으로 대체하지 않음)
- 운영(https 쿠키 또는 PRODUCTION_MODE)인데 OPENAI_API_KEY가 없음 → 503 voice_not_configured.
  로컬·테스트는 지금처럼 stub(provider="stub")으로 돌고, 화면은 provider로 시험 모드를 구분한다
- 음성 인식·음성 브리핑(TTS)은 세션마다 한 시간에 VOICE_MAX_REQUESTS_PER_HOUR번 → 넘으면 429
"""

import asyncio
import base64
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import VersionConflict, now
from app.config import get_settings
from app.schemas import (
    AgentChatRequest,
    AgentChatResponse,
    VoiceBriefingRequest,
    VoiceBriefingResponse,
    VoiceTranscription,
)
from app.usage.service_budget import ServiceBudgetExceeded, record_user_usage
from app.voice import assistant, audio, briefing, characters, streaming, vad
from app.voice import preferences as prefs
from app.voice import registration as voice_reg
from app.voice.capabilities import voice_capabilities
from app.voice.errors import retry_after_from_window, voice_error
from app.voice.provider import make_voice_provider, speak

from .deps import Store

router = APIRouter(prefix="/api", tags=["voice"])


KIND_VOICE_USAGE = "voice_usage"
DOC_VOICE_USAGE = "hourly"


def _provider(request: Request):
    return getattr(request.app.state, "voice_provider", None) or make_voice_provider(get_settings())


def _is_production(settings: Any) -> bool:
    return bool(
        getattr(settings, "production_mode", False)
        or getattr(settings, "session_cookie_secure", False)
    )


def _not_configured(
    provider: Any, settings: Any, need: tuple[str, ...] = ("tts",)
) -> JSONResponse | None:
    """운영에서 stub(키 없음)으로 답하지 않는다. 로컬·테스트는 stub 허용.

    local(오픈소스)인데 패키지가 없으면 어디서든 503 — 가짜 전사·무음으로 답하지 않는다."""
    if getattr(provider, "name", "") in ("local", "supertonic", "pocket"):
        ready = provider.available()
        # 캐릭터 목소리는 말하기만 해도 쓸 수 있다. 듣기(STT)가 없으면 그 요청만 503
        wanted = tuple(ready) if provider.name == "local" else need
        missing = [k for k in wanted if not ready.get(k)]
        if missing:
            return voice_error(
                "voice_local_unavailable",
                "로컬 음성 모델이 설치되지 않았어요. 브라우저 음성이나 글로 이용해 주세요",
                status_code=503,
                extra={"missing": missing},
            )
    if getattr(provider, "name", "") == "stub" and _is_production(settings):
        return voice_error(
            "voice_not_configured",
            "음성 기능이 아직 설정되지 않았어요. 글로 입력해 주세요",
            status_code=503,
        )
    return None


def _take_voice_budget(store, settings: Any, moment: datetime) -> JSONResponse | None:
    """세션마다 한 시간 창. 확인과 증가를 한 잠금 안에서 해서 동시에 와도 한도를 넘지 않는다."""
    limit = int(getattr(settings, "voice_max_requests_per_hour", 60))
    with store.lock:
        hit = store.get_doc(KIND_VOICE_USAGE, DOC_VOICE_USAGE)
        start, used = moment, 0
        if hit is not None:
            try:
                prev = datetime.fromisoformat(str(hit[1].get("window_start")))
                if prev.tzinfo is not None and 0 <= (moment - prev).total_seconds() < 3600:
                    start, used = prev, int(hit[1].get("requests", 0))
            except (TypeError, ValueError):
                pass
        budget = {"requests_used": used, "requests_limit": limit}
        if used + 1 > limit:
            return voice_error(
                "voice_budget_exceeded",
                f"음성은 한 시간에 {limit}번까지 쓸 수 있어요. 잠시 뒤 다시 해 주세요",
                status_code=429,
                retry_after_s=retry_after_from_window(moment, start),
                extra={"budget": budget},
            )
        store.put_doc(
            KIND_VOICE_USAGE,
            DOC_VOICE_USAGE,
            {
                "window_start": start.isoformat(),
                "requests": used + 1,
                "updated_at": moment.isoformat(),
            },
        )
    return None


@router.get("/voice/capabilities")
def get_voice_capabilities(request: Request):
    """provider·어댑터 후보·브라우저 fallback 순서·VAD·오류 계약. 비밀 값은 넣지 않는다."""
    return voice_capabilities(_provider(request), get_settings())


@router.post("/voice/transcribe", response_model=VoiceTranscription)
def transcribe(request: Request, store: Store, file: Annotated[UploadFile, File()]):
    """multipart 오디오 1개 (wav·mp3·m4a·webm·ogg). 크기·확장자·매직 바이트를 검증한다.

    stt 호출 앞에 서버 VAD 게이트(``VOICE_VAD_GATE``)를 둔다. 무음으로 확인되면 stt를 부르지 않고
    조용히 ``transcript=""`` + ``vad`` 기록으로 돌려준다(환각·헛호출 방지, 음성 한도 차감 없음).
    게이트는 WAV(PCM16)만 판정하며 다른 형식·Silero 미설치(auto)는 그대로 통과한다.
    """
    settings = get_settings()
    max_bytes = int(
        getattr(request.app.state, "voice_max_upload_bytes", settings.voice_max_upload_bytes)
    )
    data = file.file.read(max_bytes + 1)
    try:
        filename, content_type, family = audio.validate_upload(
            file.filename, file.content_type, data, max_bytes
        )
    except audio.AudioRejected as e:
        return voice_error(e.code, e.detail, status_code=e.status, stage="upload")
    provider = _provider(request)
    blocked = _not_configured(provider, settings, ("stt",))
    if blocked is not None:
        return blocked
    # stt 앞 VAD 게이트: 무음이면 조용히 no_speech (stt 호출·음성 한도 차감 없음)
    gate_mode = str(getattr(settings, "voice_vad_gate", "auto") or "auto")
    gate_result = vad.gate(data, mode=gate_mode)
    if gate_result is not None and not gate_result.speech:
        duration = audio.wav_duration_s(data) or audio.estimate_duration_s(data, family, "")
        return VoiceTranscription(
            transcript="",
            duration_s=round(float(duration), 2),
            provider=getattr(provider, "name", "stub"),
            filename=filename,
            content_type=content_type,
            size_bytes=len(data),
            format=family,
            language=None,
            warning=None,
            vad=_vad_check(gate_result, skipped_stt=True),
        )
    blocked = _take_voice_budget(store, settings, now())
    if blocked is not None:
        return blocked
    try:
        result = provider.transcribe(data, content_type, filename, family=family)
    except ServiceBudgetExceeded:
        raise  # 서비스 전체 한도는 502가 아니라 429 (main.py 핸들러)
    except Exception:  # noqa: BLE001 — VoiceProviderError 포함 provider 오류는 502
        return voice_error("stt_failed", "음성을 글자로 바꾸지 못했어요", status_code=502)
    record_user_usage(store, "voice_calls", 1)
    return VoiceTranscription(
        transcript=result.transcript,
        duration_s=round(float(result.duration_s), 2),
        provider=result.provider,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        format=family,
        language=result.language,
        warning=result.warning,
        vad=_vad_check(gate_result, skipped_stt=False) if gate_result is not None else None,
    )


def _vad_check(result: vad.VadResult, *, skipped_stt: bool) -> dict[str, Any]:
    """VoiceTranscription.vad에 넣을 게이트 기록."""
    return {
        "checked": True,
        "speech": bool(result.speech),
        "reason": result.reason,
        "backend": result.backend,
        "probability": result.speech_probability,
        "frames": int(result.frames),
        "speech_ms": int(result.speech_ms),
        "skipped_stt": bool(skipped_stt),
    }


@router.post("/voice/briefing", response_model=VoiceBriefingResponse)
def voice_briefing(request: Request, store: Store, body: VoiceBriefingRequest | None = None):
    """오늘/이번 주 브리핑 또는 알림 요약 대본을 만들고 TTS로 읽어 준다."""
    body = body or VoiceBriefingRequest()
    if body.response_format == "audio" and not body.include_audio:
        return voice_error(
            "audio_disabled", "오디오를 받으려면 include_audio가 true여야 해요", status_code=422
        )
    settings = get_settings()
    try:
        voice_id = prefs.resolve_voice(body.voice, store, settings)
        instructions = prefs.style_instructions(body.style)
    except ValueError as e:
        return voice_error(
            str(e),
            "고를 수 있는 목소리·말하기 방식이 아니에요",
            status_code=422,
            stage="request",
        )
    privacy = body.privacy or prefs.current(store, settings)[1]["privacy"]
    if body.script is not None:
        script = body.script.strip()
        item_count = 0
        items: list[dict] = []
    else:
        built = briefing.build_briefing(store, body.scope, body.focus, privacy=privacy)
        script = built["script"]
        item_count = int(built["item_count"])
        items = list(built.get("items") or [])
    goal_count = len(assistant._goal_rows(store))
    provider = _provider(request)
    speech = None
    if body.include_audio:
        settings = get_settings()
        blocked = _not_configured(provider, settings) or _take_voice_budget(store, settings, now())
        if blocked is not None:
            return blocked
        try:
            speech = speak(
                provider,
                script,
                voice=voice_id,
                instructions=instructions,
                emotion=characters.emotion_for(script, base=characters.from_style(body.style)),
            )
        except ServiceBudgetExceeded:
            raise
        except Exception:  # noqa: BLE001 — VoiceProviderError 포함
            return voice_error("tts_failed", "음성을 만들지 못했어요", status_code=502)
        record_user_usage(store, "voice_calls", 1)
    if body.response_format == "audio":
        assert speech is not None  # 위에서 막았다
        return Response(
            content=speech.audio,
            media_type=speech.content_type,
            headers={
                "X-Voice-Provider": speech.provider,
                "X-Briefing-Items": str(item_count),
                "Cache-Control": "no-store",
            },
        )
    return VoiceBriefingResponse(
        scope=body.scope,
        focus=body.focus,
        script=script,
        provider=speech.provider if speech is not None else getattr(provider, "name", "stub"),
        audio_content_type=speech.content_type if speech is not None else None,
        audio_base64=(
            base64.b64encode(speech.audio).decode("ascii") if speech is not None else None
        ),
        audio_size_bytes=len(speech.audio) if speech is not None else 0,
        item_count=item_count,
        items=items,
        goal_count=goal_count,
        generated_at=now(),
        warning=speech.warning if speech is not None else None,
    )


@router.post("/agent/chat", response_model=AgentChatResponse)
def agent_chat(store: Store, body: AgentChatRequest):
    """자연어 질의. 읽기 도구만 호출하고, 변경은 확인 카드, 외부 발송·결제는 차단한다."""
    settings = get_settings()
    try:
        return assistant.run_chat(
            store,
            body.message,
            channel=body.channel,
            pass_id=body.pass_id,
            settings=settings,
        )
    except assistant.ChatBudgetExceeded as e:
        return voice_error(
            e.code,
            e.detail,
            status_code=429,
            retry_after_s=retry_after_from_window(now(), e.window_start),
            extra={"budget": e.budget},
        )
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        return voice_error("invalid_message", str(e), status_code=422)


# ── 음성 3단계: 목소리 개인화 (V3-03~07) ─────────────────────────────


class VoicePrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str | None = Field(default=None, max_length=40)
    proactive_voice: bool | None = None
    privacy: Literal["summary", "full"] | None = None
    expected_version: int = Field(ge=0)


def _prefs_view(store, settings) -> dict:
    version, cur = prefs.current(store, settings)
    return {**cur, "version": version, "voices": prefs.catalog(), "styles": sorted(prefs.STYLES)}


@router.get("/voice/preferences")
def get_voice_preferences(store: Store):
    """저장된 목소리·능동 음성 동의·공용 공간 보호와 고를 수 있는 목록."""
    return _prefs_view(store, get_settings())


@router.patch("/voice/preferences")
def patch_voice_preferences(body: VoicePrefsIn, store: Store):
    """목록에 있는 목소리만 저장. 버전이 다르면 409 stale(최신 값 포함)."""
    settings = get_settings()
    if body.voice is not None and body.voice not in prefs.VOICE_IDS:
        return voice_error(
            "unknown_voice", "고를 수 있는 목소리가 아니에요", status_code=422, stage="request"
        )
    try:
        with store.lock:
            version, cur = prefs.current(store, settings)
            if version != body.expected_version:
                raise VersionConflict(version)
            nxt = {**cur}
            for key in ("voice", "proactive_voice", "privacy"):
                value = getattr(body, key)
                if value is not None:
                    nxt[key] = value
            store.put_doc(prefs.KIND, prefs.DOC, nxt, expected_version=version)
    except VersionConflict:
        return JSONResponse(
            {
                "error": "stale",
                "detail": "다른 곳에서 바뀌었어요",
                "latest": _prefs_view(store, settings),
            },
            status_code=409,
        )
    return _prefs_view(store, settings)


class VoicePreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str = Field(max_length=40)
    style: str | None = Field(default=None, max_length=20)


@router.post("/voice/preview")
def voice_preview(body: VoicePreviewIn, request: Request, store: Store):
    """고른 목소리로 정해진 인사 문장을 읽어 준다 (화면이 보낸 문장은 읽지 않음)."""
    settings = get_settings()
    try:
        voice_id = prefs.resolve_voice(body.voice, store, settings)
        instructions = prefs.style_instructions(body.style or "bright")
    except ValueError as e:
        return voice_error(str(e), "고를 수 있는 값이 아니에요", status_code=422, stage="request")
    provider = _provider(request)
    blocked = _not_configured(provider, settings) or _take_voice_budget(store, settings, now())
    if blocked is not None:
        return blocked
    try:
        speech = speak(
            provider,
            prefs.PREVIEW_SCRIPT,
            voice=voice_id,
            instructions=instructions,
            emotion=characters.from_style(body.style) or "welcome",
        )
    except ServiceBudgetExceeded:
        raise
    except Exception:  # noqa: BLE001
        return voice_error("tts_failed", "음성을 만들지 못했어요", status_code=502)
    return {
        "voice": voice_id,
        "script": prefs.PREVIEW_SCRIPT,
        "provider": speech.provider,
        "audio_content_type": speech.content_type,
        "audio_base64": base64.b64encode(speech.audio).decode("ascii"),
        "warning": speech.warning,
    }


# ── 음성 4단계: 능동 음성 안내 (V4-01·04·08·09·11) ─────────────────────

PROACTIVE_PRIORITIES = ("P0", "P1")  # 확인된 중요한 상황에서만


def _priority(item: dict) -> str | None:
    """알림 우선순위는 카탈로그(코드)에서. HOLD·ACTION 같은 판단 알림은 kind로 본다."""
    from app.notifications import catalog as cat

    code = str(item.get("code") or "")
    if cat.has(code):
        return cat.entry(code).priority
    return {"action": "P1", "confirm": "P1"}.get(str(item.get("kind")))


def _proactive_line(item: dict, privacy: str) -> tuple[str, str, str]:
    """(대사, 말하기 방식, 캐릭터 표정). summary면 금액·이름·본문 없이."""
    urgent = _priority(item) == "P0"
    style, expression = ("careful", "caution") if urgent else ("calm", "check")
    situ = prefs.situation_line(str(item.get("code") or ""))
    if situ is not None:
        _, style, expression = situ
    if privacy == "summary":
        line = situ[0] if situ else "확인이 필요한 중요한 알림이 하나 있어요. 화면에서 같이 볼까요?"
    else:
        title = str(item.get("title") or "").strip()
        body = str(item.get("body") or "").strip()
        line = f"{title}. {body[:80]}" if body and body != title else title
    return line, style, expression


@router.get("/voice/proactive")
def voice_proactive(store: Store):
    """동의했을 때만, 아직 말하지 않은 P0·P1 알림 하나. 오디오는 화면이 재생 버튼으로 요청한다."""
    from app.notifications import store as nstore

    settings = get_settings()
    _, cur = prefs.current(store, settings)
    if not cur["proactive_voice"]:
        return {"item": None, "reason": "not_consented"}
    spoken = prefs.spoken_ids(store)
    for item in nstore.list_items(store):
        nid = str(item.get("notification_id"))
        if item.get("read") or nid in spoken or _priority(item) not in PROACTIVE_PRIORITIES:
            continue
        line, style, expression = _proactive_line(item, cur["privacy"])
        return {
            "item": {
                "notification_id": nid,
                "script": line,
                "style": style,
                "expression": expression,
                "privacy": cur["privacy"],
                "voice": cur["voice"],
            },
            "reason": None,
        }
    return {"item": None, "reason": "nothing_new"}


@router.post("/voice/proactive/{notification_id}/ack")
def voice_proactive_ack(notification_id: str, store: Store):
    """한 번 안내했거나 사용자가 넘긴 알림은 다시 말하지 않는다 (재생·건너뛰기 모두)."""
    with store.lock:
        prefs.mark_spoken(store, notification_id[:80])
    return {"ok": True}


# ── 부분 음성 인식 (F03/F04) — 로컬 STT(faster-whisper)일 때만 ─────────────

KIND_PARTIAL_USAGE = "voice_partial_usage"
DOC_PARTIAL_USAGE = "hourly"


def _partial_budget(store, settings: Any, moment: datetime) -> JSONResponse | None:
    limit = int(getattr(settings, "voice_max_requests_per_hour", 60)) * 4
    with store.lock:
        hit = store.get_doc(KIND_PARTIAL_USAGE, DOC_PARTIAL_USAGE)
        start, used = moment, 0
        if hit is not None:
            try:
                prev = datetime.fromisoformat(str(hit[1].get("window_start")))
                if prev.tzinfo is not None and 0 <= (moment - prev).total_seconds() < 3600:
                    start, used = prev, int(hit[1].get("requests", 0))
            except (TypeError, ValueError):
                pass
        budget = {"requests_used": used, "requests_limit": limit}
        if used + 1 > limit:
            return voice_error(
                "voice_budget_exceeded",
                f"음성은 한 시간에 {limit}번까지 쓸 수 있어요. 잠시 뒤 다시 해 주세요",
                status_code=429,
                retry_after_s=retry_after_from_window(moment, start),
                extra={"budget": budget},
            )
        store.put_doc(
            KIND_PARTIAL_USAGE,
            DOC_PARTIAL_USAGE,
            {
                "window_start": start.isoformat(),
                "requests": used + 1,
                "updated_at": moment.isoformat(),
            },
        )
    return None


@router.post("/voice/transcribe/partial")
def transcribe_partial(request: Request, store: Store, file: Annotated[UploadFile, File()]):
    """발화 중 짧은 wav(최근 몇 초)를 받아 부분 전사 텍스트를 돌려준다.

    유료 OpenAI 호출을 늘리지 않기 위해 **로컬 provider(faster-whisper)** 일 때만 동작한다.
    stub·openai는 422 partial_unsupported → 화면은 부분 인식 없이 기존대로 발화 끝에 전사한다.
    """
    settings = get_settings()
    provider = _provider(request)
    if getattr(provider, "name", "") != "local":
        return voice_error(
            "partial_unsupported",
            "부분 인식은 로컬 음성 인식에서만 지원해요",
            status_code=422,
            stage="provider",
            recover=["browser_voice", "text"],
        )
    max_bytes = min(
        int(getattr(settings, "voice_max_upload_bytes", 10 * 1024 * 1024)), 2 * 1024 * 1024
    )
    data = file.file.read(max_bytes + 1)
    try:
        filename, content_type, family = audio.validate_upload(
            file.filename, file.content_type, data, max_bytes
        )
    except audio.AudioRejected as e:
        return voice_error(e.code, e.detail, status_code=e.status, stage="upload")
    if family != "wav":
        return voice_error(
            "audio_format_mismatch",
            "부분 인식은 wav(PCM16)만 받아요",
            status_code=415,
            stage="upload",
        )
    blocked = _not_configured(provider, settings) or _partial_budget(store, settings, now())
    if blocked is not None:
        return blocked
    try:
        result = provider.transcribe(data, content_type, filename, family="wav", language="ko")
    except ServiceBudgetExceeded:
        raise
    except Exception:  # noqa: BLE001
        return voice_error("stt_failed", "음성을 글자로 바꾸지 못했어요", status_code=502)
    record_user_usage(store, "voice_calls", 1)
    return {
        "transcript": result.transcript,
        "provider": result.provider,
        "final": False,
        "duration_s": round(float(result.duration_s), 2),
    }


# ── 음성 5단계: 스트리밍 응답 + 문장별 음성 청크 (F04 · V5-08) ──────────────


class ChatStreamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    channel: Literal["text", "voice"] = "voice"
    pass_id: str | None = Field(default=None, max_length=120)


async def _stream_sse(job: streaming.StreamJob, after: int = 0):
    """작업 큐에서 새 이벤트를 읽어 SSE로 내보낸다. 끝나고 남은 것까지 보낸 뒤 닫는다."""
    sent = max(0, after)
    waited = 0.0
    while True:
        with job.cond:
            pending = job.events[sent:]
            done = job.done
        for ev in pending:
            yield streaming.sse_line(ev)
            sent += 1
        if done and not pending:
            return
        if waited >= streaming.STREAM_TTL_S:
            return
        await asyncio.sleep(0.02)
        waited += 0.02


@router.post("/agent/chat/stream")
def agent_chat_stream(body: ChatStreamIn, request: Request, store: Store):
    """음성·채팅 응답을 문장 델타(text)와 문장별 합성 음성(audio) 청크로 스트리밍한다.

    서버 음성(openai·local)을 쓸 때는 음성 호출 한도를 한 번 차감하고, 응답 문장은 최대 6개만
    합성한다. stub이면 audio 이벤트 없이 text만 보낸다(화면이 브라우저 음성으로 대체).
    """
    settings = get_settings()
    provider = _provider(request)
    if getattr(provider, "name", "") in streaming.SERVER_AUDIO:
        blocked = _not_configured(provider, settings) or _take_voice_budget(store, settings, now())
        if blocked is not None:
            return blocked
    try:
        job = streaming.start_stream(
            store,
            provider,
            settings,
            message=body.message,
            channel=body.channel,
            pass_id=body.pass_id,
        )
    except ValueError as e:
        return voice_error("invalid_message", str(e), status_code=422)
    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Voice-Stream-Id": job.stream_id,
    }
    return StreamingResponse(
        _stream_sse(job), media_type="text/event-stream; charset=utf-8", headers=headers
    )


@router.get("/agent/chat/stream/{stream_id}")
def agent_chat_stream_resume(stream_id: str, request: Request, store: Store, after: int = 0):
    """끊긴 스트림을 이어받는다. 같은 세션 소유자만, after(이미 받은 이벤트 수) 다음부터."""
    job = streaming.HUB.get(stream_id, streaming.owner_of(store))
    if job is None:
        return voice_error(
            "stream_not_found",
            "이어받을 음성 응답을 찾지 못했어요. 만료됐거나 다른 세션이에요",
            status_code=404,
        )
    if store.closed:
        return voice_error("session_closed", "세션이 끝나 더 이어받을 수 없어요", status_code=401)
    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Voice-Stream-Id": stream_id,
    }
    return StreamingResponse(
        _stream_sse(job, after=max(0, after)),
        media_type="text/event-stream; charset=utf-8",
        headers=headers,
    )


@router.post("/agent/chat/stream/{stream_id}/cancel")
def agent_chat_stream_cancel(stream_id: str, request: Request, store: Store):
    """중단(Barge-in). 남은 문장의 TTS 합성을 멈추게 한다. 화면은 이미 받은 청크도 버린다."""
    fresh = streaming.HUB.cancel(stream_id, streaming.owner_of(store))
    if fresh is None:
        return voice_error(
            "stream_not_found",
            "멈출 음성 응답을 찾지 못했어요. 이미 끝났거나 다른 세션이에요",
            status_code=404,
        )
    return {"ok": True, "stream_id": stream_id, "cancelled": True, "already": not fresh}


# ── 음성 등록 (F11-05) — 신청·동의 기록·샘플 메타/형식 검증·철회/삭제 ─────────
#
# 실제 음성 복제·합성 모델 추론은 법무 확인 전이라 연결하지 않는다. 등록은 external_pending으로
# 저장하고, 원본 녹음 파일은 보관하지 않는다(메타·해시만). 계정 삭제 때 저장소와 함께 지워진다.


def _truthy_form(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


@router.get("/voice/registrations")
def list_voice_registrations(store: Store):
    """내 음성 등록 목록과 동의 안내. 지금은 법무 확인 대기 상태만 있다."""
    notice = voice_reg.consent_notice()
    return {
        "registrations": voice_reg.list_registrations(store),
        "consent_notice": notice.notice,
        "consent_version": notice.version,
        "consent_notice_sha256": notice.notice_sha256,
        "external_pending": True,
        "status_note": (
            "법무 확인 전이라 실제 음성 복제·합성 모델에는 아직 연결하지 않았어요. "
            "지금은 등록 신청과 동의 기록만 받아요."
        ),
        "max_registrations": voice_reg.MAX_REGISTRATIONS,
        "accepted_formats": ["wav", "mp3", "m4a", "webm", "ogg"],
    }


@router.post("/voice/registrations", status_code=201)
def create_voice_registration(
    request: Request,
    store: Store,
    file: Annotated[UploadFile, File()],
    consent: Annotated[str | None, Form()] = None,
):
    """내 목소리 등록 신청. 동의 없이 거절하고, 샘플은 형식·크기·매직 바이트를 검증한다.

    실제 복제·합성 모델은 부르지 않고 ``external_pending``으로 저장한다.
    """
    settings = get_settings()
    max_bytes = int(
        getattr(request.app.state, "voice_max_upload_bytes", settings.voice_max_upload_bytes)
    )
    data = file.file.read(max_bytes + 1)
    try:
        doc = voice_reg.create_registration(
            store,
            filename=file.filename,
            content_type=file.content_type,
            data=data,
            consent=_truthy_form(consent),
            settings=settings,
            max_bytes=max_bytes,
        )
    except voice_reg.VoiceRegistrationError as e:
        return voice_error(e.code, e.detail, status_code=e.status, stage="upload")
    return doc


@router.delete("/voice/registrations/{registration_id}")
def delete_voice_registration(registration_id: str, store: Store):
    """음성 등록 철회·삭제. 메타만 보관하므로 지우면 남는 사본이 없다."""
    out = voice_reg.revoke_registration(store, registration_id)
    if out is None:
        return voice_error("registration_not_found", "음성 등록을 찾을 수 없어요", status_code=404)
    return out

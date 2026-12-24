"""음성 연속 대화 스트리밍 (F04 · V5-08) — 문장 단위 텍스트 델타 + 문장별 TTS 청크 큐.

- ``POST /api/agent/chat/stream`` → 첫 ``start`` 이벤트로 ``stream_id``를 주고, 문장이
  만들어질 때마다 ``text`` 이벤트, 문장별 합성 음성이 준비될 때마다 ``audio`` 이벤트
  (``index``·``content_type``·``provider``·``audio_base64``)를 보낸다.
- 마지막 ``done`` 이벤트에 전체 응답·예산·확인 카드·승인 차단 상태를 담는다.
- 끊기면 ``GET /api/agent/chat/stream/{stream_id}?after=N`` 으로 N번 다음부터 다시 받는다.
  같은 세션(저장소) 소유자만 볼 수 있고 다른 세션이면 404다.
- 중단(Barge-in)은 ``POST /api/agent/chat/stream/{stream_id}/cancel`` → 남은 문장의 TTS 합성을
  멈추고, 화면은 재생 큐에 남은 청크를 버린다.
- 한도: 응답 600자·문장 청크 6개·대화 예산(``assistant.run_chat``)·시간 10분.
- 가짜 스트리밍 금지: 답 전체를 먼저 하나로 합성해 주지 않는다. 문장별로 ``provider.synthesize``를
  호출해 첫 청크가 나오는 대로 보낸다. stub provider는 ``provider="stub"``으로 표시하고
  audio 이벤트를 만들지 않는다(화면이 브라우저 음성으로 내려간다).
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.approval.store import now as kst_now
from app.voice import assistant, characters
from app.voice import preferences as prefs
from app.voice.errors import retry_after_from_window
from app.voice.privacy import filter_for_speech
from app.voice.provider import speak
from app.voice.spoken import to_spoken

MAX_STREAM_CHUNKS = 6
MAX_STREAM_CHARS = 600
STREAM_TTL_S = 600
MAX_JOBS = 64
SENTENCE_MAX_CHARS = 140
SHORT_CHARS = 8  # 이보다 짧은 문장은 옆 문장에 붙여 읽는다
FIRST_CHUNK_CHARS = 40  # 첫 소리를 빨리 내려고 첫 문장이 길면 쉼표에서 한 번 더 나눈다
SERVER_AUDIO = ("openai", "local", "remote", "supertonic", "pocket")
FILLER_AFTER_S = 0.9  # 답이 이보다 늦으면 '확인해 볼게'를 먼저 말한다
FILLERS = ("잠깐만, 확인해 볼게.", "응, 지금 찾아볼게.", "잠깐, 같이 살펴보자.")

_SENTENCE_END = re.compile(r"(?<=[.!?。！？])(?!\d)\s*")


def split_sentences(
    text: str, *, max_chars: int = SENTENCE_MAX_CHARS, max_chunks: int = MAX_STREAM_CHUNKS
) -> tuple[list[str], bool]:
    """응답을 문장 단위로 나눈다. (청크 목록, 잘렸는지).

    - 문장 끝(.!?。！？) 뒤에서 나누고, 너무 긴 문장은 쉼표·공백에서 max_chars 이하로 자른다
    - 빈 조각은 버리고, max_chunks를 넘으면 마지막 조각에 합쳐 순서를 유지한다
    """
    clean = (text or "").strip()
    if not clean:
        return [], False
    parts = [p.strip() for p in _SENTENCE_END.split(clean) if p.strip()]
    chunks: list[str] = []
    for part in parts:
        while len(part) > max_chars:
            cut = max(part.rfind(",", 0, max_chars), part.rfind(" ", 0, max_chars))
            if cut <= 0:
                cut = max_chars
            else:
                cut += 1
            chunks.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            chunks.append(part[:max_chars])
    truncated = False
    if len(chunks) > max_chunks:
        head = chunks[: max_chunks - 1]
        chunks = [*head, " ".join(chunks[max_chunks - 1 :])[:max_chars]]
        truncated = True
    return [c for c in chunks if c], truncated


def join_short(chunks: list[str], limit: int = SHORT_CHARS) -> list[str]:
    """짧은 말("잠깐!", "안녕!")은 뒤 문장과 한 번에 읽는다. 따로 만들어 이으면 뚝뚝 끊겨 들린다."""
    out: list[str] = []
    for chunk in chunks:
        if out and len(out[-1]) < limit and len(out[-1]) + len(chunk) < SENTENCE_MAX_CHARS:
            out[-1] = f"{out[-1]} {chunk}"
        else:
            out.append(chunk)
    if len(out) > 1 and len(out[-1]) < limit:
        tail = out.pop()
        out[-1] = f"{out[-1]} {tail}"
    return out


def front_load(chunks: list[str], limit: int = FIRST_CHUNK_CHARS) -> list[str]:
    """첫 문장이 길면 쉼표 뒤에서 나눈다. 쉼표가 없으면 어색해지므로 그대로 둔다."""
    if not chunks or len(chunks[0]) <= limit:
        return chunks
    first = chunks[0]
    cut = first.rfind(", ", 8, limit)
    if cut < 0:
        return chunks
    return [first[: cut + 1], first[cut + 2 :], *chunks[1:]]


@dataclass
class StreamJob:
    stream_id: str
    owner: int
    created_at: float
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    cancelled: bool = False
    cond: threading.Condition = field(default_factory=threading.Condition)

    def snapshot(self, after: int = 0) -> list[dict[str, Any]]:
        with self.cond:
            return list(self.events[max(0, after) :])


class StreamHub:
    """진행 중인 음성 스트림 작업을 세션 소유자별로 보관한다(프로세스 메모리, 10분 TTL)."""

    def __init__(self, ttl_s: int = STREAM_TTL_S, max_jobs: int = MAX_JOBS) -> None:
        self.ttl_s, self.max_jobs = ttl_s, max_jobs
        self._jobs: OrderedDict[str, StreamJob] = OrderedDict()
        self._lock = threading.RLock()

    def _gc(self, moment: float) -> None:
        dead = [
            sid for sid, j in self._jobs.items() if moment - j.created_at > self.ttl_s and j.done
        ]
        for sid in dead:
            self._jobs.pop(sid, None)
        while len(self._jobs) > self.max_jobs:
            oldest = next(iter(self._jobs))
            self._jobs.pop(oldest, None)

    def create(self, stream_id: str, owner: int) -> StreamJob:
        with self._lock:
            self._gc(time.monotonic())
            job = StreamJob(stream_id=stream_id, owner=owner, created_at=time.monotonic())
            self._jobs[stream_id] = job
            return job

    def get(self, stream_id: str, owner: int) -> StreamJob | None:
        with self._lock:
            self._gc(time.monotonic())
            job = self._jobs.get(stream_id)
            if job is None or job.owner != owner:
                return None
            return job

    def clear(self) -> None:
        with self._lock:
            self._jobs.clear()

    def cancel(self, stream_id: str, owner: int) -> bool | None:
        """True=새로 취소 · False=이미 취소됨 · None=없음/다른 세션."""
        job = self.get(stream_id, owner)
        if job is None:
            return None
        with job.cond:
            already = job.cancelled
            job.cancelled = True
            job.cond.notify_all()
        return not already

    @staticmethod
    def publish(job: StreamJob, event: dict[str, Any]) -> None:
        with job.cond:
            job.events.append(event)
            job.cond.notify_all()

    @staticmethod
    def finish(job: StreamJob) -> None:
        with job.cond:
            job.done = True
            job.cond.notify_all()


HUB = StreamHub()


def _json_default(value: Any) -> Any:
    """이벤트에 실리는 날짜·Enum·pydantic 모델을 JSON 값으로 바꾼다(확인 카드 created_at 등)."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "value"):
        return value.value
    return str(value)


def sse_line(event: dict[str, Any]) -> str:
    """SSE 한 이벤트. 이벤트 이름은 event 필드와 같게 쓰고, 본문은 JSON 한 줄."""
    name = str(event.get("event") or "message")
    body = json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=_json_default)
    return f"event: {name}\ndata: {body}\n\n"


def iter_sse(
    job: StreamJob, after: int = 0, *, poll_s: float = 0.03, max_wait_s: float | None = None
) -> Iterator[str]:
    """작업이 끝나고 남은 이벤트를 다 보낼 때까지 새 이벤트를 SSE 문자열로 내보낸다."""
    sent = max(0, after)
    waited = 0.0
    limit = STREAM_TTL_S if max_wait_s is None else max_wait_s
    while True:
        with job.cond:
            pending = job.events[sent:]
            done = job.done
        for ev in pending:
            yield sse_line(ev)
            sent += 1
        if done and not pending:
            return
        if waited >= limit:
            return
        time.sleep(poll_s)
        waited += poll_s


def _owner_of(store: Any) -> int:
    sid = getattr(store, "session_id", None)
    return hash(sid) if isinstance(sid, str) and sid else id(store)


owner_of = _owner_of


def start_stream(
    store: Any,
    provider: Any,
    settings: Any,
    *,
    message: str,
    channel: str = "voice",
    pass_id: str | None = None,
    hub: StreamHub | None = None,
) -> StreamJob:
    """작업을 만들고 백그라운드 스레드에서 응답·문장별 TTS를 이벤트로 쏟는다.

    message 검증(빈 값·길이)은 여기서 바로 ValueError로 알려 준다.
    """
    clean = (message or "").strip()
    if not clean:
        raise ValueError("메시지가 비어 있어요")
    max_chars = int(getattr(settings, "agent_chat_max_message_chars", 2000))
    if len(clean) > max_chars:
        raise ValueError(f"메시지는 {max_chars}자 이하여야 해요")
    use_hub = hub or HUB
    import secrets

    job = use_hub.create(f"st-{secrets.token_hex(8)}", _owner_of(store))
    thread = threading.Thread(
        target=_run,
        args=(use_hub, job, store, provider, settings),
        kwargs={"message": clean, "channel": channel, "pass_id": pass_id},
        name=f"voice-stream-{job.stream_id}",
        daemon=True,
    )
    thread.start()
    return job


def _run(
    hub: StreamHub,
    job: StreamJob,
    store: Any,
    provider: Any,
    settings: Any,
    *,
    message: str,
    channel: str,
    pass_id: str | None,
) -> None:
    try:
        _run_inner(
            hub,
            job,
            store,
            provider,
            settings,
            message=message,
            channel=channel,
            pass_id=pass_id,
        )
    except Exception:  # noqa: BLE001 — 스레드가 조용히 죽지 않게 오류 이벤트로 남긴다
        hub.publish(
            job,
            {"event": "error", "code": "stream_failed", "detail": "음성 응답을 만들지 못했어요"},
        )
    finally:
        hub.finish(job)


def _filler(
    hub: StreamHub, job: StreamJob, provider: Any, voice: str | None, answered: threading.Event
) -> None:
    """답이 늦을 때만 짧은 말을 먼저 들려준다. 답이 먼저 오면 아무 말도 하지 않는다."""
    if answered.wait(FILLER_AFTER_S):
        return
    line = FILLERS[int(job.stream_id[-2:], 16) % len(FILLERS)]
    try:
        speech = speak(provider, line, voice=voice, instructions=None, emotion="progress")
    except Exception:  # noqa: BLE001 — 덤으로 하는 말이라 실패해도 답은 그대로 간다
        return
    with job.cond:
        if job.cancelled or job.done or answered.is_set():
            return
        job.events.append(
            {
                "event": "audio",
                "index": -1,
                "filler": True,
                "spoken": to_spoken(line),
                "emotion": "progress",
                "content_type": speech.content_type,
                "provider": speech.provider,
                "duration_s": speech.duration_s,
                "audio_base64": base64.b64encode(speech.audio).decode("ascii"),
            }
        )
        job.cond.notify_all()


def _run_inner(
    hub: StreamHub,
    job: StreamJob,
    store: Any,
    provider: Any,
    settings: Any,
    *,
    message: str,
    channel: str,
    pass_id: str | None,
) -> None:
    provider_name = getattr(provider, "name", "stub")
    server_audio = provider_name in SERVER_AUDIO
    expressive = server_audio and bool(getattr(provider, "supports_emotion", False))
    hub.publish(
        job,
        {
            "event": "start",
            "stream_id": job.stream_id,
            "contract_version": "voice-chat-stream-v1",
            "channel": channel,
            "provider": provider_name,
            "tts": server_audio,
            "max_chunks": MAX_STREAM_CHUNKS,
        },
    )
    answered = threading.Event()
    if expressive and channel == "voice":
        voice_now = prefs.current(store, settings)[1].get("voice")
        threading.Thread(
            target=_filler, args=(hub, job, provider, voice_now, answered), daemon=True
        ).start()
    try:
        try:
            resp = assistant.run_chat(
                store, message, channel=channel, pass_id=pass_id, settings=settings
            )
        finally:
            answered.set()
    except assistant.ChatBudgetExceeded as e:
        hub.publish(
            job,
            {
                "event": "error",
                "code": e.code,
                "detail": e.detail,
                "retryable": True,
                "retry_after_s": retry_after_from_window(kst_now(), e.window_start),
                "budget": e.budget,
            },
        )
        return
    except LookupError as e:
        hub.publish(job, {"event": "error", "code": "not_found", "detail": str(e), "status": 404})
        return
    except ValueError as e:
        hub.publish(
            job,
            {"event": "error", "code": "invalid_message", "detail": str(e), "status": 422},
        )
        return

    _, cur = prefs.current(store, settings)
    privacy = str(cur.get("privacy") or "summary")
    reply_full = str(resp.get("reply") or "")
    reply = filter_for_speech(reply_full, privacy)
    if len(reply) > MAX_STREAM_CHARS:
        reply = reply[:MAX_STREAM_CHARS].rstrip() + "…"
    chunks, truncated = split_sentences(reply)
    if expressive:
        chunks = front_load(join_short(chunks))
    guarded = bool(resp.get("pending_confirmation") or resp.get("blocked"))

    voice_id = None
    instructions = None
    style = "careful" if (resp.get("pending_confirmation") or resp.get("blocked")) else "calm"
    if server_audio:
        try:
            voice_id = cur.get("voice")
            instructions = prefs.style_instructions(style)
        except ValueError:
            instructions = None

    audio_count = 0
    tts_failed = False
    for idx, chunk in enumerate(chunks):
        with job.cond:
            cancelled = job.cancelled
        if cancelled:
            break
        emotion = characters.emotion_for(chunk, context=f"{message} {reply}", guarded=guarded)
        hub.publish(
            job,
            {
                "event": "text",
                "index": idx,
                "text": chunk,
                "final": idx == len(chunks) - 1,
                "emotion": emotion,
                # 화면이 자기 목소리를 걸러 낼 때 쓴다(글은 12회, 소리는 열두 번)
                **({"spoken": to_spoken(chunk)} if expressive else {}),
            },
        )
        if not server_audio:
            continue
        try:
            speech = speak(
                provider, chunk, voice=voice_id, instructions=instructions, emotion=emotion
            )
            data = speech.audio
            if not data:
                raise ValueError("empty audio")
        except Exception:  # noqa: BLE001 — 한 문장 실패해도 나머지 글자는 계속 보낸다
            tts_failed = True
            continue
        with job.cond:
            cancelled = job.cancelled
        if cancelled:
            break
        hub.publish(
            job,
            {
                "event": "audio",
                "index": idx,
                "content_type": speech.content_type,
                "provider": speech.provider,
                "emotion": emotion,
                "duration_s": getattr(speech, "duration_s", 0.0),
                "audio_base64": base64.b64encode(data).decode("ascii"),
            },
        )
        audio_count += 1

    hub.publish(
        job,
        {
            "event": "done",
            "stream_id": job.stream_id,
            "reply": reply,
            "intent": resp.get("intent"),
            "channel": channel,
            "provider": provider_name,
            "tool_calls": resp.get("tool_calls") or [],
            "data": resp.get("data") or {},
            "goals": resp.get("goals") or [],
            "briefing": resp.get("briefing"),
            "pending_confirmation": resp.get("pending_confirmation"),
            "blocked": resp.get("blocked"),
            "llm": resp.get("llm"),
            "budget": resp.get("budget"),
            "privacy": privacy,
            "privacy_applied": reply != reply_full,
            "chunks": len(chunks),
            "audio_chunks": audio_count,
            "tts_failed": tts_failed,
            "tts": server_audio and not tts_failed,
            "truncated": truncated,
            "cancelled": job.cancelled,
            "generated_at": kst_now().astimezone().isoformat(),
        },
    )


def generate_sync(
    hub: StreamHub,
    store: Any,
    provider: Any,
    settings: Any,
    *,
    message: str,
    channel: str,
    pass_id: str | None,
) -> Iterator[str]:
    """테스트·스크립트용: 작업을 만들고 SSE 문자열을 끝까지 내보낸다."""
    job = start_stream(
        store, provider, settings, message=message, channel=channel, pass_id=pass_id, hub=hub
    )
    yield from iter_sse(job)


def parse_sse(text: str) -> list[dict[str, Any]]:
    """SSE 본문 → 이벤트 dict 목록 (테스트·측정 하네스용)."""
    out: list[dict[str, Any]] = []
    data_lines: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line == "" and data_lines:
            try:
                out.append(json.loads("\n".join(data_lines)))
            except ValueError:
                pass
            data_lines = []
    if data_lines:
        try:
            out.append(json.loads("\n".join(data_lines)))
        except ValueError:
            pass
    return out


def iso_now() -> datetime:
    return kst_now()

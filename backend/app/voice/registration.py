"""음성 등록 (F11-05) — 내 목소리 등록 신청·동의 기록·샘플 메타/형식 검증·철회/삭제.

중요한 경계:
- 지금은 **신청과 동의 기록, 샘플 형식·메타 검증까지만** 한다.
- 실제 음성 복제·합성 모델 추론(``voice-model-v1`` 등)은 법무 확인 전이라 **연결하지 않는다**.
  등록 상태는 정직하게 ``external_pending``이고 ``synthesis_ready=False``다.
  어떤 모델도 부르지 않는다.
- 원본 녹음 파일은 저장하지 않는다(형식·길이·크기·해시 메타만).
- 동의·등록 정보는 사용자 세션 저장소(``voice_registration`` 문서)에만 두고, 계정 삭제
  (``DELETE /api/account``)나 게스트 세션 종료 때 저장소와 함께 지워진다.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.approval.store import now
from app.voice import audio

KIND = "voice_registration"
CONSENT_VERSION = "voice-registration-2026-12-23"
STATUS_EXTERNAL_PENDING = "external_pending"
MAX_REGISTRATIONS = 5
LEGAL_REVIEW_NOTE = "법무 확인 전이라 실제 음성 복제·합성 모델은 부르지 않았어요"
CONSENT_NOTICE = (
    "내가 직접 녹음한 목소리를 떼돈 음성 등록에 쓸 수 있게 동의해요. "
    "지금은 법무 확인 전이라 실제 음성 복제·합성에는 쓰지 않고, 동의 기록과 샘플 정보만 보관해요. "
    "원본 녹음 파일은 저장하지 않아요. 언제든 철회·삭제할 수 있고, 계정을 지우면 함께 지워져요."
)
CONSENT_PURPOSE = "내 목소리로 떼돈이 읽어 주기 (음성 등록)"
CONSENT_SCOPE = "voice_clone_for_tts"


class VoiceRegistrationError(Exception):
    """음성 등록 거절 (HTTP 코드 + 화면 분기용 code + detail)."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


@dataclass(frozen=True)
class ConsentNotice:
    version: str
    notice: str
    notice_sha256: str
    purpose: str
    scope: str


def consent_notice() -> ConsentNotice:
    return ConsentNotice(
        version=CONSENT_VERSION,
        notice=CONSENT_NOTICE,
        notice_sha256=hashlib.sha256(CONSENT_NOTICE.encode("utf-8")).hexdigest(),
        purpose=CONSENT_PURPOSE,
        scope=CONSENT_SCOPE,
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def list_registrations(store) -> list[dict[str, Any]]:
    """이 저장소(사용자)의 음성 등록 목록. 오래된 순."""
    rows = [dict(body) for _id, _v, body in store.list_docs(KIND)]
    rows.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("registration_id") or "")))
    return rows


def get_registration(store, registration_id: str) -> dict[str, Any] | None:
    hit = store.get_doc(KIND, (registration_id or "")[:80])
    return dict(hit[1]) if hit is not None else None


def count_registrations(store) -> int:
    return len(list_registrations(store))


def create_registration(
    store,
    *,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    consent: bool,
    settings: Any,
    max_bytes: int | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """음성 등록을 신청한다. 동의가 없으면 거절하고, 샘플은 형식·크기·매직 바이트를 검증한다.

    실제 복제·합성 모델은 부르지 않는다(``external_pending``).
    """
    if consent is not True:
        raise VoiceRegistrationError(
            422,
            "consent_required",
            "내 목소리 등록은 직접 녹음한 목소리라는 동의를 받은 뒤에만 신청할 수 있어요",
        )
    limit = (
        int(max_bytes)
        if max_bytes is not None
        else int(getattr(settings, "voice_max_upload_bytes", 10 * 1024 * 1024))
    )
    try:
        clean_name, mime, family = audio.validate_upload(filename, content_type, data, limit)
    except audio.AudioRejected as e:
        raise VoiceRegistrationError(e.status, e.code, e.detail) from e
    duration = audio.wav_duration_s(data) if family == "wav" else None
    if duration is None:
        duration = audio.estimate_duration_s(data, family, "")
    warnings: list[str] = []
    if duration < 1.0:
        warnings.append("녹음이 1초보다 짧아요. 조금 더 길게 녹음하면 확인에 도움이 돼요")
    moment = now_dt or now()
    at = moment.isoformat()
    notice = consent_notice()
    with store.lock:
        existing = list_registrations(store)
        if len(existing) >= MAX_REGISTRATIONS:
            raise VoiceRegistrationError(
                409,
                "too_many_registrations",
                f"음성 등록은 최대 {MAX_REGISTRATIONS}개까지예요. "
                "쓰지 않는 등록을 먼저 지워 주세요",
            )
        registration_id = "vr-" + secrets.token_urlsafe(10)
        doc: dict[str, Any] = {
            "registration_id": registration_id,
            "status": STATUS_EXTERNAL_PENDING,
            "created_at": at,
            "updated_at": at,
            "consent": {
                "given": True,
                "version": notice.version,
                "agreed_at": at,
                "purpose": notice.purpose,
                "scope": notice.scope,
                "withdrawable": True,
                "notice": notice.notice,
                "notice_sha256": notice.notice_sha256,
            },
            "sample": {
                "filename": str(clean_name)[:120],
                "content_type": mime,
                "format": family,
                "size_bytes": len(data),
                "duration_s": round(float(duration), 2),
                "sha256": _sha256(data),
                "stored": False,
                "note": "원본 녹음 파일은 저장하지 않고 형식·길이·해시만 보관해요",
            },
            "validation": {"format": family, "accepted": True, "warnings": warnings},
            "external_processing": {
                "model": None,
                "invoked": False,
                "reason": "legal_review_pending",
                "note": LEGAL_REVIEW_NOTE,
            },
            "synthesis_ready": False,
            "note": "등록 신청과 동의만 접수했어요. 실제 음성 복제·합성은 법무 확인 뒤에 연결돼요.",
        }
        store.put_doc(KIND, registration_id, doc)
    return doc


def revoke_registration(
    store, registration_id: str, *, now_dt: datetime | None = None
) -> dict[str, Any] | None:
    """등록을 철회·삭제한다. 메타만 보관하므로 문서를 지우면 남는 사본이 없다."""
    rid = (registration_id or "")[:80]
    moment = now_dt or now()
    with store.lock:
        hit = store.get_doc(KIND, rid)
        if hit is None:
            return None
        store.delete_doc(KIND, rid)
    return {
        "registration_id": rid,
        "deleted": True,
        "revoked_at": moment.isoformat(),
        "note": "음성 등록과 동의 기록을 지웠어요. 원본 녹음 파일은 저장한 적이 없어요.",
    }


def purge_all(store) -> int:
    """이 저장소의 음성 등록을 전부 지운다. 지운 개수를 돌려준다."""
    with store.lock:
        rows = [doc_id for doc_id, _v, _b in store.list_docs(KIND)]
        for doc_id in rows:
            store.delete_doc(KIND, doc_id)
    return len(rows)


__all__ = [
    "CONSENT_NOTICE",
    "CONSENT_PURPOSE",
    "CONSENT_SCOPE",
    "CONSENT_VERSION",
    "KIND",
    "LEGAL_REVIEW_NOTE",
    "MAX_REGISTRATIONS",
    "STATUS_EXTERNAL_PENDING",
    "ConsentNotice",
    "VoiceRegistrationError",
    "consent_notice",
    "count_registrations",
    "create_registration",
    "get_registration",
    "list_registrations",
    "purge_all",
    "revoke_registration",
]

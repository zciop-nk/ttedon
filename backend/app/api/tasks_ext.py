"""장기 업무 확장 API — 음성 위임 확인 카드 저장(F11-06) · 전화 업무 동의·감사 로그(E12).

- GET  /api/agent/confirmations/{confirmation_id}         확인 카드 조회
- POST /api/agent/confirmations/{confirmation_id}/confirm 확인 카드 → 맡긴 일 저장(멱등)
- GET  /api/delegated-tasks                              저장된 맡긴 일 목록
- POST /api/phone-consents                               전화 업무 동의 + 요약 감사 로그(발신 없음)
- GET  /api/phone-consents                               동의 기록 목록 + 감사 체인 검증
- DELETE /api/phone-consents/{consent_id}               동의 철회(사유 선택 · 멱등 · 발신 없음)
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.tasks import delegation as deleg

from .deps import Store

router = APIRouter(prefix="/api", tags=["tasks-ext"])


def _err(e: deleg.DelegationError) -> JSONResponse:
    return JSONResponse({"error": e.code, "detail": e.detail}, status_code=e.status)


@router.get("/agent/confirmations/{confirmation_id}")
def get_confirmation(confirmation_id: str, store: Store):
    card = deleg.get_confirmation(store, confirmation_id)
    if card is None:
        return JSONResponse(
            {"error": "confirmation_not_found", "detail": "확인 카드를 찾을 수 없어요"},
            status_code=404,
        )
    return card


@router.post("/agent/confirmations/{confirmation_id}/confirm")
def confirm_card(confirmation_id: str, store: Store):
    """음성 위임 확인 카드 → 맡긴 일 저장. 두 번 눌러도 1건."""
    try:
        out = deleg.confirm_card(store, confirmation_id)
    except deleg.DelegationError as e:
        return _err(e)
    return JSONResponse(out, status_code=200 if out.get("duplicate") else 201)


@router.get("/delegated-tasks")
def list_delegated_tasks(store: Store):
    return deleg.list_delegated_tasks(store)


class PhoneConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1000)
    consent_given: bool
    target_label: str | None = Field(default=None, max_length=80)


@router.post("/phone-consents", status_code=201)
def create_phone_consent(body: PhoneConsentIn, store: Store):
    """전화 발신 전 동의와 요약을 감사 로그에 기록한다. 동의 없으면 422. 실제 발신 없음."""
    try:
        return deleg.record_phone_consent(
            store,
            purpose=body.purpose,
            summary=body.summary,
            consent_given=body.consent_given,
            target_label=body.target_label,
        )
    except deleg.DelegationError as e:
        return _err(e)


@router.get("/phone-consents")
def list_phone_consents(store: Store):
    out = deleg.verify_audit_chain(store)
    return {
        "count": out["count"],
        "active_count": out["active_count"],
        "revoked_count": out["revoked_count"],
        "audit_chain_valid": out["valid"],
        "head_hash": out["head_hash"],
        "consents": out["items"],
        "note": "동의·요약 기록만 있으며 실제 전화 발신 기록은 없어요",
    }


@router.delete("/phone-consents/{consent_id}")
def revoke_phone_consent(consent_id: str, store: Store, reason: str | None = None):
    """전화 업무 동의를 철회한다. 두 번째 철회도 같은 결과를 돌려준다(멱등). 실제 발신 없음."""
    try:
        return deleg.revoke_phone_consent(store, consent_id, reason=reason)
    except deleg.DelegationError as e:
        return _err(e)

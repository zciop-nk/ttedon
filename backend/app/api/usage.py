"""비용 가드 사용량 요약 API.

- ``GET /api/usage/summary``: 지금 세션(본인)의 오늘 사용량과 서비스 전체 하루 한도.
- ``X-Admin-Token`` 헤더가 ``USAGE_ADMIN_TOKEN``과 같으면 전체 계정의 오늘 카운터도 함께 본다.
  토큰이 비어 있으면 관리자 조회는 항상 403이다.
- 사용자 카운터는 세션 저장소의 ``usage_counter`` 문서(하루 1개)에 영속 저장한다.
  응답에는 이메일·이름·쿠키 원문을 넣지 않는다(게스트는 해시 앞 12자만).
"""

from __future__ import annotations

import secrets
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.session import COOKIE, token_hash
from app.usage.service_budget import (
    SERVICE_BUDGET,
    USAGE_KINDS,
    _day_key,
    budget_subject,
    user_usage,
)

from .deps import NO_SESSION

router = APIRouter(prefix="/api", tags=["usage"])


def _user_limits(settings: Any) -> dict[str, int]:
    """사용자별 하루 한도(현재 계약상 OCR만 사용자 일일 한도가 있다)."""
    return {"ocr_calls": int(getattr(settings, "ocr_daily_call_limit", 20))}


def _total(counts: dict[str, int]) -> int:
    return sum(int(v or 0) for v in counts.values())


def _account_subject(session_id: str, user_id: str | None) -> str:
    if user_id:
        return user_id
    return f"guest-{token_hash(session_id)[:12]}"


@router.get("/usage/summary")
def usage_summary(
    request: Request,
    day: date | None = None,
):
    settings = get_settings()
    reg = request.app.state.sessions
    store = reg.get(request.cookies.get(COOKIE))
    admin_header = request.headers.get("x-admin-token")
    is_admin = False
    if admin_header is not None:
        configured = str(getattr(settings, "usage_admin_token", "") or "")
        if not configured or not secrets.compare_digest(admin_header, configured):
            return JSONResponse(
                {"error": "invalid_admin_token", "detail": "관리자 토큰이 올바르지 않아요"},
                status_code=403,
            )
        is_admin = True
    if store is None and not is_admin:
        raise HTTPException(401, NO_SESSION)

    day_key = _day_key(day)
    limits = _user_limits(settings)
    service = SERVICE_BUDGET.snapshot(settings=settings)
    out: dict[str, Any] = {
        "day": day_key,
        "scope": "admin" if is_admin else "self",
        "service": {
            "day": service.get("day"),
            "month": service.get("month"),
            "used": service.get("used") or {},
            "limits": service.get("limits") or {},
            "month_used": service.get("month_used") or {},
            "monthly_limits": service.get("monthly_limits") or {},
            "backend": service.get("backend"),
            "note": "서비스 전체 하루·월간 한도(공유 저장소 기준). 사용자별 카운터와 따로 집계예요",
        },
        "separation_note": "서비스 전체 한도와 내 사용량은 합치지 않아요",
    }

    if store is not None:
        user = reg.user_for_session(request.cookies.get(COOKIE))
        self_usage = user_usage(store, day=day_key, limits=limits)
        out["user"] = {
            **self_usage,
            "kind": "account" if user is not None else "guest",
            "user_id": user.user_id if user is not None else None,
            "llm_budget": SERVICE_BUDGET.user_snapshot(
                budget_subject(
                    user_id=user.user_id if user is not None else None,
                    session_id=request.cookies.get(COOKIE),
                )
            ),
        }
    else:
        out["user"] = None

    if is_admin:
        accounts: list[dict[str, Any]] = []
        totals: dict[str, int] = {kind: 0 for kind in USAGE_KINDS}
        for sid, uid, usage_store in reg.list_usage_stores():
            usage = user_usage(usage_store, day=day_key, limits=limits)
            counts = usage["counts"]
            if _total(counts) == 0:
                continue
            for kind, value in counts.items():
                totals[kind] = totals.get(kind, 0) + int(value or 0)
            accounts.append(
                {
                    "subject_id": _account_subject(sid, uid),
                    "account": uid is not None,
                    "day": usage["day"],
                    "counts": counts,
                    "updated_at": usage["updated_at"],
                }
            )
        accounts.sort(key=lambda a: a["subject_id"])
        out["admin"] = {
            "account_count": len(accounts),
            "accounts": accounts,
            "totals": totals,
            "note": "관리자 토큰으로 조회한 계정별 집계(이메일·이름·쿠키 원문 없음)",
        }
    return out

"""사업자 상태 조회 API.

- POST /api/bizstatus/scan — 공지 없이 사업자 상태 조회로 잠수 폐업·휴업을 먼저 감지한다.
  요청 본문(선택): {"as_of": "2026-12-18", "pass_id": "pass-a"}
  - as_of: 판단 기준 날짜. 비우면 오늘(KST)
  - pass_id: 비우면 세션의 모든 이용권
  응답: {"as_of", "checked", "created", "results": [...]}
- GET /api/passes/{pass_id}/business-status — 이용권 상세·양도 화면의 사업자 상태 배지 (F07-06).
  상태 조회만 하고 사건·알림을 만들지 않는다(scan과 분리, 읽기 전용).
"""

from datetime import date

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from app.approval.store import now
from app.bizstatus.judge import judge_status
from app.bizstatus.lookup import get_provider
from app.bizstatus.scan import scan_business_status

from .deps import Store

router = APIRouter(prefix="/api", tags=["bizstatus"])


STATUS_LABEL = {
    "active": "정상 영업",
    "suspended": "휴업",
    "closed": "폐업",
    "unregistered": "국세청에 없는 번호",
}


def mask_biz_reg_no(no: str | None) -> str | None:
    """배지 응답에는 사업자번호 전체를 다시 띄우지 않는다 (가운데 가림)."""
    if not no:
        return None
    digits = "".join(ch for ch in str(no) if ch.isdigit())
    if len(digits) != 10:
        return None
    return f"{digits[:3]}-**-***{digits[-2:]}"


class ScanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of: date | None = None
    pass_id: str | None = None


@router.post("/bizstatus/scan")
def scan_business_status_endpoint(request: Request, store: Store, body: ScanIn | None = None):
    provider = getattr(request.app.state, "status_provider", None) or get_provider()
    as_of = body.as_of if body is not None and body.as_of is not None else None
    if as_of is None:
        as_of = getattr(request.app.state, "status_as_of", None)
    pass_id = body.pass_id if body is not None else None
    try:
        return scan_business_status(store, provider, as_of=as_of, pass_id=pass_id)
    except KeyError:
        raise HTTPException(404, f"이용권 없음: {pass_id}") from None


@router.get("/passes/{pass_id}/business-status")
def pass_business_status(pass_id: str, request: Request, store: Store, as_of: date | None = None):
    """이용권 상세·양도 화면에 보여 줄 사업자 상태 배지 (F07-06).

    조회기는 국세청 키가 없으면 가짜 명부를 쓴다(source=fake, live_lookup=false).
    상태 조회만 하고 사건·알림은 만들지 않는다. 이용권에 사업자번호가 없으면
    지어내지 않고 status=None, label='사업자등록번호 없음'을 돌려준다.
    """
    p = store.get_pass(pass_id)
    if p is None:
        raise HTTPException(404, f"이용권 없음: {pass_id}")
    day = as_of or getattr(request.app.state, "status_as_of", None) or now().date()
    name = f"{p.business.name} {p.business.branch or ''}".strip()
    base = {
        "pass_id": p.pass_id,
        "business_name": name,
        "as_of": day.isoformat(),
        "biz_reg_no_masked": mask_biz_reg_no(p.business.biz_reg_no),
    }
    if not p.business.biz_reg_no:
        return {
            **base,
            "checked": False,
            "lookup_ok": False,
            "status": None,
            "label": "사업자등록번호 없음",
            "closed_on": None,
            "source": None,
            "live_lookup": False,
            "verdict": None,
            "message": "사업자등록번호를 적으면 영업 상태를 확인할 수 있어요",
        }
    provider = getattr(request.app.state, "status_provider", None) or get_provider()
    lookup = provider.lookup(p.business.biz_reg_no)
    verdict = judge_status(lookup, None, day)
    status_val = lookup.status.value if lookup.status is not None else None
    label = STATUS_LABEL.get(status_val or "", "확인하지 못했어요")
    if lookup.source == "fake":  # 실제 조회가 아니므로 국세청 이름으로 말하지 않는다
        if not lookup.ok or status_val == "unregistered":
            label = "확인하지 못했어요"
            message = "아직 실제 조회를 하지 못했어요. 영업 여부는 국세청에서 확인해 주세요."
        else:
            message = (
                f"연습용 명부에는 '{label}'으로 나와요. 실제 영업 여부는 국세청에서 확인해 주세요."
            )
    elif not lookup.ok:
        message = "국세청 조회가 안 돼요. 잠시 뒤 다시 볼게요."
    elif lookup.status is not None and lookup.status.value == "active":
        message = "국세청 기준으로 정상 영업 중이에요. 실제 운영은 센터에 다시 확인해 주세요."
    else:
        message = verdict.message
    return {
        **base,
        "checked": True,
        "lookup_ok": lookup.ok,
        "status": status_val,
        "label": label,
        "closed_on": lookup.closed_on.isoformat() if lookup.closed_on else None,
        "source": lookup.source,
        "live_lookup": lookup.source not in (None, "fake"),
        "verdict": {
            "decision": verdict.decision.value if verdict.decision is not None else None,
            "reason": verdict.reason.value if verdict.reason is not None else None,
            "message": verdict.message,
        },
        "message": message,
        "error": lookup.error,
    }

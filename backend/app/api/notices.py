"""POST /api/notices — 공지를 받아 사건을 만들고, 처리는 뒤에서 (진행 단계는 SSE로)."""

from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel

from app.approval.store import new_id, now
from app.config import get_settings
from app.graph import notice_graph
from app.schemas import Notice, NoticeChannel, SourceTrust

from .deps import Store

router = APIRouter(prefix="/api", tags=["notices"])


class NoticeIn(BaseModel):
    pass_id: str  # 누구의 이용권에 대해 판단할지 (데모: 화면에서 고른 사용자)
    body: str
    channel: NoticeChannel = NoticeChannel.MANUAL
    business_id: str | None = None  # 없으면 그 이용권의 업체로 본다
    branch_text: str | None = None
    corrects_notice_id: str | None = None
    received_at: datetime | None = None
    # 출처 미지정 수동 입력은 미검증으로 처리한다. 문자 채널 기본값은 SMS.
    source_trust: SourceTrust | None = None


class NoticeAccepted(BaseModel):
    notice_id: str
    case_id: str
    case_url: str
    stream_url: str


@router.post("/notices", status_code=202, response_model=NoticeAccepted)
def post_notice(
    data: NoticeIn,
    background: BackgroundTasks,
    request: Request,
    store: Store,
) -> NoticeAccepted:
    with store.lock:
        p = store.get_pass(data.pass_id)
        if p is None:
            raise HTTPException(404, f"이용권 없음: {data.pass_id}")
        if (
            data.corrects_notice_id is not None
            and store.prior_notice_case_id(data.pass_id, data.corrects_notice_id) is None
        ):
            # 다른 세션·이용권 여부를 노출하지 않고, 접수와 무효화 전에 차단한다.
            # 원본 그래프가 아직 끝나지 않았어도(접수만 됐어도) 같은 이용권의 정정은 받는다.
            raise HTTPException(404, "이 이용권에서 정정할 원래 공지를 찾지 못했어요.")
        trust = data.source_trust
        if get_settings().production_mode or (
            data.channel is NoticeChannel.MANUAL and data.source_trust is None
        ):
            # A pasted message cannot authenticate its own origin. In production every
            # notice on this public route is client-submitted, whatever channel it claims
            # (group_chat/sms/email/replay/status_lookup): verified sources come only from
            # server-side paths (Gmail connector, business status scan).
            trust = SourceTrust.COMMUNITY
        notice = Notice(
            notice_id=new_id("notice"),
            business_id=data.business_id or p.business.business_id,
            branch_text=data.branch_text,
            channel=data.channel,
            received_at=data.received_at or now(),
            body=data.body,
            corrects_notice_id=data.corrects_notice_id,
            source_trust=trust
            or (SourceTrust.SMS if data.channel is NoticeChannel.SMS else SourceTrust.OFFICIAL),
        )
        case_id = store.accept_notice(notice, data.pass_id)
    background.add_task(
        notice_graph.run,
        store,
        case_id,
        notice.notice_id,
        data.pass_id,
        request.app.state.step_delay,
        getattr(request.app.state, "classifier", None),
        getattr(request.app.state, "writer", None),  # main.py: 키가 있으면 AI, 없으면 규칙 문장
        getattr(request.app.state, "evidence", None),  # main.py: 근거 검색·인용 검증
        getattr(request.app.state, "personal_model", None),  # main.py: #20 Personal 판단 보조
        status_provider=getattr(request.app.state, "status_provider", None),
        today=getattr(request.app.state, "status_as_of", None),
        main_model=getattr(request.app.state, "main_model", None),  # Deep Agents 교차 검토
    )
    return NoticeAccepted(
        notice_id=notice.notice_id,
        case_id=case_id,
        case_url=f"/api/cases/{case_id}",
        stream_url=f"/api/cases/{case_id}/stream",
    )

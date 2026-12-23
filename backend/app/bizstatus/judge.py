"""조회 결과 → 판정. 규칙만 쓴다 (LLM 없음). 규칙 표는 __init__.py 참고."""

from datetime import date

from app.schemas.common import Decision, ReasonCode, Schema

from .lookup import BizStatus, StatusLookup


class StatusVerdict(Schema):
    # None = 조회가 공지와 어긋나지 않음 → 공지 쪽 판단을 그대로 따른다 (조회가 덧붙일 말 없음)
    decision: Decision | None
    reason: ReasonCode | None
    message: str  # 화면·기록용 한 줄


class CombinedVerdict(Schema):
    """공지 판단 + 사업자 상태 조회를 합친 최종 판단 (judge_with_bizstatus)."""

    decision: Decision
    reason: ReasonCode | None = None  # 사업자 조회가 바꾼 이유. None이면 공지 쪽 이유를 쓴다
    message: str
    overridden: bool  # True면 조회 결과가 공지 기반 판단을 바꿨다
    status_decision: Decision | None = None  # 조회만으로 나온 판단 (검증·기록용)
    status_reason: ReasonCode | None = None


def judge_status(lookup: StatusLookup, notice_end_on: date | None, as_of: date) -> StatusVerdict:
    """notice_end_on: 운영 종료 공지의 종료일. 공지가 없으면 None. as_of: 판단 기준 날짜."""
    if not lookup.ok or lookup.status is None:
        return StatusVerdict(
            decision=Decision.HOLD,
            reason=ReasonCode.EXECUTION_FAILED,
            message=(
                "사업자 상태를 조회하지 못했어요. 잠시 뒤 다시 볼게요."
                if lookup.source == "fake"
                else "국세청 조회가 안 돼요. 잠시 뒤 다시 볼게요."
            ),
        )
    s = lookup.status
    if s is BizStatus.UNREGISTERED:
        return StatusVerdict(
            decision=Decision.HOLD,
            reason=ReasonCode.IMPACT_UNKNOWN,
            message=(
                "사업자 상태를 아직 실제로 조회하지 못했어요. 국세청에서 확인해 주세요."
                if lookup.source == "fake"
                else "국세청에 없는 번호예요. 번호를 다시 볼까요?"
            ),
        )

    if notice_end_on is None:  # 공지 없이 조회만 한 경우
        if s is BizStatus.CLOSED:
            when = f" ({lookup.closed_on:%m/%d} 폐업)" if lookup.closed_on else ""
            return StatusVerdict(
                decision=Decision.ACTION,
                reason=ReasonCode.STATUS_CLOSED_NO_NOTICE,
                message=f"공지 없이 폐업한 걸로 나와요{when}. 먼저 알려 드려요.",
            )
        if s is BizStatus.ACTIVE:
            return StatusVerdict(
                decision=Decision.SILENT,
                reason=ReasonCode.NO_IMPACT,
                message="정상 영업 중이에요.",
            )
        return StatusVerdict(  # 휴업
            decision=Decision.HOLD,
            reason=ReasonCode.IMPACT_UNKNOWN,
            message="휴업 중으로 나와요. 센터에 물어볼까요?",
        )

    # 운영 종료 공지가 있는 경우: 조회는 공지와 맞는지만 본다
    if s is BizStatus.ACTIVE and as_of > notice_end_on:
        return StatusVerdict(
            decision=Decision.HOLD,
            reason=ReasonCode.STATUS_CONFLICT,
            message="끝난다던 날이 지났는데 아직 영업 중이에요. 확인해 봐요.",
        )
    if s is BizStatus.SUSPENDED:
        return StatusVerdict(
            decision=Decision.HOLD,
            reason=ReasonCode.STATUS_CONFLICT,
            message="종료 공지와 달리 휴업으로 나와요. 확인해 봐요.",
        )
    return StatusVerdict(decision=None, reason=None, message="공지랑 같아요.")


def judge_with_bizstatus(
    notice_decision: Decision,
    notice_end_on: date | None,
    lookup: StatusLookup,
    as_of: date,
) -> CombinedVerdict:
    """공지 판단 위에 사업자 상태 조회 규칙을 얹는다 (그래프·API 공용).

    - 조회가 공지와 맞으면(decision None) 공지 판단 그대로
    - 조회가 HOLD(공지와 어긋남·조회 실패·휴업·없는 번호)면 HOLD로 올린다
    - 조회가 SILENT(정상 영업)여도 공지가 말한 ACTION/HOLD를 낮추지 않는다
      (종료 공지가 있는데 '아직 영업 중'이라는 이유만으로 조용히 넘기면 안 됨)
    - 조회가 ACTION(공지 없이 폐업)이고 공지도 이미 ACTION이면 공지 경로의 요청서를 그대로
      만들도록 판단을 바꾸지 않는다
    """
    v = judge_status(lookup, notice_end_on, as_of)
    if v.decision is None:
        return CombinedVerdict(
            decision=notice_decision,
            message=v.message,
            overridden=False,
            status_decision=None,
            status_reason=None,
        )
    if v.decision is Decision.HOLD:
        return CombinedVerdict(
            decision=Decision.HOLD,
            reason=v.reason,
            message=v.message,
            overridden=True,
            status_decision=v.decision,
            status_reason=v.reason,
        )
    if v.decision is Decision.ACTION:
        if notice_decision is Decision.ACTION:
            return CombinedVerdict(
                decision=notice_decision,
                message=v.message,
                overridden=False,
                status_decision=v.decision,
                status_reason=v.reason,
            )
        return CombinedVerdict(
            decision=Decision.ACTION,
            reason=v.reason,
            message=v.message,
            overridden=True,
            status_decision=v.decision,
            status_reason=v.reason,
        )
    # SILENT: 공지 판단을 조회만으로 낮추지 않는다
    return CombinedVerdict(
        decision=notice_decision,
        message=v.message,
        overridden=False,
        status_decision=v.decision,
        status_reason=v.reason,
    )

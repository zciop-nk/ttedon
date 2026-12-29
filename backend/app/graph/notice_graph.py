"""공지 판단 그래프 (LangGraph) — S01 흐름. 12/17 가짜 파이프라인을 대체.

노드: 사전 확인 → 분류(LLM, 키 없으면 규칙) → 기준 공지 갱신 → 종류별 분기 → 계약 확인
      → 근거 검색(데이터 파트 연결 전) → 검증·요청서 → 끝
각 노드가 판정을 내리면 state["done"]으로 바로 끝난다. 판정 자체는 코드 규칙이다
(모델은 공지 종류만 읽는다). LangSmith 추적이 켜져 있으면 그래프·분류 호출이 Run으로 남는다.

종류별 판단 (PM 기대값 v1.4, PR #35 리뷰):
- 종료: 남은 금액 요청서 (카드사·센터 등, app/verify/routes.plan_routes)
- 승계 (S03 정정 포함): 승계 업체에 '같은 조건 이용·환급 선택' 확인 요청서 1건만.
  카드사·환급 요청서는 만들지 않는다. 근거는 내 계약서의 양도·승계 조항
- 휴업 (S09): 본문으로 영향을 읽는다 (classify.suspension_impact)
  영향 확정(예약 취소·기한 단축) → ACTION, 센터에 '남은 횟수 유지' 확인 요청서 1건
  (근거: 계약서 휴업 조항)
  영향 모름 → HOLD 확인 질문 / 영향 없음 → SILENT
  영향 언급 없음 → 횟수제면 SILENT, 이용 기한이 있으면 HOLD (기한이 줄 수 있음)

정정·순서 규칙 (S03, 리뷰 004):
- "관련 공지" = 종료·승계 공지, 영향이 확정된 휴업 공지, 또는 정정 공지(corrects_notice_id)
  그 밖의 휴업·기타·소문은 관련 공지가 아니다
- 관련 공지만 이용권의 기준 공지(relevant_notice_of)를 바꾸고, 그때 대기 중 요청서를 무효로 한다
- 기준 공지는 접수 순서(seq)로만 앞으로 간다. 늦게 끝난 옛 공지가 새 공지를 덮지 않는다
- 요청서를 저장하기 직전에 내 공지가 아직 기준 공지인지 다시 본다. 아니면 요청서를 만들지 않는다
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from app.approval import snapshot
from app.approval.info import split_missing
from app.approval.store import KST, InMemoryStore, SessionClosed, new_id, now
from app.bizstatus.judge import judge_with_bizstatus
from app.passes.cooldown import active_decline
from app.schemas import (
    Case,
    Decision,
    Draft,
    DraftStatus,
    ExcludedRoute,
    Notice,
    NoticeClassification,
    NoticeType,
    Pass,
    ProgressStep,
    ReasonCode,
    RecordKind,
    RequestWriterInput,
    Route,
    SourceTrust,
)
from app.schemas.cooldown import condition_from_notice_type
from app.verify.money import summarize
from app.verify.routes import plan_routes

from . import personal_step
from .classify import (
    ClassifiedBy,
    Classifier,
    SuspensionImpact,
    closure_hint,
    expiry_kept,
    expiry_shortened,
    explicit_dates,
    impact_signal,
    negated,
    rule_classifier,
    shortened_until,
    suspension_changes,
    suspension_conflicts,
    suspension_impact,
)
from .evidence import (
    EXPIRY_CLAUSE,
    MISSING_EVIDENCE,
    REFUND_CLAUSE,
    REFUND_SENTENCE,
    SUCCESSION_CLAUSE,
    SUSPENSION_CLAUSE,
    EvidenceFinder,
    RouteEvidence,
    contract_citations,
)
from .writer import DraftWriter, template_writer, write

S = ProgressStep
CLASSIFIED_BY_TEXT = {
    ClassifiedBy.AI: "AI",
    ClassifiedBy.RULES: "규칙 (AI 키 없음)",
    ClassifiedBy.RULES_FALLBACK: "규칙 (AI 분류 실패)",
}
log = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


# '점'으로 끝나지만 지점이 아닌 흔한 낱말. 불필요한 HOLD(확인 질문)를 줄이는 용도일 뿐,
# 목록에 없는 낱말이 와도 SILENT로 가지는 않는다 (본문 추정은 OTHER로 단정하지 않음).
_NOT_BRANCH = frozenset(
    "문제점 장점 단점 시점 관점 요점 중점 쟁점 허점 약점 강점 초점 정점 결점 기점 거점 원점 "
    "만점 종점 개선점 공통점 차이점 유의점 주의점 출발점 접점 지점 상점 매점 점 보완점 기준점 "
    "미비점 한계점 취약점 불편점 맹점 교차점 분기점 반환점 전환점 변곡점".split()
)
_PARTICLE = r"(?:은|는|이|가|의|에|에서|도|과|와|으로|로|을|를|입니다|이에요|만)?"
_BRANCH_WORD = re.compile(r"^([가-힣A-Za-z0-9]{1,8}?점)" + _PARTICLE + "$")
_PUNCT = ".,!?·()[]\"'“”‘’:;~"


class BranchMatch(StrEnum):
    MINE = "mine"  # 내 지점 공지 (또는 지점 언급 없음)
    OTHER = "other"  # 분명히 다른 지점: 명시 branch_text·business_id가 다를 때만 → SILENT
    UNCLEAR = "unclear"  # 본문에 다른 지점 같은 낱말이 있음 → HOLD (확인 질문)


def _branch_mentions(business_name: str, body: str) -> set[str]:
    """본문에서 'OO점'(+조사) 모양의 낱말을 띄어쓰기 단위로 뽑는다. 흔한 일반 낱말은 뺀다.

    업체명이 앞에 붙은 낱말(A필라테스강남점)은 업체명을 떼고 본다. 지점 이름은 낱말 전체가
    같아야 같은 지점이다 — '신연남점'은 '연남점'이 아니다 (12/17 팀 리뷰 반례).
    """
    name, found = _norm(business_name), set()
    for tok in body.split():
        tok = tok.strip(_PUNCT)
        if name and tok.startswith(name):
            tok = tok[len(name) :]
        m = _BRANCH_WORD.match(tok)
        if m and m.group(1) not in _NOT_BRANCH:
            found.add(m.group(1))
    return found


def _branch_match(p: Pass, n: Notice) -> BranchMatch:
    """공지가 내 지점 것인지.

    SILENT(OTHER)는 구조화된 근거(business_id, branch_text)가 다를 때만. 본문 글자만 보고
    다른 지점으로 단정하지 않는다 — 낱말 목록은 끝이 없어서 (리뷰 004 라운드 4, 사용자 결정).
    본문에 다른 지점 같은 낱말이 있으면 UNCLEAR → HOLD로 사용자에게 묻는다.
    """
    if n.business_id not in (None, p.business.business_id):
        return BranchMatch.OTHER
    mine = p.business.branch
    if not mine:
        return BranchMatch.MINE
    if n.branch_text:
        same = _norm(n.branch_text) == _norm(mine)
        return BranchMatch.MINE if same else BranchMatch.OTHER
    if _branch_mentions(p.business.name, n.body) - {_norm(mine)}:
        # 내 지점 말고 다른 지점 같은 낱말이 하나라도 있으면 확인 질문. 내 지점이 함께 적혀
        # 있어도 마찬가지 — "강남점 종료, 연남점 정상 운영"을 글자로는 가려낼 수 없다 (12/17)
        return BranchMatch.UNCLEAR
    return BranchMatch.MINE  # 내 지점만 적혀 있거나 지점 언급 없음


def _relevant(n: Notice, cls: NoticeClassification, impact: SuspensionImpact | None) -> bool:
    if n.corrects_notice_id is not None:
        return True
    if cls.notice_type == NoticeType.SUSPENSION:
        return impact == SuspensionImpact.AFFECTED  # 이용 조건이 바뀐 휴업만 (S09-B)
    return cls.notice_type in (NoticeType.CLOSURE, NoticeType.TRANSFER)


def _pass(store: InMemoryStore, pass_id: str) -> Pass:
    p = store.get_pass(pass_id)
    assert p is not None, pass_id  # 공지 접수 때 이용권을 확인한다 (api/notices.py)
    return p


def _notice(store: InMemoryStore, notice_id: str) -> Notice:
    n = store.get_notice(notice_id)
    assert n is not None, notice_id  # accept_notice로 저장된 뒤에 그래프가 돈다
    return n


def _invalidate_pending(store: InMemoryStore, pass_id: str, by_notice: str) -> str | None:
    """대기 중 요청서를 무효로 하고, 그 요청서들의 사건 ID를 돌려준다 (lock 안에서 호출)."""
    superseded = None
    for d in store.pending_drafts_for_pass(pass_id):
        d.status = DraftStatus.INVALIDATED
        store.save_draft(d)
        superseded = d.case_id
        store.record(
            RecordKind.INVALIDATED, f"{d.draft_id}: 새 공지({by_notice})로 무효", d.case_id
        )
    return superseded


@dataclass
class Deps:
    store: InMemoryStore
    delay: float
    classifier: Classifier
    writer: DraftWriter = template_writer
    evidence: EvidenceFinder | None = None  # 없으면 근거 검색 없이 (요청서는 승인 불가로 남음)
    personal_model: Any = None  # #20 Personal 판단 보조용 모델. 없으면 'Personal 미실행' 기록만
    status_provider: Any = None  # 사업자 상태 조회기 (app/bizstatus). 없으면 상태 조회를 건너뛴다
    today: date | None = None  # 판단 기준 날짜 (시험·재생용). 없으면 오늘 (KST)
    # Deep Agents 메인(app/agents/main_agent.py)용 모델. 없으면 검토를 건너뛰고 기록만 남긴다
    main_model: Any = None


class State(TypedDict, total=False):
    case_id: str
    notice_id: str
    pass_id: str
    unclear: bool  # 본문에 다른 지점 같은 낱말 → HOLD
    cls: NoticeClassification
    impact: SuspensionImpact | None  # 휴업 공지일 때만 (S09)
    changes: list[str]  # 휴업 공지에 확정으로 적힌 변경 ('예약 취소' 등)
    expiry: bool  # 공식 공지로 이용 기한이 줄어 남은 횟수에 영향이 확인됨 (정책 2)
    correction: list[ReasonCode]
    superseded: str | None
    evidence: RouteEvidence  # 경로마다 검증을 통과한 인용 (근거 검색을 했을 때만)
    confirmed_goal: str | None
    recommendation: str | None  # 확인된 목표에서만 나온 추천 (추정하지 않음)
    done: bool  # 판정이 나서 끝


NEWER = (ReasonCode.NEWER_NOTICE_EXISTS, "더 최근 공지가 있어 그 공지 기준으로 판단해요")


def _deps(config: RunnableConfig) -> Deps:
    return config["configurable"]["deps"]


async def _step(d: Deps, case_id: str, s: ProgressStep, detail: str = "") -> None:
    with d.store.lock:
        if d.store.closed:
            raise SessionClosed
        d.store.emit(case_id, s, detail)
    if d.delay:
        await asyncio.sleep(d.delay)


def _finish(
    d: Deps, st: State, decision: Decision, reasons: list[ReasonCode], summary: str, **extra
) -> State:
    case = Case(
        case_id=st["case_id"],
        pass_id=st["pass_id"],
        notice_id=st["notice_id"],
        decision=decision,
        reasons=reasons,
        summary=summary,
        created_at=now(),
        **extra,
    )
    with d.store.lock:
        d.store.save_case(case)
        d.store.record(RecordKind.DECIDED, f"{decision}: {summary}", case.case_id)
        d.store.set_run(case.case_id, "done")
        d.store.emit(case.case_id, S.CASE_DONE, decision.value)
    return {"done": True}


def _common(st: State) -> dict[str, Any]:
    return {
        "classification": st["cls"],
        "supersedes_case_id": st.get("superseded"),
        # 유효한 정정은 기존 카드를 새로 만들지 않고 갱신한다 (S03)
        "card_update": bool(st.get("correction")) and bool(st.get("superseded")),
    }


def _seen(store, pass_id: str, h: str) -> bool:
    """이미 처리한 공지인가 (S02).

    그 사건의 요청서가 모두 무효이고 이어받은 사건도 없으면(목표 변경 등) 중복으로 보지 않는다.
    같은 공지를 다시 받아 지금 목표·기록으로 새 요청서를 준비할 수 있게 한다.
    실행 실패로 끝난 사건(HOLD execution_failed, 처리 오류)도 중복이 아니다. 화면이 '다시 시도'를
    안내하므로 처음부터 다시 판단한다. 처리 중인 사건은 그대로 중복이다.
    """
    case_id = store.seen_case(pass_id, h)
    if case_id is None:
        return False
    case = store.get_case(case_id)
    if case is None:
        run = store.run_status(case_id)
        return run is None or run[0] != "error"
    if case.decision is Decision.HOLD and ReasonCode.EXECUTION_FAILED in case.reasons:
        return False
    if not case.draft_ids or store.successor_case(case_id) is not None:
        return True
    return any(d.status is not DraftStatus.INVALIDATED for d in store.drafts_of(case))


async def precheck(st: State, config: RunnableConfig) -> State:
    """AI 호출 없이 거르는 단계: 다른 지점, 같은 공지, 해결된 이용권, 다 쓴 이용권."""
    d, case_id, pass_id = _deps(config), st["case_id"], st["pass_id"]
    await _step(d, case_id, S.EVENT_RECEIVED)
    store = d.store
    with store.lock:
        p, n = _pass(store, pass_id), _notice(store, st["notice_id"])
        h = snapshot.notice_hash(n)
        store.record(RecordKind.NOTICE_RECEIVED, f"공지 {n.notice_id} 받음", case_id)
        branch = _branch_match(p, n)
        if branch is BranchMatch.OTHER:
            pre = (ReasonCode.OTHER_BRANCH, "내 지점 공지가 아니에요")
        elif _seen(store, pass_id, h):
            pre = (ReasonCode.DUPLICATE_NOTICE, "같은 공지를 다시 받았어요")
        elif p.is_settled():
            pre = (ReasonCode.ALREADY_RESOLVED, "이미 해결된 이용권이에요")
        elif p.usage.used_sessions is not None and (
            p.usage.used_sessions == p.contract.total_sessions
        ):
            pre = (ReasonCode.NO_REMAINING_SESSIONS, "남은 수업이 없어요")
        elif n.source_trust is SourceTrust.COMMUNITY:
            # 공식 근거 없이 커뮤니티 글만 있으면 판단하지 않고 보류한다 (알림 정책 N24).
            # 커뮤니티 전용 키로 중복을 막되 공식 공지는 별도로 처리한다.
            community_key = f"community:{h}"
            if store.seen_case(pass_id, community_key) is not None:
                pre = (ReasonCode.DUPLICATE_NOTICE, "같은 커뮤니티 글을 다시 받았어요")
            else:
                pre = None
                store.mark_seen(pass_id, community_key, case_id)
        else:
            pre = None
            store.mark_seen(pass_id, h, case_id)
    if pre:
        await _step(d, case_id, S.PRECHECK_DONE, "사전 확인에서 멈춤")
        return _finish(d, st, Decision.SILENT, [pre[0]], pre[1])
    if n.source_trust is SourceTrust.COMMUNITY:
        await _step(d, case_id, S.PRECHECK_DONE, "커뮤니티 글만 있어 보류")
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.MISSING_NOTICE_SOURCE],
            "공식 공지 없이 커뮤니티 글만 있어서 알리지 않고 보류했어요",
            checklist=[
                "센터의 공식 채널 공지나 공식 문자를 받아 주세요",
                "공식 공지가 확인되면 다시 판단할게요",
            ],
        )
    if branch is BranchMatch.UNCLEAR:
        # 요청서를 만들지 않고, 기존 대기 요청서도 무효화하지 않는다 (리뷰 004 라운드 3)
        await _step(d, case_id, S.PRECHECK_DONE, "어느 지점 공지인지 확인 필요")
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.BRANCH_UNCLEAR],
            "어느 지점 공지인지 확실하지 않아요",
            checklist=[f"이 공지가 {p.business.branch} 공지인지 확인해 주세요"],
        )
    await _step(d, case_id, S.PRECHECK_DONE)
    return {}


async def classify(st: State, config: RunnableConfig) -> State:
    """공지 종류 읽기. 모델은 분류만 하고 판정은 하지 않는다."""
    d = _deps(config)
    with d.store.lock:
        body = _notice(d.store, st["notice_id"]).body
    cls, by = await d.classifier(body)
    with d.store.lock:
        if d.store.closed:
            raise SessionClosed
        d.store.record(
            RecordKind.NOTICE_RECEIVED,
            f"공지 분류: {cls.notice_type} ({CLASSIFIED_BY_TEXT[by]})",
            st["case_id"],
        )
    # 종료·승계 부정문('폐업하지 않습니다')의 HOLD는 order에서 (#39: 정정이면 HOLD여도 무효화)
    # 휴업 영향은 모델이 아니라 본문 규칙으로 읽는다 (AI 분류여도 같음)
    if cls.notice_type == NoticeType.SUSPENSION:
        return {"cls": cls, "impact": suspension_impact(body), "changes": suspension_changes(body)}
    return {"cls": cls, "impact": None, "changes": []}


def _refund_update(d: Deps, st: State, n: Notice) -> State | None:
    """S08-B-new: 기존 종료 사건에서 센터 접수 조건만 바뀌면 새 초안 없이 안내한다."""
    store, pid = d.store, st["pass_id"]
    with store.lock:
        p = _pass(store, pid)
        biz = f"{p.business.name} {p.business.branch or ''}".strip()
        body = n.body.strip().removeprefix(biz).lstrip(":： ").rstrip(".。")
        if not re.fullmatch(
            r"환[급불]\s*(?:신청\s*)?접수\s*"
            r"(?:창구가\s*변경(?:되었|됐)습니다|는\s*"
            r"(?:1[0-2]|[1-9])월\s*(?:3[01]|[12]\d|[1-9])일까지\s*받습니다)",
            body,
        ):
            return None
        previous = store.relevant_notice_of(pid)
        case = store.case_for_notice(pid, previous) if previous else None
        resolved = p.resolved_routes()
        if (
            case is None
            or case.decision != Decision.ACTION
            or ReasonCode.CLOSURE_WITH_REMAINING not in case.reasons
            or Route.BUSINESS not in case.routes
            or Route.CARD_COMPANY not in resolved
            or Route.BUSINESS in resolved
            or p.is_settled()
        ):
            return None
        if not store.is_latest_relevant(pid, n.notice_id):
            return _finish(d, st, Decision.SILENT, [NEWER[0]], NEWER[1], classification=st["cls"])
        # 접수 안내는 정정이 아니다. 기존 환불 장부를 대체하지 않는다.
        store.set_relevant_notice(pid, n.notice_id)
        _invalidate_pending(store, pid, n.notice_id)
        return _finish(
            d,
            st,
            Decision.ACTION,
            [ReasonCode.CLOSURE_WITH_REMAINING],
            "센터 환급 접수 안내가 새로 왔어요",
            classification=st["cls"],
            routes=[Route.BUSINESS],
            checklist=["원문에서 접수 창구와 마감일을 확인해 주세요"],
            # 새 카드를 따로 만들지 않고 기존 종료 카드를 갱신한다 (S08-B-new · action_card_update)
            supersedes_case_id=case.case_id,
            card_update=True,
            money=case.money,
        )


STALE_DAYS = 180  # 받은 날·공지 날짜가 이보다 오래되면 지금도 유효한지 묻는다 (정책 1)
_TRUST_RANK = {SourceTrust.OFFICIAL: 3, SourceTrust.SMS: 2, SourceTrust.COMMUNITY: 1}
_DRAFTING_TYPES = (NoticeType.CLOSURE, NoticeType.TRANSFER, NoticeType.SUSPENSION)


def _stale_notice(d: Deps, st: State, p: Pass, n: Notice) -> State | None:
    """정책 1: 오래된 공지는 지금 이용권과 관련 있는지·아직 유효한지 확인되기 전에는 HOLD.

    공지 날짜(연도까지 적힌 것)나 받은 날이 계약일보다 앞서면 이 이용권과 관련이 불확실하고,
    오늘보다 STALE_DAYS 넘게 지난 공지면 지금도 유효한지 불확실하다. 둘 다 요청서를 만들지
    않고, 기존 대기 요청서도 무효로 하지 않는다.
    """
    signed = p.contract.signed_on
    received = n.received_at.astimezone(KST).date()
    dates = explicit_dates(n.body)
    on = min(dates) if dates else None
    today = d.today or now().date()
    cls = st["cls"]
    if signed is not None and ((on is not None and on < signed) or received < signed):
        when = on or received
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.AGREEMENT_UNCONFIRMED],
            f"공지 날짜({when:%Y-%m-%d})가 이 이용권 계약일({signed:%Y-%m-%d})보다 앞서 "
            "이 이용권과 관련 있는지 확인이 필요해요",
            checklist=[
                "이 공지가 지금 쓰는 이용권에 대한 것인지 센터에 확인해 주세요",
                "최근 공지가 있으면 그 원문을 넣어 주세요. 다시 판단할게요",
            ],
            classification=cls,
        )
    limit = today - timedelta(days=STALE_DAYS)
    if (on is not None and on < limit) or received < limit:
        when = on or received
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.IMPACT_UNKNOWN],
            f"{when:%Y-%m-%d} 날짜의 오래된 공지라 지금도 유효한지 확인이 필요해요",
            checklist=[
                "센터가 지금도 이 공지대로 운영하는지 확인해 주세요",
                "최근 공지가 있으면 그 원문을 넣어 주세요. 다시 판단할게요",
            ],
            classification=cls,
        )
    return None


def _lower_than_relevant(store: InMemoryStore, pass_id: str, n: Notice) -> Notice | None:
    """정책 3: 지금 기준 공지보다 낮은 출처(공유 문자 등)면 그 기준 공지를 돌려준다."""
    cur_id = store.relevant_notice_of(pass_id)
    if cur_id is None or cur_id == n.notice_id:
        return None
    cur = store.get_notice(cur_id)
    if cur is None:
        return None
    if _TRUST_RANK.get(n.source_trust, 0) < _TRUST_RANK.get(cur.source_trust, 0):
        return cur
    return None


async def order(st: State, config: RunnableConfig) -> State:
    """관련 공지면 기준 공지를 갱신하고 대기 요청서를 무효로 한다 (S03)."""
    d, pass_id, notice_id = _deps(config), st["pass_id"], st["notice_id"]
    store, cls = d.store, st["cls"]
    n = _notice(store, notice_id)
    superseded: str | None = None
    correction = [ReasonCode.CORRECTION_RECEIVED] if n.corrects_notice_id else []
    if not correction and cls.notice_type == NoticeType.OTHER:
        update = _refund_update(d, st, n)
        if update is not None:
            return update
    if not correction and cls.notice_type in _DRAFTING_TYPES:
        with store.lock:
            p = _pass(store, pass_id)
        stale = _stale_notice(d, st, p, n)
        if stale is not None:
            return stale
    uncertain = cls.notice_type in (NoticeType.CLOSURE, NoticeType.TRANSFER) and negated(
        n.body, cls.notice_type
    )
    if correction or (_relevant(n, cls, st.get("impact")) and not uncertain):
        with store.lock:
            higher = _lower_than_relevant(store, pass_id, n)
        if higher is not None:
            # 낮은 출처는 공식 공지 사건·승인 대기 요청서를 바꾸지 않는다.
            # 공식 정정만 기존 정정 정책을 따른다 (정책 3)
            return _finish(
                d,
                st,
                Decision.HOLD,
                [ReasonCode.EVIDENCE_CONFLICT, *correction],
                "공식 공지와 다른 내용이 더 낮은 출처로 왔어요. 기존 사건과 요청서는 그대로 둬요",
                checklist=[
                    "센터 공식 채널에서 바뀐 내용이 맞는지 확인해 주세요",
                    "공식 정정 공지가 오면 그 원문을 '센터 공식 안내'로 넣어 주세요",
                ],
                classification=cls,
            )
    # 일반 부정문은 기존 요청서를 유지한다. 명시적 정정은 HOLD 전에도 무효화한다 (#39)
    if correction or (_relevant(n, cls, st.get("impact")) and not uncertain):
        with store.lock:
            if not store.is_latest_relevant(pass_id, notice_id):
                return _finish(d, st, Decision.SILENT, [NEWER[0]], NEWER[1], classification=cls)
            store.set_relevant_notice(pass_id, notice_id)
            superseded = _invalidate_pending(store, pass_id, notice_id)
            if n.corrects_notice_id:
                # 명시적 정정의 카드 대상은 다른 대기 요청서가 아니라 원본 공지 사건이다.
                target = store.prior_notice_case_id(pass_id, n.corrects_notice_id, notice_id)
                if target is not None:
                    superseded = target
    if uncertain:
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.CLASSIFICATION_UNCERTAIN, *correction],
            "운영 종료·승계 공지인지 확실하지 않아요",
            checklist=[
                "공지에 '하지 않습니다'·'정상 운영' 같은 말이 있어요. 실제 내용을 확인해 주세요"
            ],
            classification=cls,
            supersedes_case_id=superseded,
            card_update=bool(correction) and bool(superseded),
        )
    return {"superseded": superseded, "correction": correction}


def _notice_body(d: Deps, st: State) -> str:
    with d.store.lock:
        return _notice(d.store, st["notice_id"]).body


def _triage_suspension(d: Deps, st: State) -> State:
    """휴업 공지 (S09). 잘못된 SILENT가 가장 나쁘므로, 줄어들 수 있는 게 있으면 HOLD로 묻는다."""
    impact, correction = st.get("impact"), st["correction"]
    if impact == SuspensionImpact.AFFECTED:
        return {}  # 계약 확인 → 근거(계약서 휴업 조항) → 요청서
    if impact == SuspensionImpact.CONFLICT:
        items = "·".join(suspension_conflicts(_notice_body(d, st)))
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.IMPACT_UNKNOWN, *correction],
            f"공지에 {items} 내용이 서로 다르게 적혀 있어요 (유지·변경·미정이 함께 있음)",
            checklist=[
                f"센터에 {items}이 실제로 어떻게 되는지 서면으로 물어봐 주세요",
                "공지 원문(캡처)을 남겨 두세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    with d.store.lock:
        p = _pass(d.store, st["pass_id"])
    expiring = p.contract.expires_on is not None
    # 기한이 있는 이용권에 '기한은 그대로'면 휴업만큼 쓸 수 있는 기간이 준다 (리뷰 011 #38)
    kept = expiring and expiry_kept(_notice_body(d, st))
    if impact == SuspensionImpact.UNKNOWN or kept or (impact != SuspensionImpact.NONE and expiring):
        if impact == SuspensionImpact.UNKNOWN:
            msg = "휴업이 예약·이용 기한에 영향을 주는지 아직 정해지지 않았어요"
        elif kept:
            msg = "이용 기한이 늘어나지 않는다고 적혀 있어 휴업만큼 쓸 수 있는 기간이 줄 수 있어요"
        else:
            msg = "이용 기한이 있는 이용권이라 휴업으로 기한이 줄어드는지 확인이 필요해요"
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.IMPACT_UNKNOWN, *correction],
            msg,
            checklist=[
                "센터에 기존 예약이 유지되는지 물어봐 주세요",
                "센터에 이용 기한이 휴업 기간만큼 늘어나는지 물어봐 주세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    if impact == SuspensionImpact.NONE:
        msg = "공지에 예약·이용 기한 영향이 없다고 적혀 있어요"
    else:
        msg = "횟수제 이용권이라 휴업으로 남은 횟수가 줄지 않아요"
    reasons = [ReasonCode.SHORT_SUSPENSION_NO_IMPACT, *correction]
    return _finish(d, st, Decision.SILENT, reasons, msg, **_common(st))


def _kdate(day: date, base: date) -> str:
    """화면·요청서용 날짜: 같은 해면 '12월 31일', 다른 해면 '2027년 1월 5일'."""
    md = f"{day.month}월 {day.day}일"
    return md if day.year == base.year else f"{day.year}년 {md}"


def _triage_expiry(d: Deps, st: State) -> State:
    """정책 2: 이용 기한 단축 공지. 돈과 무관하다고 넘기지 않는다.

    남은 횟수가 있고 새 기한이 지금 기한보다 이르면(기한이 없던 이용권 포함) 영향 확인 → ACTION
    (계약서 근거가 없으면 rules_search에서 HOLD). 새 기한·남은 횟수를 모르면 HOLD.
    새 기한이 지금 기한보다 늦거나 같으면 줄어드는 게 없어 SILENT.
    """
    correction = st["correction"]
    with d.store.lock:
        p, n = _pass(d.store, st["pass_id"]), _notice(d.store, st["notice_id"])
    received = n.received_at.astimezone(KST).date()
    until = shortened_until(n.body, received)
    total, used = p.contract.total_sessions, p.usage.used_sessions
    remaining = total - used if total is not None and used is not None else None
    cur = p.contract.expires_on
    if until is None or remaining is None:
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.IMPACT_UNKNOWN, *correction],
            "이용 기한을 줄인다는 공지지만 새 기한이나 남은 횟수를 확인하지 못했어요",
            checklist=[
                "센터에 줄어든 이용 기한이 정확히 언제인지 물어봐 주세요",
                "남은 횟수를 그 안에 쓸 수 있는지 확인해 주세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    if until < received:
        # 받은 날보다 앞선 새 기한은 날짜를 잘못 읽었거나 공지가 오래된 것. 연도를 바꿔
        # 공지에 없는 날짜를 요청서에 넣지 않고 확인을 받는다.
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.IMPACT_UNKNOWN, *correction],
            f"공지의 새 기한({_kdate(until, received)})이 공지를 받은 날"
            f"({_kdate(received, received)})보다 앞서 날짜를 확인해야 해요",
            checklist=[
                "센터에 줄어든 이용 기한이 정확히 언제인지 물어봐 주세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    if cur is not None and until >= cur:
        return _finish(
            d,
            st,
            Decision.SILENT,
            [ReasonCode.NO_IMPACT, *correction],
            f"공지의 새 기한({_kdate(until, received)})이 지금 기한"
            f"({_kdate(cur, received)})보다 이르지 않아요",
            **_common(st),
        )
    # 새 기한을 분류의 적용일로 남겨 요청서 검사가 '입력에 있는 날짜'로 확인할 수 있게 한다
    cls = st["cls"].model_copy(update={"effective_on": until})
    return {"expiry": True, "cls": cls, "changes": [f"{_kdate(until, received)}까지"]}


async def triage(st: State, config: RunnableConfig) -> State:
    """요청서가 필요 없는 종류는 여기서 끝: 영향 없는 휴업(SILENT)·영향 모르는 휴업(HOLD),
    기타(SILENT), 소문(HOLD). 영향이 확정된 휴업은 요청서 단계로 간다 (S09-B)."""
    d, t, correction = _deps(config), st["cls"].notice_type, st["correction"]
    if t == NoticeType.SUSPENSION:
        return _triage_suspension(d, st)
    if t == NoticeType.OTHER and expiry_shortened(_notice_body(d, st)):
        return _triage_expiry(d, st)
    if t == NoticeType.OTHER and impact_signal(_notice_body(d, st)):
        # 분류는 '기타'지만 예약 취소·환불 같은 말이 있다 (영어 공지 등). 잘못된 SILENT 대신 확인
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.CLASSIFICATION_UNCERTAIN, *correction],
            "공지 종류를 확실히 알 수 없지만 예약·이용권이 달라진다는 말이 있어요",
            checklist=[
                "센터에 운영·예약이 어떻게 되는지 물어봐 주세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    if t == NoticeType.OTHER and closure_hint(_notice_body(d, st)):
        # '까지만 문을 엽니다'·'센터를 정리하게 되었습니다': 종료인지 확정하지 않고 묻는다
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.CLASSIFICATION_UNCERTAIN, *correction],
            "센터가 문을 닫는다는 뜻일 수 있어 확인이 필요해요",
            checklist=[
                "센터에 계속 운영하는지, 남은 수업은 어떻게 되는지 물어봐 주세요",
                "답을 받으면 그 내용을 새 공지로 넣어 주세요. 다시 판단할게요",
            ],
            **_common(st),
        )
    if t == NoticeType.OTHER:
        reasons = [ReasonCode.NOT_RELEVANT, *correction]
        return _finish(d, st, Decision.SILENT, reasons, "돈이 걸린 변화가 아니에요", **_common(st))
    if t == NoticeType.RUMOR:
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.MISSING_NOTICE_SOURCE],
            "공지 원문이 없어 확인이 더 필요해요",
            checklist=["센터의 공식 공지 원문(캡처)을 받아 주세요"],
            **_common(st),
        )
    return {}


async def cooldown(st: State, config: RunnableConfig) -> State:
    """거절한 추천 7일 쿨다운 (떼돈_v1.5_PM반영.html S.memory).

    같은 이용권·같은 조건(공지 종류: closure/transfer/suspension)의 추천을 거절했으면
    declined_until까지 다시 추천·알림을 만들지 않는다 (SILENT). 7일이 지나면 다시 허용하고,
    다른 조건(새로운 위험)은 막지 않는다. 판단 기준 날짜는 d.today(시험·재생용) 또는 오늘(KST).
    """
    d = _deps(config)
    cls = st.get("cls")
    if cls is None:
        return {}
    condition = condition_from_notice_type(cls.notice_type)
    if condition is None:
        return {}
    with d.store.lock:
        p = _pass(d.store, st["pass_id"])
        hit = active_decline(d.store, p.pass_id, condition, _cooldown_as_of(d))
    if hit is None:
        return {}
    until = hit.declined_until.astimezone(KST).strftime("%m/%d")
    return _finish(
        d,
        st,
        Decision.SILENT,
        [ReasonCode.RECOMMEND_DECLINED],
        f"거절한 추천이라 같은 조건은 {until}까지 다시 권하지 않아요",
        **_common(st),
    )


def _cooldown_as_of(d: Deps) -> datetime:
    """쿨다운 판단 시각. d.today(날짜)가 있으면 그 날의 끝으로 본다 (그 날은 7일이 지난 것으로)."""
    if d.today is None:
        return now()
    day = d.today
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return datetime.combine(day, time.max, KST)


async def bizstatus(st: State, config: RunnableConfig) -> State:
    """종료 공지 + 사업자번호가 있으면 국세청 상태를 조회해 judge_with_bizstatus 규칙을 얹는다.

    - 종료일이 지났는데 아직 '계속사업자' → HOLD (STATUS_CONFLICT)
    - 종료일 전 '계속사업자'·폐업 조회 → 조회가 공지와 맞음 → 공지 판단(요청서) 그대로
    - 조회 실패·없는 번호·휴업 → HOLD (EXECUTION_FAILED · IMPACT_UNKNOWN · STATUS_CONFLICT)
    사업자번호가 없거나 상태 조회기가 없으면 건너뛴다 (기존 흐름 그대로).
    """
    d, case_id = _deps(config), st["case_id"]
    cls = st.get("cls")
    if cls is None or cls.notice_type is not NoticeType.CLOSURE:
        return {}
    provider = d.status_provider
    if provider is None:
        return {}
    with d.store.lock:
        p = _pass(d.store, st["pass_id"])
    biz_no = p.business.biz_reg_no
    if not biz_no:
        return {}
    as_of = d.today or now().date()
    lookup = await asyncio.to_thread(provider.lookup, biz_no)
    combined = judge_with_bizstatus(Decision.ACTION, cls.effective_on, lookup, as_of)
    with d.store.lock:
        d.store.record(
            RecordKind.DECIDED,
            f"사업자 상태 조회({lookup.source}): {lookup.status or '실패'} · {combined.message}",
            case_id,
        )
    if not combined.overridden:
        return {}
    reason = combined.reason or ReasonCode.EXECUTION_FAILED
    checklist = {
        ReasonCode.STATUS_CONFLICT: [
            "센터에 실제 운영 상태를 확인해 주세요",
            "사업자 상태 조회 결과와 공지가 달라요. 공지 원문(캡처)을 남겨 두세요",
        ],
        ReasonCode.EXECUTION_FAILED: [
            "사업자 상태를 조회하지 못했어요. 잠시 뒤 다시 시도하거나 센터에 확인해 주세요"
        ],
        ReasonCode.IMPACT_UNKNOWN: [
            "사업자 상태를 확인하지 못했어요. 국세청에서 확인해 주세요"
            if lookup.source == "fake"
            else "국세청에 등록되지 않은 번호예요. 사업자번호를 다시 확인해 주세요",
            "센터에 실제 운영 상태를 확인해 주세요",
        ],
    }.get(reason, [])
    with d.store.lock:
        if d.store.relevant_notice_of(st["pass_id"]) != st["notice_id"]:
            return _finish(d, st, Decision.SILENT, [NEWER[0]], NEWER[1], **_common(st))
        return _finish(
            d,
            st,
            combined.decision,
            [reason, *st["correction"]],
            combined.message,
            checklist=checklist,
            **_common(st),
        )


async def contract(st: State, config: RunnableConfig) -> State:
    d = _deps(config)
    await _step(d, st["case_id"], S.CONTRACT_READ)
    with d.store.lock:
        missing = _pass(d.store, st["pass_id"]).missing_amount_inputs()
    if missing:
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.MISSING_CONTRACT_INFO],
            "계약서에서 회차나 금액을 확인하지 못했어요",
            checklist=[f"확인 필요: {m}" for m in missing],
            **_common(st),
        )
    return {}


async def personal(st: State, config: RunnableConfig) -> State:
    """#20 Personal 판단 보조 (app/graph/personal_step.py). 낮추면 따르고, 올리지는 않는다."""
    d, case_id, pass_id = _deps(config), st["case_id"], st["pass_id"]
    with d.store.lock:
        p, n = _pass(d.store, pass_id), _notice(d.store, st["notice_id"])
        prev = d.store.latest_case_for_pass(pass_id, exclude=case_id)
    cls = st["cls"]
    remaining = summarize(p).remaining_sessions
    impact_confirmed = (
        True  # 이용 기한 단축 영향은 triage에서 확인됨 (정책 2)
        if st.get("expiry")
        else {
            NoticeType.CLOSURE: remaining > 0,
            NoticeType.TRANSFER: True,
            NoticeType.SUSPENSION: st.get("impact") == SuspensionImpact.AFFECTED,
        }.get(cls.notice_type)
    )
    # Wave 2: Wave 1 프로필·pass_pref·확인된 기억을 구조화된 사실로 판단 노드에 넘긴다
    try:
        ctx = personal_step.load_context(d.store, pass_id)
    except Exception:  # 개인 설정을 읽지 못해도 판단 자체는 계속한다
        log.exception("Personal 컨텍스트 읽기 실패: %s", pass_id)
        ctx = {}
    inp = personal_step.build_input(
        p=p,
        notice_body=n.body,
        notice_type=cls.notice_type,
        remaining_sessions=remaining,
        impact_confirmed=impact_confirmed,
        correction=bool(n.corrects_notice_id),
        previous_artifact=bool(prev and prev.draft_ids),
        context=ctx,
        verified_source=n.source_trust is not SourceTrust.COMMUNITY and cls.is_official,
    )
    kind = "expiry" if st.get("expiry") else cls.notice_type
    v = await personal_step.consult(d.personal_model, inp, notice_type=kind, context=ctx)
    with d.store.lock:
        d.store.record(RecordKind.DECIDED, v.note, case_id)
    if not v.follow or v.decision is None:
        return {
            "confirmed_goal": inp.goal if inp.goal_confirmed else None,
            "recommendation": v.recommendation,
        }
    return _finish(
        d,
        st,
        v.decision,
        [*v.reasons, *st["correction"]],
        f"개인 판단(Personal)이 {v.decision.value}로 판단했어요",
        checklist=list(v.checklist) or ["공지 내용과 내 이용권 상황을 확인해 주세요"],
        **_common(st),
    )


class Kind(StrEnum):
    CLOSURE = "closure"  # 운영 종료 (S01)
    SUCCESSION = "succession"  # 승계 (S03 정정)
    SUSPENSION = "suspension"  # 예약·기한에 영향이 확정된 휴업 (S09-B)
    EXPIRY = "expiry"  # 공식 공지로 이용 기한이 줄어 남은 횟수에 영향 (12/21 정책 2)


@dataclass
class Plan:
    """판정 종류마다 요청서 경로·이유·근거 고르는 법. 금액·경로 계산은 코드 (app/verify)."""

    kind: Kind
    reason: ReasonCode
    routes: list[Route]
    excluded: list[ExcludedRoute]
    checklist: list[str]
    clause: re.Pattern[str] | None = None  # 있으면 검색 대신 계약서의 이 조항을 근거로
    clause_name: str = ""


_NOT_NOW = {
    Kind.SUCCESSION: "승계 조건을 아직 확인하지 못해 지금은 이 요청서를 만들지 않아요",
    Kind.SUSPENSION: "휴업이라 운영이 끝난 것은 아니어서 지금은 이 요청서를 만들지 않아요",
    Kind.EXPIRY: "운영이 끝난 것이 아니라 이용 기한만 바뀌어 지금은 이 요청서를 만들지 않아요",
}
_DEADLINE = re.compile(r"(\d+)\s*일\s*전까지")


def _clause_checks(p: Pass, clause: re.Pattern[str], what: str) -> list[str]:
    """계약서 조항에 사전 안내 기한('14일 전까지')이 있으면 확인 항목으로. 위반 단정은 하지 않음."""
    out = []
    for c in p.contract.clauses:
        if clause.search(f"{c.title} {c.text}") and (m := _DEADLINE.search(c.text)):
            out.append(
                f"계약서 {c.clause_id} 조항에 {what} {m.group(1)}일 전까지 알린다고 되어 있어요. "
                "안내를 받은 날짜를 확인해 주세요"
            )
    return out


def _plan(
    p: Pass, cls: NoticeClassification, impact: SuspensionImpact | None, expiry: bool = False
) -> Plan:
    base = plan_routes(p)
    if expiry:
        kind, reason, routes = Kind.EXPIRY, ReasonCode.EXPIRY_SHORTENED, [Route.BUSINESS]
        clause, name = EXPIRY_CLAUSE, "이용 기한·환급"
        checklist = [
            "이용 기한을 줄인다는 공지 원문(캡처)을 남겨 두세요",
            "줄어든 기한 안에 남은 횟수를 다 쓸 수 있는지 예약 가능 시간을 확인해 주세요",
            "기한 유지나 쓰지 못하는 횟수의 환급을 서면으로 요청해 주세요",
        ]
    elif cls.notice_type == NoticeType.TRANSFER:
        kind, reason, routes = Kind.SUCCESSION, ReasonCode.SUCCESSION_NOTICE, [Route.SUCCESSOR]
        clause, name = SUCCESSION_CLAUSE, "양도·승계"
        checklist = [
            *_clause_checks(p, clause, "양도일"),
            "승계 조건(남은 횟수·이용 기한)은 아직 확인되지 않았어요. 서면으로 받아 두세요",
            "조건을 받은 뒤 계속 이용과 남은 이용료 환급 가운데 고를 수 있는지 확인해 주세요",
        ]
    elif cls.notice_type == NoticeType.SUSPENSION and impact == SuspensionImpact.AFFECTED:
        kind, reason, routes = (
            Kind.SUSPENSION,
            ReasonCode.SUSPENSION_AFFECTS_AGREEMENT,
            [Route.BUSINESS],
        )
        clause, name = SUSPENSION_CLAUSE, "휴업"
        checklist = [
            *_clause_checks(p, clause, "휴업"),
            "휴업 공지 원문(캡처)을 남겨 두세요",
            "공지에 적힌 변경 내용과 날짜를 적어 두세요",
        ]
    else:
        return Plan(
            Kind.CLOSURE,
            ReasonCode.CLOSURE_WITH_REMAINING,
            list(base.routes),
            list(base.excluded),
            list(base.checklist),
        )
    excluded = [
        ExcludedRoute(route=r, reason=_NOT_NOW[kind]) for r in base.routes if r not in routes
    ]
    return Plan(kind, reason, routes, excluded, checklist, clause, name)


_SUMMARY = {
    Kind.CLOSURE: "{biz} 운영 종료, 요청서 {n}건 준비",
    Kind.SUCCESSION: "{biz} 회원권 승계 안내, 승계 조건 확인 요청서 {n}건 준비",
    Kind.SUSPENSION: "{biz} 휴업 ({changes}), 남은 횟수 유지 확인 요청서 {n}건 준비",
    Kind.EXPIRY: "{biz} 이용 기한 단축 ({changes}), 기한 유지·환급 요청서 {n}건 준비",
}


async def rules_search(st: State, config: RunnableConfig) -> State:
    """경로마다 근거 조항을 찾고 인용 검증을 통과한 것만 남긴다 (app/graph/evidence.py).

    어느 경로에도 근거가 없으면 요청서 없이 HOLD. 일부 경로만 없으면 그 요청서는
    missing_info가 남아 승인되지 않는다.
    """
    d, case_id = _deps(config), st["case_id"]
    if d.evidence is None:
        await _step(d, case_id, S.RULES_SEARCH, "근거 검색 없음")
        return {}
    with d.store.lock:
        p = _pass(d.store, st["pass_id"])
    plan = _plan(p, st["cls"], st.get("impact"), st.get("expiry", False))
    routes = plan.routes
    if plan.clause is not None:  # 승계·휴업: 내 계약서 조항이 근거 (검색 안 함)
        ev = RouteEvidence()
        for r in routes:
            got = contract_citations(p, r, plan.clause)
            ev.by_route.update(got.by_route)
            ev.notes.extend(got.notes)
    else:
        ev = await asyncio.to_thread(d.evidence.find, routes, p)
    # 법·약관 근거를 하나도 못 찾았으면(검색 실패) 계약서 조항만으로 ACTION을 내지 않는다
    found = len(ev.all())
    if plan.kind == Kind.CLOSURE and found and Route.BUSINESS in routes:
        # 운영 종료 센터 요청서: 내 계약서의 '센터 사정 환급' 문장도 붙인다 (S01 c7)
        got = contract_citations(p, Route.BUSINESS, REFUND_CLAUSE, sentence=REFUND_SENTENCE)
        ev.by_route.setdefault(Route.BUSINESS, []).extend(got.by_route.get(Route.BUSINESS, []))
        ev.notes.extend(got.notes)
        found = len(ev.all())
    with d.store.lock:
        note = "; ".join(ev.notes[:3])
        msg = f"근거 조항 {found}건 확인" + (f" ({note})" if note else "")
        d.store.record(RecordKind.DECIDED, msg, case_id)
    await _step(d, case_id, S.RULES_SEARCH, f"근거 조항 {found}건 확인")
    if routes and not found:
        if plan.clause is not None:
            check = f"계약서에서 {plan.clause_name} 조항을 찾지 못했어요. 계약서를 확인해 주세요"
        else:
            check = "요청서에 붙일 법·약관 조항을 확인하지 못했어요. 원문을 확인해 주세요"
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.CITATION_NOT_VERIFIED],
            "근거 조항을 원문에서 확인하지 못했어요",
            checklist=[check],
            money=summarize(p),
            **_common(st),
        )
    return {"evidence": ev}


def _not_current(store: InMemoryStore, st: State) -> bool:
    """요청서를 저장하기 직전, 이 공지보다 새 관련 공지가 이미 기준이 됐나 (lock 안에서).

    종료·승계·휴업 공지는 자기가 기준 공지여야 한다. 기한 단축 공지는 기준 공지를 바꾸지 않으므로
    자기보다 늦게 접수된 기준 공지가 없을 때만 만든다 (정책 2).
    """
    if st.get("expiry"):
        return not store.is_latest_relevant(st["pass_id"], st["notice_id"])
    return store.relevant_notice_of(st["pass_id"]) != st["notice_id"]


async def draft(st: State, config: RunnableConfig) -> State:
    """금액·경로는 코드로 계산하고(app/verify), 경로마다 요청서를 만든다."""
    d, case_id, pass_id, notice_id = _deps(config), st["case_id"], st["pass_id"], st["notice_id"]
    store, cls, common = d.store, st["cls"], _common(st)
    with store.lock:
        p = _pass(store, pass_id)
    money = summarize(p)
    plan = _plan(p, cls, st.get("impact"), st.get("expiry", False))
    routes = plan.routes
    ev = st.get("evidence")
    await _step(d, case_id, S.VERIFY_DONE)

    biz = f"{p.business.name} {p.business.branch or ''}".strip()
    reasons = [plan.reason, *st["correction"]]
    facts = st.get("changes", []) if plan.kind in (Kind.SUSPENSION, Kind.EXPIRY) else []
    summary = _SUMMARY[plan.kind].format(biz=biz, n=len(routes), changes=", ".join(facts))
    recommendation = st.get("recommendation")
    if plan.kind == Kind.SUCCESSION:
        if st.get("confirmed_goal") == "continue_using":
            summary += " · 계속 이용하려면 승계 조건을 먼저 확인해 주세요"
            recommendation = recommendation or "continuation_terms"
            plan.checklist = [
                "남은 횟수와 이용 기한이 그대로 승계되는지 서면으로 확인해 주세요",
                "예약 가능 시간과 추가 비용 여부를 확인해 주세요",
                *plan.checklist,
            ]
        elif st.get("confirmed_goal") == "want_to_end":
            summary += " · 이용을 끝내려면 환불 조건을 먼저 확인해 주세요"
            recommendation = recommendation or "refund_review"
            plan.checklist = [
                "이용 종료를 선택할 수 있는지 서면으로 확인해 주세요",
                "남은 이용료 환급 조건과 신청 절차를 확인해 주세요",
                *plan.checklist,
            ]
    planned = Case(
        case_id=case_id,
        pass_id=pass_id,
        notice_id=notice_id,
        decision=Decision.ACTION,
        reasons=reasons,
        summary=summary,
        created_at=now(),
        money=money,
        routes=routes,
        excluded_routes=plan.excluded,
        checklist=plan.checklist,
        recommendation=recommendation,
        **common,
    )
    inp = RequestWriterInput(
        case=planned,
        pass_record=p,
        routes=routes,
        excluded_routes=plan.excluded,
        checklist=plan.checklist,
        citations=ev.all() if ev else [],
        facts=facts,
    )

    # 작성기(검사·재작성 포함)는 lock 밖에서. 실패하면 요청서 없이 HOLD → 승인·발송 불가 (S01-V06)
    async def goal_writer(writer_input: RequestWriterInput):
        result = await write(d.writer, writer_input)
        if result.ok and result.output is not None and plan.kind == Kind.SUCCESSION:
            goal = st.get("confirmed_goal")
            suffix = {
                "continue_using": "남은 이용 횟수와 기한, 예약 가능 조건을 우선 확인 부탁드립니다.",
                "want_to_end": (
                    "이용 종료 선택 가능 여부와 환급 조건 및 절차를 우선 확인 부탁드립니다."
                ),
            }.get(goal)
            if suffix:
                for item in result.output.drafts:
                    if item.route == Route.SUCCESSOR:
                        # 목적별 문장을 앞에 붙이되 원래 요청서 본문(계약·근거 안내)은 유지한다
                        item.body = suffix + "\n\n" + item.body
        return result

    res = await write(goal_writer, inp)
    if not res.ok or res.output is None:
        # 재확인과 저장을 한 lock 구간에서 (RLock이라 _finish가 다시 잡아도 됨). 그사이 정정이
        # 처리돼 옛 사건이 HOLD로 남는 경합을 막는다 (리뷰 010 재리뷰 2)
        with store.lock:
            if _not_current(store, st):
                return _finish(d, st, Decision.SILENT, [NEWER[0]], NEWER[1], **common)
            issues = "; ".join(res.issues[:3]) or "사유 없음"
            store.record(
                RecordKind.DECIDED, f"요청서 작성 실패 ({res.attempts}회): {issues}", case_id
            )
            return _finish(
                d,
                st,
                Decision.HOLD,
                [ReasonCode.EXECUTION_FAILED],
                "요청서를 자동으로 완성하지 못했어요",
                checklist=["요청서 검사를 통과하지 못했어요. 내용을 확인한 뒤 다시 시도해 주세요"],
                money=money,
                **common,
            )
    with store.lock:
        # 저장 직전 재확인: 그사이 더 새 관련 공지가 처리됐으면 옛 공지로 요청서를 만들지 않는다
        if _not_current(store, st):
            return _finish(d, st, Decision.SILENT, [NEWER[0]], NEWER[1], **common)
        snap = snapshot.take(store, pass_id, notice_id)
        # 판단에 실제로 쓴 목표를 적는다. 처리하는 사이 목표가 바뀌었으면 승인 때 무효가 된다
        context = snapshot.verification_context(store, planned).model_copy(
            update={"goal": st.get("confirmed_goal")}
        )
        verified_at = now()
        draft_ids = []
        for w in res.output.drafts:
            missing = list(w.missing_info)
            if ev is not None and not w.citation_ids and MISSING_EVIDENCE not in missing:
                missing.append(MISSING_EVIDENCE)  # 근거 없는 요청서는 승인되지 않게 (서버 규칙)
            # 빈칸 나누기는 서버가 (AI 표시는 믿지 않음): 필수·근거 → 승인 차단, 선택 → 표시만
            blocking, optional = split_missing(missing)
            dr = Draft(
                draft_id=new_id("draft"),
                case_id=case_id,
                route=w.route,
                title=w.title,
                body=w.body,
                citations=[c for c in inp.citations if c.citation_id in w.citation_ids],
                evidence=w.evidence,
                missing_info=blocking,
                optional_info=optional,
                snapshot=snap,
                verified_context=context,
                verified_at=verified_at,
                created_at=verified_at,
            )
            store.save_draft(dr)
            draft_ids.append(dr.draft_id)
            store.record(RecordKind.DRAFT_READY, f"{dr.draft_id} ({w.route}) 준비", case_id)
        # 사건을 drafts와 같은 lock 구간에서 저장 (승인이 사건 없는 요청서를 보지 않게)
        case = planned.model_copy(update={"draft_ids": draft_ids, "created_at": now()})
        store.save_case(case)
        store.record(RecordKind.DECIDED, f"ACTION: {case.summary}", case_id)
    await _step(d, case_id, S.DRAFT_READY, f"요청서 {len(draft_ids)}건")
    with store.lock:
        store.set_run(case_id, "done")
        store.emit(case_id, S.CASE_DONE, Decision.ACTION.value)
    return {"done": True}


DEEP_REVIEW_DOC = "deep_review"  # case_id → Deep Agents 검토 보고 (답·도구·위임 수)
DEEP_REVIEW_QUESTION = (
    "이 사건의 계약·결제·이용 기록을 contract_checker로 확인하고, 근거 조항을 "
    "rules_researcher로 찾아 원문을 읽고, request_writer로 요청서 미리보기와 증빙 목록을 "
    "준비한 뒤 세 결과를 한국어로 요약해 주세요. 판정을 바꾸거나 저장·발송하지 마세요."
)


async def deep_review(st: State, config: RunnableConfig) -> State:
    """Deep Agents 메인 + 하위 3역할 교차 검토 (계약 확인 · 근거 조사 · 요청서 미리보기).

    결정형 경로(분류·Personal·근거 검증)가 ACTION으로 요청서를 만들기 직전에 돈다.
    - 낮추기만 한다: 실행 실패·예산 초과·빈 응답이면 요청서 없이 HOLD(execution_failed).
      성공해도 판정·금액·인용은 바꾸지 않는다 (요청서는 draft 노드가 코드로 만든다)
    - 도구는 읽기 전용 허용목록뿐이고 외부 발송·결제는 막혀 있다 (app/agents/tools.py)
    - 모델이 없으면(키 없음) 실행하지 않고 그 사실을 처리 기록에 남긴다
    """
    d, case_id, pass_id = _deps(config), st["case_id"], st["pass_id"]
    if d.main_model is None:
        with d.store.lock:
            d.store.record(
                RecordKind.DECIDED, "Deep Agents 검토: 모델 키가 없어 실행하지 않았어요", case_id
            )
        return {}
    from app.agents.main_agent import build_main_agent, run_main_agent

    def _run() -> dict[str, Any]:
        searcher = d.evidence.searcher() if d.evidence is not None else None
        agent = build_main_agent(d.main_model, d.store, pass_id, searcher=searcher, case_id=case_id)
        return run_main_agent(agent, DEEP_REVIEW_QUESTION)

    try:
        out = await asyncio.to_thread(_run)
    except Exception as exc:  # 허용목록 위반(PermissionError) 포함, 실패는 모두 사람 확인으로
        log.warning("Deep Agents 검토 실패: %s (%s)", case_id, type(exc).__name__)
        out = {"answer": None, "tools": [], "delegations": 0, "failure": type(exc).__name__}
    report = {
        "status": "failed" if out.get("failure") else "done",
        "failure": out.get("failure"),
        "delegations": int(out.get("delegations") or 0),
        "tools": [t.get("name") for t in out.get("tools", [])],
        "read_audit": out.get("read_audit", []),
        "answer": (out.get("answer") or "")[:2000],
        "at": now().isoformat(),
    }
    with d.store.lock:
        d.store.put_doc(DEEP_REVIEW_DOC, case_id, report)
    if report["status"] == "failed":
        with d.store.lock:
            p = _pass(d.store, pass_id)
        return _finish(
            d,
            st,
            Decision.HOLD,
            [ReasonCode.EXECUTION_FAILED],
            "AI 검토가 끝나지 않아 요청서는 아직 안 만들었어요",
            checklist=["잠시 뒤 다시 시도하거나 공지와 계약서를 직접 확인해 주세요"],
            money=summarize(p),
            **_common(st),
        )
    with d.store.lock:
        d.store.record(
            RecordKind.DECIDED,
            f"Deep Agents 검토: 하위 역할 {report['delegations']}번 위임, "
            f"읽기 도구 {len(report['tools'])}번 호출 (판정은 바꾸지 않음)",
            case_id,
        )
    return {}


ORDER = [
    "precheck",
    "classify",
    "order",
    "triage",
    "bizstatus",
    "contract",
    "personal",
    "rules_search",
    "cooldown",
    "deep_review",
    "draft",
]
NODES = {
    "precheck": precheck,
    "classify": classify,
    "order": order,
    "triage": triage,
    "cooldown": cooldown,
    "deep_review": deep_review,
    "bizstatus": bizstatus,
    "contract": contract,
    "personal": personal,
    "rules_search": rules_search,
    "draft": draft,
}


def build_graph():
    """판정이 나면(done) 바로 END, 아니면 다음 노드로."""
    g = StateGraph(State)
    for name in ORDER:
        g.add_node(name, NODES[name])
    g.add_edge(START, ORDER[0])
    for cur, nxt in zip(ORDER, ORDER[1:], strict=False):
        g.add_conditional_edges(cur, lambda st, nxt=nxt: END if st.get("done") else nxt, [nxt, END])
    g.add_edge(ORDER[-1], END)
    return g.compile()


GRAPH = build_graph()


async def run(
    store: InMemoryStore,
    case_id: str,
    notice_id: str,
    pass_id: str,
    delay: float,
    classifier: Classifier | None = None,
    writer: DraftWriter | None = None,
    evidence: EvidenceFinder | None = None,
    personal_model: Any = None,
    status_provider: Any = None,
    today: date | None = None,
    main_model: Any = None,
) -> None:
    deps = Deps(
        store,
        delay,
        classifier or rule_classifier,
        writer or template_writer,
        evidence,
        personal_model,
        status_provider,
        today,
        main_model,
    )
    try:
        from app.agents.tracing import trace_config

        trace = trace_config(
            run_name="notice_graph",
            tags=("notice", "S01"),
            metadata={
                "case_id": case_id,
                "pass_id": pass_id,
                "notice_id": notice_id,
                "personal_model": deps.personal_model is not None,
                "deep_agents": deps.main_model is not None,
            },
        )
        cfg = {
            **trace,
            "configurable": {"deps": deps},
        }
        await GRAPH.ainvoke(
            {"case_id": case_id, "notice_id": notice_id, "pass_id": pass_id},
            config=cfg,
        )
    except SessionClosed:  # 세션이 지워짐. 볼 사람이 없으니 그냥 멈춘다
        log.info("세션 종료로 처리 중단: %s", case_id)
    except Exception:  # 화면이 멈추지 않게 오류도 이벤트로 알린다
        with store.lock:
            store.set_run(case_id, "error", "처리 중 문제가 생겼어요")
            store.emit(case_id, S.CASE_ERROR, "처리 중 문제가 생겼어요. 다시 시도해 주세요")
        log.exception("그래프 실패: %s", case_id)

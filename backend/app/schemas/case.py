"""사건(Case) · 요청서(Draft) · 처리 기록(Record) · 모의 발송함 · 진행 단계(SSE)."""

from datetime import date, datetime
from enum import StrEnum

from pydantic import Field

from .common import Citation, Decision, ReasonCode, Route, Schema, Won
from .notice import NoticeClassification


class MoneySummary(Schema):
    """돈 두 가지. 서로 다른 돈이라 합치지 않는다. 계산 못 하면 None (HOLD)."""

    unused_value: Won | None = Field(default=None, ge=0)  # 받지 못한 수업 금액 (예: 192만 원)
    remaining_installment_principal: Won | None = Field(default=None, ge=0)  # 남은 할부 원금
    next_billing_on: date | None = None
    remaining_sessions: int | None = Field(default=None, ge=0)
    basis: str = ""  # 계산 근거 한 줄, 예: "240만 원 ÷ 40회 × 32회 (단순 환산)"


class VersionSnapshot(Schema):
    """요청서를 만들 때 본 상태. 승인 직후 다시 비교해 하나라도 다르면 승인 무효 (S03).

    - latest_notice_id: 이용권의 기준 공지 (종료·승계·정정 중 가장 늦게 접수, 정정이 오면 달라짐)
    - pass_hash: 결제·이용·해결 기록의 해시 (환급 입금·추가 이용이 생기면 달라짐)
    해시 계산은 approval/service.py가 한 곳에서 한다.
    """

    notice_hash: str
    latest_notice_id: str
    contract_version: int
    pass_hash: str


class DraftVerification(Schema):
    """요청서를 마지막으로 검증할 때 본 맥락 (승인 만료 뒤 복구 재검증, EXEC-04).

    계약·금액·사건 버전은 snapshot이, 확인된 목표와 사건 내용은 이 값이 맡는다.
    승인·수정·복구할 때 지금 값과 다르면 요청서를 무효로 한다.
    - goal: 이용권의 확인된 목표 (확인하지 않은 목표는 None). 바뀌면 무효
    - goal_confirmed_at / preference_version: 기록용. 알림 날짜·말투만 바꿔도 달라지므로
      비교하지 않는다
    - case_hash: 사건 판단 내용(판정·이유·금액·경로·추천 등)의 해시
    """

    goal: str | None = None
    goal_confirmed_at: str | None = None
    preference_version: int = 0
    case_hash: str


class DraftStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"  # 승인됨, 모의 발송 직전
    MOCK_SENT = "mock_sent"  # 모의 발송함에 저장됨 (실제 발송 아님)
    REJECTED = "rejected"  # 사용자가 거절 (S07)
    INVALIDATED = "invalidated"  # 정정 공지·버전 변경으로 무효 (S03)
    SUPERSEDED = "superseded"  # 사용자가 본문을 고쳐 새 요청서로 바뀜


class DraftOrigin(StrEnum):
    WRITER = "writer"  # 요청서 작성 AI·서버가 만듦 (다시 요청서 포함)
    USER_EDIT = "user_edit"  # 사용자가 본문을 고침 (다시 검사를 통과한 것)


class ExcludedRoute(Schema):
    route: Route
    reason: str  # 예: "할부를 모두 냈어요" (금지어 없이)


class EvidenceItem(Schema):
    label: str  # 예: "운영 종료 공지 캡처"
    source_ref: str | None = None  # 예: notice_id, "contract.c7", "payment"


class ProvidedInfo(Schema):
    """사용자가 빈칸에 넣고 서버가 형식을 확인한 값 (POST /api/drafts/{id}/info)."""

    label: str  # 채운 빈칸 문구 (missing_info에 있던 그대로)
    value: str


class Draft(Schema):
    draft_id: str
    case_id: str
    route: Route
    title: str
    body: str
    citations: list[Citation] = []
    evidence: list[EvidenceItem] = []
    # 승인을 막는 빈칸: 필수 정보·근거 부족 (나누기는 app/approval/info.py, AI가 아니라 서버)
    missing_info: list[str] = []
    optional_info: list[str] = []  # 없어도 보낼 수 있는 빈칸 (화면에만, 승인을 막지 않음)
    provided_info: list[ProvidedInfo] = []  # 사용자가 채운 필수 빈칸 (승인 때 다시 검사)
    status: DraftStatus = DraftStatus.PENDING_APPROVAL
    origin: DraftOrigin = DraftOrigin.WRITER
    supersedes_draft_id: str | None = None  # 고쳐 쓴 경우 원래 요청서
    snapshot: VersionSnapshot
    verified_context: DraftVerification | None = None  # 마지막 검증 때의 목표·사건 내용
    # 마지막 검증 시각. 승인 유효기간 24시간의 기준이다. 본문 수정·빈칸 채우기로는 바뀌지 않고
    # 재검증(reverify)만 새로 찍는다. 없으면(예전 자료) created_at으로 본다
    verified_at: datetime | None = None
    created_at: datetime


class Case(Schema):
    """공지 하나 × 이용권 하나에 대한 판단 결과."""

    case_id: str
    pass_id: str
    notice_id: str
    decision: Decision
    reasons: list[ReasonCode] = Field(min_length=1)
    summary: str  # 화면 한 줄 요약 (금지어 없이)
    classification: NoticeClassification | None = None  # 사전 차단에서 멈추면 None
    money: MoneySummary | None = None
    routes: list[Route] = []  # ACTION일 때 준비한 경로
    excluded_routes: list[ExcludedRoute] = []  # 뺀 경로와 이유 (예: 완납이라 카드사 제외)
    # 사용자가 확인할 것. HOLD면 필수, ACTION이면 참고 (예: 보증 가입 확인)
    checklist: list[str] = []
    draft_ids: list[str] = []
    # 확인된 목표에 따른 추천 (예: 승계 공지의 계속 이용/이용 종료). 추정하지 않고 없으면 None
    recommendation: str | None = None
    supersedes_case_id: str | None = None  # 정정으로 다시 판단한 경우 이전 사건
    # 정정·새 사실로 기존 카드를 갱신한 사건인가 (S03 · S08-B-new). 목록(GET /api/cases)은
    # 이 사건을 기존 카드 한 장으로 합쳐 보여 주고, 최신 개정 사건 상세는 latest_case_id로 가리킨다.
    card_update: bool = False
    latest_case_id: str | None = None
    created_at: datetime


class RecordKind(StrEnum):
    NOTICE_RECEIVED = "notice_received"
    DECIDED = "decided"
    DRAFT_READY = "draft_ready"
    APPROVED = "approved"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"
    EDITED = "edited"
    MOCK_SENT = "mock_sent"


class Record(Schema):
    """처리 기록 한 줄. 침묵한 판단도 이유와 함께 남긴다."""

    record_id: str
    case_id: str | None = None
    kind: RecordKind
    at: datetime
    message: str
    # 이 기록이 나온 사건의 출처 (GET /api/records가 채운다): manual | replay | internal.
    # UI-09 출처 배지 — 실제 수신·직접 입력과 예제 재생, 자동 점검을 구분해 보여 준다.
    source_kind: str | None = None


class OutboxItem(Schema):
    """모의 발송함 1건. draft_id당 정확히 1건만 생긴다 (S06)."""

    outbox_id: str
    draft_id: str
    route: Route
    saved_at: datetime


class ProgressStep(StrEnum):
    """SSE 진행 단계 이벤트 이름. 화면 문구 키와 1:1."""

    EVENT_RECEIVED = "event.received"
    PRECHECK_DONE = "precheck.done"
    CONTRACT_READ = "contract.read"
    RULES_SEARCH = "rules.search"
    VERIFY_DONE = "verify.done"
    DRAFT_READY = "draft.ready"
    BALANCE_DONE = "balance.done"  # 차용 상환·취소로 잔액을 실제로 다시 계산했을 때 (UI-12)
    CASE_DONE = "case.done"  # 끝. detail에 판정 (ACTION/SILENT/HOLD)
    CASE_ERROR = "case.error"  # 실패. detail에 이유. 화면은 다시 시도 안내


class ProgressEvent(Schema):
    step: ProgressStep
    case_id: str | None = None
    at: datetime
    detail: str = ""

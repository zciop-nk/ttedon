"""개인 간 차용. 기획안 v1.3 11-A · 11-B · 11-D, 시나리오 S10–S15.

- 기존 Pass·Case·Draft·Route·ReasonCode는 바꾸지 않는다. 차용은 이 파일의 모델로 따로 둔다
- 잔액은 저장하지 않는다. 서버 검증 코드가 principal · repayments로 계산한다 (LLM 숫자 사용 금지)
- 모르는 값은 None / unknown. 무이자·송금 완료를 임의로 확정하지 않는다 (S10)
- 문서 양측 확인(confirmation)과 메시지 발송 승인(status)은 서로 다른 권한이다
"""

from datetime import date
from enum import StrEnum

from pydantic import AwareDatetime, Field, model_validator

from .case import DraftStatus, EvidenceItem
from .common import Citation, Decision, Schema, Won


class LoanRole(StrEnum):
    LENDER = "lender"  # 빌려준 사람
    BORROWER = "borrower"  # 빌린 사람


class FundedStatus(StrEnum):
    UNKNOWN = "unknown"  # 송금했는지 근거 없음
    CONFIRMED = "confirmed"  # 송금 증빙 확인


class InterestKind(StrEnum):
    NONE_EXPLICIT = "none_explicit"  # 무이자라고 명시됨 (근거 있음)
    AGREED = "agreed"  # 이자 약정 있음
    UNKNOWN = "unknown"  # 근거 없음 → 잔액 확정 보류 (S12)


class InterestTerms(Schema):
    kind: InterestKind = InterestKind.UNKNOWN
    annual_rate_pct: float | None = Field(default=None, ge=0, le=20)  # 약정일 때만
    basis_ref: str | None = None  # 근거 위치 (대화 조각·문서 ID). UNKNOWN이 아니면 필수

    @model_validator(mode="after")
    def _check(self) -> "InterestTerms":
        if self.kind is not InterestKind.UNKNOWN and not self.basis_ref:
            raise ValueError("무이자·약정은 근거(basis_ref)가 있어야 함")
        if (self.kind is InterestKind.AGREED) != (self.annual_rate_pct is not None):
            raise ValueError("이율은 이자 약정일 때만, 그리고 반드시 있어야 함")
        return self


class LoanStatus(StrEnum):
    PENDING_REVIEW = "pending_review"  # 후보. 필수 조건이 비었거나 사용자 확인 전
    ACTIVE = "active"  # 조건 확정, 상환 중
    COMPLETED = "completed"  # 서버가 완료 조건 확인 (잔액 0 · 증빙 · 양측 같은 버전)
    CANCELLED = "cancelled"


class RepaymentStatus(StrEnum):
    PENDING = "pending"  # 기록만 됨, 증빙 확인 전 → 잔액 계산에 넣지 않음
    CONFIRMED = "confirmed"
    REVERSED = "reversed"  # 취소·정정됨 → 완료였다면 재판단


class Repayment(Schema):
    repayment_id: str
    amount: Won = Field(gt=0)
    on: date
    evidence_ref: str | None = None
    # 원금·이자 배분. 서버 검증 전에는 None
    principal_applied: Won | None = Field(default=None, ge=0)
    interest_applied: Won | None = Field(default=None, ge=0)
    # 분할 상환(F05-03) 몇 회차인지. 분할로 정하지 않은 약속의 기록이면 None
    installment_no: int | None = Field(default=None, ge=1)
    status: RepaymentStatus = RepaymentStatus.PENDING

    @model_validator(mode="after")
    def _check(self) -> "Repayment":
        p, i = self.principal_applied, self.interest_applied
        if (p is None) != (i is None):
            raise ValueError("원금·이자 배분은 둘 다 채우거나 둘 다 비움")
        if p is not None and i is not None and p + i != self.amount:
            raise ValueError("원금 + 이자 배분이 상환액과 다름")
        if self.status is RepaymentStatus.CONFIRMED and not self.evidence_ref:
            raise ValueError("증빙 없이 확인된 상환은 없음")
        return self


class LoanAgreement(Schema):
    loan_id: str
    owner_id: str
    role: LoanRole  # 사용자(owner) 쪽 역할
    counterparty_ref: str  # 상대 식별자 (가상 B). 실명·연락처 저장 안 함
    principal: Won | None = Field(default=None, gt=0)  # None = 후보 단계에서 아직 모름
    due_on: date | None = None
    interest: InterestTerms = Field(default_factory=InterestTerms)
    # 분할 상환 횟수(F05-03). None = 분할로 정하지 않음(한 번에 갚기)
    installment_count: int | None = Field(default=None, ge=2, le=120)
    funded_status: FundedStatus = FundedStatus.UNKNOWN
    terms_version: int = Field(ge=1)  # 조건이 바뀌면(양측 확인 후) +1
    repayment_version: int = Field(default=0, ge=0)  # 상환 기록이 바뀌면 +1
    status: LoanStatus = LoanStatus.PENDING_REVIEW
    repayments: list[Repayment] = []
    source_refs: list[str] = []  # 조건을 뽑은 대화·문서 위치

    @model_validator(mode="after")
    def _check(self) -> "LoanAgreement":
        if self.status is not LoanStatus.PENDING_REVIEW and (
            self.principal is None or self.due_on is None
        ):
            raise ValueError("원금·기한이 비면 검토 대기(pending_review)여야 함")
        ids = [r.repayment_id for r in self.repayments]
        if len(ids) != len(set(ids)):
            raise ValueError("같은 상환 ID가 두 번 있음")
        if self.repayments and self.repayment_version == 0:
            raise ValueError("상환 기록이 있으면 repayment_version ≥ 1")
        if self.status is LoanStatus.COMPLETED:
            self._check_completed()
        return self

    def confirmed_principal_paid(self) -> int:
        """증빙 확인된 상환 중 원금으로 들어간 합.

        원금·이자 배분이 없는 입금은 무이자가 명시된(none_explicit) 차용에서만 전액 원금으로 본다.
        이자가 약정됐거나 모르면(unknown) 배분 확인 전까지 원금 상환으로 세지 않는다
        (리뷰 005 라운드 2).
        """
        free = self.interest.kind is InterestKind.NONE_EXPLICIT
        total = 0
        for r in self.repayments:
            if r.status is not RepaymentStatus.CONFIRMED:
                continue
            if r.principal_applied is not None:
                total += r.principal_applied
            elif free:
                total += r.amount
        return total

    def _check_completed(self) -> None:
        """completed의 최소 조건 (리뷰 005). 이 모델이 볼 수 있는 것만 검사한다.

        - 증빙 확인 전(pending) 상환이 남아 있으면 안 됨
        - 무이자 명시가 아니면 확인된 상환마다 원금·이자 배분이 있어야 함
        - 증빙 확인된 원금 상환 합 ≥ 원금
        양측 확인(LoanConfirmation)이 같은 terms_version·repayment_version인지는 이 모델 밖이라,
        완료 전이 함수(서버)가 확인과 저장을 한 번에(원자적으로) 처리한다.
        그 함수만 completed를 만든다.
        """
        if any(r.status is RepaymentStatus.PENDING for r in self.repayments):
            raise ValueError("증빙 확인 전 상환이 있으면 완료(completed) 불가")
        if self.interest.kind is not InterestKind.NONE_EXPLICIT and any(
            r.status is RepaymentStatus.CONFIRMED and r.principal_applied is None
            for r in self.repayments
        ):
            raise ValueError("무이자 명시가 없으면 원금·이자 배분 확인 전 완료(completed) 불가")
        if self.principal is None or self.confirmed_principal_paid() < self.principal:
            raise ValueError("증빙 확인된 원금 상환이 원금보다 적으면 완료(completed) 불가")


class LoanReasonCode(StrEnum):
    """차용 판정 이유. 기존 ReasonCode와 섞지 않는다. 기대값 확정(PM) 후 바뀔 수 있음."""

    # SILENT
    DUPLICATE_EVENT = "duplicate_event"  # 정확 중복
    SEMANTIC_DUPLICATE = "semantic_duplicate"  # 말만 다른 같은 요청 (S15)
    ALREADY_COMPLETED = "already_completed"  # 완료된 약속 (S13 재생)
    NOT_DEADLINE_YET = "not_deadline_yet"  # 알림 시점 아님 (S14-B)
    REMINDER_OFF = "reminder_off"  # 알림 끔·미설정 (S14-B)
    DECLINED_THIS_CYCLE = "declined_this_cycle"  # 이번 기한은 안 보내기로 함 (S14-C)
    ALREADY_RESPONDED = "already_responded"  # 상대가 이미 예정 응답 (S14-D)
    NEWER_EVENT_EXISTS = "newer_event_exists"  # 더 최근 이벤트가 먼저 반영됨
    # HOLD
    MISSING_TERMS = "missing_terms"  # 원금·기한 등 필수 조건 없음 (S10)
    INTEREST_UNKNOWN = "interest_unknown"  # 이자 근거 없음 → 잔액 보류 (S12)
    EVIDENCE_CONFLICT = "evidence_conflict"  # 증빙·금액 충돌 (S12)
    PAID_CLAIM_UNVERIFIED = "paid_claim_unverified"  # 상대가 갚았다고만 함 (S14-D)
    WAITING_OTHER_CONFIRMATION = "waiting_other_confirmation"  # 한쪽만 확인 (S13-B)
    # ACTION
    NEW_AGREEMENT_CANDIDATE = "new_agreement_candidate"  # 대화에서 약속 후보 (S10)
    RESCHEDULE_REQUESTED = "reschedule_requested"  # 기한 변경 요청 (S11)
    DEADLINE_REMINDER_DUE = "deadline_reminder_due"  # 알림 시점 도래 (S14-A)
    PARTIAL_REPAYMENT = "partial_repayment"  # 일부 상환 반영 (S12)
    FULLY_REPAID = "fully_repaid"  # 완료 조건 충족 (S13)
    CORRECTION_RECEIVED = "correction_received"  # 정정·증빙 취소로 재판단 (S15)

    # Personal 판단(PR #20)이 내는 이유 — PM 합의 12/17. 차용·공통 사용분
    # SILENT
    DEADLINE_PASSED = "deadline_passed"  # 알림 시점이 이미 지남 (S14)
    INACTIVE_AGREEMENT = "inactive_agreement"  # 끝났거나 멈춘 약속
    NO_NEW_FACTS = "no_new_facts"  # 이미 처리한 사건에 새 사실 없음
    UNRELATED_EVENT = "unrelated_event"  # 내 약속과 무관한 소식
    # HOLD
    AGREEMENT_UNCONFIRMED = "agreement_unconfirmed"  # 어떤 약속인지 확인 필요
    EVENT_ORDER_UNCERTAIN = "event_order_uncertain"  # 소식 발생 순서·현재 시점이 불분명
    EXECUTION_FAILED = "execution_failed"  # 판단 실행 실패 (모델 오류·예산 초과) → 사람 확인
    IMPACT_UNKNOWN = "impact_unknown"  # 실제 영향 여부 확인 필요
    PAYMENT_CHECK_REQUIRED = "payment_check_required"  # 알림 전에 입금 확인 필요 (S14)


class LoanCase(Schema):
    """이벤트 하나 × 차용 하나에 대한 판단 결과."""

    case_id: str
    event_id: str
    loan_id: str
    decision: Decision
    reasons: list[LoanReasonCode] = Field(min_length=1)
    summary: str
    checklist: list[str] = []  # 사용자가 확인할 것. HOLD면 필수
    artifact_ids: list[str] = []
    supersedes_case_id: str | None = None
    created_at: AwareDatetime

    @model_validator(mode="after")
    def _check(self) -> "LoanCase":
        if self.decision is Decision.HOLD and not self.checklist:
            raise ValueError("HOLD는 확인 항목(checklist)이 있어야 함")
        if self.decision is not Decision.ACTION and self.artifact_ids:
            raise ValueError("ACTION이 아니면 결과물을 만들지 않음")
        return self


class ArtifactKind(StrEnum):
    LOAN_DOC = "loan_doc"  # 차용증 (양측 확인 대상)
    AMENDMENT = "amendment"  # 변경 합의서 (양측 확인 대상)
    REMINDER = "reminder"  # 기한 스티커·메시지 (발송 승인 대상)
    REPLY = "reply"  # 상대 요청에 대한 회신 (발송 승인 대상)


DOCUMENT_KINDS = frozenset({ArtifactKind.LOAN_DOC, ArtifactKind.AMENDMENT})


class ConfirmationState(StrEnum):
    """문서 양측 확인 상태. 문구를 고치면 새 버전이 되고 옛 확인은 사라진다."""

    NONE = "none"
    OWNER_CONFIRMED = "owner_confirmed"
    COUNTERPARTY_CONFIRMED = "counterparty_confirmed"
    BOTH_CONFIRMED = "both_confirmed"
    CHANGE_REQUESTED = "change_requested"
    DECLINED = "declined"


class LoanSnapshot(Schema):
    """결과물을 만들 때 본 상태. 승인·확인 직전에 다시 비교해 다르면 stale."""

    terms_version: int = Field(ge=1)
    repayment_version: int = Field(ge=0)
    profile_version: int | None = Field(default=None, ge=1)  # 선호가 없으면 None
    latest_event_sequence: int = Field(ge=1)
    artifact_hash: str
    recipient_ref: str | None = None  # 발송 대상 (문서면 None)


class LoanArtifact(Schema):
    artifact_id: str
    case_id: str
    loan_id: str
    kind: ArtifactKind
    title: str
    body: str
    version: int = Field(ge=1)
    citations: list[Citation] = []
    evidence: list[EvidenceItem] = []
    snapshot: LoanSnapshot
    status: DraftStatus = DraftStatus.PENDING_APPROVAL  # 발송 승인 (reminder·reply)
    confirmation: ConfirmationState | None = None  # 양측 확인 (loan_doc·amendment)
    supersedes_artifact_id: str | None = None
    created_at: AwareDatetime

    @model_validator(mode="after")
    def _check(self) -> "LoanArtifact":
        is_doc = self.kind in DOCUMENT_KINDS
        if is_doc and self.confirmation is None:
            raise ValueError("문서는 확인 상태가 있어야 함 (처음엔 none)")
        if not is_doc and self.confirmation is not None:
            raise ValueError("메시지는 양측 확인 대상이 아님 (발송 승인만)")
        if is_doc and self.snapshot.recipient_ref is not None:
            raise ValueError("문서는 발송 대상이 없음")
        if not is_doc and self.snapshot.recipient_ref is None:
            raise ValueError("메시지는 발송 대상(recipient_ref)이 있어야 함")
        if is_doc and self.status is DraftStatus.MOCK_SENT:
            raise ValueError("문서 확인으로 자동 발송하지 않음")
        return self


class ActorRole(StrEnum):
    OWNER = "owner"  # 본인 세션 (A)
    COUNTERPARTY = "counterparty"  # 공유 토큰을 받은 가상 상대 (B)


class ConfirmTargetKind(StrEnum):
    DOCUMENT = "document"  # target_id = artifact_id, target_version = artifact version
    REPAYMENT = "repayment"  # target_id = loan_id, target_version = repayment_version


class ConfirmChoice(StrEnum):
    CONFIRM = "confirm"
    REQUEST_CHANGE = "request_change"
    DECLINE = "decline"


class LoanConfirmation(Schema):
    """한쪽의 확인 기록. 같은 대상·같은 버전·같은 해시에 양쪽 CONFIRM이 있어야 완료."""

    confirmation_id: str
    loan_id: str
    target_kind: ConfirmTargetKind
    target_id: str
    target_version: int = Field(ge=1)
    target_hash: str
    actor_role: ActorRole
    choice: ConfirmChoice
    confirmed_at: AwareDatetime


class LoanOutboxItem(Schema):
    """차용 모의 발송함 1건. artifact_id당 정확히 1건 (기존 OutboxItem과 타입 분리)."""

    outbox_id: str
    artifact_id: str
    recipient_ref: str
    saved_at: AwareDatetime


class ResponseChoice(StrEnum):
    PLANNED = "planned"  # 기한에 갚을 예정
    PAID_CLAIM = "paid_claim"  # 이미 갚았다고 함 → 증빙 확인 전 완료 아님
    RESCHEDULE = "reschedule"  # 날짜 조정 요청 → S11 흐름, 기존 기한은 그대로


class CounterpartyResponse(Schema):
    """가상 상대 B의 응답. 약속 변경이나 지급 증명이 아니다."""

    response_id: str
    outbox_id: str
    choice: ResponseChoice
    proposed_due_on: date | None = None
    at: AwareDatetime

    @model_validator(mode="after")
    def _check(self) -> "CounterpartyResponse":
        if (self.choice is ResponseChoice.RESCHEDULE) != (self.proposed_due_on is not None):
            raise ValueError("제안 날짜는 날짜 조정 응답에만, 그리고 반드시 있어야 함")
        return self

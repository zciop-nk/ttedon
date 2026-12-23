"""이용권 직접 입력·수정·사용량·문서 인식(intake) 입력 모양.

- 출력은 기존 `Pass` 그대로다. 여기 모델들은 API로 들어오는 입력을 정리한다.
- 직접 입력은 중첩(Pass 모양)을 기본으로 하고, 화면 폼에서 흔히 쓰는 납작한 필드도 받는다.
- 금액·횟수는 모르면 None으로 둔다. 추측해서 채우지 않는다.
"""

from datetime import date, datetime
from typing import Any

from pydantic import ConfigDict, Field, model_validator

from .common import PaymentMethod, Schema
from .pass_ import (
    ContractClause,
    GuaranteeStatus,
    Installment,
    Resolution,
)


class _In(Schema):
    pass


class MemberCreate(_In):
    member_id: str | None = Field(default=None, max_length=80)
    display_name: str | None = Field(default=None, max_length=80)


class BusinessCreate(_In):
    business_id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    branch: str | None = Field(default=None, max_length=80)
    biz_reg_no: str | None = Field(default=None, max_length=30)


class ContractCreate(_In):
    product_name: str = Field(min_length=1, max_length=120)
    total_sessions: int | None = Field(default=None, gt=0)
    price: int | None = Field(default=None, ge=0)
    signed_on: date
    expires_on: date | None = None
    prepayment_guarantee: GuaranteeStatus = GuaranteeStatus.UNKNOWN
    clauses: list[ContractClause] = []
    version: int | None = Field(default=None, ge=1)


class PaymentCreate(_In):
    method: PaymentMethod
    amount: int = Field(ge=0)
    paid_on: date
    card_label: str | None = Field(default=None, max_length=60)
    installment: Installment | None = None

    @model_validator(mode="after")
    def _installment_only_for_card_installment(self) -> "PaymentCreate":
        is_inst = self.method is PaymentMethod.CARD_INSTALLMENT
        if is_inst and self.installment is None:
            raise ValueError("card_installment에는 installment가 필요합니다")
        if not is_inst and self.installment is not None:
            raise ValueError("card_installment가 아니면 installment를 넣지 않습니다")
        return self


class UsageCreate(_In):
    used_sessions: int | None = Field(default=0, ge=0)
    last_used_on: date | None = None


def _pick(data: dict[str, Any], names: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for target, keys in names.items():
        for key in keys:
            if key in data and data[key] is not None:
                out[target] = data[key]
                break
    return out


_FLAT_KEYS = frozenset(
    (
        "business_id",
        "biz_id",
        "business_name",
        "biz_name",
        "name",
        "branch",
        "branch_name",
        "biz_reg_no",
        "business_reg_no",
        "product_name",
        "product",
        "total_sessions",
        "sessions",
        "price",
        "contract_price",
        "signed_on",
        "contract_date",
        "start_date",
        "expires_on",
        "expiry_date",
        "payment_method",
        "method",
        "payment_amount",
        "amount",
        "paid_on",
        "payment_date",
        "card_label",
        "installment",
        "used_sessions",
        "last_used_on",
    )
)


def _normalize_flat_pass(data: Any) -> Any:
    """납작한 폼 필드(business_name, product_name, payment_method …)를 중첩으로 옮긴다."""
    if not isinstance(data, dict):
        return data
    d = dict(data)
    consumed: set[str] = set()

    if "business" not in d:
        biz = _pick(
            d,
            {
                "business_id": ("business_id", "biz_id"),
                "name": ("business_name", "biz_name", "name"),
                "branch": ("branch", "branch_name"),
                "biz_reg_no": ("biz_reg_no", "business_reg_no"),
            },
        )
        if biz:
            d["business"] = biz
            consumed.update(
                (
                    "business_id",
                    "biz_id",
                    "business_name",
                    "biz_name",
                    "name",
                    "branch",
                    "branch_name",
                    "biz_reg_no",
                    "business_reg_no",
                )
            )

    if "contract" not in d:
        contract = _pick(
            d,
            {
                "product_name": ("product_name", "product"),
                "total_sessions": ("total_sessions", "sessions"),
                "price": ("price", "contract_price"),
                "signed_on": ("signed_on", "contract_date", "start_date"),
                "expires_on": ("expires_on", "expiry_date"),
            },
        )
        if contract:
            d["contract"] = contract
            consumed.update(
                (
                    "product_name",
                    "product",
                    "total_sessions",
                    "sessions",
                    "price",
                    "contract_price",
                    "signed_on",
                    "contract_date",
                    "start_date",
                    "expires_on",
                    "expiry_date",
                )
            )

    if "payment" not in d:
        pay = _pick(
            d,
            {
                "method": ("payment_method", "method"),
                "amount": ("payment_amount", "amount"),
                "paid_on": ("paid_on", "payment_date"),
                "card_label": ("card_label",),
                "installment": ("installment",),
            },
        )
        if pay:
            d["payment"] = pay
            consumed.update(
                (
                    "payment_method",
                    "method",
                    "payment_amount",
                    "amount",
                    "paid_on",
                    "payment_date",
                    "card_label",
                    "installment",
                )
            )

    if "usage" not in d:
        usage = _pick(d, {"used_sessions": ("used_sessions",), "last_used_on": ("last_used_on",)})
        if usage:
            d["usage"] = usage
            consumed.update(("used_sessions", "last_used_on"))

    for key in consumed:
        d.pop(key, None)
    return d


class PassCreate(_In):
    """직접 입력 등록. pass_id·member·usage는 비우면 서버가 만든다."""

    pass_id: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")
    member: MemberCreate | None = None
    business: BusinessCreate
    contract: ContractCreate
    payment: PaymentCreate
    usage: UsageCreate = Field(default_factory=UsageCreate)
    resolutions: list[Resolution] = []

    @model_validator(mode="before")
    @classmethod
    def _flat(cls, data: Any) -> Any:
        return _normalize_flat_pass(data)


class PassPatch(_In):
    """부분 수정. 중첩 묶음은 보낸 키만 깊게 합친다.

    expected_version은 필수다. 지금 `contract.version`과 다르면 409(stale).
    """

    expected_version: int = Field(ge=0)
    member: dict[str, Any] | None = None
    business: dict[str, Any] | None = None
    contract: dict[str, Any] | None = None
    payment: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _flat(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        d = dict(data)
        flat = {k: v for k, v in d.items() if k in _FLAT_KEYS}
        if flat:
            norm = _normalize_flat_pass(flat)
            for section in ("member", "business", "contract", "payment", "usage"):
                if isinstance(norm.get(section), dict):
                    explicit = d.get(section) if isinstance(d.get(section), dict) else {}
                    d[section] = {**norm[section], **explicit}
            for key in flat:
                d.pop(key, None)
        return d


class UsageRecordIn(_In):
    """사용량 기록. used_sessions(절대값) 또는 delta/sessions(증가분, 기본 1회).

    last_used_on/on을 비우면 오늘(KST)로 기록한다.
    """

    used_sessions: int | None = None
    delta: int | None = None
    sessions: int | None = None
    last_used_on: date | None = None
    on: date | None = None
    # 실제 이용 시각(선택) — 요일·시간대 이용 패턴(F02-01)에 쓴다. 없으면 기록 시각으로 대신한다
    used_at: datetime | None = None
    expected_version: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _one_mode(self) -> "UsageRecordIn":
        given = sum(x is not None for x in (self.used_sessions, self.delta, self.sessions))
        if given > 1:
            raise ValueError("used_sessions와 delta/sessions를 함께 보낼 수 없습니다")
        return self


class IntakeConfirmIn(Schema):
    """추출 초안에서 고친 값을 함께 보낼 수 있다. 비우면 저장된 초안 그대로 확정한다."""

    model_config = ConfigDict(extra="allow")
    pass_id: str | None = Field(default=None, max_length=80)
    member: dict[str, Any] | None = None
    business: dict[str, Any] | None = None
    contract: dict[str, Any] | None = None
    payment: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    draft: dict[str, Any] | None = None

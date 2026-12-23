"""구독·단건 결제 상태 머신 기반 — 플랜 카탈로그(가설 티어)·결제 전이·환불·구독.

원칙
- **실제 PG는 연결되지 않았다.** 상태를 바꾸는 결제 요청은 API에서
  ``PAYMENT_TEST_MODE=true``일 때만 통과하고, 기본(false)이면 ``501 payment_not_configured``다.
  여기서 만드는 결제·환불은 전부 테스트 모드의 모의 기록(``real_payment: false``)이다.
- 플랜 가격(2,900 / 3,900 / 4,900 / 9,900 / 구독 4,900·8,900)은 전부 **실험안(가설)**이며
  카탈로그의 모든 플랜에 ``hypothesis: true``를 명시한다.
- 결제 시도는 ``idempotency_key``로 중복을 막는다: 같은 소유자·같은 키·같은 요청은 처음 결제를
  그대로 돌려주고(1건), 같은 키에 다른 요청이면 409 ``idempotency_conflict``.
- 상태 전이는 ``pending → paid → (partially_refunded → refunded) | cancelled | failed``.
  허용되지 않은 전이(환불 완료 후 다시 취소 등)는 409 ``invalid_transition``.
- 환불은 전액·부분(남은 환불 가능액 이내)만 가능하며 중복 환불은 0건이다.
"""

from __future__ import annotations

import calendar
import hashlib
import hmac
import secrets
from datetime import date, datetime
from typing import Any

from app.approval.store import now
from app.v15.common import KST, as_date

# ---------------------------------------------------------------- 플랜 카탈로그 (가설)

CURRENCY = "KRW"
CATALOG_VERSION = "2026-12-22.hypothesis"
HYPOTHESIS_NOTE = (
    "모든 가격은 실험안(가설)이며 최종 확정·법무 검토 전이에요. "
    "실제 PG 결제는 아직 연결되지 않았어요."
)

PLANS: list[dict[str, Any]] = [
    {
        "plan_id": "report_single",
        "name": "단건 안심 리포트",
        "kind": "one_time",
        "price_krw": 2900,
        "period": None,
        "tier": "phase1_exp",
        "hypothesis": True,
        "includes": [
            "블러 해제(계약서 원문 하이라이트)",
            "양도비·위약금 계산표",
            "회당가 비교",
            "센터 확인 질문 5개",
            "PDF 저장",
        ],
        "note": "가설 가격 · 결제 전 약관 동의 필요",
    },
    {
        "plan_id": "seller_verified_link",
        "name": "판매자 인증 링크",
        "kind": "one_time",
        "price_krw": 3900,
        "period": None,
        "tier": "phase1_exp",
        "hypothesis": True,
        "includes": ["떼돈 확인됨 공개 공유 링크(/r/[token])", "개인정보 자동 마스킹"],
        "note": "가설 가격",
    },
    {
        "plan_id": "transfer_package",
        "name": "양도 패키지",
        "kind": "one_time",
        "price_krw": 4900,
        "period": None,
        "tier": "phase1_exp",
        "hypothesis": True,
        "includes": ["단건 리포트", "인증 링크", "명의 변경·입금 확인 체크리스트"],
        "note": "가설 가격",
    },
    {
        "plan_id": "work_package",
        "name": "업무 패키지",
        "kind": "one_time",
        "price_krw": 9900,
        "period": None,
        "tier": "phase2_exp",
        "hypothesis": True,
        "includes": ["장기 업무 위임", "결과물 PDF", "성과 영수증"],
        "note": "가설 가격",
    },
    {
        "plan_id": "subscription_personal",
        "name": "구독 — 개인",
        "kind": "subscription",
        "price_krw": 4900,
        "period": "monthly",
        "tier": "phase3_exp",
        "hypothesis": True,
        "includes": ["무제한 기본 관리", "고급 알림", "월간 리포트"],
        "note": "가설 가격 · 언제든 해지, 다음 결제일까지 이용",
    },
    {
        "plan_id": "subscription_family",
        "name": "구독 — 가족",
        "kind": "subscription",
        "price_krw": 8900,
        "period": "monthly",
        "tier": "phase3_exp",
        "hypothesis": True,
        "max_members": 5,
        "max_members_hypothesis": True,
        "includes": ["가족 구성원 최대 5명(가설) 읽기 공유", "통합 최적화"],
        "note": "가설 가격",
    },
]
PLANS_BY_ID: dict[str, dict[str, Any]] = {p["plan_id"]: p for p in PLANS}

REFUND_POLICY_HYPOTHESIS = {
    "hypothesis": True,
    "summary": [
        "리포트가 열리기 전(결제 후 5분 내·미열람)에는 전액 환불(가설)",
        "열람 후에는 디지털 콘텐츠 특성상 환불 제한. 단 점검 오류면 전액 환불(가설)",
        "중복·오류 결제는 24시간 내 자동 취소(가설)",
        "모든 약관은 PG 계약·법무 검토 후 확정",
    ],
    "max_days": 14,
    "consumer_note": "14일 청약철회 예외(디지털 콘텐츠) 고지 필요(가설)",
}

# ---------------------------------------------------------------- 청약철회 제한 고지·동의

# 결제 전 고지 문안(전자상거래법 제17조 제2항 제5호 — 즉시 제공 디지털 콘텐츠의 청약철회 제한).
# 프런트 체크아웃 화면(lib/checkout.ts)의 WITHDRAWAL_CONSENT_WORDING 과 같은 문구·버전이어야 한다.
# 서버는 자유 입력 문구를 저장하지 않고, 버전 이름과 문구 해시·동의 시각만 최소한으로 남긴다.
WITHDRAWAL_CONSENT_VERSION = "2026-12-23.v1"
WITHDRAWAL_CONSENT_VERSIONS = (WITHDRAWAL_CONSENT_VERSION,)
WITHDRAWAL_CONSENT_LAW_REF = "전자상거래 등에서의 소비자보호에 관한 법률 제17조 제2항 제5호"
WITHDRAWAL_CONSENT_WORDING = (
    "나는 이 상품이 결제 즉시 제공이 시작되는 디지털 콘텐츠이며, "
    "콘텐츠를 열람한 경우 청약철회가 제한된다는 사실을 확인했습니다. "
    f"({WITHDRAWAL_CONSENT_LAW_REF})"
)

# 실결제 완료(real_payment)로 인정할 PG. 이 밖의 값은 실결제 게이트에서 열람을 허용하지 않는다.
REAL_PAYMENT_PROVIDERS = ("toss", "portone")

# ---------------------------------------------------------------- 상태 머신

PENDING = "pending"
PAID = "paid"
FAILED = "failed"
CANCELLED = "cancelled"
PARTIALLY_REFUNDED = "partially_refunded"
REFUNDED = "refunded"
STATUSES = (PENDING, PAID, FAILED, CANCELLED, PARTIALLY_REFUNDED, REFUNDED)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    PENDING: frozenset({PAID, FAILED, CANCELLED}),
    PAID: frozenset({PARTIALLY_REFUNDED, REFUNDED}),
    PARTIALLY_REFUNDED: frozenset({PARTIALLY_REFUNDED, REFUNDED}),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
    REFUNDED: frozenset(),
}

STATUS_LABEL = {
    PENDING: "결제 대기",
    PAID: "결제 완료",
    FAILED: "결제 실패",
    CANCELLED: "결제 취소",
    PARTIALLY_REFUNDED: "부분 환불",
    REFUNDED: "환불 완료",
}

COLLECTION_PAYMENT = "payment"
COLLECTION_SUBSCRIPTION = "subscription"
COLLECTION_IDEM = "idem"
COLLECTION_REFUND_IDEM = "refund_idem"


class BillingError(Exception):
    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def _iso(moment: datetime | None = None) -> str:
    return (moment or now()).astimezone(KST).isoformat()


def _new_id(prefix: str, nbytes: int = 9) -> str:
    return f"{prefix}-{secrets.token_urlsafe(nbytes)}"


def _add_one_month(day: date) -> date:
    year = day.year + (1 if day.month == 12 else 0)
    month = 1 if day.month == 12 else day.month + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _idem_key(prefix: str, principal: str, idempotency_key: str) -> str:
    return f"{prefix}:{principal}|{idempotency_key}"


def _clean_idem(idempotency_key: str | None) -> str:
    text = (idempotency_key or "").strip()
    if not text:
        raise BillingError(422, "idempotency_key_required", "멱등키(idempotency_key)가 필요해요")
    if len(text) > 120:
        raise BillingError(422, "invalid_idempotency_key", "멱등키는 120자 이하여야 해요")
    return text


def build_withdrawal_consent(
    *,
    agreed: bool,
    wording_version: str | None = None,
    client_agreed_at: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """결제 전 청약철회 제한 고지 동의를 검증하고 저장용 최소 메타를 만든다.

    - ``agreed=False`` → 422 ``withdrawal_consent_required`` (동의 없이는 결제 시도를 만들지 않는다)
    - 모르는 문구 버전 → 422 ``invalid_consent_version``
    - 동의 시각은 서버 시계(KST)를 ``withdrawn_consent_at`` 으로 남기고, 브라우저가 보낸 시각은
      참고값(``client_agreed_at``)으로만 둔다. 문구 원문은 저장하지 않고 SHA-256 해시·버전만 남긴다.
    """
    if not agreed:
        raise BillingError(
            422,
            "withdrawal_consent_required",
            "디지털 콘텐츠 청약철회 제한 안내에 동의해야 결제를 진행할 수 있어요",
        )
    version = str(wording_version or WITHDRAWAL_CONSENT_VERSION).strip()
    if version not in WITHDRAWAL_CONSENT_VERSIONS:
        raise BillingError(
            422,
            "invalid_consent_version",
            f"알 수 없는 청약철회 고지 문구 버전이에요: {version}",
            {"allowed_versions": list(WITHDRAWAL_CONSENT_VERSIONS)},
        )
    client_at = str(client_agreed_at).strip() if client_agreed_at else None
    if client_at is not None and len(client_at) > 40:
        raise BillingError(422, "invalid_consent_time", "동의 시각 값은 40자 이하여야 해요")
    return {
        "agreed": True,
        "withdrawn_consent_at": _iso(at),
        "wording_version": version,
        "wording_sha256": hashlib.sha256(WITHDRAWAL_CONSENT_WORDING.encode("utf-8")).hexdigest(),
        "law_ref": WITHDRAWAL_CONSENT_LAW_REF,
        "client_agreed_at": client_at,
    }


# ---------------------------------------------------------------- 카탈로그


def plan_catalog(
    *,
    payment_test_mode: bool,
    billing_provider: str = "none",
    provider_configured: bool = False,
    missing_env: list[str] | None = None,
) -> dict[str, Any]:
    """플랜 카탈로그. 모든 항목이 가설(실험안)이며 실제 PG는 BILLING_PROVIDER로 켠다."""
    real_pg_connected = bool(provider_configured)
    payment_configured = bool(payment_test_mode or provider_configured)
    return {
        "catalog_version": CATALOG_VERSION,
        "currency": CURRENCY,
        "hypothesis": True,
        "tier_status": "hypothesis",
        "note": HYPOTHESIS_NOTE,
        "real_pg_connected": real_pg_connected,
        "payment_test_mode": bool(payment_test_mode),
        "billing_provider": billing_provider,
        "payment_gate": {
            "payment_configured": payment_configured,
            "real_pg_connected": real_pg_connected,
            "billing_provider": billing_provider,
            "provider_configured": bool(provider_configured),
            "missing_env": list(missing_env or []),
            "default_without_test_mode": {
                "status": 501,
                "error": "payment_not_configured",
            },
            "provider_not_configured": {
                "status": 503,
                "error": "payment_provider_not_configured",
            },
            "note": (
                "실제 PG가 연결되지 않아 PAYMENT_TEST_MODE=false(기본)에서는 결제 시도가 "
                "501 payment_not_configured로 거절돼요. 테스트 모드에서만 모의 결제로 "
                "상태 전이를 검증할 수 있어요. BILLING_PROVIDER=toss|portone인데 키가 "
                "비어 있으면 503 payment_provider_not_configured로 거절해요."
            ),
        },
        "plans": [dict(p) for p in PLANS],
        "plan_count": len(PLANS),
        "refund_policy_hypothesis": REFUND_POLICY_HYPOTHESIS,
        "refund_policy_enforced": _enforced_refund_policy(),
        "prices_are_hypothesis": True,
    }


def _enforced_refund_policy() -> dict[str, Any]:
    """코드로 강제하는 환불 규칙(P-11). refund_rules가 service를 쓰므로 함수 안에서 읽는다."""
    from app.billing import refund_rules

    return refund_rules.REFUND_POLICY


def _require_plan(plan_id: str) -> dict[str, Any]:
    plan = PLANS_BY_ID.get(str(plan_id or "").strip())
    if plan is None:
        raise BillingError(
            422,
            "unknown_plan",
            f"알 수 없는 플랜이에요: {plan_id}",
            {"available_plans": [p["plan_id"] for p in PLANS]},
        )
    return plan


# ---------------------------------------------------------------- 공개 모양


def _public_content(payment: dict[str, Any]) -> dict[str, Any] | None:
    """결제에 묶인 유료 결과와 열람 기록(없으면 None)."""
    content = payment.get("content")
    if not isinstance(content, dict) or not content:
        return None
    return {
        "kind": content.get("kind"),
        "content_id": content.get("content_id"),
        "linked_at": content.get("linked_at"),
        "viewed": bool(content.get("viewed_at")),
        "viewed_at": content.get("viewed_at"),
        "views": int(content.get("views") or 0),
    }


def _public_payment(payment: dict[str, Any]) -> dict[str, Any]:
    """응답용 결제 (소유자 내부 식별자·세션 ID는 내보내지 않는다)."""
    status = payment.get("status")
    amount = int(payment.get("amount_krw") or 0)
    refunded = int(payment.get("refunded_krw") or 0)
    refundable = max(amount - refunded, 0) if status in (PAID, PARTIALLY_REFUNDED) else 0
    return {
        "payment_id": payment["payment_id"],
        "plan_id": payment["plan_id"],
        "plan_name": payment.get("plan_name"),
        "kind": payment.get("kind"),
        "amount_krw": amount,
        "currency": payment.get("currency", CURRENCY),
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "refunded_krw": refunded,
        "refundable_krw": refundable,
        "refunds": list(payment.get("refunds") or []),
        "idempotency_key": payment.get("idempotency_key"),
        "experiment_arm": payment.get("experiment_arm"),
        "test_mode": bool(payment.get("test_mode")),
        "real_payment": bool(payment.get("real_payment")),
        "pg_provider": payment.get("pg_provider"),
        "pg_tx_id": payment.get("pg_tx_id"),
        "withdrawn_consent_at": (payment.get("withdrawal_consent") or {}).get(
            "withdrawn_consent_at"
        ),
        "withdrawal_consent_version": (payment.get("withdrawal_consent") or {}).get(
            "wording_version"
        ),
        "withdrawal_consent": (
            dict(payment["withdrawal_consent"]) if payment.get("withdrawal_consent") else None
        ),
        "failure_reason": payment.get("failure_reason"),
        "created_at": payment.get("created_at"),
        "updated_at": payment.get("updated_at"),
        "paid_at": payment.get("paid_at"),
        "failed_at": payment.get("failed_at"),
        "cancelled_at": payment.get("cancelled_at"),
        "refunded_at": payment.get("refunded_at"),
        "content": _public_content(payment),
        "status_history": list(payment.get("status_history") or []),
        "hypothesis": True,
        "note": (
            "테스트 모드 모의 결제 기록이에요. 실제 카드 승인·청구·환불은 일어나지 않아요."
            if payment.get("test_mode")
            else (
                f"{payment.get('pg_provider') or 'PG'} 승인·조회 API로 확인된 결제 기록이에요."
                if payment.get("real_payment")
                else None
            )
        ),
    }


def _public_subscription(sub: dict[str, Any]) -> dict[str, Any]:
    return {
        "subscription_id": sub["subscription_id"],
        "plan_id": sub["plan_id"],
        "plan_name": sub.get("plan_name"),
        "status": sub["status"],
        "monthly_price_krw": sub.get("monthly_price_krw"),
        "currency": sub.get("currency", CURRENCY),
        "started_on": sub.get("started_on"),
        "current_period_start": sub.get("current_period_start"),
        "current_period_end": sub.get("current_period_end"),
        "next_billing_on": sub.get("next_billing_on"),
        "access_until": sub.get("access_until"),
        "cancel_at_period_end": bool(sub.get("cancel_at_period_end")),
        "cancelled_at": sub.get("cancelled_at"),
        "payment_ids": list(sub.get("payment_ids") or []),
        "test_mode": bool(sub.get("test_mode")),
        "real_payment": False,
        "hypothesis": True,
        "created_at": sub.get("created_at"),
        "updated_at": sub.get("updated_at"),
    }


def _require_payment(reg, payment_id: str) -> dict[str, Any]:
    payment = reg.get(COLLECTION_PAYMENT, payment_id)
    if payment is None:
        raise BillingError(404, "payment_not_found", f"결제 기록을 찾을 수 없어요: {payment_id}")
    return payment


def _require_owned_payment(reg, payment_id: str, principal: str) -> dict[str, Any]:
    payment = _require_payment(reg, payment_id)
    if payment.get("owner_principal") != principal:
        raise BillingError(403, "forbidden", "이 결제에 접근할 권한이 없어요")
    return payment


def _transition(payment: dict[str, Any], to: str, *, at: str, reason: str) -> dict[str, Any]:
    frm = payment.get("status") or PENDING
    allowed = ALLOWED_TRANSITIONS.get(frm, frozenset())
    if to not in allowed:
        raise BillingError(
            409,
            "invalid_transition",
            f"'{STATUS_LABEL.get(frm, frm)}' 결제는 '{STATUS_LABEL.get(to, to)}'로 바꿀 수 없어요",
            {"from": frm, "to": to, "allowed": sorted(allowed)},
        )
    payment["status"] = to
    payment["updated_at"] = at
    payment.setdefault("status_history", []).append(
        {"from": frm, "to": to, "at": at, "reason": reason}
    )
    return payment


def _build_payment(
    *,
    principal: str,
    session_id: str,
    plan: dict[str, Any],
    amount_krw: int,
    idempotency_key: str,
    experiment_arm: str | None,
    at: str,
    test_mode: bool = True,
    pg_provider: str = "test",
    withdrawal_consent: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "payment_id": _new_id("pay", 12),
        "owner_principal": principal,
        "owner_session_id": session_id,
        "plan_id": plan["plan_id"],
        "plan_name": plan["name"],
        "kind": plan["kind"],
        "amount_krw": int(amount_krw),
        "currency": CURRENCY,
        "status": PENDING,
        "idempotency_key": idempotency_key,
        "experiment_arm": experiment_arm,
        "test_mode": bool(test_mode),
        "real_payment": False,
        "pg_provider": pg_provider,
        "pg_tx_id": None,
        "refunded_krw": 0,
        "refunds": [],
        "failure_reason": None,
        "created_at": at,
        "updated_at": at,
        "paid_at": None,
        "failed_at": None,
        "cancelled_at": None,
        "refunded_at": None,
        "withdrawal_consent": dict(withdrawal_consent) if withdrawal_consent else None,
        "status_history": [{"from": None, "to": PENDING, "at": at, "reason": "created"}],
    }


# ---------------------------------------------------------------- 결제 시도·승인·실패


def create_payment(
    reg,
    *,
    principal: str,
    session_id: str,
    plan_id: str,
    idempotency_key: str,
    amount_krw: int | None = None,
    experiment_arm: str | None = None,
    test_mode: bool = True,
    pg_provider: str = "test",
    withdrawal_consent: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """결제 시도(pending) 생성. (payment, 새로 만들었는지)

    ``test_mode=False``·``pg_provider=toss|portone``은 실제 PG 결제의 대기 레코드다(아직 paid 아님).
    ``withdrawal_consent``는 ``build_withdrawal_consent``가 만든 최소 메타를 그대로 저장한다.
    """
    key = _clean_idem(idempotency_key)
    plan = _require_plan(plan_id)
    expected = int(plan["price_krw"])
    if amount_krw is not None and int(amount_krw) != expected:
        raise BillingError(
            422,
            "amount_mismatch",
            f"결제 금액이 플랜 가격과 달라요. '{plan['name']}'은(는) {expected:,}원이에요",
            {
                "expected_amount_krw": expected,
                "received_amount_krw": int(amount_krw),
                "plan_id": plan["plan_id"],
            },
        )
    fingerprint = {"plan_id": plan["plan_id"], "amount_krw": expected}
    idem_key = _idem_key("pay", principal, key)
    with reg.lock:
        hit = reg.get(COLLECTION_IDEM, idem_key)
        if hit is not None:
            if hit.get("fingerprint") != fingerprint:
                raise BillingError(
                    409,
                    "idempotency_conflict",
                    "같은 멱등키로 다른 결제 요청을 보낼 수 없어요",
                    {"idempotency_key": key, "existing": hit.get("fingerprint")},
                )
            existing = reg.get(COLLECTION_PAYMENT, hit["payment_id"])
            if existing is None:  # pragma: no cover - 저장소 손상 방어
                raise BillingError(409, "idempotency_conflict", "멱등 기록을 찾을 수 없어요")
            return {**_public_payment(existing), "idempotent_replay": True}, False
        at = _iso()
        payment = _build_payment(
            principal=principal,
            session_id=session_id,
            plan=plan,
            amount_krw=expected,
            idempotency_key=key,
            experiment_arm=experiment_arm,
            at=at,
            test_mode=test_mode,
            pg_provider=pg_provider,
            withdrawal_consent=withdrawal_consent,
        )
        reg.put(COLLECTION_PAYMENT, payment["payment_id"], payment)
        reg.put(
            COLLECTION_IDEM,
            idem_key,
            {
                "type": "payment",
                "payment_id": payment["payment_id"],
                "fingerprint": fingerprint,
                "created_at": at,
            },
        )
    return {**_public_payment(payment), "idempotent_replay": False}, True


def get_payment(reg, payment_id: str, *, principal: str) -> dict[str, Any]:
    return _public_payment(_require_owned_payment(reg, payment_id, principal))


def get_payment_record(reg, payment_id: str, *, principal: str) -> dict[str, Any]:
    """소유자 확인을 거친 내부 결제 레코드(API의 PG 어댑터용). 응답에 그대로 내보내지 않는다."""
    return _require_owned_payment(reg, payment_id, principal)


def get_payment_record_unscoped(reg, payment_id: str) -> dict[str, Any] | None:
    """웹훅 PG 교차 확인용 결제 레코드(웹훅은 서명·PG 조회로 이미 인증됨)."""
    return reg.get(COLLECTION_PAYMENT, payment_id)


def list_payments(reg, *, principal: str) -> dict[str, Any]:
    rows = reg.list_where(COLLECTION_PAYMENT, owner_principal=principal)
    rows.sort(key=lambda p: p.get("created_at") or "")
    payments = [_public_payment(p) for p in rows]
    paid_rows = [p for p in rows if p.get("status") in (PAID, PARTIALLY_REFUNDED, REFUNDED)]
    total_paid = sum(int(p["amount_krw"]) for p in paid_rows)
    total_refunded = sum(int(p.get("refunded_krw") or 0) for p in rows)
    any_real = any(bool(p.get("real_payment")) for p in rows)
    return {
        "count": len(payments),
        "payments": payments,
        "total_paid_krw": total_paid,
        "total_refunded_krw": total_refunded,
        "net_paid_krw": total_paid - total_refunded,
        "note": (
            "합계는 PG 승인·조회로 확인된 결제 기록과 테스트 모드 기록을 함께 포함해요."
            if any_real
            else "합계는 테스트 모드 모의 결제 기준이며 실제 청구액이 아니에요."
        ),
    }


def approve_payment(
    reg, payment_id: str, *, principal: str, amount_krw: int | None = None
) -> dict[str, Any]:
    """승인(pending → paid). 이미 승인된 결제는 같은 결과를 돌려주고 다시 청구하지 않는다."""
    with reg.lock:
        payment = _require_owned_payment(reg, payment_id, principal)
        status = payment.get("status")
        if status == PAID:
            return {**_public_payment(payment), "idempotent_replay": True, "changed": False}
        if status != PENDING:
            raise BillingError(
                409,
                "invalid_transition",
                f"'{STATUS_LABEL.get(status, status)}' 결제는 승인할 수 없어요",
                {"from": status, "to": PAID, "allowed": sorted(ALLOWED_TRANSITIONS[status])},
            )
        if amount_krw is not None and int(amount_krw) != int(payment["amount_krw"]):
            raise BillingError(
                422,
                "amount_mismatch",
                "승인 금액이 결제 시도 금액과 달라요",
                {
                    "expected_amount_krw": int(payment["amount_krw"]),
                    "received_amount_krw": int(amount_krw),
                },
            )
        at = _iso()
        _transition(payment, PAID, at=at, reason="approved_test_mode")
        payment["paid_at"] = at
        payment["pg_tx_id"] = f"test-tx-{payment['payment_id']}"
        reg.put(COLLECTION_PAYMENT, payment_id, payment)
        return {**_public_payment(payment), "idempotent_replay": False, "changed": True}


def approve_provider_payment(
    reg,
    payment_id: str,
    *,
    principal: str,
    provider: str,
    tx_id: str | None,
    amount_krw: int | None = None,
    paid_at: str | None = None,
) -> dict[str, Any]:
    """실제 PG 승인·조회 확인 뒤 pending → paid. 이미 paid면 다시 바꾸지 않고 그대로 돌려준다.

    호출자(API)는 어댑터가 주문 금액·주문번호를 대조한 뒤에만 이 함수를 부른다.
    ``amount_krw``가 있으면 로컬 결제 금액과 한 번 더 대조한다.
    """
    if provider not in ("toss", "portone"):
        raise BillingError(400, "invalid_provider", f"지원하지 않는 PG예요: {provider}")
    with reg.lock:
        payment = _require_owned_payment(reg, payment_id, principal)
        status = payment.get("status")
        if status == PAID:
            return {**_public_payment(payment), "idempotent_replay": True, "changed": False}
        if status != PENDING:
            raise BillingError(
                409,
                "invalid_transition",
                f"'{STATUS_LABEL.get(status, status)}' 결제는 PG 승인으로 바꿀 수 없어요",
                {"from": status, "to": PAID, "allowed": sorted(ALLOWED_TRANSITIONS[status])},
            )
        if amount_krw is not None and int(amount_krw) != int(payment["amount_krw"]):
            raise BillingError(
                400,
                "amount_mismatch",
                "승인 금액이 결제 시도 금액과 달라요",
                {
                    "expected_amount_krw": int(payment["amount_krw"]),
                    "received_amount_krw": int(amount_krw),
                },
            )
        at = paid_at or _iso()
        _transition(payment, PAID, at=at, reason=f"approved_{provider}")
        payment["paid_at"] = at
        payment["pg_provider"] = provider
        payment["pg_tx_id"] = (tx_id or "").strip() or None
        payment["real_payment"] = True
        payment["test_mode"] = False
        reg.put(COLLECTION_PAYMENT, payment_id, payment)
        return {**_public_payment(payment), "idempotent_replay": False, "changed": True}


def fail_payment(
    reg, payment_id: str, *, principal: str, reason: str | None = None
) -> dict[str, Any]:
    """결제 실패 처리(pending → failed). 이미 실패면 같은 결과(멱등)."""
    with reg.lock:
        payment = _require_owned_payment(reg, payment_id, principal)
        status = payment.get("status")
        if status == FAILED:
            return {**_public_payment(payment), "idempotent_replay": True, "changed": False}
        if status != PENDING:
            raise BillingError(
                409,
                "invalid_transition",
                f"'{STATUS_LABEL.get(status, status)}' 결제는 실패 처리할 수 없어요",
                {"from": status, "to": FAILED, "allowed": sorted(ALLOWED_TRANSITIONS[status])},
            )
        at = _iso()
        _transition(payment, FAILED, at=at, reason=reason or "card_declined_test_mode")
        payment["failed_at"] = at
        payment["failure_reason"] = reason or "card_declined"
        payment["pg_tx_id"] = None
        reg.put(COLLECTION_PAYMENT, payment_id, payment)
        return {**_public_payment(payment), "idempotent_replay": False, "changed": True}


# ---------------------------------------------------------------- 취소·환불


def _refund(
    reg,
    payment: dict[str, Any],
    *,
    amount_krw: int | None,
    reason: str | None,
    idempotency_key: str | None,
    at: str,
    real_refund: bool = False,
    provider_cancel_id: str | None = None,
) -> dict[str, Any]:
    status = payment.get("status")
    total = int(payment["amount_krw"])
    refunded = int(payment.get("refunded_krw") or 0)
    remaining = total - refunded
    if status not in (PAID, PARTIALLY_REFUNDED):
        raise BillingError(
            409,
            "invalid_transition",
            f"'{STATUS_LABEL.get(status, status)}' 결제는 환불할 수 없어요",
            {
                "from": status,
                "to": REFUNDED,
                "allowed": sorted(ALLOWED_TRANSITIONS.get(status, frozenset())),
            },
        )
    if remaining <= 0:
        raise BillingError(
            409, "already_refunded", "이미 전액 환불된 결제예요", {"refundable_krw": 0}
        )
    amount = remaining if amount_krw is None else int(amount_krw)
    if amount <= 0 or amount > remaining:
        raise BillingError(
            422,
            "invalid_refund_amount",
            f"환불 금액은 1원 이상, 남은 환불 가능액 {remaining:,}원 이하이어야 해요",
            {"refundable_krw": remaining, "received_amount_krw": amount},
        )
    new_refunded = refunded + amount
    is_full = new_refunded >= total
    refund = {
        "refund_id": _new_id("rfd", 9),
        "amount_krw": amount,
        "type": "full" if is_full else "partial",
        "reason": reason or "user_requested",
        "idempotency_key": idempotency_key,
        "at": at,
        "test_mode": not real_refund,
        "real_refund": bool(real_refund),
        "provider_cancel_id": provider_cancel_id,
    }
    payment.setdefault("refunds", []).append(refund)
    payment["refunded_krw"] = new_refunded
    _transition(
        payment,
        REFUNDED if is_full else PARTIALLY_REFUNDED,
        at=at,
        reason=f"refund_full:{refund['reason']}"
        if is_full
        else f"refund_partial:{refund['reason']}",
    )
    if is_full:
        payment["refunded_at"] = at
    return refund


def refund_payment(
    reg,
    payment_id: str,
    *,
    principal: str,
    amount_krw: int | None = None,
    reason: str | None = None,
    idempotency_key: str | None = None,
    real_refund: bool = False,
    provider_cancel_id: str | None = None,
) -> dict[str, Any]:
    """환불(전액: amount 생략 / 부분: amount 지정). 같은 멱등키는 같은 환불 결과를 돌려준다.

    PG 취소 API로 이미 취소를 확인한 뒤 기록할 때만 ``real_refund``·``provider_cancel_id``를 쓴다.
    """
    requested = "full" if amount_krw is None else int(amount_krw)
    key = (idempotency_key or "").strip() or None
    refund_idem_key = f"{payment_id}|{key}" if key else None
    with reg.lock:
        payment = _require_owned_payment(reg, payment_id, principal)
        if refund_idem_key is not None:
            hit = reg.get(COLLECTION_REFUND_IDEM, refund_idem_key)
            if hit is not None:
                if hit.get("requested") != requested:
                    raise BillingError(
                        409,
                        "idempotency_conflict",
                        "같은 환불 멱등키로 다른 금액을 요청할 수 없어요",
                        {"idempotency_key": key, "existing": hit.get("requested")},
                    )
                return {
                    **_public_payment(payment),
                    "idempotent_replay": True,
                    "changed": False,
                    "last_refund": next(
                        (
                            r
                            for r in payment.get("refunds", [])
                            if r.get("refund_id") == hit.get("refund_id")
                        ),
                        None,
                    ),
                }
        at = _iso()
        refund = _refund(
            reg,
            payment,
            amount_krw=amount_krw,
            reason=reason,
            idempotency_key=key,
            at=at,
            real_refund=real_refund,
            provider_cancel_id=provider_cancel_id,
        )
        reg.put(COLLECTION_PAYMENT, payment_id, payment)
        if refund_idem_key is not None:
            reg.put(
                COLLECTION_REFUND_IDEM,
                refund_idem_key,
                {
                    "payment_id": payment_id,
                    "requested": requested,
                    "resolved_amount_krw": refund["amount_krw"],
                    "refund_id": refund["refund_id"],
                    "at": at,
                },
            )
        return {
            **_public_payment(payment),
            "idempotent_replay": False,
            "changed": True,
            "last_refund": refund,
        }


def cancel_payment(
    reg,
    payment_id: str,
    *,
    principal: str,
    reason: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """결제 취소.

    - pending → cancelled (청구 전이면 그냥 취소)
    - paid → 전액 환불(refunded). 결제 직후 취소는 전액 환불이다.
    - 이미 cancelled/refunded → 같은 결과(멱등, 다시 환불하지 않음)
    """
    with reg.lock:
        payment = _require_owned_payment(reg, payment_id, principal)
        status = payment.get("status")
        if status in (CANCELLED, REFUNDED):
            return {**_public_payment(payment), "idempotent_replay": True, "changed": False}
        if status == FAILED:
            raise BillingError(
                409,
                "invalid_transition",
                "'결제 실패' 결제는 취소할 수 없어요",
                {"from": status, "to": CANCELLED, "allowed": []},
            )
        if status == PARTIALLY_REFUNDED:
            raise BillingError(
                409,
                "invalid_transition",
                "이미 부분 환불된 결제예요. 남은 금액은 환불(refund)로 처리해 주세요",
                {"from": status, "to": CANCELLED, "allowed": sorted(ALLOWED_TRANSITIONS[status])},
            )
        at = _iso()
        refund = None
        if status == PENDING:
            _transition(payment, CANCELLED, at=at, reason=reason or "cancelled_before_charge")
            payment["cancelled_at"] = at
        else:  # PAID → 전액 환불
            refund = _refund(
                reg,
                payment,
                amount_krw=None,
                reason=reason or "cancelled_after_payment",
                idempotency_key=(idempotency_key or "").strip() or None,
                at=at,
            )
            payment["cancelled_at"] = at
        reg.put(COLLECTION_PAYMENT, payment_id, payment)
        return {
            **_public_payment(payment),
            "idempotent_replay": False,
            "changed": True,
            "full_refund": refund is not None,
            "last_refund": refund,
        }


def payment_receipt(reg, payment_id: str, *, principal: str) -> dict[str, Any]:
    payment = _require_owned_payment(reg, payment_id, principal)
    pub = _public_payment(payment)
    return {
        "document_no": f"PAY-{payment['payment_id']}",
        "kind": "payment_receipt",
        "issued_at": _iso(),
        "payment_id": payment["payment_id"],
        "plan_id": payment["plan_id"],
        "plan_name": payment.get("plan_name"),
        "amount_krw": pub["amount_krw"],
        "currency": pub["currency"],
        "status": pub["status"],
        "status_label": pub["status_label"],
        "refunded_krw": pub["refunded_krw"],
        "refundable_krw": pub["refundable_krw"],
        "refunds": pub["refunds"],
        "paid_at": pub["paid_at"],
        "created_at": pub["created_at"],
        "test_mode": bool(payment.get("test_mode")),
        "real_payment": bool(payment.get("real_payment")),
        "hypothesis": True,
        "note": (
            "테스트 모드 모의 결제 기록이에요. 실제 카드 승인·청구·환불은 일어나지 않아요."
            if payment.get("test_mode")
            else (
                f"{payment.get('pg_provider') or 'PG'} 승인·조회 API로 확인된 결제 영수증이에요."
                if payment.get("real_payment")
                else None
            )
        ),
    }


# ---------------------------------------------------------------- 구독


def _require_owned_subscription(reg, subscription_id: str, principal: str) -> dict[str, Any]:
    sub = reg.get(COLLECTION_SUBSCRIPTION, subscription_id)
    if sub is None:
        raise BillingError(
            404, "subscription_not_found", f"구독을 찾을 수 없어요: {subscription_id}"
        )
    if sub.get("owner_principal") != principal:
        raise BillingError(403, "forbidden", "이 구독에 접근할 권한이 없어요")
    return sub


def create_subscription(
    reg, *, principal: str, session_id: str, plan_id: str, idempotency_key: str
) -> tuple[dict[str, Any], bool]:
    """구독 시작(테스트 모드). 같은 멱등키는 처음 구독을 그대로 돌려주고, 중복 결제를 막는다."""
    key = _clean_idem(idempotency_key)
    plan = _require_plan(plan_id)
    if plan["kind"] != "subscription":
        raise BillingError(
            422,
            "not_a_subscription_plan",
            f"'{plan['name']}'은(는) 구독 플랜이 아니에요",
            {"subscription_plans": [p["plan_id"] for p in PLANS if p["kind"] == "subscription"]},
        )
    fingerprint = {"plan_id": plan["plan_id"], "kind": "subscription"}
    idem_key = _idem_key("sub", principal, key)
    with reg.lock:
        hit = reg.get(COLLECTION_IDEM, idem_key)
        if hit is not None:
            if hit.get("fingerprint") != fingerprint:
                raise BillingError(
                    409,
                    "idempotency_conflict",
                    "같은 멱등키로 다른 구독 요청을 보낼 수 없어요",
                    {"idempotency_key": key, "existing": hit.get("fingerprint")},
                )
            existing = reg.get(COLLECTION_SUBSCRIPTION, hit["subscription_id"])
            if existing is None:  # pragma: no cover
                raise BillingError(409, "idempotency_conflict", "멱등 기록을 찾을 수 없어요")
            payment = reg.get(COLLECTION_PAYMENT, hit.get("payment_id"))
            return (
                {
                    **_public_subscription(existing),
                    "payment": _public_payment(payment) if payment else None,
                    "idempotent_replay": True,
                },
                False,
            )
        for active in reg.list_where(COLLECTION_SUBSCRIPTION, owner_principal=principal):
            if active.get("status") == "active" and active.get("plan_id") == plan["plan_id"]:
                raise BillingError(
                    409,
                    "subscription_already_active",
                    "이미 같은 플랜을 구독 중이에요. 다음 결제일 전에 중복 결제할 수 없어요",
                    {
                        "subscription_id": active["subscription_id"],
                        "next_billing_on": active.get("next_billing_on"),
                    },
                )
        at = _iso()
        today = now().astimezone(KST).date()
        period_end = _add_one_month(today)
        payment = _build_payment(
            principal=principal,
            session_id=session_id,
            plan=plan,
            amount_krw=int(plan["price_krw"]),
            idempotency_key=key,
            experiment_arm=None,
            at=at,
        )
        _transition(payment, PAID, at=at, reason="subscription_start_test_mode")
        payment["paid_at"] = at
        payment["pg_tx_id"] = f"test-tx-{payment['payment_id']}"
        reg.put(COLLECTION_PAYMENT, payment["payment_id"], payment)
        subscription = {
            "subscription_id": _new_id("sub", 12),
            "owner_principal": principal,
            "owner_session_id": session_id,
            "plan_id": plan["plan_id"],
            "plan_name": plan["name"],
            "status": "active",
            "monthly_price_krw": int(plan["price_krw"]),
            "currency": CURRENCY,
            "started_on": today.isoformat(),
            "current_period_start": today.isoformat(),
            "current_period_end": period_end.isoformat(),
            "next_billing_on": period_end.isoformat(),
            "access_until": period_end.isoformat(),
            "cancel_at_period_end": False,
            "cancelled_at": None,
            "payment_ids": [payment["payment_id"]],
            "test_mode": True,
            "created_at": at,
            "updated_at": at,
        }
        reg.put(COLLECTION_SUBSCRIPTION, subscription["subscription_id"], subscription)
        reg.put(
            COLLECTION_IDEM,
            idem_key,
            {
                "type": "subscription",
                "subscription_id": subscription["subscription_id"],
                "payment_id": payment["payment_id"],
                "fingerprint": fingerprint,
                "created_at": at,
            },
        )
    return (
        {
            **_public_subscription(subscription),
            "payment": _public_payment(payment),
            "idempotent_replay": False,
        },
        True,
    )


def list_subscriptions(reg, *, principal: str) -> dict[str, Any]:
    rows = reg.list_where(COLLECTION_SUBSCRIPTION, owner_principal=principal)
    rows.sort(key=lambda s: s.get("created_at") or "")
    subs = [_public_subscription(s) for s in rows]
    return {"count": len(subs), "subscriptions": subs}


def cancel_subscription(reg, subscription_id: str, *, principal: str) -> dict[str, Any]:
    """구독 해지: 다음 결제일(current_period_end)까지 이용, 이후 청구 중단(next_billing_on=None)."""
    with reg.lock:
        sub = _require_owned_subscription(reg, subscription_id, principal)
        if sub.get("status") == "cancelled":
            return {**_public_subscription(sub), "idempotent_replay": True, "changed": False}
        if sub.get("status") != "active":
            raise BillingError(
                409,
                "invalid_transition",
                f"'{sub.get('status')}' 구독은 해지할 수 없어요",
                {"from": sub.get("status"), "to": "cancelled"},
            )
        at = _iso()
        access_until = sub.get("current_period_end")
        sub["status"] = "cancelled"
        sub["cancelled_at"] = at
        sub["cancel_at_period_end"] = True
        sub["access_until"] = access_until
        sub["next_billing_on"] = None  # 다음 갱신 청구 없음
        sub["updated_at"] = at
        reg.put(COLLECTION_SUBSCRIPTION, subscription_id, sub)
        return {
            **_public_subscription(sub),
            "idempotent_replay": False,
            "changed": True,
            "renewals_after_cancel": 0,
            "note": (
                f"{access_until}까지는 결제한 기간을 그대로 이용할 수 있고, "
                "이후 자동 갱신은 없어요."
            ),
        }


# ---------------------------------------------------------------- 유료 권한 · Webhook

COLLECTION_WEBHOOK = "webhook"
WEBHOOK_EVENT_TYPES = (
    "payment.approved",
    "payment.failed",
    "payment.cancelled",
    "payment.refunded",
    "subscription.cancelled",
)
# 플랜별로 주는 유료 혜택. 2,900원 점검서(report_single)는 check_report 잠금해제 권한이다
PLAN_ENTITLEMENTS: dict[str, tuple[str, ...]] = {
    "report_single": ("check_report",),
    "seller_verified_link": ("verified_link",),
    "transfer_package": ("check_report", "verified_link", "transfer_checklist"),
    "work_package": ("work_package",),
    "subscription_personal": ("subscription_personal",),
    "subscription_family": ("subscription_family",),
}
ACCESS_GRANTING_STATUSES = (PAID, PARTIALLY_REFUNDED)


def entitlement_status(
    reg,
    *,
    principal: str,
    payment_id: str,
    at: datetime | None = None,
    require_real: bool = False,
) -> dict[str, Any]:
    """결제 1건의 유료 열람 권한을 지금 기준으로 판정한다.

    - 타인의 결제 → 403 (``_require_owned_payment``)
    - paid·partially_refunded만 권한 유지. pending·failed·cancelled·refunded는 권한 없음(사유 포함)
    - 취소·환불 뒤에도 무료 안전 정보는 별도로 유지된다(``free_safety_info`` = True).
    - ``require_real=True``(실결제 게이트, PAYMENT_TEST_MODE=false): PG가 승인·조회로 확인한 실결제
      (``real_payment=True`` · ``test_mode=False`` · pg_provider toss|portone · pg_tx_id 있음)이면서
      플랜 가격과 결제 금액이 같고 환불이 한 푼도 없을 때만 권한을 인정한다.
      모의(test) 결제·금액 불일치·부분 환불 포함 환불된 결제는 모두 차단한다.
    """
    payment = _require_owned_payment(reg, payment_id, principal)
    status = payment.get("status")
    plan_id = payment.get("plan_id")
    has_access = status in ACCESS_GRANTING_STATUSES
    reason: str | None = None
    if status == PENDING:
        reason = "payment_pending"
    elif status == FAILED:
        reason = "payment_failed"
    elif status == CANCELLED:
        reason = "payment_cancelled"
    elif status == REFUNDED:
        reason = "payment_refunded"
    elif not has_access:
        reason = "payment_not_active"
    provider = str(payment.get("pg_provider") or "").strip().lower()
    real_payment = bool(payment.get("real_payment")) and not bool(payment.get("test_mode"))
    refunded = int(payment.get("refunded_krw") or 0)
    if require_real and has_access:
        plan = PLANS_BY_ID.get(str(plan_id or ""))
        expected_amount = int(plan["price_krw"]) if plan is not None else None
        amount = int(payment.get("amount_krw") or 0)
        if (
            not real_payment
            or provider not in REAL_PAYMENT_PROVIDERS
            or not str(payment.get("pg_tx_id") or "").strip()
        ):
            has_access, reason = False, "not_real_payment"
        elif expected_amount is None or amount != expected_amount:
            has_access, reason = False, "amount_mismatch"
        elif refunded > 0:
            has_access, reason = False, "payment_refunded"
    return {
        "payment_id": payment_id,
        "plan_id": plan_id,
        "plan_name": payment.get("plan_name"),
        "kind": payment.get("kind"),
        "status": status,
        "amount_krw": int(payment.get("amount_krw") or 0),
        "refunded_krw": refunded,
        "has_access": has_access,
        "reason": reason,
        "entitlements": list(PLAN_ENTITLEMENTS.get(str(plan_id), ())) if has_access else [],
        "free_safety_info": True,
        "paid_at": payment.get("paid_at"),
        "real_payment": real_payment,
        "pg_provider": provider or None,
        "require_real": bool(require_real),
        "withdrawn_consent_at": (payment.get("withdrawal_consent") or {}).get(
            "withdrawn_consent_at"
        ),
        "checked_at": _iso(at),
    }


def subscription_entitlement(sub: dict[str, Any], *, at: datetime | None = None) -> dict[str, Any]:
    """구독 1건의 이용 권한을 기준일(at, 기본 지금 KST)로 판정한다.

    - active: 지금 이용 중(next_billing_on이 지났으면 기간 만료로 본다)
    - cancelled: access_until까지는 이용 유지, 그 뒤에는 권한 없음(subscription_period_ended)
    """
    moment = at or now()
    today = moment.astimezone(KST).date() if moment.tzinfo else moment.date()
    status = sub.get("status")
    access_until = as_date(sub.get("access_until"))
    in_period = access_until is None or today <= access_until
    if status == "active":
        has_access = in_period
        reason = None if has_access else "subscription_period_ended"
    elif status == "cancelled":
        has_access = in_period
        reason = None if has_access else "subscription_period_ended"
    else:
        has_access = False
        reason = "subscription_not_active"
    return {
        "subscription_id": sub.get("subscription_id"),
        "plan_id": sub.get("plan_id"),
        "status": status,
        "has_access": has_access,
        "reason": reason,
        "access_until": sub.get("access_until"),
        "cancel_at_period_end": bool(sub.get("cancel_at_period_end")),
        "next_billing_on": sub.get("next_billing_on"),
        "entitlements": list(PLAN_ENTITLEMENTS.get(str(sub.get("plan_id")), ()))
        if has_access
        else [],
        "checked_on": today.isoformat(),
    }


def verify_webhook_signature(secret: str, payload: bytes, signature: str | None) -> bool:
    """HMAC-SHA256(raw body, secret) 서명 검증. 형식: ``sha256=<hex>`` (접두사 생략 허용)."""
    if not secret or not signature:
        return False
    given = str(signature).strip()
    if given.lower().startswith("sha256="):
        given = given[len("sha256=") :]
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given)


def apply_webhook_event(reg, event: dict[str, Any]) -> dict[str, Any]:
    """PG Webhook 이벤트 1건을 상태 머신에 반영한다(멱등키: event_id).

    - 같은 event_id가 이미 처리됐으면 상태를 또 바꾸지 않고 처음 결과를 돌려준다(duplicate=True)
    - 서명 검증은 호출 전(API)에서 한다. 이 함수는 검증된 이벤트만 받는다
    - 상태 전이 규칙을 벗어나는 이벤트(이미 환불된 결제에 취소 등)는 409를 전파하지 않고
      ``ignored=True``로 기록하고 200을 돌려준다(PG가 같은 이벤트를 반복 전송하지 않게)
    """
    event_id = str(event.get("event_id") or "").strip()
    if not event_id:
        raise BillingError(422, "event_id_required", "Webhook 이벤트에 event_id가 필요해요")
    if len(event_id) > 200:
        raise BillingError(422, "invalid_event_id", "event_id는 200자 이하여야 해요")
    etype = str(event.get("type") or "").strip()
    if etype not in WEBHOOK_EVENT_TYPES:
        raise BillingError(
            422,
            "unknown_event_type",
            f"알 수 없는 Webhook 이벤트예요: {etype}",
            {"allowed_event_types": list(WEBHOOK_EVENT_TYPES)},
        )
    at = _iso()
    with reg.lock:
        hit = reg.get(COLLECTION_WEBHOOK, event_id)
        if hit is not None:
            return {**hit, "duplicate": True, "processed": False, "idempotent_replay": True}
        result: dict[str, Any] = {
            "event_id": event_id,
            "type": etype,
            "received_at": at,
            "processed": False,
            "ignored": False,
            "duplicate": False,
            "idempotent_replay": False,
        }
        try:
            if etype.startswith("payment."):
                payment_id = str(event.get("payment_id") or "").strip()
                if not payment_id:
                    raise BillingError(
                        422, "payment_id_required", "결제 Webhook 이벤트에 payment_id가 필요해요"
                    )
                payment = _require_payment(reg, payment_id)
                principal = payment["owner_principal"]
                if etype == "payment.approved":
                    out = approve_payment(
                        reg,
                        payment_id,
                        principal=principal,
                        amount_krw=event.get("amount_krw"),
                    )
                    # 실제 PG 모드(test_mode=False)로 만든 대기 결제면 PG 확인 결제로 표시한다
                    event_provider = str(event.get("provider") or "").strip()
                    updated = reg.get(COLLECTION_PAYMENT, payment_id)
                    if (
                        updated is not None
                        and event_provider in ("toss", "portone")
                        and not updated.get("test_mode")
                        and updated.get("status") == PAID
                    ):
                        updated["pg_provider"] = event_provider
                        updated["real_payment"] = True
                        tx_id = str(event.get("tx_id") or "").strip()
                        if tx_id:
                            updated["pg_tx_id"] = tx_id
                        elif str(updated.get("pg_tx_id") or "").startswith("test-tx-"):
                            updated["pg_tx_id"] = None
                        reg.put(COLLECTION_PAYMENT, payment_id, updated)
                        out = {
                            **out,
                            "real_payment": True,
                            "pg_provider": event_provider,
                            "pg_tx_id": updated.get("pg_tx_id"),
                        }
                elif etype == "payment.failed":
                    out = fail_payment(
                        reg, payment_id, principal=principal, reason=event.get("reason")
                    )
                elif etype == "payment.cancelled":
                    out = cancel_payment(
                        reg,
                        payment_id,
                        principal=principal,
                        reason=event.get("reason"),
                        idempotency_key=event.get("idempotency_key"),
                    )
                else:  # payment.refunded
                    out = refund_payment(
                        reg,
                        payment_id,
                        principal=principal,
                        amount_krw=event.get("amount_krw"),
                        reason=event.get("reason"),
                        idempotency_key=event.get("idempotency_key") or f"webhook:{event_id}",
                    )
                result.update(
                    {
                        "payment_id": payment_id,
                        "plan_id": out.get("plan_id"),
                        "status": out.get("status"),
                        "amount_krw": out.get("amount_krw"),
                        "refunded_krw": out.get("refunded_krw"),
                        "processed": True,
                        "changed": bool(out.get("changed", True)),
                    }
                )
            else:  # subscription.cancelled
                subscription_id = str(event.get("subscription_id") or "").strip()
                if not subscription_id:
                    raise BillingError(
                        422,
                        "subscription_id_required",
                        "구독 Webhook 이벤트에 subscription_id가 필요해요",
                    )
                sub = reg.get(COLLECTION_SUBSCRIPTION, subscription_id)
                if sub is None:
                    raise BillingError(
                        404, "subscription_not_found", f"구독을 찾을 수 없어요: {subscription_id}"
                    )
                out = cancel_subscription(reg, subscription_id, principal=sub["owner_principal"])
                result.update(
                    {
                        "subscription_id": subscription_id,
                        "status": out.get("status"),
                        "access_until": out.get("access_until"),
                        "processed": True,
                        "changed": bool(out.get("changed", True)),
                    }
                )
        except BillingError as e:
            if e.status != 409:
                raise
            result.update(
                {
                    "processed": False,
                    "ignored": True,
                    "ignored_reason": e.code,
                    "detail": e.detail,
                }
            )
        reg.put(COLLECTION_WEBHOOK, event_id, result)
        return result


def anonymize_principal(reg, *, principal: str) -> dict[str, Any]:
    """계정 삭제(DELETE /api/account) 때 결제·구독 기록의 개인식별자를 익명화한다.

    정책(02_FAMILY_PRIVACY_POLICY_DRAFT.md §5.2의 결제 레코드 항목):
    - 전자상거래법 시행령상 거래 기록(금액·상태·시각·환불 내역)은 보존 대상으로 보고 지우지 않는다
      (보존 기간·범위는 법무 검토 전 — 실제 PG 계약 전에 확정한다)
    - 대신 owner_principal·owner_session_id·idempotency_key·자유 입력 사유 등 식별자·원문은
      지우거나 삭제 전용 tombstone으로 바꿔 재식별·접근을 막는다
    - 진행 중 구독은 즉시 해지 상태로 바꾼다(실제 PG 빌링키 해지는 실제 PG 연동 때 필요)
    - 원시 principal이 들어 있는 멱등키(idem)와 해당 결제의 환불 멱등키(refund_idem)는 삭제한다
    - webhook 컬렉션은 PG 재전송 멱등 판정용이며 principal을 담지 않으므로 그대로 둔다
    """
    if not principal:
        return {
            "payments_anonymized": 0,
            "subscriptions_anonymized": 0,
            "subscriptions_cancelled": 0,
            "idem_removed": 0,
            "refund_idem_removed": 0,
        }
    at = _iso()
    tombstone = f"deleted:{secrets.token_hex(6)}"
    summary = {
        "payments_anonymized": 0,
        "subscriptions_anonymized": 0,
        "subscriptions_cancelled": 0,
        "idem_removed": 0,
        "refund_idem_removed": 0,
    }
    payment_ids: set[str] = set()
    with reg.lock:
        for payment in reg.list_where(COLLECTION_PAYMENT, owner_principal=principal):
            payment_id = payment["payment_id"]
            payment_ids.add(payment_id)
            payment["owner_principal"] = tombstone
            payment["owner_session_id"] = None
            payment["idempotency_key"] = None
            payment["failure_reason"] = None
            for refund in payment.get("refunds") or []:
                if isinstance(refund, dict):
                    refund["reason"] = "account_deleted"
                    refund["idempotency_key"] = None
            for step in payment.get("status_history") or []:
                if isinstance(step, dict) and isinstance(step.get("reason"), str):
                    reason = step["reason"]
                    if reason.startswith("refund_full"):
                        step["reason"] = "refund_full"
                    elif reason.startswith("refund_partial"):
                        step["reason"] = "refund_partial"
            payment["anonymized_at"] = at
            reg.put(COLLECTION_PAYMENT, payment_id, payment)
            summary["payments_anonymized"] += 1

        for sub in reg.list_where(COLLECTION_SUBSCRIPTION, owner_principal=principal):
            subscription_id = sub["subscription_id"]
            if sub.get("status") == "active":
                sub["status"] = "cancelled"
                sub["cancel_at_period_end"] = True
                sub["cancelled_at"] = at
                summary["subscriptions_cancelled"] += 1
            sub["owner_principal"] = tombstone
            sub["owner_session_id"] = None
            sub["updated_at"] = at
            sub["anonymized_at"] = at
            reg.put(COLLECTION_SUBSCRIPTION, subscription_id, sub)
            summary["subscriptions_anonymized"] += 1

        for key in reg.keys(COLLECTION_IDEM):
            if key.startswith(f"pay:{principal}|") or key.startswith(f"sub:{principal}|"):
                if reg.delete(COLLECTION_IDEM, key):
                    summary["idem_removed"] += 1
        if payment_ids:
            for key in reg.keys(COLLECTION_REFUND_IDEM):
                if key.split("|", 1)[0] in payment_ids and reg.delete(COLLECTION_REFUND_IDEM, key):
                    summary["refund_idem_removed"] += 1
    return summary


__all__ = [
    "ALLOWED_TRANSITIONS",
    "BillingError",
    "CATALOG_VERSION",
    "COLLECTION_WEBHOOK",
    "PLANS",
    "PLANS_BY_ID",
    "PLAN_ENTITLEMENTS",
    "STATUSES",
    "WEBHOOK_EVENT_TYPES",
    "apply_webhook_event",
    "anonymize_principal",
    "approve_payment",
    "approve_provider_payment",
    "cancel_payment",
    "cancel_subscription",
    "create_payment",
    "create_subscription",
    "entitlement_status",
    "fail_payment",
    "get_payment",
    "get_payment_record",
    "get_payment_record_unscoped",
    "list_payments",
    "list_subscriptions",
    "payment_receipt",
    "plan_catalog",
    "refund_payment",
    "subscription_entitlement",
    "verify_webhook_signature",
]

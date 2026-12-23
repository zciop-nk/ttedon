"""B13 정기 결제(빌링키) · 자동 갱신 어댑터 골격.

실제 빌링키 발급·저장·자동 청구는 PG 계약(빌링키 발급 계약·정산 계약)과 법무 검토 뒤에만
켠다. 이 골격은 어떤 경우에도 PG로 나가지 않는다(외부 호출 0):

- ``BILLING_PROVIDER=none`` 이거나 PG 키가 비어 있으면 ``503 payment_provider_not_configured``
  + ``payment_connected: false`` 로 잠근다.
- PG가 설정돼 있어도 아직 빌링키 계약 전이므로 ``503 billing_key_contract_required``
  + ``payment_connected: true`` 로 잠근다. 구독 상태는 바꾸지 않는다.
- ``plan_renewals`` 는 갱신 예정 구독을 결정형으로 세기만 하며 ``charge_allowed: false`` 를
  명시한다(실제 청구 없음).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.billing.providers import provider_readiness
from app.billing.providers.base import StoredOrder
from app.v15.common import now_kst

BILLING_KEY_VERSION = "billing-key-skeleton-v1"
LOCK_CONTRACT = "pg_contract_required"
LOCK_NOT_CONNECTED = "payment_provider_not_configured"


class BillingKeyError(Exception):
    """빌링키·자동 갱신 잠금 사유(HTTP 상태 + 코드 + 안내 + 추가 필드)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def billing_key_readiness(settings: Any) -> dict[str, Any]:
    """빌링키·자동 갱신 준비 상태(읽기 전용, 키 값은 내보내지 않음)."""
    base = provider_readiness(settings)
    connected = bool(base["provider_configured"])
    provider = str(base["billing_provider"])
    missing = list(base.get("missing_env") or [])
    if connected:
        lock_reason = LOCK_CONTRACT
        detail = (
            f"{provider} PG 키는 있지만 빌링키 발급·자동 갱신 계약 전이라 아직 잠겨 있어요. "
            "지금은 어떤 PG도 호출하지 않아요"
        )
    else:
        lock_reason = LOCK_NOT_CONNECTED
        detail = (
            "실제 PG가 연결되지 않아 빌링키·자동 갱신을 쓸 수 없어요. "
            "지금은 어떤 PG도 호출하지 않아요"
        )
    return {
        "billing_provider": provider,
        "payment_connected": connected,
        "billing_key_available": False,
        "auto_renew_available": False,
        "missing_env": missing,
        "lock_reason": lock_reason,
        "lock_detail": detail,
        "skeleton_version": BILLING_KEY_VERSION,
        "external_call_performed": False,
        "note": (
            "빌링키 발급과 자동 갱신은 PG 계약·법무 검토 뒤에 열려요. "
            "지금은 잠금 상태만 확인할 수 있고 결제·청구는 일어나지 않아요"
        ),
    }


def locked_error(readiness: dict[str, Any]) -> BillingKeyError:
    connected = bool(readiness["payment_connected"])
    if connected:
        return BillingKeyError(
            503,
            "billing_key_contract_required",
            str(readiness.get("lock_detail") or "빌링키 계약 전이라 잠겨 있어요"),
            {
                "billing_provider": readiness.get("billing_provider"),
                "payment_connected": True,
                "billing_key_available": False,
                "auto_renew_available": False,
                "lock_reason": LOCK_CONTRACT,
                "external_call_performed": False,
                "skeleton_version": BILLING_KEY_VERSION,
            },
        )
    return BillingKeyError(
        503,
        "payment_provider_not_configured",
        str(readiness.get("lock_detail") or "실제 PG가 연결되지 않았어요"),
        {
            "billing_provider": readiness.get("billing_provider"),
            "payment_connected": False,
            "billing_key_available": False,
            "auto_renew_available": False,
            "missing_env": list(readiness.get("missing_env") or []),
            "lock_reason": LOCK_NOT_CONNECTED,
            "external_call_performed": False,
            "skeleton_version": BILLING_KEY_VERSION,
        },
    )


class BillingKeyAdapter:
    """빌링키 어댑터 골격. 모든 메서드가 잠금 오류(503)를 낸다 — PG 호출 없음."""

    name = "billing-key-skeleton"

    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.readiness = billing_key_readiness(settings)

    def issue(self, *, customer_key: str, subscription_id: str) -> dict[str, Any]:
        raise locked_error(self.readiness)

    def charge(self, *, billing_key_id: str, order: StoredOrder) -> dict[str, Any]:
        raise locked_error(self.readiness)

    def revoke(self, *, billing_key_id: str) -> dict[str, Any]:
        raise locked_error(self.readiness)

    def renew(self, *, subscription_id: str, billing_key_id: str) -> dict[str, Any]:
        raise locked_error(self.readiness)


def build_billing_key_adapter(settings: Any) -> BillingKeyAdapter:
    return BillingKeyAdapter(settings)


def issue_subscription_billing_key(reg, subscription_id: str, *, settings: Any) -> dict[str, Any]:
    """구독 빌링키 발급 요청 — 지금은 항상 잠금(503). 저장소·구독 상태를 바꾸지 않는다."""
    raise locked_error(billing_key_readiness(settings))


def revoke_subscription_billing_key(reg, subscription_id: str, *, settings: Any) -> dict[str, Any]:
    """구독 빌링키 해지 요청 — 지금은 항상 잠금(503)."""
    raise locked_error(billing_key_readiness(settings))


def renew_subscription_now(reg, subscription_id: str, *, settings: Any) -> dict[str, Any]:
    """구독 즉시 갱신(자동 청구) 요청 — 지금은 항상 잠금(503). 청구 없음."""
    raise locked_error(billing_key_readiness(settings))


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def plan_renewals(reg, *, as_of: date | datetime | None = None) -> dict[str, Any]:
    """갱신 예정 구독을 결정형으로 고른다(읽기 전용 · 실제 청구 없음).

    ``active`` 이고 ``next_billing_on`` 이 오늘(as_of) 이하인 구독만 due로 센다.
    자동 청구는 빌링키 계약 전이라 ``charge_allowed: false`` 로 표시한다.
    """
    today = _as_date(as_of) or now_kst().date()
    due: list[dict[str, Any]] = []
    for sub in reg.list("subscription"):
        if sub.get("status") != "active":
            continue
        next_on = _as_date(sub.get("next_billing_on"))
        if next_on is None or next_on > today:
            continue
        due.append(
            {
                "subscription_id": sub.get("subscription_id"),
                "plan_id": sub.get("plan_id"),
                "monthly_price_krw": sub.get("monthly_price_krw"),
                "next_billing_on": next_on.isoformat(),
                "billing_key_registered": False,
                "charge_allowed": False,
                "reason": "billing_key_not_available",
            }
        )
    due.sort(
        key=lambda r: (str(r.get("next_billing_on") or ""), str(r.get("subscription_id") or ""))
    )
    return {
        "as_of": today.isoformat(),
        "due_count": len(due),
        "due": due,
        "charge_allowed": False,
        "reason": "billing_key_not_available",
        "external_call_performed": False,
        "note": "빌링키 계약 전이라 갱신 예정 구독을 세기만 하고 자동 청구는 하지 않아요",
        "skeleton_version": BILLING_KEY_VERSION,
    }


__all__ = [
    "BILLING_KEY_VERSION",
    "LOCK_CONTRACT",
    "LOCK_NOT_CONNECTED",
    "BillingKeyAdapter",
    "BillingKeyError",
    "billing_key_readiness",
    "build_billing_key_adapter",
    "issue_subscription_billing_key",
    "locked_error",
    "plan_renewals",
    "renew_subscription_now",
    "revoke_subscription_billing_key",
]

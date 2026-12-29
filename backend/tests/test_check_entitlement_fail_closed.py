"""Security regression: paid check access must fail closed if entitlement cannot be verified."""

from types import SimpleNamespace

from app.api import check as check_api


def test_paid_check_with_payment_id_denied_when_billing_registry_missing(monkeypatch):
    monkeypatch.setattr(check_api, "_billing_registry", lambda _req: None)
    monkeypatch.setattr(check_api, "_principal", lambda _req: "user:owner")
    enabled, access = check_api._paid_access(
        SimpleNamespace(),
        {"paid": True, "payment_id": "pay-123", "payment_principal": "user:owner"},
    )
    assert enabled is False
    assert access["paid"] is False
    assert access["revoked"] is True
    assert access["reason"] == "entitlement_check_unavailable"
    assert access["free_safety_info"] is True


def test_paid_check_with_payment_id_denied_when_principal_missing(monkeypatch):
    monkeypatch.setattr(check_api, "_billing_registry", lambda _req: object())
    monkeypatch.setattr(check_api, "_principal", lambda _req: None)
    enabled, access = check_api._paid_access(
        SimpleNamespace(), {"paid": True, "payment_id": "pay-123"}
    )
    assert enabled is False
    assert access["reason"] == "entitlement_check_unavailable"


def test_mock_unlock_keeps_existing_test_mode_compatibility(monkeypatch):
    monkeypatch.setattr(check_api, "_billing_registry", lambda _req: None)
    enabled, access = check_api._paid_access(SimpleNamespace(), {"paid": True})
    assert enabled is True
    assert access["source"] == "test_mode_mock"

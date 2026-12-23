"""보관 기간이 지난 기록 정리 — 외부 tick(POST /api/internal/tick)과 앱 안 스케줄러가 함께 쓴다.

한 가지가 실패해도 나머지는 정리하고, 실패한 항목은 None으로 돌려준다(지운 것처럼 보이지 않게).
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


def run_housekeeping(state: Any) -> dict[str, Any]:
    """가족 감사 로그(1년)와 자동 수집 기록(90일·1년)을 정리하고 지운 수를 돌려준다."""
    out: dict[str, Any] = {}
    family = getattr(state, "family_registry", None)
    if family is not None:
        from app.family import service as family_service

        try:
            out["family_audits_purged"] = family_service.purge_expired_audits(family)["purged"]
        except Exception:  # noqa: BLE001
            log.exception("가족 감사 로그 보관 기간 정리 실패")
            out["family_audits_purged"] = None
    ingest = getattr(state, "ingest_registry", None)
    if ingest is not None:
        from app.ingest import service as ingest_service

        try:
            out["ingest_purged"] = ingest_service.purge_expired(ingest)
        except Exception:  # noqa: BLE001
            log.exception("자동 수집 기록 보관 기간 정리 실패")
            out["ingest_purged"] = None
    return out

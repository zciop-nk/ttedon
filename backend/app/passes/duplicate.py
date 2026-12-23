"""중복 구매 경고 (F12-05) — 새 이용권을 사기 전에 이미 가진 이용권과 겹치는지 본다.

결정형 규칙만 쓴다(LLM·외부 호출 없음). 저장·결제·알림을 하지 않는다.

- 업종: 업체 이름·상품 이름에서 업종을 키워드로 읽어 후보 업종과 견준다
- 기간: 기준일(as_of)부터 기존 이용권의 만료일 사이와 후보 이용 기간이 겹치는지 본다
- 잔여: 기존 이용권에 남은 횟수가 있어야 겹침 경고를 낸다. 남은 횟수를 모르면 주의(caution)로만 둔다
- 같은 업체(이름이 같음)면 업종이 달라도 겹침을 알린다

겹침 판정:
- 만료일을 모르면 기간 겹침을 단정하지 않는다(period_unknown → caution)
- 후보 만료일을 안 적어도 기존 이용권이 아직 유효한 동안 사는 것으로 보고 caution으로만 알린다
- 기존 이용권이 이미 끝났거나(만료일 < 기준일) 남은 횟수가 0이면 그 이용권은 보지 않는다
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.v15.common import now_kst

# 업종 키워드 사전. 앞에 있는 업종부터 견준다. 영문은 소문자로 견준다
INDUSTRY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("필라테스", ("필라테스", "pilates")),
    ("요가", ("요가", "yoga")),
    ("헬스", ("헬스", "피트니스", "휘트니스", "fitness", "gym", "체육관", "헬스장")),
    ("골프", ("골프", "golf", "스크린골프")),
    ("수영", ("수영", "swim")),
    ("댄스", ("댄스", "dance", "무용")),
    ("학원", ("학원", "교습소", "과외", "학습")),
    ("뷰티", ("피부", "에스테틱", "네일", "왁싱", "미용실", "헤어샵")),
)


class DuplicateError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


class DuplicateCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    industry: str = Field(min_length=1, max_length=50)
    business_name: str | None = Field(default=None, max_length=120)
    start_on: date | None = None  # 이용 시작일. 기본 = 기준일
    expires_on: date | None = None  # 후보 이용권의 만료일
    total_sessions: int | None = Field(default=None, ge=1, le=10_000)
    price: int | None = Field(default=None, ge=0, le=100_000_000)
    as_of: date | None = None


def _norm(value: Any) -> str:
    return re.sub(r"[\s·.,:;()\[\]\-_/]+", "", str(value or "").lower())


def infer_industry(text: str | None) -> str | None:
    """업체·상품 이름에서 업종을 읽는다. 못 읽으면 None (지어내지 않는다)."""
    low = (text or "").lower()
    for industry, words in INDUSTRY_KEYWORDS:
        if any(w in low for w in words):
            return industry
    return None


def normalize_industry(value: str | None) -> str:
    """후보 업종을 사전의 대표 이름으로 맞춘다. 사전에 없으면 공백·기호만 지운 값."""
    raw = (value or "").strip()
    low = raw.lower()
    for industry, words in INDUSTRY_KEYWORDS:
        if industry in raw or any(w == low or w in low for w in words):
            return industry
    return _norm(raw)


def _remaining(p) -> tuple[int | None, bool]:
    """(남은 횟수, 알 수 있는지). 총 횟수나 쓴 횟수가 비면 모른다."""
    total, used = p.contract.total_sessions, p.usage.used_sessions
    if total is None or used is None:
        return None, False
    return max(total - used, 0), True


def _display_name(p) -> str:
    return f"{p.business.name} {p.business.branch or ''}".strip()


@dataclass
class _Candidate:
    industry_raw: str
    industry: str
    business_name: str | None
    business_key: str
    start_on: date
    expires_on: date | None
    as_of: date

    def view(self) -> dict[str, Any]:
        return {
            "industry": self.industry_raw,
            "industry_normalized": self.industry,
            "business_name": self.business_name,
            "start_on": self.start_on.isoformat(),
            "expires_on": self.expires_on.isoformat() if self.expires_on else None,
        }


def check(store, req: dict[str, Any]) -> dict[str, Any]:
    """새 이용권 후보와 내 이용권을 견준다. 같은 입력에는 같은 답만 돌려준다."""
    try:
        body = DuplicateCheckIn.model_validate(req)
    except Exception as e:  # noqa: BLE001
        raise DuplicateError(422, "invalid_duplicate_check", f"입력이 올바르지 않아요: {e}") from e
    as_of = body.as_of or now_kst().date()
    start = body.start_on or as_of
    if body.expires_on is not None and body.expires_on < start:
        raise DuplicateError(422, "invalid_period", "만료일이 이용 시작일보다 빨라요")
    cand = _Candidate(
        industry_raw=body.industry.strip(),
        industry=normalize_industry(body.industry),
        business_name=(body.business_name or "").strip() or None,
        business_key=_norm(body.business_name),
        start_on=start,
        expires_on=body.expires_on,
        as_of=as_of,
    )

    warnings: list[dict[str, Any]] = []
    checked = 0
    for p in sorted(store.list_passes(), key=lambda x: x.pass_id):
        if p.is_settled():
            continue
        checked += 1
        remaining, remaining_known = _remaining(p)
        if remaining_known and remaining == 0:
            continue  # 다 쓴 이용권은 겹쳐도 경고하지 않는다
        exp = p.contract.expires_on
        if exp is not None and exp < as_of:
            continue  # 기간이 지난 이용권은 보지 않는다

        name = _display_name(p)
        p_industry = infer_industry(f"{p.business.name} {p.contract.product_name}")
        industry_match: bool | None = None
        if p_industry is not None:
            industry_match = p_industry == cand.industry
        business_match = bool(cand.business_key) and (
            cand.business_key == _norm(p.business.name)
            or cand.business_key in _norm(p.business.name)
            or _norm(p.business.name) in cand.business_key
        )
        # 업종이 같거나(읽혔을 때) 같은 업체일 때만 후보로 본다
        if not (industry_match is True or business_match):
            continue

        # 기간 겹침: 만료일을 모르면 None(단정 안 함)
        overlap_days: int | None = None
        if exp is None or cand.expires_on is None:
            period_overlap: bool | None = None
        else:
            lo = max(start, as_of)
            hi = min(cand.expires_on, exp)
            period_overlap = lo <= hi
            if period_overlap:
                overlap_days = (hi - lo).days + 1
        if period_overlap is False:
            continue  # 기간이 안 겹치면 경고하지 않는다

        base = {
            "pass_id": p.pass_id,
            "business_name": name,
            "product_name": p.contract.product_name,
            "industry": p_industry,
            "industry_match": industry_match,
            "business_match": business_match,
            "remaining_sessions": remaining,
            "remaining_known": remaining_known,
            "expires_on": exp.isoformat() if exp else None,
            "overlap_days": overlap_days,
        }
        remaining_text = f"{remaining}회" if remaining_known else "남은 횟수 미확인"
        if not remaining_known:
            warnings.append(
                {
                    **base,
                    "severity": "caution",
                    "code": "remaining_unknown",
                    "message": (
                        f"{name} {p.contract.product_name}의 남은 횟수를 몰라 겹쳐도 되는지 "
                        "확실히 말하기 어려워요. 남은 횟수를 확인해 주세요"
                    ),
                }
            )
        elif period_overlap is None:
            warnings.append(
                {
                    **base,
                    "severity": "caution",
                    "code": "period_unknown",
                    "message": (
                        f"{name} {p.contract.product_name}에 {remaining_text} 남아 있어요. "
                        "만료일을 알 수 없어 기간이 겹치는지 단정하지 않아요"
                    ),
                }
            )
        elif business_match and industry_match is not True:
            warnings.append(
                {
                    **base,
                    "severity": "warn",
                    "code": "same_business_overlap",
                    "message": (
                        f"같은 업체 {name} 이용권에 {remaining_text} 남았는데 "
                        f"새 이용권과 {overlap_days}일 겹쳐요"
                    ),
                }
            )
        else:
            warnings.append(
                {
                    **base,
                    "severity": "warn",
                    "code": "same_industry_overlap",
                    "message": (
                        f"같은 업종 {name} {p.contract.product_name}에 {remaining_text} 남았는데 "
                        f"새 이용권과 {overlap_days}일 겹쳐요"
                    ),
                }
            )

    warnings.sort(
        key=lambda w: (
            0 if w["severity"] == "warn" else 1,
            -(w["overlap_days"] or 0),
            w["pass_id"],
        )
    )
    strong = [w for w in warnings if w["severity"] == "warn"]
    level = "warn" if strong else ("caution" if warnings else "ok")
    rules: list[str] = []
    if strong:
        rules.append("same_industry_or_business_overlap")
    if any(w["code"] == "remaining_unknown" for w in warnings):
        rules.append("remaining_unknown")
    if any(w["code"] == "period_unknown" for w in warnings):
        rules.append("period_unknown")
    if not warnings:
        rules.append("no_overlap")
    messages = [w["message"] for w in warnings]
    if not messages:
        messages.append("겹치는 이용권이 없어요. 같은 업종·기간에 남은 이용권이 없어요")
    return {
        "as_of": as_of.isoformat(),
        "candidate": cand.view(),
        "level": level,
        "warning": level != "ok",
        "strong_warning": level == "warn",
        "warnings": warnings,
        "messages": messages,
        "rules": rules,
        "checked_passes": checked,
        "note": "저장하거나 결제를 막지 않아요. 사기 전에 겹치는지만 먼저 알려 드려요",
        "basis": {
            "industry": "업체·상품 이름의 업종 키워드로 견줌",
            "period": "기준일~기존 만료일 사이와 후보 이용 기간의 겹침",
            "remaining": "총 횟수 − 쓴 횟수가 1회 이상일 때",
        },
    }

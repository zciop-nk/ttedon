"""이용권 양도·양수 사전 검토. 거래 실행 없이 선택적으로 검토 결과만 저장한다."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from app.approval.store import new_id
from app.bizstatus import get_provider as default_status_provider
from app.bizstatus.lookup import BizStatus
from app.bizstatus.lookup import normalize as normalize_biz_no
from app.v15 import contract_ops as cops
from app.v15.common import as_date, biz_digits, now_kst
from app.v15.transfer_guidance import guidance

TRANSFER_REVIEW = "transfer_review"  # doc_id = review_id

_STATUS_LABEL = {
    BizStatus.ACTIVE: "계속사업(정상 영업)",
    BizStatus.SUSPENDED: "휴업",
    BizStatus.CLOSED: "폐업",
    BizStatus.UNREGISTERED: "국세청에 없는 번호",
}
_BUSINESS = re.compile(
    r"(영업|사업|시설|센터|업체)(장|자)?(을|를|의|이|가)?(포괄)?(양도|양수|승계|인수)|운영자변경|승계업체"
)
_DENY = re.compile(
    r"(불가|금지|허용하지|할수없|할수는없|는불가|되지않|안[돼됨되]|못한|불허|인정하지)"
)
_ALLOW = re.compile(r"(양도|명의변경)(를|을|가|이|는)?(할수있|가능|허용)")
_FEE = re.compile(
    r"(?:양도|명의변경)(?:시|의)?수수료(?:는|가|:|금액)?(?:이용료의|결제금액의|잔액의)?(\d+(?:,\d{3})*(?:\.\d+)?)(%|만(?:\d천)?원|천원|원)"
)


def _personal(clauses):
    evidence = []
    for row in clauses:
        for line in re.split(r"(?<!\d)[.!?。\n;]", str(row.get("text") or "")):
            compact = re.sub(r"\s+", "", line)
            if not re.search("양도|명의변경", compact) or _BUSINESS.search(compact):
                continue
            # "환불 불가, 양도 가능"처럼 서로 다른 조항이 한 줄에 있을 수 있다.
            parts = re.split(r"(?<!\d)[,，]", compact)
            relevant = "".join(part for part in parts if re.search("양도|명의변경", part))
            deny = bool(_DENY.search(relevant))
            if re.search("금지하지|불가하지|금지가아|불가가아|금지되지|불가한것은아", relevant):
                compact = "조건" + compact
                deny = False
            if re.search("동의없이|동의없이는|미동의|동의가없|승인없이|승인없이는", compact):
                deny = False
                compact = "조건" + compact
            allow = bool(_ALLOW.search(compact)) and not re.search(
                (
                    "조건|한정|이내|경우|한해|한하여|제한|아니|않|가족|직계|불가능|만가능|예외|타인에게만|[0-9]회|전까지"
                ),
                compact,
            )
            evidence.append(
                {
                    "clause_id": row.get("clause_id"),
                    "text": line.strip(),
                    "permission": False if deny else True if allow else None,
                }
            )
    evidence.sort(key=lambda row: {False: 0, True: 1, None: 2}[row["permission"]])
    return evidence


class TransferError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _iso(dt: datetime | None = None) -> str:
    return (dt or now_kst()).isoformat()


def _fee_from_clauses(evidence):
    hits = []
    for row in evidence:
        compact = re.sub(r"\s+", "", row["text"])
        if not re.search(r"(양도|명의변경)(시|의)?수수료", compact):
            continue
        hit = {
            "found": True,
            "clause_id": row["clause_id"],
            "text": row["text"],
            "type": "mentioned",
            "note": "수수료 금액과 부담할 사람을 센터에 확인해 주세요.",
        }
        matches = list(_FEE.finditer(compact))
        if (
            len(matches) == 1
            and compact.count("수수료") == 1
            and not re.search(r"\d+(?:원|만원|천원|%)", compact[matches[0].end() :])
            and not re.search("면제|별도|또는|~|최대|최소|이상|이하", compact)
        ):
            value, unit = matches[0].groups()
            number = value.replace(",", "")
            if len(number) <= 12:
                if unit == "%" and float(number) <= 100:
                    hit.update(type="percent", percent=float(number))
                elif unit != "%" and ("." not in number or unit in ("만원", "천원")):
                    multiplier = 10000 if unit.startswith("만") else 1000 if unit == "천원" else 1
                    extra = int(unit[1]) * 1000 if len(unit) == 4 else 0
                    hit.update(type="amount", amount=round(float(number) * multiplier) + extra)
        hits.append(hit)
    if not hits:
        return {"found": False, "note": "양도 수수료를 찾지 못했어요. 없다는 뜻은 아니에요."}
    if len(hits) > 1:
        return {
            "found": True,
            "type": "mentioned",
            "note": "수수료 조항이 여러 개예요. 적용 금액을 확인해 주세요.",
        }
    return hits[0]


def review(
    store,
    *,
    pass_id: str | None = None,
    payload: dict[str, Any] | None = None,
    role: str = "buyer",
    situation: str = "normal",
    payment_stage: str | None = None,
    registered: bool | None = None,
    payment_made: bool | None = None,
    listing_only: bool = False,
    seller_name: str | None = None,
    seller_is_contract_member: bool | None = None,
    business_consent_confirmed: bool | None = None,
    status_provider: Any = None,
    as_of: date | datetime | None = None,
    save: bool = True,
) -> dict[str, Any]:
    """양수 검토 1건. 저장소의 이용권을 읽거나 입력값을 받아 검토만 한다 (변경 없음)."""
    as_of_d = as_date(as_of) or now_kst().date()
    if payment_stage is not None:
        paid = {"full": True, "partial": True, "none": False, "unknown": None}[payment_stage]
        if payment_made is not None and payment_made != paid:
            raise TransferError(
                422, "payment_conflict", "입금 여부와 지급 단계를 다시 확인해 주세요."
            )
        payment_made = paid
    if situation == "business_transfer":
        listing_only = False
        payment_stage = payment_made = registered = seller_is_contract_member = (
            business_consent_confirmed
        ) = None
    if situation == "refused":
        business_consent_confirmed = False
    if pass_id is not None and payload:
        raise TransferError(
            422, "mixed_sources", "등록 이용권과 직접 입력 중 하나만 선택해 주세요."
        )
    payload = dict(payload or {})
    warnings: list[str] = []

    if pass_id is not None:
        p = store.get_pass(pass_id)
        if p is None:
            raise TransferError(404, "pass_not_found", "내 약속에서 이용권을 다시 선택해 주세요.")
        clauses = cops._pass_clauses(store, p)
        analyzed = cops.analyze_clauses(clauses)
        business_name = f"{p.business.name} {p.business.branch or ''}".strip()
        biz_no = biz_digits(p.business.biz_reg_no)
        total = p.contract.total_sessions
        used = p.usage.used_sessions
        expires_on = p.contract.expires_on
        price = p.contract.price
        member_name = p.member.display_name
        source = f"pass:{pass_id}"
    else:
        text = payload.get("text") or ""
        clauses = payload.get("clauses") or []
        if (
            not isinstance(text, str)
            or not isinstance(clauses, list)
            or any(not isinstance(c, dict) for c in clauses)
        ):
            raise TransferError(422, "invalid_contract", "계약 문구를 다시 확인해 주세요.")
        if clauses and text:
            raise TransferError(422, "mixed_contract", "검토할 계약 문구를 하나만 선택해 주세요.")
        if not clauses and text:
            clauses = [
                {"clause_id": f"c{i}", "title": "", "text": line}
                for i, line in enumerate(text.splitlines(), 1)
                if line.strip()
            ]
        analyzed = cops.analyze_clauses(clauses)
        business_name = payload.get("business_name")
        if not isinstance(payload.get("biz_reg_no") or "", str):
            raise TransferError(422, "invalid_business", "사업자등록번호를 다시 확인해 주세요.")
        biz_no = biz_digits(payload.get("biz_reg_no"))
        total = payload.get("total_sessions")
        used = payload.get("used_sessions")
        expires_on = as_date(payload.get("expires_on"))
        if payload.get("expires_on") and (
            not expires_on or expires_on.isoformat() != payload["expires_on"]
        ):
            raise TransferError(422, "invalid_expiry", "만료일을 다시 확인해 주세요.")
        price = payload.get("price")
        member_name = payload.get("member_name")
        source = "listing_input"

    if any(x is not None and (type(x) is not int or x < 0) for x in (total, used, price)) or (
        total is not None and used is not None and used > total
    ):
        raise TransferError(422, "invalid_usage", "총 횟수와 사용 횟수를 다시 확인해 주세요.")
    personal = [] if situation == "business_transfer" else _personal(clauses)
    permission = personal[0]["permission"] if personal else None
    if permission is True and any(
        row["permission"] is None
        and re.search("한해|조건|가족|한정|제한|전까지|이내|횟수|1회", row["text"])
        for row in personal
    ):
        permission = None
    if listing_only and situation != "business_transfer":
        permission = None
        for item in personal:
            item["permission"] = None
        warnings.append("판매글은 계약서와 다를 수 있어요. 원계약서를 확인해 주세요.")
    # 잔여 횟수·만료일 (모르면 None)
    remaining_sessions = total - used if isinstance(total, int) and isinstance(used, int) else None
    if source == "listing_input" and payload.get("remaining_sessions") is not None:
        count = payload["remaining_sessions"]
        if (
            type(count) is not int
            or count < 0
            or (total is not None and count > total)
            or (remaining_sessions is not None and remaining_sessions != count)
        ):
            raise TransferError(422, "invalid_remaining", "남은 횟수를 다시 확인해 주세요.")
        remaining_sessions = count
    days_left = (expires_on - as_of_d).days if expires_on else None
    remaining: dict[str, Any] = {
        "total_sessions": total,
        "used_sessions": used,
        "remaining_sessions": remaining_sessions,
        "expires_on": expires_on.isoformat() if expires_on else None,
        "days_left": days_left,
    }
    if (
        isinstance(price, int)
        and isinstance(total, int)
        and total > 0
        and remaining_sessions is not None
    ):
        remaining["remaining_value_estimate"] = price * remaining_sessions // total
        remaining["remaining_value_basis"] = (
            f"{price:,}원 ÷ {total}회 × 남은 {remaining_sessions}회 (단순 환산)"
        )

    # 양도 수수료
    fee = _fee_from_clauses(personal)

    # 사업자 상태
    biz_status: dict[str, Any]
    if not biz_no:
        biz_status = {
            "ok": False,
            "status": None,
            "source": None,
            "error": "missing_biz_reg_no",
            "label": "사업자등록번호를 몰라 조회하지 않았어요",
        }
        warnings.append("사업자등록번호가 없어 국세청 사업자 상태를 확인하지 못했어요")
    else:
        provider = status_provider or default_status_provider()
        try:
            lookup = provider.lookup(normalize_biz_no(biz_no))
            raw = lookup.model_dump(mode="json") if hasattr(lookup, "model_dump") else dict(lookup)
            status_val = raw.get("status")
            label = (
                _STATUS_LABEL.get(BizStatus(status_val), str(status_val)) if status_val else None
            )
            biz_status = {
                "ok": bool(raw.get("ok")),
                "status": status_val,
                "label": label,
                "source": raw.get("source"),
                "closed_on": raw.get("closed_on"),
                "error": raw.get("error"),
                "biz_reg_no": biz_no,
            }
            if biz_status["source"] == "fake" and status_val == BizStatus.UNREGISTERED.value:
                biz_status["label"] = "확인하지 못했어요"
                warnings.append("사업자 상태를 실제로 조회하지 못했어요 — 국세청에서 확인해 주세요")
            elif biz_status["ok"] and status_val != BizStatus.ACTIVE.value:
                if biz_status.get("source") == "fake":
                    label = f"연습용 조회 · {label}"
                warnings.append(f"사업자 상태가 '{label}'예요 — 센터에 확인해 주세요")
        except Exception as e:  # noqa: BLE001 — 조회 실패도 예외를 던지지 않고 기록
            biz_status = {
                "ok": False,
                "status": None,
                "source": None,
                "error": type(e).__name__,
                "label": "사업자 상태를 조회하지 못했어요",
            }

    if (
        biz_status["ok"]
        and biz_status.get("source") == "nts"
        and biz_status["status"] in (BizStatus.CLOSED.value, BizStatus.SUSPENDED.value)
        and situation == "normal"
    ):
        situation = "closed" if biz_status["status"] == BizStatus.CLOSED.value else "interrupted"
    if situation != "normal":
        warnings.append(
            {
                "closed": "폐업 공지와 이용 기록을 보관해 주세요.",
                "interrupted": "휴업과 폐업은 달라요. 공식 공지를 확인해 주세요.",
                "unreachable": "판매글과 대화 내용, 연락을 시도한 날짜를 남겨 두세요.",
                "refused": "명의 변경이 거절됐어요. 거절 답변과 거래 조건을 보관해 주세요.",
                "business_transfer": "운영자 변경은 회원 간 양도와 달라요.",
                "refund": "환불을 요청하기 전에 양도계약서와 결제 기록을 대조해 주세요.",
            }[situation]
        )
    if payment_stage == "partial":
        warnings.append(
            "보낸 금액과 남은 금액을 나눠 적고 잔금은 더 보내지 마세요."
            if role == "buyer"
            else "받은 금액과 남은 금액을 나눠 적고 잔금 날짜를 확인해 주세요."
        )
    if registered is True and (
        seller_is_contract_member is False
        or situation == "refused"
        or business_consent_confirmed is False
    ):
        warnings.append(
            "명의 변경 답변과 다른 기록이 있어요. 센터에 변경일과 현재 명의를 다시 확인해 주세요."
        )
    if payment_made is True and situation != "business_transfer":
        warnings.append("이미 거래한 금액과 입금일을 확인하고 이체 내역을 보관해 주세요.")
    if biz_status.get("source") == "fake":
        biz_status["demo"] = True
    duration_only = source == "listing_input" and payload.get("duration_only") is True
    if duration_only and any(x is not None for x in (total, used, remaining_sessions)):
        raise TransferError(422, "mixed_usage", "기간권과 횟수권 중 하나만 선택해 주세요.")
    remaining["duration_only"] = duration_only
    if not remaining_sessions and not duration_only:
        warnings.append(
            "남은 횟수가 없어요." if remaining_sessions == 0 else "남은 횟수를 확인해 주세요."
        )
    if days_left is None:
        warnings.append("만료일을 확인해 주세요.")
    ready = (
        permission is True
        and registered is not True
        and payment_stage != "partial"
        and business_consent_confirmed is True
        and seller_is_contract_member is True
        and situation == "normal"
        and (bool(remaining_sessions) or duration_only)
        and days_left is not None
        and days_left > 0
        and biz_status.get("source") == "nts"
        and biz_status["ok"]
        and biz_status["status"] == BizStatus.ACTIVE.value
    )
    status, label = "needs_confirmation", "개인 간 양도가 가능한지 센터에 서면으로 확인해 주세요."
    if permission is False:
        status, label = "prohibited_by_clause", "계약서에 양도를 제한하는 문구가 있어요."
    elif ready:
        status, label = (
            "allowed_with_consent",
            "입력한 조건상 양도 가능성이 있어요. 명의 이전은 아직이에요.",
        )
    elif (
        personal
        and not registered
        and business_consent_confirmed is not True
        and situation == "normal"
    ):
        status, label = "needs_business_consent", "센터 동의와 개인 간 양도 조건을 확인해 주세요."
    if situation == "normal":
        if registered is True:
            label = "명의 변경일과 실제 이용 기록을 대조해 주세요."
        elif permission is False:
            label = "계약서에 양도 제한이 있어요. 먼저 예외가 있는지 물어보세요."
        elif seller_is_contract_member is False:
            label = "계약 명의자가 달라요. 거래를 멈추고 센터에 확인해 주세요."
        elif remaining_sessions == 0 or (days_left is not None and days_left <= 0):
            label = "지금 넘길 수 있는 횟수와 기간부터 확인해 주세요."
        elif payment_stage == "partial":
            label = (
                "잔금을 보내기 전에 명의 변경 조건을 확인해 주세요."
                if role == "buyer"
                else "잔금과 명의 변경 일정을 서면으로 정해 주세요."
            )
        elif (
            permission is None and personal and not listing_only and status == "needs_confirmation"
        ):
            label = "양도 조건을 모두 충족했는지 센터에 확인해 주세요."
    if situation != "normal":
        label = {
            "unreachable": "추가로 돈을 보내지 말고 거래 기록을 남겨 두세요."
            if role == "buyer"
            else "입금 내역과 명의 변경 상태를 먼저 확인해 주세요.",
            "interrupted": "센터에 운영 재개일과 이용 기간 연장 여부를 물어보세요.",
            "business_transfer": "기존 이용권을 어디에서 쓸 수 있는지 확인해 주세요.",
            "refused": "명의 변경을 거절한 이유를 서면으로 받아 두세요.",
            "closed": "폐업 공지와 명의 변경 기록을 먼저 챙겨 주세요.",
            "refund": "환불을 신청할 사람과 받을 사람을 확인해 주세요.",
        }[situation]
        if permission is False:
            warnings.append("원계약서에 양도 제한 문구도 있어요.")

    if (
        situation == "normal"
        and registered is True
        and role == "seller"
        and payment_stage in ("none", "partial")
    ):
        label = "명의는 바뀌었지만 대금이 남았어요. 입금 날짜를 확인해 주세요."
    transferability = {
        "status": status,
        "label": label,
        "basis": personal,
        "permission": permission,
        "requires_business_consent": situation != "business_transfer"
        and not registered
        and business_consent_confirmed is not True,
    }
    succession = {
        "status": "possible_with_consent" if ready else "needs_confirmation",
        "label": label,
        "basis_note": "최종 승계는 센터에서 명의 변경 기록을 확인해 주세요.",
        "clause_basis": personal,
    }

    if registered and permission is False and situation == "normal":
        warnings.append("원계약에 양도 제한이 있어요. 센터가 허용한 예외를 서면으로 받아 두세요.")
    if seller_is_contract_member is False:
        warnings.append("양도인이 계약 명의자와 달라요. 센터에 위임 여부를 확인해 주세요.")
    if seller_is_contract_member is None and situation != "business_transfer":
        warnings.append("양도인이 계약 명의자 본인인지 확인하지 않았어요")
    if days_left is not None and days_left < 0:
        warnings.append("이용권 유효기간이 이미 지났어요")
    if days_left == 0:
        warnings.append("오늘이 만료일이에요. 오늘 사용할 수 있는지 확인해 주세요.")
    if days_left is not None and 0 < days_left <= 14:
        warnings.append(f"만료가 {days_left}일 남았어요 — 다 쓸 수 있을지 확인해 주세요")

    additional = [
        {
            "id": "business_consent",
            "required": True,
            "question": "사업자(업체)에 양도·명의 변경 동의를 받았나요?",
            "why": "표준약관상 회원자격 양도에는 사업자 동의가 필요해요",
        },
        {
            "id": "seller_identity",
            "required": True,
            "question": "양도인이 계약서의 회원 명의자 본인인가요? (센터에서 본인 확인)",
            "why": "명의가 다르면 나중에 권리를 주장하기 어려워요",
        },
        {
            "id": "transfer_fee",
            "required": bool(fee.get("found")),
            "question": "양도 수수료가 얼마인지 확인했나요?"
            if fee.get("found")
            else "계약서에 없는 양도 수수료를 따로 요구하지 않는지 확인했나요?",
            "why": "수수료가 있으면 실제로 내는 돈이 늘어나요",
        },
        {
            "id": "remaining_usage",
            "required": True,
            "question": "잔여 횟수·만료일을 업체에 직접 확인했나요?",
            "why": "양도인의 말만으로는 남은 횟수를 확정할 수 없어요",
        },
        {
            "id": "biz_status",
            "required": True,
            "question": "업체 사업자 상태가 정상 영업인가요?",
            "why": "폐업·휴업이면 양수한 이용권을 쓰지 못할 수 있어요",
        },
        {
            "id": "receipt_history",
            "required": False,
            "question": "기존 결제 내역·계약서 사본을 받았나요?",
            "why": "분쟁이 생겼을 때 원 계약 조건을 확인할 근거가 돼요",
        },
    ]

    if duration_only:
        for check in additional:
            if check["id"] == "remaining_usage":
                check["question"] = "센터에 남은 기간과 만료일을 확인했나요?"
                check["why"] = "명의가 바뀐 뒤에도 만료일이 같은지 확인해 주세요."
    if situation == "business_transfer":
        additional = [
            q for q in additional if q["id"] in ("remaining_usage", "biz_status", "receipt_history")
        ]
    out: dict[str, Any] = {
        "review_id": new_id("trv"),
        "flow": "read_only_review",
        "read_only": True,
        "actions_performed": [],
        "no_payment_note": "이 검토는 읽기만 해요. 양도·결제·송금·계약 변경은 하지 않아요",
        "as_of": as_of_d.isoformat(),
        "created_at": _iso(),
        "source": source,
        "pass_id": pass_id,
        "seller_name": seller_name,
        "seller_is_contract_member": seller_is_contract_member,
        "business_name": business_name,
        "biz_reg_no": biz_no,
        "member_name": member_name,
        "clauses": analyzed,
        "transferability": transferability,
        "remaining": remaining,
        "transfer_fee": fee,
        "business_status": biz_status,
        "contract_succession": succession,
        "additional_checks": additional,
        "warnings": warnings,
        "role": role,
        "situation": situation,
        "listing_only": listing_only,
        "payment_made": payment_made,
        "payment_stage": payment_stage,
        "registered": registered,
        **guidance(
            role, situation, as_of_d, payment_made, payment_stage, registered, duration_only
        ),
        "roadmap": {
            "market_price_comparison": {"available": False, "note": "시세 비교는 로드맵이에요"},
            "family_management": {
                "available": False,
                "note": "가족·지인 이용권 관리는 로드맵이에요",
            },
        },
        "transaction_performed": False,
    }
    if save:
        with store.lock:
            store.put_doc(TRANSFER_REVIEW, out["review_id"], out)
    return out


def list_reviews(store) -> list[dict[str, Any]]:
    rows = [body for _id, _v, body in store.list_docs(TRANSFER_REVIEW)]
    return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)


def get_review(store, review_id: str) -> dict[str, Any]:
    hit = store.get_doc(TRANSFER_REVIEW, review_id)
    if hit is None:
        raise TransferError(404, "review_not_found", f"검토 기록 없음: {review_id}")
    return dict(hit[1])


__all__ = ["TRANSFER_REVIEW", "TransferError", "get_review", "list_reviews", "review"]

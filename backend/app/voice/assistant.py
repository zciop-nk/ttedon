"""자연어(음성 전사·텍스트) 질의 → 읽기 도구 호출 · 확인 카드 (Wave 4 / 07).

- 읽기 의도는 기존 저장소의 읽기 도구(passes · cases · notifications · loans)만 호출한다
- 실행·변경이 필요한 요청은 실행하지 않고 확인 카드(pending_confirmation)만 돌려준다
- 외부 발송(메일·문자·전송)과 결제·송금은 이 경로에서 차단한다 (blocked)
- 한 세션에 한 시간 창의 요청 수·토큰 예산을 둔다 (agent_chat_* 설정). 넘기면 429
- 이 모듈은 발송함·요청서·사건을 만들지 않는다. 상태를 바꾸는 쓰기는 예산 문서와 확인 카드뿐
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from app.approval.store import new_id
from app.approval.store import now as kst_now
from app.loans import service as loans
from app.passes import registration as reg
from app.schemas import PaymentMethod
from app.verify.money import summarize
from app.voice import briefing, luna

KIND_USAGE = "agent_chat_usage"
DOC_USAGE = "hourly"
KIND_CONFIRM = "pending_confirmation"

_SEND = re.compile(
    r"(메일|이메일|문자|문자메시지|카톡|카카오톡|dm|쪽지|연락).{0,14}(보내|발송|전송)"
    r"|(보내|발송|전송)\s*(줘|주세요|해|해줘|하자|할래|라)",
    re.IGNORECASE,
)
_PAYMENT = re.compile(
    r"(결제|송금|이체|입금|출금|충전|구매|주문|페이)\s*(을|를)?\s*"
    r"(해\s*줘|해줘|해\s*주세요|주세요|해\s*주십시오|하자|할래|진행|바로|부터)"
    r"|(해\s*줘|해줘|해\s*주세요|주세요|하자|할래)\s*(결제|송금|이체|입금|출금|충전|구매|주문)",
    re.IGNORECASE,
)
# 음성으로 맡긴 일(위임) — 확인 카드에서 저장(F11-06 / E2-05-0046). 발송·결제는 위에서 먼저 차단된다
# '처리해줘' 같은 일반 변경 요청은 action_confirm으로 남기고, 맡김을 드러내는 말이 있을 때만 위임
_DELEGATE = re.compile(
    r"(맡겨|맡아\s*줘|맡아\s*주세요|"
    r"대신\s*(?:해\s*줘|해\s*주세요|처리|확인|문의|전화|알아봐))"
)
CHANGE_WORDS = (
    "등록",
    "추가",
    "기록",
    "수정",
    "바꿔",
    "변경",
    "승인",
    "거절",
    "취소",
    "삭제",
    "지워",
    "신청",
    "예약",
    "응모",
    "만들어",
    "넣어",
)
# 말로 전하는 기록('필라테스 다녀왔어'). 바로 저장하지 않고 채운 확인 카드만 띄운다
_ASKING = re.compile(r"몇|얼마|언제|누구|\?|(?:했|갔|썼|줬|왔)지$|있(?:어|나|었)")
_WON = re.compile(r"(?:\d|[일이삼사오육칠팔구십백천만])\s*(?:만\s*)?\d*\s*원")
_SAID: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("create_loan", re.compile(r"(?:빌려|꿔)\s*(?:줬|주었|드렸)")),
    ("record_repayment", re.compile(r"갚았|상환했|상환\s*받았")),
    ("create_pass", re.compile(r"(?:회|개월|이용|회원|수강)권.{0,24}(?:끊었|샀|결제했|등록했)")),
    ("record_usage", re.compile(
        r"다녀왔|갔다\s*왔|출석했|수업\s*(?:받았|들었)|(?:번|회)\s*(?:썼|사용했|이용했|갔)")),
)  # fmt: skip
_TRANSFER = re.compile(r"양도|양수|넘겨받|넘기고|명의\s*변경")
_CONTRACT = re.compile(r"계약서|약관|증빙|영수증")
_NOTIFY_WORDS = ("알림", "새 소식", "새소식", "안 읽", "읽지 않")
_CASE_WORDS = ("사건", "요청서", "진행 중", "처리 현황", "어떻게 됐", "결과", "환불", "환급")
_PASS_WORDS = ("이용권", "수강권", "회원권", "남은 횟수", "몇 회", "만료", "횟수", "결제")
_LOAN_WORDS = ("상환", "갚", "빌려", "차용", "기한")
_OVERVIEW_WORDS = ("뭐 있", "뭐가 있", "뭐있", "현황", "상황", "전체", "한눈")
_BRIEF_WORDS = ("브리핑", "요약", "정리")
_GOAL_WORDS = ("맡긴 일", "맡긴일", "목표", "어디까지 했", "어디까지 진행")
_GOAL_STATUS_LABEL = {
    "replan_needed": "계획을 다시 세우는 중",
    "running": "진행 중",
    "waiting_external": "상대 답변을 기다리는 중",
    "waiting_approval": "승인을 기다리는 중",
    "partial": "일부 받았어요",
    "on_hold": "확인이 필요해요",
    "retrying": "다시 확인하는 중",
    "paused": "멈춰 있어요",
    "completed": "완료됐어요",
    "cancelled": "취소됐어요",
}
_DECISION_LABEL = {
    "ACTION": "조치가 필요해요",
    "HOLD": "확인이 더 필요해요",
    "SILENT": "조용히 지나갔어요",
}


class ChatBudgetExceeded(Exception):
    def __init__(
        self,
        code: str,
        detail: str,
        budget: dict[str, int],
        *,
        window_start: datetime | None = None,
    ) -> None:
        super().__init__(detail)
        self.code, self.detail, self.budget = code, detail, budget
        self.window_start = window_start or kst_now()


def estimate_tokens(text: str) -> int:
    """보수적 어림: 한국어는 글자당 약 0.5~1토큰이라 2글자=1토큰으로 센다 (최소 1)."""
    return max(1, (len(text or "") + 1) // 2)


def _budget_view(used: dict[str, int], settings: Any) -> dict[str, int]:
    return {
        "requests_used": used["requests"],
        "requests_limit": int(getattr(settings, "agent_chat_max_requests_per_hour", 120)),
        "tokens_used": used["tokens"],
        "tokens_limit": int(getattr(settings, "agent_chat_max_tokens_per_hour", 60_000)),
    }


def _load_usage(store, moment: datetime) -> dict[str, Any]:
    hit = store.get_doc(KIND_USAGE, DOC_USAGE)
    if hit is not None:
        body = hit[1]
        try:
            start = datetime.fromisoformat(str(body.get("window_start")))
            if start.tzinfo is not None and (moment - start).total_seconds() < 3600:
                return {
                    "window_start": start,
                    "requests": int(body.get("requests", 0)),
                    "tokens": int(body.get("tokens", 0)),
                }
        except (TypeError, ValueError):
            pass
    return {"window_start": moment, "requests": 0, "tokens": 0}


def _save_usage(store, used: dict[str, Any], moment: datetime) -> None:
    body = {
        "window_start": used["window_start"].isoformat(),
        "requests": used["requests"],
        "tokens": used["tokens"],
        "updated_at": moment.isoformat(),
    }
    with store.lock:
        store.put_doc(KIND_USAGE, DOC_USAGE, body)


# ---------------- 읽기 도구 ----------------


def _pass_rows(store, pass_id: str | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in store.list_passes():
        if pass_id is not None and p.pass_id != pass_id:
            continue
        rows.append(
            {
                "pass_id": p.pass_id,
                "business_name": p.business.name,
                "branch": p.business.branch,
                "product_name": p.contract.product_name,
                "total_sessions": p.contract.total_sessions,
                "used_sessions": p.usage.used_sessions,
                "remaining_sessions": reg.remaining_sessions(p),
                "expires_on": p.contract.expires_on.isoformat() if p.contract.expires_on else None,
                "price": p.contract.price,
                "contract_version": p.contract.version,
            }
        )
    return rows


def _case_rows(store, pass_id: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in store.list_cases(pass_id)[:limit]:
        cls = c.classification
        out.append(
            {
                "case_id": c.case_id,
                "pass_id": c.pass_id,
                "decision": str(c.decision.value),
                "summary": c.summary,
                "notice_type": str(cls.notice_type.value) if cls is not None else None,
                "created_at": c.created_at.isoformat(),
            }
        )
    return out


def _notification_rows(store, limit: int = 20) -> list[dict[str, Any]]:
    items = briefing._notifications(store)
    return [
        {
            "notification_id": it.get("notification_id"),
            "code": it.get("code"),
            "kind": it.get("kind"),
            "title": it.get("title"),
            "body": it.get("body"),
            "read": bool(it.get("read")),
            "created_at": it.get("created_at"),
        }
        for it in items[:limit]
    ]


def _goal_rows(store, limit: int = 10) -> list[dict[str, Any]]:
    """맡긴 일(사건 목표 + 차용 장기 목표)을 응답 계약 모양으로 읽는다. 읽기 전용."""
    from app.tasks import lifecycle as lc
    from app.tasks import loan_goal as lg

    rows: list[dict[str, Any]] = []
    for g in lc.list_goals(store)[:limit]:
        v = lc.view(g)
        prog = v.get("progress") or {}
        rows.append(
            {
                "goal_id": str(v.get("goal_id") or g.get("goal_id")),
                "source": "case_goal",
                "title": str(v.get("title") or "맡긴 일"),
                "status": str(v.get("status") or ""),
                "progress_done": int(prog.get("done") or 0),
                "progress_total": int(prog.get("total") or 0),
                "current_step": prog.get("current"),
                "next_check_on": v.get("next_check_on"),
                "needs_approval": bool(v.get("needs_approval")),
                "updated_at": v.get("updated_at"),
            }
        )
    if len(rows) < limit:
        for g in lg.list_all(store)[: limit - len(rows)]:
            v = lg.view(g)
            prog = v.get("progress") or {}
            rows.append(
                {
                    "goal_id": str(v.get("goal_id")),
                    "source": "loan_goal",
                    "title": str(v.get("title") or "빌려준 돈 받기"),
                    "status": str(v.get("status") or ""),
                    "progress_done": int(prog.get("done") or 0),
                    "progress_total": int(prog.get("total") or 0),
                    "current_step": None,
                    "next_check_on": None,
                    "needs_approval": False,
                    "updated_at": v.get("updated_at"),
                }
            )
    return rows


def _loan_rows(store) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for loan in loans.list_loans(store):
        rows.append(
            {
                "loan_id": loan.loan_id,
                "role": loan.role.value,
                "counterparty_ref": loan.counterparty_ref,
                "principal": loan.principal,
                "due_on": loan.due_on.isoformat() if loan.due_on else None,
                "balance": loans.balance(loan),
                "status": str(loan.status.value),
            }
        )
    return rows


def _money_rows(store, pass_id: str | None = None) -> list[dict[str, Any]]:
    """이용권별 두 금액. 화면·요청서와 같은 계산(verify.money.summarize)만 쓴다."""
    picked = store.list_passes()
    if pass_id is None:  # 요청서를 준비한 사건이 있으면 그 이용권 이야기로 본다
        pass_id = next((c.pass_id for c in store.list_cases() if c.draft_ids), None)
    if pass_id is not None:
        picked = [p for p in picked if p.pass_id == pass_id]
    rows: list[dict[str, Any]] = []
    for p in picked:
        m, inst = summarize(p), p.payment.installment
        paid_by = _PAID_BY.get(p.payment.method, "")
        rows.append(
            {
                "pass_id": p.pass_id,
                "label": " ".join(x for x in (p.business.name, p.business.branch) if x),
                "paid_by": f"{inst.months}개월 할부로 산" if inst is not None else paid_by,
                "settled": p.is_settled(),
                "unused_value": m.unused_value,
                "remaining_installment_principal": m.remaining_installment_principal,
                "next_billing_on": m.next_billing_on.isoformat() if m.next_billing_on else None,
                "basis": m.basis,
            }
        )
    return rows


def _refund_rows(store) -> list[dict[str, Any]]:
    """환불 예정일·확인 상태(H9)를 읽기 전용으로. Luna 컨텍스트·조회용."""
    from app.passes import refund_check

    rows: list[dict[str, Any]] = []
    for c in refund_check.list_checks(store):
        rows.append(
            {
                "case_id": c.case_id,
                "pass_id": c.pass_id,
                "status": str(getattr(c.status, "value", c.status)),
                "route": str(getattr(c.route, "value", c.route)),
                "expected_refund_on": c.expected_refund_on.isoformat()
                if c.expected_refund_on
                else None,
                "expected_refund_amount": c.expected_refund_amount,
                "received_amount": c.received_amount,
                "remaining_amount": c.remaining_amount,
                "progress_pct": c.progress_pct,
                "next_check_on": c.next_check_on.isoformat() if c.next_check_on else None,
            }
        )
    return rows


def _llm_context(
    store, pass_id: str | None, moment: datetime
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Luna에게 주는 읽기 전용 사용자 자료(이용권·환불·차용·알림·공지 사건·맡긴 일).

    행 수를 줄여 프롬프트가 커지지 않게 한다. 호출한 읽기 도구 기록도 함께 돌려준다.
    """
    passes = _pass_rows(store, pass_id)[:10]
    refunds = _refund_rows(store)[:10]
    loan_rows = _loan_rows(store)[:10]
    notes = _notification_rows(store, limit=8)
    goal_rows = _goal_rows(store, limit=5)
    cases = _case_rows(store, pass_id, limit=5)
    context = {
        "now": moment.isoformat(),
        "passes": passes,
        "refunds": refunds,
        "loans": loan_rows,
        "notifications": notes,
        "goals": goal_rows,
        "cases": cases,
    }
    calls = [
        {"tool": "passes", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(passes)},
        {"tool": "refunds", "arguments": {}, "ok": True, "count": len(refunds)},
        {"tool": "loans", "arguments": {}, "ok": True, "count": len(loan_rows)},
        {"tool": "notifications", "arguments": {}, "ok": True, "count": len(notes)},
        {"tool": "goals", "arguments": {}, "ok": True, "count": len(goal_rows)},
        {"tool": "cases", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(cases)},
    ]
    return context, calls


# ---------------- 의도 파악 ----------------

_PAID_BY = {
    PaymentMethod.CARD_LUMP_SUM: "카드 일시불로 산",
    PaymentMethod.BANK_TRANSFER: "계좌이체로 산",
    PaymentMethod.CASH: "현금으로 산",
}
# 돈의 액수를 묻는 말. '얼마나 남았어'처럼 횟수·기간을 묻는 말은 뺀다
_MONEY = re.compile(r"얼마(?!나)|얼마나 ?(?:돌려|받)|금액|돌려 ?받|할부")
_GREETING = re.compile(r"^(?:안녕|반가|하이|헬로)")
_COUNT = re.compile(r"횟수|몇 ?(?:회|번)")
_CLOSING = re.compile(r"폐업|문 ?닫|문을 ?닫|종료")
# 앞 질문을 이어 묻는 말 ('그럼 지금 얼마 남았어?')
_FOLLOW_UP = re.compile(r"^(?:그럼|그러면|그거|그건|그때|그 |걔|언제|얼마|왜|몇)")
# 화면이 최근 대화를 앞에 붙여 보내는 모양 (frontend/lib/voice-agent.ts contextual)
_NOW = "지금 질문: "
_BEFORE = re.compile(r"^이전 질문: (.*?) / 답: ", re.M)


def split_context(text: str) -> tuple[str, str]:
    """(지금 질문, 바로 앞 질문). 앞의 답까지 읽으면 같은 답만 되풀이하게 된다 (여름 점검 U5)."""
    head, mark, now_text = text.partition("\n" + _NOW)
    if not mark or not now_text.strip() or not (before := _BEFORE.findall(head)):
        return text, ""
    return now_text.strip(), before[-1].strip()


def resolve_intent(question: str, before: str) -> str:
    """지금 질문으로 정한다. 이어 묻는 짧은 말일 때만 앞 질문의 '읽기' 주제를 이어받는다."""
    intent = detect_intent(question)
    if not before or not _FOLLOW_UP.search(question):
        return intent
    earlier = detect_intent(before)
    if earlier in _READ_TOPICS and (
        intent == "unknown" or (intent == "money" and earlier == "loans")
    ):
        return earlier
    return intent


_READ_TOPICS = ("notifications", "goals", "cases", "passes", "loans", "money")


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def _said_action(text: str) -> str | None:
    """이미 한 일을 전하는 말인지. 묻는 말이면 None. 금액이 있어야 하는 기록은 금액도 본다."""
    if _ASKING.search(text):
        return None
    for action, pat in _SAID:
        if pat.search(text) and (action in ("record_usage", "create_pass") or _WON.search(text)):
            return action
    return None


def _change_action(text: str) -> str:
    if said := _said_action(text):
        return said
    if re.search(r"(횟수|사용|출석|이용).{0,8}(기록|추가|차감|처리|늘려|줄여)", text):
        return "record_usage"
    if "이름" in text or "프로필" in text:
        return "update_profile"
    if _has_any(text, ("알림", "조용한 시간", "한도", "리마인더", "말투", "선호")):
        return "update_preference"
    if "승인" in text:
        return "approve_request"
    if "거절" in text:
        return "reject_request"
    if "이용권" in text and _has_any(text, ("추가", "등록")):
        return "create_pass"
    return "general_change"


def detect_intent(text: str) -> str:
    """규칙 기반 의도. 앞쪽(차단·확인)이 우선한다."""
    if _SEND.search(text):
        return "blocked_send"
    if _PAYMENT.search(text):
        return "blocked_payment"
    if _DELEGATE.search(text):
        return "delegate_confirm"
    if any(w in text for w in CHANGE_WORDS) or _said_action(text):
        return "action_confirm"
    if _has_any(text, _NOTIFY_WORDS):
        return "notifications"
    if _has_any(text, _GOAL_WORDS):
        return "goals"
    if _MONEY.search(text) and not _COUNT.search(text) and not _has_any(text, _LOAN_WORDS):
        return "money"
    if _has_any(text, _CASE_WORDS):
        return "cases"
    if _has_any(text, _PASS_WORDS):
        return "passes"
    if _has_any(text, _LOAN_WORDS):
        return "loans"
    if _has_any(text, _BRIEF_WORDS):
        return "briefing"
    if _has_any(text, _OVERVIEW_WORDS):
        return "overview"
    return "unknown"


# ---------------- 응답 문장 ----------------


def _passes_reply(rows: list[dict[str, Any]], pass_id: str | None) -> str:
    if not rows:
        return "등록된 이용권이 없어요." if pass_id is None else "그 이용권을 찾지 못했어요."
    if pass_id is not None:
        r = rows[0]
        where = " ".join(x for x in (r["business_name"], r["branch"]) if x)
        bits = [f"{where} {r['product_name']} 이용권이에요."]
        if r["remaining_sessions"] is not None:
            bits.append(f"남은 횟수는 {r['remaining_sessions']}회예요.")
        elif r["total_sessions"] is not None:
            bits.append(f"총 {r['total_sessions']}회 이용권이에요.")
        if r["expires_on"]:
            bits.append(f"만료일은 {r['expires_on']}이에요.")
        return " ".join(bits)
    parts = [f"등록된 이용권은 {len(rows)}개예요."]
    groups: dict[str, list[int | None]] = {}  # 이름이 같은 이용권은 한 문장으로 묶는다
    for r in rows:
        where = " ".join(x for x in (r["business_name"], r["branch"], r["product_name"]) if x)
        groups.setdefault(where, []).append(r["remaining_sessions"])
    for name, left in list(groups.items())[:3]:
        if len(left) > 1:
            counts = ", ".join("기록 없음" if n is None else f"{n}회" for n in left)
            parts.append(f"{name} {len(left)}개가 있어요. 남은 횟수: {counts}.")
        elif left[0] is not None:
            parts.append(f"{name}은 {left[0]}회 남았어요.")
        else:
            parts.append(f"{name}이 있어요.")
    return " ".join(parts)


def _money_reply(rows: list[dict[str, Any]], question: str, prepared: bool) -> str:
    """두 금액을 따로 말한다. 돌려받는다고 약속하지 않고, 모르는 금액은 만들지 않는다."""
    if not rows:
        return "등록된 이용권이 없어서 금액을 계산할 수 없어요. 이용권을 먼저 넣어 주세요."
    same_name = len({r["label"] for r in rows}) < len(rows)
    parts: list[str] = []
    counted = False
    for r in rows[:3]:
        name = f"{r['paid_by']} {r['label']}" if same_name and r["paid_by"] else r["label"]
        unused, principal = r["unused_value"], r["remaining_installment_principal"]
        if r["settled"]:
            parts.append(f"{name} 이용권은 이미 해결된 것으로 기록돼 있어요.")
        elif unused is None:
            parts.append(f"{name} 이용권은 계약 금액이나 이용 횟수를 몰라 계산하지 않았어요.")
        elif unused == 0:
            parts.append(f"{name} 이용권은 남은 수업이 없어요.")
        else:
            counted = True
            line = f"{name} 이용권에서 아직 받지 못한 수업은 {unused:,}원이에요."
            if principal:
                line += f" 앞으로 낼 할부 원금은 {principal:,}원이고, 이 둘은 서로 다른 돈이에요."
                if r["next_billing_on"]:
                    line += f" 다음 결제일은 {r['next_billing_on']}이에요."
            parts.append(line)
    if len(rows) > 3:
        parts.append("나머지는 이용권 화면에서 볼 수 있어요.")
    if counted:
        parts.append(
            "횟수로 나눠 계산한 금액이라, 실제로 돌려받는 돈은 계약과 업체 확인에 따라 달라져요."
        )
    if _CLOSING.search(question) and not prepared:
        parts.append("센터 공지를 넣어 주시면 요청서를 준비할 수 있는지 확인할게요.")
    return " ".join(parts)


def _cases_reply(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "아직 처리한 사건이 없어요."
    parts = [f"최근 사건은 {len(rows)}건이에요."]
    lines = [f"{r['summary']} — {_DECISION_LABEL.get(r['decision'], r['decision'])}." for r in rows]
    return " ".join(parts + list(dict.fromkeys(lines))[:2])


def _notifications_reply(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "지금은 알림이 없어요."
    unread = [r for r in rows if not r["read"]]
    parts = [
        f"확인할 알림은 {len(unread)}건이에요."
        if unread
        else f"알림은 {len(rows)}건 있고, 모두 읽었어요."
    ]
    titles = dict.fromkeys(f"{r['title']}." for r in unread or rows)  # 같은 제목은 한 번만
    return " ".join(parts + list(titles)[:3])


def _goals_reply(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "아직 맡긴 일이 없어요."
    parts = [f"맡긴 일은 {len(rows)}건이에요."]
    for r in rows[:3]:
        label = _GOAL_STATUS_LABEL.get(r["status"], r["status"] or "진행 중")
        progress = ""
        if r["progress_total"]:
            progress = f" 진행 {r['progress_done']}/{r['progress_total']}."
        parts.append(f"{r['title']} — {label}.{progress}")
        if r["needs_approval"]:
            parts.append("승인을 기다리는 단계가 있어요.")
    return " ".join(parts)


def _loans_reply(rows: list[dict[str, Any]], message: str = "") -> str:
    """이름을 말하면 그 사람 것만. 빌려준 돈과 빌린 돈을 구분해 말한다 (수아 점검 B1)."""
    if not rows:
        return "기록된 차용은 없어요."
    asked = "".join(message.split())
    named = [
        r for r in rows if (n := "".join((r["counterparty_ref"] or "").split())) and n in asked
    ]
    shown = named or rows
    parts = [] if named else [f"기록된 차용은 {len(rows)}건이에요."]
    for r in shown[:3]:
        lent = r["role"] == "lender"
        who = f"{r['counterparty_ref']}에게 " if r["counterparty_ref"] else ""
        money = "받을 돈" if lent else "갚을 돈"
        if r["balance"] == 0:
            parts.append(f"{who}{money}은 다 {'받았어요' if lent else '갚았어요'}.")
            continue
        amount = "얼마인지 아직 몰라요" if r["balance"] is None else f"{r['balance']:,}원이에요"
        due = f"기한은 {r['due_on']}이에요" if r["due_on"] else "기한은 아직 적혀 있지 않아요"
        parts.append(f"{who}{money}은 {amount}. {due}.")
    return " ".join(parts)


# ---------------- 확인 카드 ----------------


def _confirmation_card(
    store,
    *,
    action: str,
    message: str,
    pass_id: str | None,
    moment: datetime,
    ttl_s: int,
) -> dict[str, Any]:
    cid = new_id("conf")
    expires = moment + timedelta(seconds=max(ttl_s, 1))
    summary_text = (
        f"음성으로 맡긴 일 '{message[:80]}'을(를) 저장하기 전에 확인이 필요해요."
        if action == "delegate_task"
        else f"'{message[:80]}' 요청을 실행하기 전에 확인이 필요해요."
    )
    card = {
        "confirmation_id": cid,
        "action": action,
        "summary": summary_text,
        "details": {"message": message, "pass_id": pass_id, "requested_action": action},
        "requires_confirmation": True,
        "status": "pending",
        "created_at": moment,
        "expires_at": expires,
    }
    stored = {
        **card,
        "created_at": moment.isoformat(),
        "expires_at": expires.isoformat(),
    }
    with store.lock:
        store.put_doc(KIND_CONFIRM, cid, stored)
    return card


# ---------------- Luna 응답 (읽기 전용 · 규칙 폴백) ----------------


def _llm_reply(
    store,
    settings: Any,
    *,
    question: str,
    intent: str,
    rule_reply: str,
    pending: dict[str, Any] | None,
    blocked: dict[str, Any] | None,
    channel: str,
    inline_history: list[dict[str, str]],
    tool_calls: list[dict[str, Any]],
    data: dict[str, Any],
    moment: datetime,
    pass_id: str | None,
) -> tuple[luna.LunaOutcome, str]:
    """규칙 응답을 만든 뒤 Luna로 문장만 다듬는다. 실패하면 (결과, 규칙 응답) 그대로.

    - 변경(확인 카드)·차단(발송·결제)·브리핑 스크립트는 Luna를 부르지 않는다 (V5-13 보존)
    - Luna가 실패·타임아웃·429·예산 초과·위험한 실행 주장·같은 답 반복이면 규칙 응답을 쓴다
    """
    model = luna.model_name(settings)
    traced = luna.tracing_enabled(settings)
    if pending is not None or blocked is not None:
        return (
            luna.LunaOutcome(reason="guarded_intent", model=model, traced=traced),
            rule_reply,
        )
    if intent == "briefing":
        return (
            luna.LunaOutcome(reason="briefing_script", model=model, traced=traced),
            rule_reply,
        )
    if intent not in luna.READ_INTENTS:
        return (
            luna.LunaOutcome(reason="not_read_intent", model=model, traced=traced),
            rule_reply,
        )
    enabled, why = luna.decision(settings)
    if not enabled:
        return luna.LunaOutcome(reason=why, model=model, traced=traced), rule_reply

    context, ctx_calls = _llm_context(store, pass_id, moment)
    data["refunds"] = context["refunds"]
    already = {str(c.get("tool")) for c in tool_calls}
    for call in ctx_calls:
        if call["tool"] not in already:
            tool_calls.append(call)
    history = luna.load_history(store) or inline_history
    out = luna.complete(
        settings=settings,
        question=question,
        intent=intent,
        context=context,
        history=history,
        channel=channel,
    )
    if out.used and out.text.strip():
        return out, out.text.strip()
    return out, rule_reply


# ---------------- 진입점 ----------------


def run_chat(
    store,
    message: str,
    *,
    channel: str = "text",
    pass_id: str | None = None,
    settings: Any = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """질의 1건 처리. 반환은 AgentChatResponse 모양(dict). 예산 초과는 ChatBudgetExceeded."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    clean = (message or "").strip()
    if not clean:
        raise ValueError("메시지가 비어 있어요")
    max_chars = int(getattr(settings, "agent_chat_max_message_chars", 2000))
    if len(clean) > max_chars:
        raise ValueError(f"메시지는 {max_chars}자 이하여야 해요")
    # 화면이 붙여 보낸 이전 대화 문맥을 분리한다 — 의도 판정은 지금 질문만으로
    question, inline_history = luna.split_inline_context(clean)
    if pass_id is not None and store.get_pass(pass_id) is None:
        raise LookupError(f"이용권 없음: {pass_id}")

    moment = now_dt or kst_now()
    used = _load_usage(store, moment)
    room = _budget_view(used, settings)
    if used["requests"] + 1 > room["requests_limit"]:
        raise ChatBudgetExceeded(
            "request_budget_exceeded",
            f"한 시간에 {room['requests_limit']}번까지 물어볼 수 있어요. "
            "잠시 뒤 다시 시도해 주세요",
            room,
            window_start=used["window_start"],
        )
    msg_tokens = estimate_tokens(clean)
    if used["tokens"] + msg_tokens > room["tokens_limit"]:
        raise ChatBudgetExceeded(
            "token_budget_exceeded",
            "이번 시간의 대화 토큰 한도를 넘었어요. 잠시 뒤 다시 시도해 주세요",
            room,
            window_start=used["window_start"],
        )

    # 화면 문맥은 luna.split_inline_context가 question·inline_history로 나눴다.
    # 바로 앞 질문(before)은 U5 이어 묻기 주제 판정에만 쓴다 (#120 + #123 양쪽 보존).
    _, before = split_context(clean)
    intent = resolve_intent(question, before)
    tool_calls: list[dict[str, Any]] = []
    data: dict[str, Any] = {}
    pending: dict[str, Any] | None = None
    blocked: dict[str, Any] | None = None
    goals_out: list[dict[str, Any]] = []
    briefing_out: dict[str, Any] | None = None

    if intent == "blocked_send":
        blocked = {
            "reason": "external_send_blocked",
            "detail": (
                "메일·문자 같은 외부 발송은 여기서 실행할 수 없어요. 초안이 필요하면 말해 주세요."
            ),
        }
        reply = (
            "외부로 나가는 메시지 발송은 제가 바로 실행하지 않아요. 초안만 필요하면 말씀해 주세요."
        )
    elif intent == "blocked_payment":
        blocked = {
            "reason": "payment_blocked",
            "detail": "결제·송금·이체는 이 경로에서 실행할 수 없어요.",
        }
        reply = "결제나 송금처럼 돈이 나가는 요청은 여기서 실행할 수 없어요."
    elif intent == "delegate_confirm":
        # 음성으로 맡긴 일 → 바로 저장하지 않고 확인 카드 → 사용자가 확인하면 저장(E2-05-0046)
        pending = _confirmation_card(
            store,
            action="delegate_task",
            message=question,
            pass_id=pass_id,
            moment=moment,
            ttl_s=int(getattr(settings, "pending_confirmation_ttl_s", 600)),
        )
        reply = (
            "맡길 일로 저장하기 전에 확인 카드에서 한 번 더 확인해 주세요. "
            "실제 전화·발송은 여기서 하지 않아요."
        )
    elif intent == "action_confirm":
        action = _change_action(question)
        pending = _confirmation_card(
            store,
            action=action,
            message=question,
            pass_id=pass_id,
            moment=moment,
            ttl_s=int(getattr(settings, "pending_confirmation_ttl_s", 600)),
        )
        reply = (
            "들은 말을 카드에 적어 뒀어요. 아직 저장하지 않았으니, 맞는지 보고 눌러 주세요."
            if _said_action(question)
            else "바로 실행하지 않았어요. 확인 카드에서 한 번 더 확인해 주시면 진행할 수 있어요."
        )
    elif intent == "notifications":
        rows = _notification_rows(store)
        tool_calls.append(
            {"tool": "notifications", "arguments": {}, "ok": True, "count": len(rows)}
        )
        data["notifications"] = rows
        reply = _notifications_reply(rows)
    elif intent == "goals":
        rows = _goal_rows(store)
        tool_calls.append({"tool": "goals", "arguments": {}, "ok": True, "count": len(rows)})
        data["goals"] = rows
        goals_out = rows
        reply = _goals_reply(rows)
    elif intent == "money":
        rows = _money_rows(store, pass_id)
        tool_calls.append(
            {"tool": "passes", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(rows)}
        )
        data["amounts"] = rows
        prepared = any(c.draft_ids for c in store.list_cases(pass_id))
        reply = _money_reply(rows, question, prepared)
    elif intent == "cases":
        rows = _case_rows(store, pass_id)
        tool_calls.append(
            {"tool": "cases", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(rows)}
        )
        data["cases"] = rows
        reply = _cases_reply(rows)
    elif intent == "passes":
        rows = _pass_rows(store, pass_id)
        tool_calls.append(
            {"tool": "passes", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(rows)}
        )
        data["passes"] = rows
        reply = _passes_reply(rows, pass_id)
    elif intent == "loans":
        rows = _loan_rows(store)
        tool_calls.append({"tool": "loans", "arguments": {}, "ok": True, "count": len(rows)})
        data["loans"] = rows
        # '그럼 얼마 남았어?'는 앞에서 말한 사람 이야기로 본다
        about = f"{before} {question}" if _FOLLOW_UP.search(question) else question
        reply = _loans_reply(rows, about)
    elif intent == "briefing":
        built = briefing.build_briefing(store, "today", "full", now_dt=moment)
        n_rows = _notification_rows(store)
        p_rows = _pass_rows(store, pass_id)
        goal_rows = _goal_rows(store)
        tool_calls.append(
            {"tool": "notifications", "arguments": {}, "ok": True, "count": len(n_rows)}
        )
        tool_calls.append(
            {"tool": "passes", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(p_rows)}
        )
        briefing_out = {
            "scope": built.get("scope", "today"),
            "focus": built.get("focus", "full"),
            "script": built["script"],
            "item_count": int(built["item_count"]),
            "items": list(built.get("items") or []),
            "goal_count": len(goal_rows),
        }
        data["notifications"] = n_rows
        data["passes"] = p_rows
        data["goals"] = goal_rows
        data["briefing"] = {
            "script": built["script"],
            "item_count": built["item_count"],
            "goal_count": len(goal_rows),
        }
        goals_out = goal_rows
        reply = built["script"]
    elif intent == "unknown":  # 모르는 질문에 이용권 목록으로 답하지 않는다 (수아 점검 B2)
        if _TRANSFER.search(question):
            opening = "양도 조건은 화면에서 하나씩 물어보고 정리해 드려요."
        elif _CONTRACT.search(question):
            opening = "계약서와 증빙은 내 약속에서 이용권을 누르면 볼 수 있어요."
        else:
            opening = "안녕하세요." if _GREETING.search(question) else "그건 제가 답할 수 없어요."
        reply = (
            f"{opening} 이용권, 사건과 요청서, 알림, 맡긴 일, 빌려주거나 빌린 돈은 물어보셔도 돼요."
        )
    else:  # overview
        p_rows = _pass_rows(store, pass_id)
        n_rows = _notification_rows(store)
        tool_calls.append(
            {"tool": "passes", "arguments": {"pass_id": pass_id}, "ok": True, "count": len(p_rows)}
        )
        tool_calls.append(
            {"tool": "notifications", "arguments": {}, "ok": True, "count": len(n_rows)}
        )
        data["passes"] = p_rows
        data["notifications"] = n_rows
        reply = f"{_passes_reply(p_rows, pass_id)} {_notifications_reply(n_rows)}".strip()

    llm_out, reply = _llm_reply(
        store,
        settings,
        question=question,
        intent=intent,
        rule_reply=reply,
        pending=pending,
        blocked=blocked,
        channel=channel,
        inline_history=inline_history,
        tool_calls=tool_calls,
        data=data,
        moment=moment,
        pass_id=pass_id,
    )
    luna.append_history(store, question, reply)

    reply_tokens = estimate_tokens(reply)
    used["requests"] += 1
    used["tokens"] += msg_tokens + reply_tokens
    _save_usage(store, used, moment)
    return {
        "contract_version": "voice-chat-v1",
        "reply": reply,
        "intent": intent,
        "channel": channel,
        "tool_calls": tool_calls,
        "data": data,
        "goals": goals_out,
        "briefing": briefing_out,
        "pending_confirmation": pending,
        "blocked": blocked,
        "llm": llm_out.as_dict(),
        "budget": _budget_view(used, settings),
    }

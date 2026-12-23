"""결정형 1차 분류 — 외부 API·LLM 없이 단어·금액·날짜 규칙만 쓴다.

결과(카테고리/의도):
- ``pass_payment``   이용권 결제 후보 (카드 승인·결제 문자 등)
- ``refund_closure`` 환불·폐업 신호
- ``loan``           차용 요청(loan_request) · 기한 업데이트(loan_due_update) · 상환(loan_repayment)
- ``general_ignore`` 일반 무시 (광고·날씨·인증번호·돈과 무관)

같은 입력이면 언제나 같은 결과가 나온다. 기기(iOS 단축어·Android 알림 리스너)에서 1차로
거른 알림만 오지만, 서버도 다시 분류하고 돈과 무관한 내용은 저장하지 않는다.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

PASS_PAYMENT = "pass_payment"
REFUND_CLOSURE = "refund_closure"
LOAN = "loan"
GENERAL_IGNORE = "general_ignore"

INTENT_IGNORED = "ignored"
INTENT_LOAN_REQUEST = "loan_request"
INTENT_LOAN_DUE_UPDATE = "loan_due_update"
INTENT_LOAN_REPAYMENT = "loan_repayment"


@dataclass(frozen=True)
class Classification:
    category: str
    intent: str
    reason: str
    amount: int | None = None
    due_on: str | None = None
    vendor: str | None = None

    @property
    def ignored(self) -> bool:
        return self.category == GENERAL_IGNORE


# --- 금액 ---
# 숫자 + 원/만/천 단위만 금액으로 본다. "12/23 09:41", "3개월권"처럼 단위가 없는 숫자는 세지 않는다.
_AMOUNT_RE = re.compile(
    r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(만\s*원|만|천\s*원|천|원)"
)


def extract_amount(text: str) -> int | None:
    """원 단위 금액 중 가장 큰 값. 없으면 None. '50만 원' → 500000, '500,000원' → 500000."""
    best: int | None = None
    for m in _AMOUNT_RE.finditer(text):
        num = m.group(1).replace(",", "")
        frac = m.group(2)
        unit = re.sub(r"\s+", "", m.group(3))
        if unit.startswith("만"):
            mult = 10_000
        elif unit.startswith("천"):
            mult = 1_000
        else:
            mult = 1
        try:
            value = int(Decimal(f"{num}.{frac}" if frac else num) * mult)
        except (InvalidOperation, ValueError):
            continue
        if value > 0 and (best is None or value > best):
            best = value
    return best


# --- 기한(날짜) ---
_NEXT_MONTH_DAY = re.compile(r"다음\s*달\s*(\d{1,2})\s*일")
_THIS_MONTH_DAY = re.compile(r"(?:이번\s*달|이\s*달)\s*(\d{1,2})\s*일")
_MONTH_DAY = re.compile(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_DAY_ONLY = re.compile(r"(?<![\d월])(\d{1,2})\s*일")


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        if not 1 <= month <= 12 or day < 1 or day > calendar.monthrange(year, month)[1]:
            return None
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def parse_due_date(text: str, base: date) -> str | None:
    """'다음 달 15일'·'1월 15일'·'15일까지'·'내일' 같은 표현을 기준일 기준 YYYY-MM-DD로 바꾼다."""
    if "모레" in text:
        return (base + timedelta(days=2)).isoformat()
    if "내일" in text:
        return (base + timedelta(days=1)).isoformat()
    m = _NEXT_MONTH_DAY.search(text)
    if m:
        year = base.year + (1 if base.month == 12 else 0)
        return _iso(year, base.month % 12 + 1, int(m.group(1)))
    m = _THIS_MONTH_DAY.search(text)
    if m:
        return _iso(base.year, base.month, int(m.group(1)))
    m = _MONTH_DAY.search(text)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            return None
        year = base.year + (1 if (month, day) < (base.month, base.day) else 0)
        return _iso(year, month, day)
    m = _DAY_ONLY.search(text)
    if m:
        day = int(m.group(1))
        year, month = base.year, base.month
        if day < base.day:
            month += 1
            if month == 13:
                month, year = 1, year + 1
        return _iso(year, month, day)
    return None


# --- 단어 규칙 ---
_AUTH_CODE_WORDS = ("인증번호", "인증 코드", "인증코드", "otp", "비밀번호", "보안코드")
_AD_WORDS = (
    "(광고)",
    "[광고]",
    "광고",
    "수신거부",
    "무료수신거부",
    "날씨",
    "미세먼지",
    "초미세먼지",
)
_REFUND_WORDS = (
    "폐업",
    "영업 종료",
    "영업종료",
    "영업을 종료",
    "운영을 종료",
    "운영 종료",
    "운영종료",
    "환불",
    "휴업",
    "휴원",
)
_LOAN_PAST = (
    "입금했",
    "입금 완료",
    "입금완료",
    "입금됐",
    "입금 됐",
    "송금했",
    "송금 완료",
    "송금완료",
    "갚았",
    "상환했",
    "돌려줬",
    "돌려보냈",
)
_LOAN_FUTURE = ("갚을", "갚겠", "갚아", "돌려줄", "상환할", "기한")
_LOAN_REQUEST = ("빌려", "빌릴", "빌려달")
# 부탁하는 말만 본다. "빌려줘서 고마워", "빌려준 돈"은 이미 빌린 돈 이야기다
_LOAN_ASK = re.compile(
    r"빌려\s*(?:줘(?!서)|줄\s*(?:수|래)|달(?!라[던는고])|주(?:라|면|세|시|실))|빌릴\s*수"
)
_PAYMENT_WORDS = ("승인", "결제", "일시불", "할부", "청구", "정기결제", "카드")
_VENDORS = (
    "헬스장",
    "필라테스",
    "요가원",
    "요가",
    "학원",
    "수영장",
    "골프",
    "미용실",
    "네일",
    "병원",
    "의원",
    "클리닉",
    "수강권",
)


def _vendor(text: str) -> str | None:
    # 카드 문자 꼬리("… - 헬스장")를 먼저 보고, 없으면 업종 단어를 찾는다.
    m = re.search(r"[-–]\s*([가-힣A-Za-z][가-힣A-Za-z0-9 ]{0,19})\s*$", text)
    if m and not re.search(r"\d", m.group(1)):
        return m.group(1).strip()
    for v in _VENDORS:
        if v in text:
            return v
    return None


def classify(text: str, base: date) -> Classification:
    """결정형 1차 분류. ``base``는 메시지가 오간 날짜(한국 시간)다."""
    t = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()
    if not t:
        return Classification(GENERAL_IGNORE, INTENT_IGNORED, "empty")
    low = t.casefold()
    if any(w in low for w in _AUTH_CODE_WORDS):
        return Classification(GENERAL_IGNORE, INTENT_IGNORED, "auth_code")
    if any(w in t for w in _AD_WORDS):
        return Classification(GENERAL_IGNORE, INTENT_IGNORED, "ad_or_notice")
    amount = extract_amount(t)
    if any(w in t for w in _REFUND_WORDS):
        return Classification(REFUND_CLOSURE, REFUND_CLOSURE, "refund_or_closure", amount=amount)
    if any(w in t for w in _LOAN_PAST) or ("보냈" in t and amount is not None):
        return Classification(LOAN, INTENT_LOAN_REPAYMENT, "loan_repayment", amount=amount)
    due = parse_due_date(t, base)
    # "50만원만 빌려줘, 10일에 갚을게"는 날짜가 있어도 새로 빌려 달라는 부탁이다
    asking = bool(_LOAN_ASK.search(t))
    if due is not None and not asking and any(w in t for w in _LOAN_FUTURE):
        return Classification(
            LOAN, INTENT_LOAN_DUE_UPDATE, "loan_due_update", amount=amount, due_on=due
        )
    if asking or any(w in t for w in _LOAN_REQUEST):
        return Classification(LOAN, INTENT_LOAN_REQUEST, "loan_request", amount=amount, due_on=due)
    if amount is not None and (any(w in t for w in _PAYMENT_WORDS) or "이용권" in t):
        return Classification(
            PASS_PAYMENT, PASS_PAYMENT, "pass_payment", amount=amount, vendor=_vendor(t)
        )
    return Classification(GENERAL_IGNORE, INTENT_IGNORED, "not_relevant")

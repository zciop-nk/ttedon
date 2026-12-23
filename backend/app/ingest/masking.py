"""원문 최소화 — 계좌·카드·주민번호·전화번호·이메일을 가리고 저장 길이를 자른다.

원문은 저장하지 않는다. 분류(금액 추출)는 들어온 원문으로 하고, 저장·응답에는 이 모듈을 거친
마스킹 문장만 쓴다. 금액(예: 500,000원)은 마스킹 대상이 아니다.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

# 순서가 중요하다: 카드번호(4-4-4-4)·주민번호(6-7)를 일반 숫자·전화번호보다 먼저.
# 한글은 \w에 들어가서 \b가 "456789로" 같은 경계를 못 잡는다 → 숫자 앞뒤를 명시적으로 본다.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[이메일]"),
    (re.compile(r"(?<![\d-])\d{6}\s*[-–]\s*[1-9]\d{6}(?!\d)"), "[주민번호]"),
    (re.compile(r"(?<![\d-])(?:\d{4}[-\s]){3}\d{4}(?!\d)"), "[카드번호]"),
    (re.compile(r"(?<![\d-])01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"), "[전화번호]"),
    (re.compile(r"(?<![\d-])0\d{1,2}[-\s]\d{3,4}[-\s]\d{4}(?!\d)"), "[전화번호]"),
    (re.compile(r"(?<![\d-])\d{2,6}-\d{2,6}-\d{2,8}(?!\d)"), "[계좌번호]"),
    (re.compile(r"(?<![\d,])\d{10,}(?!\d)"), "[계좌번호]"),
)

EVIDENCE_MAX = 300


def mask_text(text: str, *, limit: int = EVIDENCE_MAX) -> str:
    """줄바꿈·연속 공백을 한 칸으로 접고 민감 정보를 자리표시로 바꾼 뒤 ``limit``자까지만 남긴다."""
    cleaned = re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()
    for pattern, placeholder in _PATTERNS:
        cleaned = pattern.sub(placeholder, cleaned)
    if len(cleaned) > limit:
        return cleaned[: max(0, limit - 1)].rstrip() + "…"
    return cleaned


def clean_sender_name(raw: str | None, *, max_len: int = 40) -> str:
    """사람 이름 표시용. 제어문자를 지우고 공백을 한 칸으로 접는다. 비면 '알 수 없음'."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", unicodedata.normalize("NFC", raw or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "알 수 없음"
    return cleaned[:max_len].strip() or "알 수 없음"


_MOBILE = re.compile(r"(?<!\d)(?:\+?82[-.\s]?0?|0)(1[016789])[-.\s]?(\d{3,4})[-.\s]?(\d{4})(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")


def display_sender(name: str) -> str:
    """저장·화면에 쓰는 보낸 사람. 저장 안 된 번호로 온 문자는 이름 자리에 전화번호가 온다.

    누구인지 구분할 만큼만 남긴다: 전화번호는 끝 네 자리, 이메일은 주소의 회사 부분.
    """
    out = _MOBILE.sub(lambda m: f"번호 끝 {m.group(3)}", name)
    out = _EMAIL.sub(lambda m: f"***＠{m.group(1)}", out)
    return mask_text(out, limit=40).replace("＠", "@")


def person_key(sender_name: str) -> str:
    """타임라인을 묶는 키. 같은 사람의 이름 표기 차이(대소문자·공백)를 흡수한다.

    전화번호·이메일로 온 사람은 원래 값 대신 해시로 묶는다(번호 표기가 달라도 같은 사람).
    """
    base = unicodedata.normalize("NFC", sender_name or "").casefold()
    base = _MOBILE.sub(lambda m: "0" + "".join(m.groups()), base)
    base = re.sub(r"\s+", "", base) or "unknown"
    if display_sender(sender_name or "") != (sender_name or ""):
        return "hidden:" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]
    return base

"""화면 글 → 소리로 읽을 글. 숫자·날짜·금액·횟수를 한국어로 풀고 기호를 정리한다.

화면에 보이는 글은 바꾸지 않는다. 숫자는 읽는 말로 바꾼 뒤 **다시 숫자로 되돌려** 같은 값인지
확인하고, 다르면 바꾸지 않고 숫자 그대로 둔다. 그래서 소리로 읽는 금액이 화면과 달라지지 않는다.
"""

from __future__ import annotations

import re

_DIGIT = "영일이삼사오육칠팔구"
_UNIT = ("", "십", "백", "천")
_BIG = ("", "만", "억", "조")
_ONES = ("", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉")
_TENS = ("", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔")


def sino(n: int) -> str:
    """48 → 사십팔, 10000 → 만, 120000000 → 일억 이천만."""
    if n == 0:
        return "영"
    groups: list[str] = []
    big = 0
    while n:
        n, part = divmod(n, 10000)
        if part:
            s = "".join(
                ("" if d == 1 and p else _DIGIT[d]) + _UNIT[p]
                for p in (3, 2, 1, 0)
                if (d := part // 10**p % 10)
            )
            # 1만은 '만', 1억은 '일억'
            groups.append(("" if part == 1 and big == 1 and not n else s) + _BIG[big])
        big += 1
    return " ".join(reversed(groups))


def sino_value(text: str) -> int | None:
    """sino()의 반대. 읽은 말이 원래 숫자와 같은지 확인할 때 쓴다."""
    total = section = digit = 0
    for ch in text.replace(" ", ""):
        if ch in _DIGIT:
            digit = _DIGIT.index(ch)
        elif ch in _UNIT[1:]:
            section += (digit or 1) * 10 ** _UNIT.index(ch)
            digit = 0
        elif ch in _BIG[1:]:
            total += (section + digit or 1) * 10000 ** _BIG.index(ch)
            section = digit = 0
        else:
            return None
    return total + section + digit


def native(n: int) -> str | None:
    """1~99 → 한·두·열두·스무. 범위 밖은 None."""
    if not 1 <= n <= 99:
        return None
    if n == 20:
        return "스무"
    return _TENS[n // 10] + _ONES[n % 10]


def native_value(text: str) -> int | None:
    if text == "스무":
        return 20
    for t, ten in enumerate(_TENS):
        for o, one in enumerate(_ONES):
            if ten + one == text and ten + one:
                return t * 10 + o
    return None


def _int(raw: str) -> int:
    return int(raw.replace(",", ""))


def _say(raw: str) -> str:
    """정수·소수를 한자어로. 되돌린 값이 다르면 원래 글자를 그대로 준다."""
    whole, _, frac = raw.partition(".")
    n = _int(whole)
    word = sino(n)
    if sino_value(word) != n:
        return raw
    return word + (" 점 " + "".join(_DIGIT[int(d)] for d in frac) if frac else "")


def _native_or_sino(raw: str) -> str:
    n = _int(raw)
    word = native(n)
    return word if word is not None and native_value(word) == n else _say(raw)


_NUM = r"\d{1,3}(?:,\d{3})+|\d+"
_LETTERS = dict(
    zip(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 "
        "더블유 엑스 와이 지".split(),
        strict=True,
    )
)
_WORDS = {"OK": "오케이", "D-DAY": "디데이", "QR": "큐알", "KAKAO": "카카오", "PT": "피티"}
_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2190-\u21ff\u2b00-\u2bff\ufe0f\u200d\u20e3]+"
)
# 고유어로 세는 말 (회·일·개월·분·원은 한자어)
_NATIVE_UNITS = (
    r"번째|번|개(?!월)|명|장|시간|시(?=에|까지|부터|쯤|반|[\s,.!?]|$)"
    r"|살|달|곳|건|가지|군데|마리|잔|권"
)

_PARTICLES = (
    "(?:에서|까지|부터|보다|으로|로|은|는|이|가|을|를|도|의|와|과|예요|이에요|야)(?![가-힣])"
)


# '십이 회'는 '십 위'처럼 들려서(전사 측정) '열두 번'으로 읽는다. 받침이 생기므로 조사도 맞춘다
_TIMES_TAIL = {
    "이에요": "이에요", "예요": "이에요", "였": "이었", "야": "이야", "나": "이나", "를": "을",
    "가": "이", "는": "은", "로": "으로", "와": "과", "라": "이라",
}  # fmt: skip
_TIMES = re.compile(
    rf"(?<![\d.제])({_NUM})\s*회(?![차당권원비용]|\s*이용권)({'|'.join(_TIMES_TAIL)})?"
)


def _times(m: re.Match[str]) -> str:
    n = _int(m[1])
    word = native(n)
    if word is None or native_value(word) != n:
        return m[0]
    return f"{word} 번" + _TIMES_TAIL.get(m[2] or "", "")


def _month(m: int) -> str:
    return {6: "유", 10: "시"}.get(m, sino(m)) + "월"


def _date(y: str | None, m: str, d: str) -> str:
    head = f"{sino(int(y))}년 " if y else ""
    return f"{head}{_month(int(m))} {sino(int(d))}일"


def _valid(m: str, d: str) -> bool:
    return 1 <= int(m) <= 12 and 1 <= int(d) <= 31


def _clock(h: int, m: int) -> str:
    part = "오전" if h < 12 else "오후"
    word = native(h % 12 or 12)
    return f"{part} {word} 시" + (f" {sino(m)} 분" if m else "")


def strip_markup(text: str) -> str:
    out = re.sub(r"```.*?```", " ", text, flags=re.S)
    out = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", out)
    out = re.sub(r"https?://\S+", " 링크 ", out)
    out = _EMOJI.sub(" ", out)
    lines = []
    for line in out.splitlines():
        line = re.sub(r"^\s*(?:[-*•·]|\d+[.)]|#{1,6}|>)\s+", "", line).strip()
        if line:
            lines.append(line if re.search(r"[.!?…,:]$", line) else line + ".")
    out = " ".join(lines)
    out = re.sub(r"[*_`#|<>\[\]{}]", "", out)
    out = re.sub(r"\s*\(([^)]*)\)", r", \1,", out)
    return out


def to_spoken(text: str) -> str:
    """소리로 읽을 글. 사실(숫자)은 그대로, 읽는 방법만 바꾼다."""
    out = strip_markup(text or "")
    out = out.replace("₩", "").replace("&", " 앤 ").replace("→", ", ").replace("·", ", ")
    out = re.sub(r"(\d)\s*[~∼〜]\s*(?=\d)", r"\1에서 ", out)
    out = re.sub(r"[~∼〜]+", "", out)
    # 날짜·시각
    out = re.sub(
        r"(?<!\d)(\d{4})[-./](\d{1,2})[-./](\d{1,2})(?!\d)\.?",
        lambda m: _date(m[1], m[2], m[3]) if _valid(m[2], m[3]) else m[0],
        out,
    )
    out = re.sub(
        r"(?<!\d)(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일",
        lambda m: _date(m[1], m[2], m[3]) if _valid(m[2], m[3]) else m[0],
        out,
    )
    out = re.sub(
        r"(?<!\d)(\d{1,2})월(?!\s*\d)",
        lambda m: _month(int(m[1])) if 1 <= int(m[1]) <= 12 else m[0],
        out,
    )
    out = re.sub(
        r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)", lambda m: _clock(int(m[1]), int(m[2])), out
    )
    out = re.sub(r"\bD-(\d+)\b", lambda m: f"{_say(m[1])} 일 전", out)
    out = re.sub(r"\bD-?DAY\b", "디데이", out, flags=re.I)
    # 전화번호·긴 번호는 한 자리씩
    out = re.sub(
        r"(?<!\d)0\d{1,2}-\d{3,4}-\d{4}(?!\d)",
        lambda m: ", ".join("".join(_DIGIT[int(c)] for c in p) for p in m[0].split("-")),
        out,
    )
    # 큰 단위가 섞인 금액: 1억 2,000만 원 · 48만 원 · 48만 5,000원
    out = re.sub(
        rf"({_NUM})\s*(억|만|천)(?=[\s\d원]|$)",
        lambda m: m[2] + " " if _int(m[1]) == 1 and m[2] != "억" else f"{_say(m[1])}{m[2]} ",
        out,
    )
    out = re.sub(r"(?<!\d)(\d{1,2})에서 (?=\d{1,2}\s*회(?![차당]))", r"\1회에서 ", out)
    out = _TIMES.sub(_times, out)
    out = re.sub(rf"({_NUM}(?:\.\d+)?)\s*%", lambda m: f"{_say(m[1])} 퍼센트", out)
    out = re.sub(
        rf"(?<![\d.])({_NUM})\s*(?={_NATIVE_UNITS})", lambda m: _native_or_sino(m[1]) + " ", out
    )
    out = re.sub(rf"({_NUM})(\.\d+)?", lambda m: _say(m[1] + (m[2] or "")) + " ", out)
    out = re.sub(rf"(?<=[{_DIGIT}십백천만억]) (?={_PARTICLES})", "", out)
    # 영어: 아는 약어는 읽는 말로, 대문자 약어는 한 글자씩. 나머지 낱말은 모델에 맡긴다
    out = re.sub(
        r"(?<![A-Za-z])[A-Z]{1,5}(?![A-Za-z])",
        lambda m: _WORDS.get(m[0]) or "".join(_LETTERS[c] for c in m[0]),
        out,
    )
    out = re.sub(r"\.{2,}|…", ", ", out)
    out = re.sub(r"([!?])[!?]+", r"\1", out)
    out = re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", out))
    out = re.sub(r",(?:\s*,)+", ",", out)
    out = re.sub(r",\s*([.!?])", r"\1", out)
    return out.strip(" ,")


def numbers(text: str) -> list[str]:
    """화면 글에 있는 숫자 목록(점검·시험용)."""
    return [m[0].replace(",", "") for m in re.finditer(rf"{_NUM}", text or "")]

"""떼돈 캐릭터 목소리 4종과 감정 14종.

목소리와 감정은 따로 다룬다. 목소리는 "누가 말하나"(서로 다른 화자), 감정은 "어떻게 말하나".

- 목소리 ID(``alloy`` 등)는 저장된 사용자 설정과 API 계약 때문에 그대로 둔다. 이름표일 뿐이고,
  실제 소리는 아래 ``speaker``가 정한다. 화면 이름은 임시이며 청취 뒤 PM이 확정한다.
- 감정은 같은 화자의 스타일 벡터를 활기 축(lively-calm)·단단함 축(firm-soft)으로 조금 옮기고
  속도·크기·숨소리를 함께 바꿔 만든다. 얼마나 옮길 수 있는지는 ``scripts/voice_character_eval.py``로
  재서 정했다: 어떤 감정이든 다른 목소리보다 자기 목소리에 더 가까워야 한다.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_VOICE = "alloy"
DEFAULT_EMOTION = "neutral"
# 세게 넣을수록 화자 원래 소리에서 멀어진다. 0이면 원래 소리 그대로
EMOTION_STRENGTH = 0.5
PACE = 0.96  # 전체 말 빠르기


@dataclass(frozen=True)
class Character:
    voice_id: str
    label: str
    description: str
    speaker: str
    lively: tuple[str, str]  # (활기 쪽 화자, 차분한 쪽 화자)
    firm: tuple[str, str]  # (단단한 쪽 화자, 부드러운 쪽 화자)
    speed: float
    up: float = 1.0  # 활기를 올릴 때 배율
    down: float = 1.0  # 차분하게 내릴 때 배율
    firmness: float = 1.0


CHARACTERS: dict[str, Character] = {
    c.voice_id: c
    for c in (
        Character("nova", "발랄한 떼돈", "맑고 경쾌해요. 장난도 잘 쳐요", "F2",
                  ("F2", "F5"), ("F4", "F5"), 1.08, down=0.6, firmness=0.6),
        Character("coral", "다정한 떼돈", "포근해요. 친한 친구처럼 편하게 말해요", "F5",
                  ("F2", "F5"), ("F3", "F1"), 1.03, up=0.8, firmness=0.6),
        Character("alloy", "야무진 떼돈", "또렷해요. 금액과 날짜를 똑부러지게 짚어요", "F4",
                  ("F2", "F5"), ("F4", "F5"), 1.03, up=0.8, down=0.8),
        Character("sage", "능청스러운 떼돈", "넉살 좋은 목소리예요. 농담도 슬쩍 던져요", "M1",
                  ("M1", "M5"), ("M3", "M5"), 1.04, down=0.8, firmness=0.8),
    )
}  # fmt: skip


@dataclass(frozen=True)
class Emotion:
    key: str
    label: str
    lively: float = 0.0
    firm: float = 0.0
    speed: float = 1.0
    gain_db: float = 0.0
    tag: str = ""  # 모델이 아는 소리 태그: <laugh> <breath> <sigh>
    gap_ms: int = 180  # 문장 뒤 쉼


EMOTIONS: dict[str, Emotion] = {
    e.key: e
    for e in (
        Emotion("neutral", "기본"),
        Emotion("welcome", "반가움", lively=0.25, speed=1.03, gain_db=0.5),
        Emotion("joy", "기쁨", lively=0.40, speed=1.06, gain_db=1.0, gap_ms=140),
        Emotion("playful", "장난", lively=0.30, speed=1.02, tag="<laugh>", gap_ms=160),
        Emotion("surprise", "놀람", lively=0.50, speed=1.12, gain_db=1.5, gap_ms=120),
        Emotion("worry", "걱정", lively=-0.25, speed=0.96, gain_db=-1.0, gap_ms=240),
        Emotion("comfort", "위로", lively=-0.40, speed=0.92, gain_db=-1.5, tag="<breath>",
                gap_ms=300),
        Emotion("serious", "진지한 설명", lively=-0.20, firm=0.25, speed=0.97, gap_ms=240),
        Emotion("caution", "주의", firm=0.35, speed=0.94, gain_db=0.5, gap_ms=240),
        Emotion("urgent", "긴급", lively=0.20, firm=0.45, speed=1.14, gain_db=1.5, gap_ms=100),
        Emotion("achievement", "성취", lively=0.45, firm=0.15, speed=1.04, gain_db=1.5),
        Emotion("confirm", "확인 요청", lively=0.12, firm=0.15, speed=0.97, gap_ms=220),
        Emotion("progress", "진행 중", lively=-0.10, speed=1.05, gain_db=-0.5, gap_ms=160),
        Emotion("retry", "실패·재시도", lively=-0.30, speed=0.95, gain_db=-1.0, tag="<sigh>",
                gap_ms=260),
    )
}  # fmt: skip

# 말하기 방식(preferences.STYLES) → 감정. 화면은 계속 방식 이름을 보낸다
STYLE_EMOTION = {
    "calm": "neutral",
    "bright": "welcome",
    "careful": "caution",
    "relief": "comfort",
}
LIGHT = frozenset({"playful", "joy", "surprise", "achievement", "welcome"})


def character(voice_id: str | None) -> Character:
    return CHARACTERS.get(str(voice_id or ""), CHARACTERS[DEFAULT_VOICE])


def pace(who: Character, feel: Emotion) -> float:
    return who.speed * PACE * (1 + (feel.speed - 1) * EMOTION_STRENGTH)


def weights(who: Character, feel: Emotion) -> dict[str, float]:
    """화자 가중치. 자기 화자 1에서 시작해 두 축만큼 더하고 뺀다(합은 늘 1)."""
    out: dict[str, float] = {who.speaker: 1.0}

    def move(axis: tuple[str, str], amount: float) -> None:
        out[axis[0]] = out.get(axis[0], 0.0) + amount
        out[axis[1]] = out.get(axis[1], 0.0) - amount

    move(who.lively, EMOTION_STRENGTH * feel.lively * (who.up if feel.lively > 0 else who.down))
    move(who.firm, EMOTION_STRENGTH * feel.firm * who.firmness)
    return {k: round(v, 4) for k, v in out.items() if abs(v) > 1e-6}


_SERIOUS = re.compile(
    r"폐업|파산|연락이?\s*(?:안|두절)|소송|분쟁|사기|손해|손실|못\s*받|미납|연체|거절|위약금|피해"
)
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("urgent", re.compile(r"오늘까지|지금\s*바로|당장|마감이\s*오늘|오늘이\s*마지막|긴급")),
    ("retry", re.compile(r"실패|못\s*불러|다시\s*시도|문제가\s*생|알아듣지\s*못|답할\s*수\s*없")),
    ("caution", re.compile(
        r"주의|조심|아직\s.*(?:아니|않)|실행하지\s*않|실행할\s*수\s*없|바로\s*실행|기한이\s*(?:곧|다가)")),
    ("comfort", re.compile(r"괜찮|걱정\s*(?:마|하지)|속상|힘들|천천히\s*해")),
    ("worry", re.compile(r"사라지|모자라|부족|놓치|지났")),
    ("achievement", re.compile(r"돌아왔다|완료됐|다\s*(?:받았|됐|썼)|돌려받았|성공|본전")),
    ("progress", re.compile(r"찾아\s*볼게|확인해\s*볼게|챙겨\s*둘게|살펴보|잠깐만|진행\s*중")),
    ("welcome", re.compile(r"^(?:안녕|반가|어서|좋은\s*아침|왔)")),
    ("confirm", re.compile(
        r"(?:맞나요|맞아|할까요|볼까요|주시겠어요|확인해\s*(?:줘|주세요))[?.!]*$")),
    ("joy", re.compile(r"좋아요!|잘했|축하|최고|챙겼네")),
)  # fmt: skip


def emotion_for(
    text: str, *, base: str | None = None, context: str = "", guarded: bool = False
) -> str:
    """문장 하나의 감정. 손실·분쟁 맥락이면 가벼운 감정을 쓰지 않는다.

    guarded=True는 확인 카드·차단 응답이다. 이때는 장난·기쁨 없이 주의·확인만 쓴다.
    """
    found = next((key for key, pat in _RULES if pat.search(text or "")), None)
    pick = found or (base if base in EMOTIONS else None) or DEFAULT_EMOTION
    if guarded and pick not in ("caution", "confirm", "urgent", "retry"):
        return "caution"
    if pick in LIGHT and _SERIOUS.search(f"{context} {text}"):
        return "serious"
    if pick == DEFAULT_EMOTION and _SERIOUS.search(text or ""):
        return "serious"
    return pick


def from_style(style: str | None) -> str | None:
    return STYLE_EMOTION.get(str(style or ""))


def catalog() -> list[dict]:
    return [
        {"voice_id": c.voice_id, "label": c.label, "description": c.description}
        for c in CHARACTERS.values()
    ]


def emotion_labels() -> Mapping[str, str]:
    return {e.key: e.label for e in EMOTIONS.values()}

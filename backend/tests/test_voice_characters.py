"""캐릭터 목소리: 서로 다른 화자·감정·읽는 글·먼저 하는 말.

소리가 정말 다르게 들리는지는 여기서 판단하지 않는다(모델이 없는 CI에서도 도는 계약 시험이다).
실제 소리는 ``scripts/voice_character_eval.py``와 사람 청취로 확인한다.
"""

import random
import time
from types import SimpleNamespace

import numpy as np
import pytest

from app.voice import assistant, characters, spoken, streaming
from app.voice import character_provider as cp
from app.voice import preferences as prefs
from app.voice.provider import SpeechResult, VoiceProviderError
from app.voice.supertonic import SPEAKERS, Pcm, SupertonicEngine, is_ready


class FakeEngine:
    name = "supertonic-3"
    loaded, load_ms, steps = True, 1.0, 6

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def blend(self, ttl, dp=None):
        return tuple(sorted(ttl.items()))

    def synthesize(self, text, style, *, speed=1.0, **_):
        if self.fail:
            raise RuntimeError("silent_audio")
        self.calls.append((text, style, speed))
        return Pcm(np.full(4410, 0.1, dtype=np.float32), 44100, 1.0)


@pytest.fixture
def provider():
    p = cp.CharacterVoiceProvider("/no/model")
    p.engine = FakeEngine()
    return p


def test_four_voices_use_four_different_speakers():
    used = [c.speaker for c in characters.CHARACTERS.values()]
    assert len(used) == 4 and len(set(used)) == 4 and set(used) <= set(SPEAKERS)
    assert {v["voice_id"] for v in characters.catalog()} == set(characters.CHARACTERS)


def test_same_sentence_reaches_engine_with_four_different_styles(provider):
    for voice in characters.CHARACTERS:
        provider.synthesize("오늘은 이것부터 보면 돼.", voice=voice)
    styles = [style for _, style, _ in provider.engine.calls]
    assert len(set(styles)) == 4


@pytest.mark.parametrize("who", characters.CHARACTERS.values(), ids=lambda c: c.voice_id)
def test_emotion_keeps_the_speaker_dominant(who):
    assert len(characters.EMOTIONS) == 14
    for feel in characters.EMOTIONS.values():
        w = characters.weights(who, feel)
        assert sum(w.values()) == pytest.approx(1, abs=1e-3)
        assert w[who.speaker] == max(w.values()) and w[who.speaker] >= 0.5, (feel.key, w)


def test_loss_and_dispute_never_sound_playful():
    lines = ("안녕! 헬스장이 폐업했어.", "좋아요! 못 받은 돈이 있어.", "성공했어. 소송이 남았어.")
    for line in lines:
        for base in characters.LIGHT:
            assert characters.emotion_for(line, base=base) not in characters.LIGHT
    assert characters.emotion_for("좋아요!", context="업체가 연락 두절이에요") == "serious"
    assert characters.emotion_for("좋아요! 챙겼네.", guarded=True) == "caution"


def test_laugh_is_after_the_last_sentence_only(provider):
    provider.synthesize("잠깐! 이거 봐. 재밌지?", voice="nova", emotion="playful")
    texts = [t for t, _, _ in provider.engine.calls]
    assert texts[-1].endswith("<laugh>")
    assert not any("<laugh>" in t for t in texts[:-1])


def test_failure_is_reported_not_replaced(provider):
    provider.engine = FakeEngine(fail=True)
    with pytest.raises(VoiceProviderError):
        provider.synthesize("안녕", voice="nova")
    with pytest.raises(VoiceProviderError):
        cp.CharacterVoiceProvider("/no/model").synthesize("안녕", voice="nova")
    assert is_ready("") is False and is_ready("/no/model") is False


def test_only_app_lines_are_cached_and_voices_do_not_mix(provider):
    provider.synthesize("민지에게 5만 원 받을 게 있어.", voice="nova")
    assert not provider._cache
    for voice in ("nova", "sage", "nova"):
        provider.synthesize(prefs.PREVIEW_SCRIPT, voice=voice)
    assert len(provider._cache) == 2
    assert {k[0] for k in provider._cache} == {"nova", "sage"}


def test_engine_rejects_empty_long_and_unknown_speaker():
    e = SupertonicEngine("/no/model")
    with pytest.raises(ValueError):
        e.synthesize(" ", None)
    with pytest.raises(ValueError):
        e.synthesize("가" * 401, None)
    with pytest.raises(ValueError):
        e.speaker("real-person")


@pytest.mark.parametrize(
    ("screen", "voice"),
    [
        ("PT 12회 남았어요.", "피티 열두 번 남았어요."),
        ("12회예요.", "열두 번이에요."),
        ("3~5회", "세 번에서 다섯 번"),
        ("3회차 수업", "삼 회차 수업"),
        ("**48만 5,000원**이에요 😀", "사십팔만 오천 원이에요."),
        ("2026-06-10까지", "이천이십육년 유월 십일까지"),
        ("10월 3일 14:30", "시월 삼일 오후 두 시 삼십 분"),
        ("15%", "십오 퍼센트"),
        ("20개", "스무 개"),
    ],
)
def test_reading_korean_numbers(screen, voice):
    assert spoken.to_spoken(screen).rstrip(".") == voice.rstrip(".")


def test_number_words_round_trip():
    rnd = random.Random(1)
    values = [0, 1, 10, 11, 10_000, 10_001, 110_000, 100_000_000, 100_010_000, 999_999_999_999]
    values += [rnd.randrange(10 ** rnd.randint(1, 13)) for _ in range(5000)]
    assert all(spoken.sino_value(spoken.sino(n)) == n for n in values)
    assert all(spoken.native_value(spoken.native(n)) == n for n in range(1, 100))


def test_long_first_sentence_is_split_without_losing_text():
    long = (
        "이번 달에 먼저 볼 건 헬스장 이용권이고, 그다음은 친구에게 빌려준 돈을 확인하는 일이에요."
    )
    out = streaming.front_load([long, "다음."])
    assert len(out) == 3 and " ".join(out[:2]) == long and out[2] == "다음."
    assert streaming.front_load(["짧아요."]) == ["짧아요."]


def test_short_words_are_read_with_the_next_sentence():
    join = streaming.join_short
    assert join(["안녕!", "앞으로 네 돈은 나랑 같이 챙기자."]) == [
        "안녕! 앞으로 네 돈은 나랑 같이 챙기자."
    ]
    assert join(["이용권이 열두 번 남아 있어요.", "좋아요!"]) == [
        "이용권이 열두 번 남아 있어요. 좋아요!"
    ]
    assert join(["좋아요."]) == ["좋아요."] and join([]) == []
    far = ["짧아.", "가" * 138]
    assert join(far) == far


class Slow:
    name, supports_emotion = "supertonic", True

    def available(self):
        return {"stt": False, "tts": True}

    def synthesize(self, text, *, voice=None, instructions=None, emotion=None):
        return SpeechResult(audio=b"RIFF", content_type="audio/wav", provider=self.name)


@pytest.mark.parametrize(("delay", "expected"), [(0.25, 1), (0.0, 0)])
def test_filler_only_when_the_answer_is_late(monkeypatch, delay, expected):
    monkeypatch.setattr(streaming, "FILLER_AFTER_S", 0.05)
    monkeypatch.setattr(streaming.prefs, "current", lambda *_: (None, {"voice": "sage"}))

    def chat(*_, **__):
        time.sleep(delay)
        return {"reply": "이용권이 12회 남았어요. 같이 확인해 볼까요?", "intent": "x"}

    monkeypatch.setattr(streaming.assistant, "run_chat", chat)
    hub = streaming.StreamHub()
    job = streaming.start_stream(
        SimpleNamespace(session_id="s"), Slow(), SimpleNamespace(), message="안녕", hub=hub
    )
    events = streaming.parse_sse("".join(streaming.iter_sse(job, max_wait_s=5)))
    fillers = [e for e in events if e.get("filler")]
    assert len(fillers) == expected and all(e["index"] == -1 for e in fillers)
    done = events[-1]
    assert done["event"] == "done" and done["audio_chunks"] == done["chunks"] == 2
    # 화면 글은 숫자 그대로 둔다
    assert "12회" in " ".join(e["text"] for e in events if e["event"] == "text")


@pytest.mark.parametrize(
    ("said", "action"),
    [
        ("오늘 필라테스 다녀왔어", "record_usage"),
        ("헬스 두 번 썼어", "record_usage"),
        ("친구한테 5만 원 빌려줬어", "create_loan"),
        ("친구가 3만 원 갚았어", "record_repayment"),
        ("필라테스 30회권 150만 원에 끊었어", "create_pass"),
    ],
)
def test_spoken_records_become_a_card_not_a_change(said, action):
    assert assistant.detect_intent(said) == "action_confirm"
    assert assistant._change_action(said) == action


@pytest.mark.parametrize(
    "asked",
    ["빌려준 돈 얼마야", "필라테스 몇 번 썼어", "친구한테 언제 빌려줬지", "환불 얼마 받아", "안녕"],
)
def test_questions_do_not_become_records(asked):
    assert assistant.detect_intent(asked) != "action_confirm"

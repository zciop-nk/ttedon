"""Pocket-TTS 엔진 연결. 모델 없는 CI에서도 도는 계약 시험이다(소리 품질은 판단하지 않는다)."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from app.voice import character_provider as cp
from app.voice import characters, pocket, streaming
from app.voice.provider import VoiceProviderError, make_voice_provider
from app.voice.supertonic import Pcm


@pytest.fixture
def bundle(tmp_path):
    (tmp_path / "voices").mkdir()
    for name in (*pocket.MODEL_FILES, *(f"voices/{v}.npy" for v in pocket.VOICES)):
        (tmp_path / name).write_bytes(b"x")
    return tmp_path


class FakeEngine:
    name, loaded, load_ms, steps = "pocket", True, 1.0, 1

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def synthesize(self, text, voice):
        if self.fail:
            raise RuntimeError("no_end")
        self.calls.append((text, voice))
        return Pcm(np.full(2400, 0.1, dtype=np.float32), 24000, 1.0)


def test_folder_decides_the_engine(bundle, tmp_path_factory):
    assert pocket.is_ready(bundle) and cp.ready(str(bundle))
    settings = SimpleNamespace(voice_provider="auto", voice_character_model_dir=str(bundle))
    p = make_voice_provider(settings)
    assert p.name == "pocket" and p.name in streaming.SERVER_AUDIO
    assert p.engine_info()["license"] == "CC-BY-4.0"
    (bundle / "voices" / "sage.npy").unlink()
    assert not pocket.is_ready(bundle)
    assert cp.CharacterVoiceProvider(str(tmp_path_factory.mktemp("e"))).name == "supertonic"
    assert not pocket.is_ready("") and not pocket.is_ready(None)


def test_each_character_uses_its_own_voice_and_plain_text(bundle):
    p = cp.CharacterVoiceProvider(str(bundle))
    p.engine = FakeEngine()
    for voice in characters.CHARACTERS:
        p.synthesize("남은 횟수는 12회예요.", voice=voice, emotion="playful")
    assert [v for _, v in p.engine.calls] == list(characters.CHARACTERS)
    assert all("<" not in t and not any(c.isdigit() for c in t) for t, _ in p.engine.calls)


def test_failure_is_reported_not_replaced(bundle):
    p = cp.CharacterVoiceProvider(str(bundle))
    p.engine = FakeEngine(fail=True)
    with pytest.raises(VoiceProviderError):
        p.synthesize("안녕.", voice="nova")


@pytest.mark.parametrize(
    ("said", "read"),
    [("안녕!", "안녕!"), ("그래\n 좋아 ", "그래 좋아."), ("하나,", "하나."), ("정말?", "정말?")],
)
def test_prompt_ends_like_a_sentence(said, read):
    assert pocket.prompt(said) == read


@pytest.mark.parametrize("text", ["", "  ", "가" * 401])
def test_engine_rejects_empty_and_long(text):
    with pytest.raises(ValueError):
        next(pocket.PocketEngine("/no/model").stream(text, "nova"))


class Speaker:
    """세 번째 조각에서 끝을 알리는 가짜 모델. quiet면 끝을 알리지 않는다."""

    def __init__(self, quiet=False):
        self.step, self.quiet, self.pasts = 0, quiet, []

    def run(self, _, feeds):
        n = feeds["tokens"].shape[1] + 1
        self.pasts.append(feeds["past"].shape[3])
        self.step += 1
        eos = -9.0 if self.quiet or self.step < 3 else 1.0
        new = np.zeros((1, 2, 1, n, 1, 2), np.float32)
        return feeds["latent"], np.asarray([[eos]], np.float32), new


class Decoder:
    def run(self, _, feeds):
        new = np.zeros((1, 2, 1, 2, 1, 2), np.float32)
        return np.full((1, 1, 1920), 0.2, np.float32), new, feeds["c0"]


def engine(speaker):
    e = pocket.PocketEngine("/no/model")
    e.cfg = json.loads(
        '{"sample_rate":24000,"latent_dim":2,"bos":[0,0],"temperature":0.3,"eos_threshold":-4,'
        '"min_frames":0,"tokens_per_second":3,"padding_s":1,"frame_rate":12.5,"decoder_step":2,'
        '"decoder_context":4,"decoder_past":[1,2,1,0,1,2],"decoder_states":[[1,1,1]]}'
    )
    e.sample_rate = 24000
    e._tokens = SimpleNamespace(encode=lambda _: [1, 2, 3])
    e._voices = {v: np.zeros((1, 2, 1, 5, 1, 2), np.float16) for v in pocket.VOICES}
    e._sessions = (speaker, Decoder())
    return e


def test_stops_after_the_end_and_remembers_the_past():
    speaker = Speaker()
    chunks = list(engine(speaker).stream("안녕!", "nova"))
    assert len(chunks) == 2 + 5  # 끝을 알린 조각부터 여운 다섯 조각까지
    assert speaker.pasts[:3] == [5, 9, 10]  # 목소리 5 → 글 3 + 시작 1 → 조각마다 1
    assert chunks[0][0] == 0 and chunks[1][0] == pytest.approx(0.2)


def test_endless_speech_is_an_error():
    with pytest.raises(RuntimeError, match="no_end"):
        list(engine(Speaker(quiet=True)).stream("안녕!", "nova"))

"""캐릭터 목소리 provider: 글 → 읽는 글 → 화자·감정 → 실제 오디오.

- 말하기(TTS)는 모델 폴더에 든 것으로 정한다. Pocket-TTS(직접 디자인한 캐릭터 목소리) 묶음이면
  그것을, 아니면 Supertonic 3을 쓴다. 둘 다 CPU·무료다. Pocket은 감정에 따라 크기와 쉼만 바꾼다.
- 듣기(STT)는 faster-whisper가 깔려 있을 때만 서버에서 한다.
- 오디오 캐시는 **앱이 정해 둔 문장만** 담는다(미리 듣기·잠깐만 확인해 볼게 등). 사용자 이야기가 든
  문장은 담지 않으므로 사용자 사이에 섞일 것이 없다. 키에는 목소리·감정·단계 수가 모두 들어간다.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

import numpy as np

from . import characters, pocket, spoken
from .adapters import FasterWhisperAdapter
from .profiles import instruction_style
from .provider import (
    SpeechResult,
    STTProvider,
    TranscriptionResult,
    TTSProvider,
    VoiceProviderError,
)
from .supertonic import Pcm, Style, SupertonicEngine, is_ready, to_wav

CACHE_MAX = 64


def ready(model_dir: str | None) -> bool:
    """캐릭터 목소리 모델 폴더가 갖춰졌는지. 어느 엔진 묶음이든 된다."""
    return pocket.is_ready(model_dir) or is_ready(model_dir)


def _fixed_lines() -> frozenset[str]:
    from .preferences import PREVIEW_SCRIPT, SITUATION_LINES
    from .streaming import FILLERS

    return frozenset({PREVIEW_SCRIPT, *FILLERS, *(line for line, _, _ in SITUATION_LINES.values())})


class CharacterVoiceProvider(STTProvider, TTSProvider):
    supports_emotion = True

    def __init__(
        self, model_dir: str, *, threads: int = 2, steps: int = 8, stt_model: str = "small"
    ) -> None:
        self.model_dir = model_dir
        self.engine: Any
        if pocket.is_ready(model_dir):
            self.name = "pocket"
            self.engine = pocket.PocketEngine(model_dir, threads=threads)
        else:
            self.name = "supertonic"
            self.engine = SupertonicEngine(model_dir, threads=threads, steps=steps)
        self._stt = FasterWhisperAdapter(model=stt_model, device="cpu", compute_type="int8")
        self._styles: dict[tuple[str, str], Style] = {}
        self._cache: OrderedDict[tuple, SpeechResult] = OrderedDict()
        self._lock = threading.Lock()

    def available(self) -> dict[str, bool]:
        return {"stt": FasterWhisperAdapter.is_installed(), "tts": ready(self.model_dir)}

    def engine_info(self) -> dict[str, Any]:
        designed = self.name == "pocket"
        return {
            "name": self.engine.name,
            "license": "CC-BY-4.0" if designed else "OpenRAIL-M",
            "cost_krw": 0,
            "loaded": self.engine.loaded,
            "load_ms": self.engine.load_ms,
            "steps": self.engine.steps,
            "speakers": {
                c.voice_id: c.voice_id if designed else c.speaker
                for c in characters.CHARACTERS.values()
            },
            "emotions": dict(characters.emotion_labels()),
        }

    def transcribe(
        self,
        data: bytes,
        content_type: str,
        filename: str,
        *,
        family: str | None = None,
        language: str | None = None,
    ) -> TranscriptionResult:
        if not self.available()["stt"]:
            raise VoiceProviderError("stt_unavailable", "faster_whisper not installed")
        return self._stt.transcribe(data, language=language or "ko", vad_filter=True, beam_size=1)

    def _style(self, who: characters.Character, feel: characters.Emotion) -> Style:
        key = (who.voice_id, feel.key)
        if key not in self._styles:
            self._styles[key] = self.engine.blend(characters.weights(who, feel))
        return self._styles[key]

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        instructions: str | None = None,
        emotion: str | None = None,
    ) -> SpeechResult:
        who = characters.character(voice)
        key = emotion or characters.from_style(instruction_style(instructions))
        feel = characters.EMOTIONS.get(key or "", characters.EMOTIONS[characters.DEFAULT_EMOTION])
        cache_key = (who.voice_id, feel.key, self.engine.steps, text)
        with self._lock:
            hit = self._cache.get(cache_key)
        if hit is not None:
            return hit
        try:
            rate, samples = self._render(text, who, feel)
        except Exception as e:  # noqa: BLE001 — 무음·다른 목소리로 바꾸지 않고 실패로 알린다
            raise VoiceProviderError("tts_failed", f"{type(e).__name__}: {e}"[:200]) from e
        result = SpeechResult(
            audio=to_wav(samples, rate),
            content_type="audio/wav",
            provider=self.name,
            duration_s=round(len(samples) / rate, 2),
        )
        if text in _fixed_lines():
            with self._lock:
                self._cache[cache_key] = result
                while len(self._cache) > CACHE_MAX:
                    self._cache.popitem(last=False)
        return result

    def _say(
        self,
        say: str,
        who: characters.Character,
        feel: characters.Emotion,
        *,
        first: bool,
        last: bool,
    ) -> Pcm:
        if self.name == "pocket":
            return self.engine.synthesize(say, who.voice_id)
        # 웃음을 앞에 두면 첫 낱말이 웃음에 묻혀(전사 측정) 마지막 문장 뒤에 붙인다
        if feel.tag == "<laugh>":
            say = f"{say} {feel.tag}" if last else say
        elif feel.tag and first:
            say = f"{feel.tag} {say}"
        return self.engine.synthesize(say, self._style(who, feel), speed=characters.pace(who, feel))

    def _render(
        self, text: str, who: characters.Character, feel: characters.Emotion
    ) -> tuple[int, np.ndarray]:
        from .streaming import join_short, split_sentences

        chunks, _ = split_sentences(text, max_chunks=40)
        chunks = join_short(chunks)
        parts: list[np.ndarray] = []
        rate = 44100
        for i, chunk in enumerate(chunks):
            say = spoken.to_spoken(chunk)
            if not any(c.isalnum() for c in say):
                continue
            pcm = self._say(say, who, feel, first=i == 0, last=i == len(chunks) - 1)
            rate = pcm.sample_rate
            gained = np.clip(pcm.samples * 10 ** (feel.gain_db / 20), -0.98, 0.98)
            parts += [gained, np.zeros(rate * feel.gap_ms // 1000, dtype=np.float32)]
        if not parts:
            raise ValueError("nothing_to_say")
        return rate, np.concatenate(parts)


_SHARED: dict[tuple, CharacterVoiceProvider] = {}
_SHARED_LOCK = threading.Lock()


def make_character_provider(settings: Any) -> CharacterVoiceProvider:
    """모델이 커서(약 400MB) 프로세스에 하나만 만들어 같이 쓴다."""
    key = (
        str(getattr(settings, "voice_character_model_dir", "") or ""),
        int(getattr(settings, "voice_character_threads", 2)),
        int(getattr(settings, "voice_character_steps", 8)),
        str(getattr(settings, "voice_local_stt_model", "small")),
    )
    with _SHARED_LOCK:
        if key not in _SHARED:
            _SHARED[key] = CharacterVoiceProvider(
                key[0], threads=key[1], steps=key[2], stt_model=key[3]
            )
        return _SHARED[key]

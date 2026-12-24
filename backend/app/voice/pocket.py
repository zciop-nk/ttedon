"""Pocket-TTS 한국어 엔진 (ONNX Runtime · CPU 전용).

- 가중치: ``ummjevel/pocket-tts-korean-100m-distilled`` (CC BY 4.0, 출처 표시 필요)를
  ``scripts/voice_pocket_export.py``로 바꾼 묶음. 서버에는 PyTorch를 넣지 않는다.
- 목소리 네 개는 글로 설명해 만든 합성 음성이다. 실존 인물 음성을 쓰지 않는다.
- 소리를 80ms씩 만들어 내므로 문장이 끝나기 전에도 앞부분을 쓸 수 있다.
- 실패하면 예외를 낸다. 무음이나 다른 목소리로 대신하지 않는다.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from .supertonic import MAX_TEXT_CHARS, Pcm, level, trim_silence

ENGINE_NAME = "pocket-tts-korean"
VOICES = ("nova", "coral", "alloy", "sage")
MODEL_FILES = ("config.json", "speaker.onnx", "decoder.onnx", "tokenizer.model", "NOTICE.txt")
_END = re.compile(r"[.!?…]$")
_WEAK_END = re.compile(r"[\s,;:\-–—]+$")


def is_ready(model_dir: str | Path | None) -> bool:
    """모델 파일이 모두 있는지 (내려받기는 하지 않는다)."""
    if not str(model_dir or "").strip():
        return False
    root = Path(str(model_dir)).expanduser()
    return all((root / n).is_file() for n in (*MODEL_FILES, *(f"voices/{v}.npy" for v in VOICES)))


def prompt(text: str) -> str:
    """모델이 배운 글 모양으로: 한 줄, 문장 부호로 끝난다."""
    clean = re.sub(r"\s+", " ", text).strip()
    return clean if _END.search(clean) else _WEAK_END.sub("", clean) + "."


class PocketEngine:
    """프로세스에 하나만 둔다. 첫 호출 때 모델을 올리고, 합성은 한 번에 하나씩 한다."""

    name = ENGINE_NAME
    steps = 1

    def __init__(self, model_dir: str | Path, *, threads: int = 2) -> None:
        self.root = Path(model_dir).expanduser()
        self.threads = max(1, int(threads))
        self._load_lock = threading.Lock()
        self._slot = threading.Lock()
        self._sessions: tuple[Any, Any] | None = None
        self.load_ms: float | None = None

    @property
    def loaded(self) -> bool:
        return self._sessions is not None

    def load(self) -> None:
        if self._sessions is not None:
            return
        with self._load_lock:
            if self._sessions is not None:
                return
            import onnxruntime as ort
            import sentencepiece

            started = time.perf_counter()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.threads
            opts.inter_op_num_threads = 1
            opts.log_severity_level = 3
            # 쉬는 스레드가 CPU를 붙잡고 돌면 2코어 서버에서 API가 같이 느려진다
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            # 앞 소리 길이가 계속 바뀌어 메모리 패턴·아레나를 켜면 RSS만 커진다
            opts.enable_mem_pattern = False
            opts.enable_cpu_mem_arena = False
            self.cfg = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
            self.sample_rate = int(self.cfg["sample_rate"])
            self._tokens = sentencepiece.SentencePieceProcessor(
                model_file=str(self.root / "tokenizer.model")
            )
            self._voices = {v: np.load(self.root / "voices" / f"{v}.npy") for v in VOICES}
            sessions = tuple(
                ort.InferenceSession(str(self.root / f), opts, providers=["CPUExecutionProvider"])
                for f in ("speaker.onnx", "decoder.onnx")
            )
            self.load_ms = round((time.perf_counter() - started) * 1000, 1)
            self._sessions = sessions  # type: ignore[assignment]

    def _latents(self, ids: list[int], voice: str, words: int, seed: int) -> Iterator[np.ndarray]:
        assert self._sessions is not None
        c, speaker = self.cfg, self._sessions[0]
        kept = self._voices[voice].astype(np.float32)
        most = math.ceil((len(ids) / c["tokens_per_second"] + c["padding_s"]) * c["frame_rate"])
        layers, two, one, used, heads, size = kept.shape
        # 앞에서 만든 소리를 이어 붙일 자리를 한 번에 잡아 둔다
        past = np.empty((layers, two, one, used + len(ids) + most + 1, heads, size), np.float32)
        past[:, :, :, :used] = kept
        rng = np.random.default_rng(seed)
        tokens = np.asarray([ids], dtype=np.int64)
        latent = np.asarray(c["bos"], dtype=np.float32).reshape(1, 1, -1)
        spread = math.sqrt(c["temperature"])
        tail = (3 if words <= 4 else 1) + 2  # 끝난 뒤 여운으로 더 만들 조각 수
        ended: int | None = None
        for step in range(most):
            noise = (rng.standard_normal((1, c["latent_dim"])) * spread).astype(np.float32)
            latent, eos, new = speaker.run(
                None,
                {"tokens": tokens, "latent": latent, "noise": noise, "past": past[:, :, :, :used]},
            )
            past[:, :, :, used : used + new.shape[3]] = new
            used += new.shape[3]
            tokens = np.zeros((1, 0), dtype=np.int64)
            if ended is None and step >= c["min_frames"] and float(eos[0, 0]) > c["eos_threshold"]:
                ended = step
            if ended is not None and step >= ended + tail:
                return
            yield latent
        raise RuntimeError("no_end")  # 끝을 못 찾으면 말이 늘어지거나 되풀이된 것이다

    def stream(self, text: str, voice: str, *, seed: int = 7) -> Iterator[np.ndarray]:
        """80ms씩 만든 소리를 차례로 낸다."""
        spoken = (text or "").strip()
        if not spoken:
            raise ValueError("empty_text")
        if len(spoken) > MAX_TEXT_CHARS:
            raise ValueError("text_too_long")
        if voice not in VOICES:
            raise ValueError("unknown_speaker")
        self.load()
        assert self._sessions is not None
        c, decoder = self.cfg, self._sessions[1]
        say = prompt(spoken)
        with self._slot:
            past = np.zeros(c["decoder_past"], np.float32)
            states = [np.zeros(s, np.float32) for s in c["decoder_states"]]
            offset = 0
            for latent in self._latents(self._tokens.encode(say), voice, len(say.split()), seed):
                feeds = {"latent": latent, "offset": np.asarray(offset, np.int64), "past": past}
                feeds |= {f"c{i}": s for i, s in enumerate(states)}
                wav, new, *states = decoder.run(None, feeds)
                past = np.concatenate([past, new], axis=3)[:, :, :, -(c["decoder_context"] - 1) :]
                chunk = np.ravel(wav)
                if offset == 0:  # 첫 표본의 '딱' 소리를 없앤다
                    n = self.sample_rate // 200
                    chunk[:n] *= np.linspace(0, 1, n, dtype=np.float32)
                offset += c["decoder_step"]
                yield chunk

    def synthesize(self, text: str, voice: str, *, seed: int = 7) -> Pcm:
        started = time.perf_counter()
        wav = np.concatenate(list(self.stream(text, voice, seed=seed)))
        wav = level(trim_silence(wav, self.sample_rate), target_rms=0.09)
        if not len(wav) or float(np.abs(wav).max()) < 0.01:
            raise RuntimeError("silent_audio")
        return Pcm(wav, self.sample_rate, round((time.perf_counter() - started) * 1000, 1))

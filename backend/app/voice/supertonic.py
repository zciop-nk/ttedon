"""Supertonic 3 한국어 음성 합성 엔진 (ONNX Runtime · CPU 전용).

- 가중치: ``Supertone/supertonic-3`` (OpenRAIL-M). 상업 이용·서비스 호스팅을 허용하고,
  용도 제한(부속서 A)과 "기계가 만든 것임을 밝힐 것"을 요구한다. 추론 코드는 공식 예제(MIT)의
  계산 순서를 따라 새로 썼다. 업스트림은 지원이 끝나 커밋과 sha256을 고정한다
  (``scripts/voice_supertonic_setup.py``).
- 화자 10명의 스타일 벡터가 공개돼 있어, 목소리마다 **다른 화자**를 쓸 수 있다.
  속도·높이만 바꾼 같은 목소리가 아니다.
- 스타일 벡터는 화자 공간 안에서 섞을 수 있다. 감정은 같은 화자를 유지한 채 다른 화자의
  말투 쪽으로 조금만 옮겨 만든다(``blend``). 섞는 양의 근거는 docs/voice 측정표에 있다.
- 실패하면 예외를 낸다. 무음이나 다른 목소리로 대신하지 않는다.
"""

from __future__ import annotations

import io
import json
import re
import threading
import time
import wave
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unicodedata import normalize

import numpy as np

ENGINE_NAME = "supertonic-3"
MODEL_FILES = (
    "onnx/duration_predictor.onnx",
    "onnx/text_encoder.onnx",
    "onnx/vector_estimator.onnx",
    "onnx/vocoder.onnx",
    "onnx/tts.json",
    "onnx/unicode_indexer.json",
)
SPEAKERS = ("F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5")
MAX_TEXT_CHARS = 400
_END = re.compile(r"[.!?;:,'\"')\]}…。」』】〉》›»]$")


@dataclass(frozen=True)
class Style:
    ttl: np.ndarray  # [1, 50, 256] 음색·말투
    dp: np.ndarray  # [1, 8, 16] 길이·리듬


@dataclass(frozen=True)
class Pcm:
    samples: np.ndarray  # float32 mono
    sample_rate: int
    synth_ms: float

    @property
    def duration_s(self) -> float:
        return len(self.samples) / self.sample_rate


def is_ready(model_dir: str | Path | None) -> bool:
    """모델 파일이 모두 있는지 (내려받기는 하지 않는다)."""
    if not str(model_dir or "").strip():
        return False
    root = Path(str(model_dir)).expanduser()
    names = [*MODEL_FILES, *(f"voice_styles/{s}.json" for s in SPEAKERS)]
    return all((root / n).is_file() for n in names)


def _mask(length: int) -> np.ndarray:
    return np.ones((1, 1, length), dtype=np.float32)


def trim_silence(samples: np.ndarray, rate: int, *, keep_ms: int = 40) -> np.ndarray:
    """앞뒤 무음을 잘라 문장 사이가 늘어지지 않게 한다. 소리가 없으면 그대로 둔다."""
    win = max(1, rate // 100)
    n = len(samples) // win
    if n < 3:
        return samples
    rms = np.sqrt((samples[: n * win].reshape(n, win) ** 2).mean(axis=1))
    loud = np.flatnonzero(rms > max(0.004, float(rms.max()) * 0.02))
    if not len(loud):
        return samples
    pad = rate * keep_ms // 1000
    return samples[max(0, loud[0] * win - pad) : (loud[-1] + 1) * win + pad]


def level(samples: np.ndarray, *, target_rms: float = 0.09, peak: float = 0.95) -> np.ndarray:
    """화자마다 다른 음량을 맞춘다. 말소리 구간의 RMS 기준이고 최대값은 넘지 않는다."""
    voiced = samples[np.abs(samples) > 0.01]
    if not len(voiced):
        return samples
    rms = float(np.sqrt((voiced**2).mean()))
    return samples * min(target_rms / rms, peak / float(np.abs(samples).max()))


def to_wav(samples: np.ndarray, rate: int) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class SupertonicEngine:
    """프로세스에 하나만 둔다. 첫 호출 때 모델을 올리고, 합성은 동시에 ``max_parallel``개까지."""

    name = ENGINE_NAME

    def __init__(
        self, model_dir: str | Path, *, threads: int = 2, steps: int = 8, max_parallel: int = 1
    ) -> None:
        self.root = Path(model_dir).expanduser()
        self.threads, self.steps = max(1, int(threads)), max(2, int(steps))
        self._load_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(1, int(max_parallel)))
        self._sessions: dict[str, Any] | None = None
        self._styles: dict[str, Style] = {}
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

            started = time.perf_counter()
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = self.threads
            opts.inter_op_num_threads = 1
            opts.log_severity_level = 3
            # 쉬는 스레드가 CPU를 붙잡고 돌면 2코어 서버에서 API가 같이 느려진다
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            # 문장 길이마다 모양이 달라 메모리 패턴·아레나를 켜면 RSS만 계속 커진다
            opts.enable_mem_pattern = False
            opts.enable_cpu_mem_arena = False
            onnx = self.root / "onnx"
            sessions = {
                key: ort.InferenceSession(
                    str(onnx / f"{key}.onnx"), opts, providers=["CPUExecutionProvider"]
                )
                for key in ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")
            }
            cfg = json.loads((onnx / "tts.json").read_text(encoding="utf-8"))
            self._indexer = json.loads((onnx / "unicode_indexer.json").read_text(encoding="utf-8"))
            self.sample_rate = int(cfg["ae"]["sample_rate"])
            self._chunk = int(cfg["ae"]["base_chunk_size"] * cfg["ttl"]["chunk_compress_factor"])
            self._dim = int(cfg["ttl"]["latent_dim"] * cfg["ttl"]["chunk_compress_factor"])
            self.load_ms = round((time.perf_counter() - started) * 1000, 1)
            self._sessions = sessions

    def speaker(self, name: str) -> Style:
        if name not in SPEAKERS:
            raise ValueError("unknown_speaker")
        hit = self._styles.get(name)
        if hit is None:
            raw = json.loads(
                (self.root / "voice_styles" / f"{name}.json").read_text(encoding="utf-8")
            )
            parts = [
                np.asarray(raw[k]["data"], dtype=np.float32).reshape(raw[k]["dims"])
                for k in ("style_ttl", "style_dp")
            ]
            hit = self._styles[name] = Style(*parts)
        return hit

    def blend(self, ttl: Mapping[str, float], dp: Mapping[str, float] | None = None) -> Style:
        """화자 가중 합. 가중치 합은 1로 맞춘다. dp(리듬)를 안 주면 ttl과 같은 비율."""

        def mix(weights: Mapping[str, float], attr: str) -> np.ndarray:
            total = sum(weights.values())
            if total <= 0:
                raise ValueError("bad_blend")
            return sum(getattr(self.speaker(k), attr) * (w / total) for k, w in weights.items())

        return Style(mix(ttl, "ttl").astype(np.float32), mix(dp or ttl, "dp").astype(np.float32))

    def _ids(self, text: str) -> np.ndarray:
        clean = re.sub(r"\s+", " ", normalize("NFKD", text)).strip()
        if not _END.search(clean):
            clean += "."
        codes = [ord(c) for c in f"<ko>{clean}</ko>"]
        ids = [self._indexer[c] if c < len(self._indexer) else -1 for c in codes]
        # 모델이 모르는 글자(-1)는 읽을 수 없으므로 뺀다. 숫자·한글은 모두 아는 글자다
        return np.asarray([[i for i in ids if i >= 0]], dtype=np.int64)

    def synthesize(
        self,
        text: str,
        style: Style,
        *,
        speed: float = 1.05,
        steps: int | None = None,
        seed: int = 7,
    ) -> Pcm:
        spoken = (text or "").strip()
        if not spoken:
            raise ValueError("empty_text")
        if len(spoken) > MAX_TEXT_CHARS:
            raise ValueError("text_too_long")
        self.load()
        s = self._sessions
        assert s is not None
        total = max(2, int(steps or self.steps))
        with self._slots:
            started = time.perf_counter()
            ids = self._ids(spoken)
            tmask = _mask(ids.shape[1])
            dur = s["duration_predictor"].run(
                None, {"text_ids": ids, "style_dp": style.dp, "text_mask": tmask}
            )[0]
            seconds = float(np.ravel(dur)[0]) / max(0.5, min(2.0, speed))
            emb = s["text_encoder"].run(
                None, {"text_ids": ids, "style_ttl": style.ttl, "text_mask": tmask}
            )[0]
            frames = max(1, int((seconds * self.sample_rate + self._chunk - 1) // self._chunk))
            lmask = _mask(frames)
            # 같은 문장·목소리는 늘 같은 소리가 나게 시드를 고정한다(미리 듣기와 대화가 같아진다)
            rng = np.random.default_rng(seed)
            x = rng.standard_normal((1, self._dim, frames)).astype(np.float32)
            for step in range(total):
                x = s["vector_estimator"].run(
                    None,
                    {
                        "noisy_latent": x,
                        "text_emb": emb,
                        "style_ttl": style.ttl,
                        "text_mask": tmask,
                        "latent_mask": lmask,
                        "current_step": np.asarray([step], dtype=np.float32),
                        "total_step": np.asarray([total], dtype=np.float32),
                    },
                )[0]
            wav = np.ravel(s["vocoder"].run(None, {"latent": x})[0]).astype(np.float32)
            wav = level(trim_silence(wav[: int(seconds * self.sample_rate)], self.sample_rate))
            ms = round((time.perf_counter() - started) * 1000, 1)
        if not len(wav) or float(np.abs(wav).max()) < 0.01:
            raise RuntimeError("silent_audio")
        return Pcm(wav, self.sample_rate, ms)

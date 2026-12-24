"""캐릭터 목소리 비교 샘플 생성과 측정.

    python scripts/voice_character_eval.py samples --model <모델 폴더> --out <출력 폴더>
    python scripts/voice_character_eval.py measure --out <출력 폴더> --speaker-model <campplus.onnx>
    python scripts/voice_character_eval.py asr --out <출력 폴더> [--voice nova]

- samples: 요청서의 12문장 × 4목소리, 감정 14종 × 4목소리를 실제로 합성한다(백엔드 의존성만 필요).
- measure: 화자 임베딩·음높이·속도·크기를 잰다(librosa·pyworld·sherpa-onnx 필요).
- asr: faster-whisper로 받아 적어 글자 오류율(CER)을 잰다.

이 숫자는 사람이 듣는 평가를 대신하지 않는다. 자연스러움·캐릭터 점수는 청취로만 매긴다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 문장과 어울리는 감정을 함께 둔다. 비교가 되도록 네 목소리 모두 같은 감정으로 읽는다
SENTENCES: tuple[tuple[str, str], ...] = (
    ("안녕! 앞으로 네 돈은 나랑 같이 챙기자.", "welcome"),
    ("민지야, 오늘 필라테스 다녀왔어?", "neutral"),
    ("응, 그건 내가 기억해 둘게.", "neutral"),
    ("오늘도 한 회 챙겼네! 본전에 한 걸음 더.", "joy"),
    ("잠깐! 네 돈이 운동도 못 하고 사라지겠는데?", "playful"),
    ("돌아왔다, 내 돈!", "achievement"),
    ("아직 48만 원이나 남아 있는데?", "surprise"),
    ("120만 원 중에서 30만 원을 돌려받았어.", "neutral"),
    ("1월 25일까지 이용권이 12회 남아 있어.", "neutral"),
    ("이건 내가 챙겨 둘게. 확인할 게 생기면 알려 줄게.", "progress"),
    ("지금은 증빙부터 확인하는 게 중요해.", "serious"),
    ("아직 실제 환불이 완료된 건 아니야. 입금 여부를 확인해 줘.", "caution"),
)
# 감정 비교는 문장이 같아야 말투 차이만 들린다
EMOTION_SENTENCE = "이용권이 열두 번 남아 있어. 같이 확인해 보자."
VOICES = ("nova", "coral", "alloy", "sage")


def samples(model: str, out: Path) -> None:
    from app.voice.character_provider import CharacterVoiceProvider
    from app.voice.characters import EMOTIONS

    out.mkdir(parents=True, exist_ok=True)
    provider = CharacterVoiceProvider(model, threads=4)
    jobs = [(f"s{i:02d}", t, e) for i, (t, e) in enumerate(SENTENCES, 1)]
    jobs += [(f"e_{key}", EMOTION_SENTENCE, key) for key in EMOTIONS]
    rows = []
    for voice in VOICES:
        for name, text, emotion in jobs:
            started = time.perf_counter()
            speech = provider.synthesize(text, voice=voice, emotion=emotion)
            ms = round((time.perf_counter() - started) * 1000)
            file = f"{voice}_{name}.wav"
            (out / file).write_bytes(speech.audio)
            rows.append(
                dict(file=file, voice=voice, id=name, text=text, emotion=emotion,
                     synth_ms=ms, duration_s=speech.duration_s)
            )  # fmt: skip
    (out / "index.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    rtf = [r["synth_ms"] / 1000 / r["duration_s"] for r in rows]
    print(
        f"{len(rows)}개 합성, 실시간 배율 p50 {np.median(rtf):.2f} p95 {np.percentile(rtf, 95):.2f}"
    )


def read(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        return raw.astype(np.float32) / 32768, w.getframerate()


def measure(out: Path, speaker_model: str) -> None:
    import librosa
    import pyworld
    import sherpa_onnx

    ext = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=speaker_model, num_threads=4)
    )
    rows = json.loads((out / "index.json").read_text(encoding="utf-8"))
    for r in rows:
        x, sr = read(out / r["file"])
        y = librosa.resample(x, orig_sr=sr, target_sr=16000)
        s = ext.create_stream()
        s.accept_waveform(16000, y)
        s.input_finished()
        v = np.array(ext.compute(s))
        r["_v"] = v / np.linalg.norm(v)
        f, _ = pyworld.harvest(y.astype(np.float64), 16000, f0_floor=60, f0_ceil=600)
        st = 12 * np.log2(f[f > 0] / 55)
        r["f0_st"] = float(np.median(st))
        r["range_st"] = float(np.percentile(st, 90) - np.percentile(st, 10))
        loud = x[np.abs(x) > 0.01]
        r["db"] = float(20 * np.log10(np.sqrt((loud**2).mean())))

    def unit(v: np.ndarray) -> np.ndarray:
        return v / np.linalg.norm(v)

    center = {
        v: unit(np.mean([r["_v"] for r in rows if r["voice"] == v and r["id"][0] == "s"], axis=0))
        for v in VOICES
    }
    print("목소리 사이 유사도(1=같은 사람)")
    for a in VOICES:
        print(f"  {a:6}", " ".join(f"{center[a] @ center[b]:5.2f}" for b in VOICES))
    wrong = 0
    print("감정별 (자기 / 가장 가까운 다른 목소리 유사도 | 음높이 Δ반음 · 억양폭 · 길이 · 크기 Δ)")
    for v in VOICES:
        base = next(r for r in rows if r["voice"] == v and r["id"] == "e_neutral")
        for r in (r for r in rows if r["voice"] == v):
            own = float(r["_v"] @ center[v])
            other = max(float(r["_v"] @ center[o]) for o in VOICES if o != v)
            wrong += own <= other
            r.update(own=round(own, 3), other=round(other, 3))
            if r["id"][0] == "e":
                print(
                    f"  {v:6}{r['emotion']:12}{own:5.2f}/{other:4.2f} | "
                    f"{r['f0_st'] - base['f0_st']:+5.1f} {r['range_st']:5.1f} "
                    f"{r['duration_s']:5.2f}s {r['db'] - base['db']:+5.1f}dB"
                )
    print(f"다른 목소리로 헷갈린 샘플: {wrong}/{len(rows)}")
    for r in rows:
        r.pop("_v")
    (out / "measure.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def normalize(text: str) -> str:
    from app.voice.spoken import to_spoken

    return re.sub(r"[^가-힣a-z]", "", unicodedata.normalize("NFKC", to_spoken(text)).lower())


def cer(ref: str, hyp: str) -> float:
    a, b = normalize(ref), normalize(hyp)
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1] / max(1, len(a))


def asr(out: Path, voice: str | None, threads: int) -> None:
    import librosa
    from faster_whisper import WhisperModel

    model = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=threads)
    rows = json.loads((out / "index.json").read_text(encoding="utf-8"))
    rows = [r for r in rows if voice in (None, r["voice"])]
    scores = []
    for r in rows:
        x, sr = read(out / r["file"])
        segs, _ = model.transcribe(
            librosa.resample(x, orig_sr=sr, target_sr=16000), language="ko", beam_size=1
        )
        heard = " ".join(s.text.strip() for s in segs)
        score = cer(r["text"], heard)
        scores.append(score)
        if score:
            print(f"  {r['file']:24}{score:.2f}  {heard}", flush=True)
    print(f"{voice or '전체'}: 평균 CER {np.mean(scores):.3f} ({len(scores)}개)")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["samples", "measure", "asr"])
    p.add_argument("--model", default="")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--speaker-model", default="")
    p.add_argument("--voice", choices=VOICES)
    p.add_argument("--threads", type=int, default=4)
    a = p.parse_args()
    if a.what == "samples":
        samples(a.model, a.out)
    elif a.what == "measure":
        measure(a.out, a.speaker_model)
    else:
        asr(a.out, a.voice, a.threads)


if __name__ == "__main__":
    main()

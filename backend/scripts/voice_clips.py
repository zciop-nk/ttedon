"""앱이 정해 둔 말을 원본 품질의 음성 파일로 미리 만든다(개발 PC의 GPU에서 한 번).

    python scripts/voice_clips.py --out ../frontend/public/voice   # torch·qwen-tts·soundfile 필요
    python scripts/voice_clips.py --list                            # 문장만 보기

- Qwen3-TTS 1.7B Base(Apache-2.0, 커밋 고정)가 docs/voice/reference의 합성 목소리로 말한다.
  기준 음성은 글로 설명해 만든 것이고 실존 인물 음성이 아니다.
- 사용자 이야기·금액·날짜가 들어가는 문장은 넣지 않는다. 그런 말은 서버가 그때 만든다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
REFERENCE = ROOT / "docs" / "voice" / "reference"
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
REVISION = "fd4b254389122332181a7c3db7f27e918eec64e3"
VOICES = ("nova", "coral", "alloy", "sage")

# 대화에서 자주 나오는 짧은 말. 혼자 읽을 때 가장 뭉개져 들려서 미리 만든다
SHORT = (
    "안녕!", "안녕하세요!", "반가워요!", "좋아요!", "알겠어요.", "네, 맞아요.", "고마워요!",
    "괜찮아요.", "잠깐만요.", "응, 알겠어.", "좋아!",
)  # fmt: skip
# assistant.py가 값 없이 그대로 말하는 문장(tests/test_voice_clips.py가 코드와 맞는지 본다)
REPLIES = (
    "등록된 이용권이 없어요.",
    "그 이용권을 찾지 못했어요.",
    "등록된 이용권이 없어서 금액을 계산할 수 없어요. 이용권을 먼저 넣어 주세요.",
    "아직 처리한 사건이 없어요.",
    "지금은 알림이 없어요.",
    "아직 맡긴 일이 없어요.",
    "기록된 차용은 없어요.",
    "결제나 송금처럼 돈이 나가는 요청은 여기서 실행할 수 없어요.",
    "외부로 나가는 메시지 발송은 제가 바로 실행하지 않아요. 초안만 필요하면 말씀해 주세요.",
    "들은 말을 카드에 적어 뒀어요. 아직 저장하지 않았으니, 맞는지 보고 눌러 주세요.",
    "바로 실행하지 않았어요. 확인 카드에서 한 번 더 확인해 주시면 진행할 수 있어요.",
)


def lines() -> list[str]:
    """대화가 나누는 것과 똑같이 나눈 문장 목록."""
    from app.voice.preferences import PREVIEW_SCRIPT, SITUATION_LINES
    from app.voice.streaming import FILLERS, join_short, split_sentences

    out: dict[str, None] = {}
    for text in (PREVIEW_SCRIPT, *FILLERS, *(v[0] for v in SITUATION_LINES.values()), *REPLIES):
        for chunk in join_short(split_sentences(text)[0]):
            out[chunk] = None
    return [*out, *(s for s in SHORT if s not in out)]


def clip_id(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=ROOT / "frontend" / "public" / "voice")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--lines", type=Path, help="--list로 만든 문장 목록(앱 코드가 없는 환경용)")
    ap.add_argument("--voice", action="append", choices=VOICES)
    ap.add_argument("--only", action="append", help="다시 만들 파일 이름(발음이 흐릴 때)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    todo = json.loads(args.lines.read_text(encoding="utf-8")) if args.lines else lines()
    if args.list:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(todo, ensure_ascii=False, indent=1))
        return

    import numpy as np
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    spoken = json.loads((REFERENCE / "reference.json").read_text(encoding="utf-8"))
    model = Qwen3TTSModel.from_pretrained(
        MODEL, revision=REVISION, device_map="cuda:0", dtype=torch.bfloat16
    )
    for voice in args.voice or VOICES:
        (args.out / voice).mkdir(parents=True, exist_ok=True)
        prompt = model.create_voice_clone_prompt(
            ref_audio=str(REFERENCE / f"{voice}.flac"), ref_text=spoken[voice]["text"]
        )
        for text in todo:
            target = args.out / voice / f"{clip_id(text)}.mp3"
            if target.exists() if not args.only else target.stem not in args.only:
                continue
            torch.manual_seed(args.seed)
            wav, rate = model.generate_voice_clone(
                text=text, language="Korean", voice_clone_prompt=prompt
            )
            x = np.asarray(wav[0], dtype=np.float32)
            loud = np.flatnonzero(np.abs(x) > 0.01)
            pad = rate // 25
            x = x[max(0, loud[0] - pad) : loud[-1] + pad]
            rms = float(np.sqrt((x[np.abs(x) > 0.01] ** 2).mean()))
            x = x * min(0.09 / rms, 0.95 / float(np.abs(x).max()))
            sf.write(target, x, rate, format="MP3", subtype="MPEG_LAYER_III")
            print(voice, round(len(x) / rate, 1), text, flush=True)


if __name__ == "__main__":
    main()

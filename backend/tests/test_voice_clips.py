"""미리 만든 음성 파일 목록이 앱이 실제로 하는 말과 맞는지. 말을 바꾸면 여기서 알 수 있다."""

import json
from pathlib import Path

import pytest

from app.voice import assistant
from scripts import voice_clips

ROOT = Path(__file__).resolve().parents[2]
INDEX = json.loads((ROOT / "frontend/lib/voice-lines.json").read_text(encoding="utf-8"))


def test_index_matches_the_lines_the_app_says():
    assert INDEX == {t: voice_clips.clip_id(t) for t in voice_clips.lines()}


@pytest.mark.parametrize("voice", voice_clips.VOICES)
def test_every_line_has_a_file(voice):
    folder = ROOT / "frontend/public/voice" / voice
    assert {p.stem for p in folder.glob("*.mp3")} == set(INDEX.values())


def test_replies_are_still_in_the_code():
    source = Path(assistant.__file__).read_text(encoding="utf-8")
    assert [r for r in voice_clips.REPLIES if r not in source] == []


def test_no_personal_values_in_prerecorded_lines():
    assert not [t for t in INDEX if any(c.isdigit() for c in t)]

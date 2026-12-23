"""F11-05 음성 등록 — 신청·동의 기록·샘플 형식/메타 검증·철회/삭제·계정 삭제 파기.

실제 음성 복제·합성 모델은 부르지 않는다(external_pending). 네트워크·유료 호출 없음.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.session import SessionCreateLimiter
from app.voice import audio
from app.voice import registration as reg
from tests.test_auth import auth_env as auth_env  # noqa: F401 — 메모리·Postgres 양쪽 fixture
from tests.test_auth import guest


@pytest.fixture(autouse=True)
def _many_sessions():
    old = getattr(app.state, "session_limiter", None)
    app.state.session_limiter = SessionCreateLimiter(limit=100_000, window_s=600)
    yield
    app.state.session_limiter = (
        old if old is not None else SessionCreateLimiter(limit=20, window_s=600)
    )


def _upload(
    c: TestClient,
    data: bytes | None = None,
    *,
    filename="my-voice.wav",
    content_type="audio/wav",
    consent="true",
):
    payload = data if data is not None else audio.stub_payload("제 목소리입니다", seconds=1.5)
    files = {"file": (filename, payload, content_type)}
    form = {} if consent is None else {"consent": consent}
    return c.post("/api/voice/registrations", files=files, data=form), payload


def test_list_is_empty_with_consent_notice_and_external_pending():
    c = guest()
    r = c.get("/api/voice/registrations")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["registrations"] == []
    assert body["external_pending"] is True
    assert "동의" in body["consent_notice"]
    assert body["consent_version"] == reg.CONSENT_VERSION
    assert (
        body["consent_notice_sha256"]
        == hashlib.sha256(body["consent_notice"].encode("utf-8")).hexdigest()
    )
    assert body["max_registrations"] == reg.MAX_REGISTRATIONS
    assert set(body["accepted_formats"]) == {"wav", "mp3", "m4a", "webm", "ogg"}
    assert "법무 확인" in body["status_note"]


@pytest.mark.parametrize("consent", [None, "false", "no", ""])
def test_registration_requires_consent(consent):
    c = guest()
    r, _data = _upload(c, consent=consent)
    assert r.status_code == 422
    assert r.json()["error"] == "consent_required"
    assert c.get("/api/voice/registrations").json()["registrations"] == []


def test_create_records_consent_and_sample_metadata_without_storing_audio():
    c = guest()
    r, data = _upload(c)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["registration_id"].startswith("vr-")
    assert doc["status"] == "external_pending"
    assert doc["synthesis_ready"] is False
    # 동의 기록
    consent = doc["consent"]
    assert consent["given"] is True and consent["version"] == reg.CONSENT_VERSION
    assert consent["scope"] == reg.CONSENT_SCOPE
    assert consent["withdrawable"] is True and consent["agreed_at"]
    assert consent["notice"] == reg.CONSENT_NOTICE
    assert (
        consent["notice_sha256"] == hashlib.sha256(reg.CONSENT_NOTICE.encode("utf-8")).hexdigest()
    )
    # 샘플 메타·형식 검증 — 원본 바이트는 저장하지 않는다
    sample = doc["sample"]
    assert sample["format"] == "wav" and sample["content_type"] == "audio/wav"
    assert sample["size_bytes"] == len(data)
    assert sample["duration_s"] == pytest.approx(1.5, abs=0.05)
    assert sample["sha256"] == hashlib.sha256(data).hexdigest()
    assert sample["stored"] is False
    assert doc["validation"]["accepted"] is True
    # 외부 모델 호출 없음
    ext = doc["external_processing"]
    assert ext["invoked"] is False and ext["model"] is None
    assert ext["reason"] == "legal_review_pending"
    # 응답에 원본 오디오(마커·base64)가 없다
    text = r.text
    assert "STUBTEXT" not in text
    assert "base64" not in text.lower()
    # 목록에도 같은 기록이 하나
    listed = c.get("/api/voice/registrations").json()["registrations"]
    assert [x["registration_id"] for x in listed] == [doc["registration_id"]]


def test_registration_never_calls_voice_provider(monkeypatch):
    class Boom:
        def __getattr__(self, name):
            raise AssertionError(f"음성 등록이 provider.{name}를 불렀다")

    monkeypatch.setattr(app.state, "voice_provider", Boom(), raising=False)
    c = guest()
    r, _ = _upload(c)
    assert r.status_code == 201, r.text


def test_sample_format_validation_rejects_bad_files(monkeypatch):
    c = guest()
    # 빈 파일
    r, _ = _upload(c, b"", filename="my-voice.wav")
    assert r.status_code == 400 and r.json()["error"] == "empty_file"
    # 허용하지 않는 확장자
    r, _ = _upload(c, b"hello", filename="note.txt", content_type="text/plain")
    assert r.status_code == 415 and r.json()["error"] == "unsupported_file_type"
    # 확장자와 실제 내용 불일치
    r, _ = _upload(c, audio.stub_payload("x", family="mp3"), filename="my-voice.wav")
    assert r.status_code == 415 and r.json()["error"] == "audio_format_mismatch"
    # 크기 제한
    monkeypatch.setattr(app.state, "voice_max_upload_bytes", 64, raising=False)
    r, _ = _upload(c)
    assert r.status_code == 413 and r.json()["error"] == "file_too_large"
    # 거절된 것은 기록으로 남지 않는다
    assert c.get("/api/voice/registrations").json()["registrations"] == []


@pytest.mark.parametrize(
    ("family", "ext", "mime"),
    [
        ("mp3", ".mp3", "audio/mpeg"),
        ("m4a", ".m4a", "audio/mp4"),
        ("webm", ".webm", "audio/webm"),
        ("ogg", ".ogg", "audio/ogg"),
    ],
)
def test_other_audio_formats_accepted(family, ext, mime):
    c = guest()
    data = audio.stub_payload("제 목소리", family=family, seconds=1.2)
    r, _ = _upload(c, data, filename=f"my-voice{ext}", content_type=mime)
    assert r.status_code == 201, r.text
    sample = r.json()["sample"]
    assert sample["format"] == family and sample["content_type"] == mime
    assert sample["stored"] is False


def test_short_sample_is_accepted_with_warning():
    c = guest()
    r, _ = _upload(c, audio.stub_payload("짧음", seconds=0.3))
    assert r.status_code == 201, r.text
    warnings = r.json()["validation"]["warnings"]
    assert any("1초보다 짧" in w for w in warnings)


def test_delete_revokes_and_removes_and_other_session_cannot_touch_it():
    owner = guest()
    other = guest()
    doc = _upload(owner)[0].json()
    rid = doc["registration_id"]
    # 다른 세션은 삭제하지 못하고 목록에도 없다
    assert other.delete(f"/api/voice/registrations/{rid}").status_code == 404
    assert other.get("/api/voice/registrations").json()["registrations"] == []
    # 소유 세션은 철회·삭제할 수 있고 두 번째는 404
    out = owner.delete(f"/api/voice/registrations/{rid}")
    assert out.status_code == 200, out.text
    assert out.json()["deleted"] is True and out.json()["registration_id"] == rid
    assert owner.get("/api/voice/registrations").json()["registrations"] == []
    again = owner.delete(f"/api/voice/registrations/{rid}")
    assert again.status_code == 404 and again.json()["error"] == "registration_not_found"


def test_registration_limit():
    c = guest()
    for i in range(reg.MAX_REGISTRATIONS):
        r, _ = _upload(c)
        assert r.status_code == 201, f"{i}: {r.text}"
    r, _ = _upload(c)
    assert r.status_code == 409 and r.json()["error"] == "too_many_registrations"
    assert len(c.get("/api/voice/registrations").json()["registrations"]) == reg.MAX_REGISTRATIONS


def test_account_delete_purges_voice_registrations(auth_env):  # noqa: F811
    _reg, _mode = auth_env
    c = guest()
    login = c.get("/api/auth/google/login", follow_redirects=True)
    assert login.status_code == 200, login.text
    assert c.get("/api/me").json()["authenticated"] is True
    created = _upload(c)[0]
    assert created.status_code == 201, created.text
    assert len(c.get("/api/voice/registrations").json()["registrations"]) == 1

    deleted = c.delete("/api/account")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["deleted"] is True
    assert body["voice_registrations"] == {"deleted": 1}

    fresh = guest()
    assert fresh.get("/api/voice/registrations").json()["registrations"] == []

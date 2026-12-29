"""카톡 캡처 읽기: 글자만 돌려주고 저장하지 않는다. 동의·형식·한도 검사는 그대로 지킨다."""

import pytest

from app.api.deps import get_store
from app.main import app
from app.passes.ocr import OpenAIVisionParser
from tests.test_flow import client as _client  # noqa: F401
from tests.test_ocr_complete import _FakeOpener, _png, _vision_response

CHAT = "[민서] [오후 3:12] 언니 나 30만 원만 빌려줘\n연락은 010-1234-5678"
URL = "/api/loans/read-capture"


@pytest.fixture
def client(_client):  # noqa: F811
    return _client


def _post(client, monkeypatch, opener, *, consent=True, mime="image/png", name="chat.png"):
    monkeypatch.setitem(
        app.state._state, "pass_parser", OpenAIVisionParser("sk-test", opener=opener)
    )
    data = {"consent_external": "true"} if consent else {}
    return client.post(URL, files={"file": (name, _png(), mime)}, data=data)


def test_reads_text_without_saving_and_masks_phone(client, monkeypatch):
    store = client.app.dependency_overrides[get_store]()
    counters = ("ocr", "usage_counter")  # 읽기 횟수만 남는다(내용 없음)
    before = {k for k in store.docs if not k[0].startswith(counters)}
    r = _post(client, monkeypatch, _FakeOpener([_vision_response(CHAT, {})]))
    assert r.status_code == 200, r.text
    assert "언니 나 30만 원만 빌려줘" in r.json()["text"] and r.json()["saved"] is False
    assert "010-1234-5678" not in r.json()["text"]
    assert {k for k in store.docs if not k[0].startswith(counters)} == before
    assert not any("언니" in str(v) for v in store.docs.values())


def test_needs_consent_before_sending(client, monkeypatch):
    def never(*a, **kw):
        raise AssertionError("동의 전에 보내면 안 된다")

    assert _post(client, monkeypatch, never, consent=False).status_code == 428


def test_unreadable_capture_and_wrong_type(client, monkeypatch):
    r = _post(client, monkeypatch, _FakeOpener([_vision_response("", {})]))
    assert r.status_code == 422 and r.json()["error"] == "capture_unreadable"
    r = client.post(URL, files={"file": ("a.txt", b"hi", "text/plain")})
    assert r.status_code == 415


def test_daily_limit(client, monkeypatch):
    limits = {"daily": 0, "monthly": 0}
    monkeypatch.setitem(app.state._state, "ocr_limits", limits)
    r = _post(client, monkeypatch, _FakeOpener([_vision_response(CHAT, {})]))
    assert r.status_code == 429

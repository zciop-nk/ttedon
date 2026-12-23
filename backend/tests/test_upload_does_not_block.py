"""문서를 읽는 동안에도 다른 요청에 답한다 (사진·PDF 점검, 이용권 올리기)."""

from __future__ import annotations

import asyncio
import threading

import httpx
import pytest

from app.main import app
from app.passes.ocr import ParsedDocument
from app.session import SessionCreateLimiter


@pytest.mark.parametrize("path", ["/api/check/analyze", "/api/passes/intake/uploads"])
def test_server_answers_while_document_is_being_read(monkeypatch, path):
    reading, release = threading.Event(), threading.Event()

    class SlowParser:
        def parse(self, data, content_type, filename):
            reading.set()
            assert release.wait(10), "문서를 읽는 동안 서버가 다른 요청에 답하지 못했다"
            return ParsedDocument(
                text="제1조 (환불) 환불은 7일 안에 가능하다.", fields={}, parser="slow", warnings=[]
            )

    monkeypatch.setitem(app.state._state, "pass_parser", SlowParser())
    monkeypatch.setitem(app.state._state, "session_limiter", SessionCreateLimiter(100, 600))

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            assert (await c.post("/api/session")).status_code == 201
            files = {"file": ("a.pdf", b"%PDF-1.4 fixture", "application/pdf")}
            upload = asyncio.create_task(c.post(path, files=files))
            assert await asyncio.to_thread(reading.wait, 10)
            me = await asyncio.wait_for(c.get("/api/me"), 5)
            assert me.status_code == 200 and not upload.done()
            release.set()
            assert (await upload).status_code == 201

    asyncio.run(run())


def test_check_analyze_rejects_broken_bodies():
    from fastapi.testclient import TestClient

    c = TestClient(app)
    for body in (b"", b"not json", b"[]"):
        r = c.post("/api/check/analyze", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422 and r.json()["error"] == "invalid_request"
    r = c.post(
        "/api/check/analyze", content=b"junk", headers={"content-type": "multipart/form-data"}
    )
    assert r.status_code == 422

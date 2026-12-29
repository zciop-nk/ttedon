"""음성 대화 지연 측정: 켜져 있는 서버에 실제로 묻고 첫 글·첫 소리까지 걸린 시간을 잰다.

    python scripts/voice_latency_check.py --url http://localhost:8010 --turns 20 --parallel 1

말이 끝났다고 판단하는 시간(0.35~1.9초)과 브라우저 음성 인식 시간은 들어 있지 않다.
게스트 세션과 가상 예시 데이터만 쓴다.
"""

from __future__ import annotations

import argparse
import json
import threading
import time

import httpx

ASKS = ("남은 이용권 알려 줘", "새 알림 있어?", "빌려준 돈은?", "맡긴 일 어디까지 했어?", "안녕")


def one(client: httpx.Client, text: str) -> dict[str, float]:
    started, seen = time.perf_counter(), {}
    body = {"message": text, "channel": "voice"}
    with client.stream("POST", "/api/agent/chat/stream", json=body) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            kind = "filler" if ev.get("filler") else ev["event"]
            seen.setdefault(kind, (time.perf_counter() - started) * 1000)
            if kind == "audio" and "sound" not in seen:
                seen["sound"] = seen.get("filler", seen["audio"])
            if ev["event"] == "error":
                raise RuntimeError(ev.get("code"))
    return seen


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8010")
    p.add_argument("--turns", type=int, default=20)
    p.add_argument("--parallel", type=int, default=1)
    a = p.parse_args()
    rows: list[dict[str, float]] = []
    errors: list[str] = []

    def user(n: int) -> None:
        with httpx.Client(base_url=a.url, timeout=60) as c:
            c.post("/api/session").raise_for_status()
            for i in range(a.turns):
                try:
                    rows.append(one(c, ASKS[(i + n) % len(ASKS)]))
                except Exception as e:  # noqa: BLE001 — 실패도 결과로 센다
                    errors.append(type(e).__name__)

    threads = [threading.Thread(target=user, args=(n,)) for n in range(a.parallel)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"동시 {a.parallel}명, {len(rows)}번 성공, 실패 {len(errors)} {errors[:3]}")
    for key, label in (
        ("text", "첫 글"),
        ("sound", "첫 소리"),
        ("audio", "답 첫 소리"),
        ("done", "끝"),
    ):
        v = [r[key] for r in rows if key in r]
        if v:
            half, most = pct(v, 0.5), pct(v, 0.95)
            print(f"  {label:8} p50 {half:6.0f}ms  p95 {most:6.0f}ms  최대 {max(v):6.0f}ms")


if __name__ == "__main__":
    main()

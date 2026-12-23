"""장기 업무·재연결용 영속 이벤트 로그 (UI-12 기반).

- 스트림별 ``event_id``를 1부터 단조 증가시킨다(중간 결번 없음).
- ``idempotency_key``가 같으면 새 이벤트를 만들지 않고 기존 이벤트를 돌려준다.
- 메모리 저장소(개발·테스트)와 Postgres DDL(``EVENT_LOG_DDL``)을 같은 계약으로 제공한다.
- SSE 재연결의 ``Last-Event-ID``는 그대로 ``after_event_id``가 되어 누락·중복 없이 이어 읽는다.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb

from app.approval.store import KST

EVENT_LOG_DDL = """
CREATE TABLE IF NOT EXISTS sse_streams (
    scope_id text NOT NULL,
    stream_id text NOT NULL,
    last_event_id bigint NOT NULL DEFAULT 0,
    updated_at double precision NOT NULL,
    PRIMARY KEY (scope_id, stream_id)
);
CREATE TABLE IF NOT EXISTS sse_events (
    scope_id text NOT NULL,
    stream_id text NOT NULL,
    event_id bigint NOT NULL,
    event_type text NOT NULL,
    data jsonb NOT NULL,
    idempotency_key text,
    created_at text NOT NULL,
    PRIMARY KEY (scope_id, stream_id, event_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS sse_events_idempotency
    ON sse_events (scope_id, stream_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS sse_events_stream
    ON sse_events (scope_id, stream_id, event_id);
"""

TERMINAL_EVENTS = frozenset({"job.done", "job.error", "stream.done"})
_EVENT_TYPE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
_MAX_IDEM_KEY = 120


class EventLogError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _validate(
    scope_id: str, stream_id: str, event_type: str, idempotency_key: str | None
) -> tuple[str, str, str, str | None]:
    scope = str(scope_id or "").strip()
    stream = str(stream_id or "").strip()
    etype = str(event_type or "").strip()
    if not scope or len(scope) > 200:
        raise EventLogError(422, "invalid_scope", "이벤트 스트림 범위가 올바르지 않아요")
    if not stream or len(stream) > 200:
        raise EventLogError(422, "invalid_stream", "이벤트 스트림 ID가 올바르지 않아요")
    if not _EVENT_TYPE_RE.match(etype):
        raise EventLogError(
            422, "invalid_event_type", "이벤트 종류는 영문·숫자·._:- 기호 80자 이하여야 해요"
        )
    key = (str(idempotency_key).strip() if idempotency_key is not None else "") or None
    if key is not None and len(key) > _MAX_IDEM_KEY:
        raise EventLogError(422, "invalid_idempotency_key", "idempotency_key가 너무 길어요")
    return scope, stream, etype, key


def _event_from_row(row: tuple, scope: str, stream: str) -> dict[str, Any]:
    event_id, event_type, data, idem, created_at = row
    return {
        "scope_id": scope,
        "stream_id": stream,
        "event_id": int(event_id),
        "event_type": event_type,
        "data": copy.deepcopy(dict(data or {})),
        "idempotency_key": idem,
        "created_at": created_at,
    }


class EventLogRegistry:
    def __init__(self, pool: Any = None) -> None:
        self.pool = pool
        self.lock = threading.RLock()
        self._last: dict[tuple[str, str], int] = {}
        self._events: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._idem: dict[tuple[str, str, str], int] = {}
        if pool is not None:
            with pool.connection() as conn:
                conn.execute(EVENT_LOG_DDL)

    @staticmethod
    def _now_iso(now: datetime | None) -> str:
        if now is None:
            return datetime.now(KST).isoformat()
        if now.tzinfo is None:
            return now.replace(tzinfo=KST).isoformat()
        return now.astimezone(KST).isoformat()

    def append_event(
        self,
        *,
        scope_id: str,
        stream_id: str,
        event_type: str,
        data: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """이벤트 1건 추가 → (이벤트, 새로 생성했는지). 같은 key면 기존 이벤트 반환."""
        scope, stream, etype, key = _validate(scope_id, stream_id, event_type, idempotency_key)
        payload = copy.deepcopy(data) if isinstance(data, dict) else {}
        created_at = self._now_iso(now)
        if self.pool is None:
            with self.lock:
                if key:
                    prev_id = self._idem.get((scope, stream, key))
                    if prev_id is not None:
                        for ev in self._events.get((scope, stream), []):
                            if ev["event_id"] == prev_id:
                                return copy.deepcopy(ev), False
                last = self._last.get((scope, stream), 0)
                event = {
                    "scope_id": scope,
                    "stream_id": stream,
                    "event_id": last + 1,
                    "event_type": etype,
                    "data": payload,
                    "idempotency_key": key,
                    "created_at": created_at,
                }
                self._events.setdefault((scope, stream), []).append(event)
                self._last[(scope, stream)] = event["event_id"]
                if key:
                    self._idem[(scope, stream, key)] = event["event_id"]
                return copy.deepcopy(event), True

        with self.lock, self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO sse_streams (scope_id, stream_id, last_event_id, updated_at)"
                " VALUES (%s, %s, 0, %s) ON CONFLICT (scope_id, stream_id) DO NOTHING",
                (scope, stream, time.time()),
            )
            row = conn.execute(
                "SELECT last_event_id FROM sse_streams"
                " WHERE scope_id = %s AND stream_id = %s FOR UPDATE",
                (scope, stream),
            ).fetchone()
            last = int(row[0]) if row else 0
            if key:
                prev = conn.execute(
                    "SELECT event_id, event_type, data, idempotency_key, created_at"
                    " FROM sse_events WHERE scope_id = %s AND stream_id = %s"
                    " AND idempotency_key = %s",
                    (scope, stream, key),
                ).fetchone()
                if prev is not None:
                    return _event_from_row(prev, scope, stream), False
            new_id = last + 1
            conn.execute(
                "INSERT INTO sse_events"
                " (scope_id, stream_id, event_id, event_type, data, idempotency_key, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (scope, stream, new_id, etype, Jsonb(payload), key, created_at),
            )
            conn.execute(
                "UPDATE sse_streams SET last_event_id = %s, updated_at = %s"
                " WHERE scope_id = %s AND stream_id = %s",
                (new_id, time.time(), scope, stream),
            )
        return {
            "scope_id": scope,
            "stream_id": stream,
            "event_id": new_id,
            "event_type": etype,
            "data": payload,
            "idempotency_key": key,
            "created_at": created_at,
        }, True

    def last_event_id(self, scope_id: str, stream_id: str) -> int:
        scope, stream = str(scope_id), str(stream_id)
        if self.pool is None:
            with self.lock:
                return int(self._last.get((scope, stream), 0))
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT last_event_id FROM sse_streams WHERE scope_id = %s AND stream_id = %s",
                (scope, stream),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_events(
        self,
        scope_id: str,
        stream_id: str,
        *,
        after_event_id: int = 0,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if after_event_id < 0:
            raise EventLogError(422, "invalid_after", "after_event_id는 0 이상이어야 해요")
        scope, stream = str(scope_id), str(stream_id)
        if self.pool is None:
            with self.lock:
                rows = [
                    copy.deepcopy(e)
                    for e in self._events.get((scope, stream), [])
                    if e["event_id"] > after_event_id
                ]
        else:
            with self.pool.connection() as conn:
                rows = conn.execute(
                    "SELECT event_id, event_type, data, idempotency_key, created_at"
                    " FROM sse_events WHERE scope_id = %s AND stream_id = %s AND event_id > %s"
                    " ORDER BY event_id",
                    (scope, stream, after_event_id),
                ).fetchall()
            rows = [_event_from_row(r, scope, stream) for r in rows]
        if limit is not None:
            rows = rows[: max(0, int(limit))]
        return rows

    def delete_scopes(self, scope_ids: Iterable[str | None]) -> int:
        """세션이 지워지면 그 세션의 이벤트를 모두 지운다. 지운 이벤트 수를 돌려준다."""
        scopes = {str(s) for s in scope_ids if s}
        if not scopes:
            return 0
        if self.pool is None:
            with self.lock:
                gone = [k for k in self._events if k[0] in scopes]
                count = sum(len(self._events.pop(k)) for k in gone)
                self._last = {k: v for k, v in self._last.items() if k[0] not in scopes}
                self._idem = {k: v for k, v in self._idem.items() if k[0] not in scopes}
            return count
        ids = list(scopes)
        with self.lock, self.pool.connection() as conn:
            # 스트림 행을 먼저 지운다: 기록 중인 쪽이 잡은 행 잠금을 기다린 뒤 그 이벤트까지 지운다
            conn.execute("DELETE FROM sse_streams WHERE scope_id = ANY(%s)", (ids,))
            return conn.execute("DELETE FROM sse_events WHERE scope_id = ANY(%s)", (ids,)).rowcount

    def delete_orphans(self) -> int:
        """이미 지워진 세션이 남긴 이벤트를 지운다 (삭제 연결 전에 쌓인 기록 정리, Postgres만)."""
        if self.pool is None:
            return 0
        gone = " WHERE NOT EXISTS (SELECT 1 FROM sessions s WHERE s.session_id = scope_id)"
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM sse_streams" + gone)
            return conn.execute("DELETE FROM sse_events" + gone).rowcount

    def clear(self) -> None:
        if self.pool is None:
            with self.lock:
                self._last.clear()
                self._events.clear()
                self._idem.clear()
            return
        with self.lock, self.pool.connection() as conn:
            conn.execute("DELETE FROM sse_events")
            conn.execute("DELETE FROM sse_streams")


__all__ = [
    "EVENT_LOG_DDL",
    "TERMINAL_EVENTS",
    "EventLogError",
    "EventLogRegistry",
]

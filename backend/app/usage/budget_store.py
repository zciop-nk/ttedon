"""AI 사용 한도 카운터 저장소 — 메모리(기본)와 Postgres 공유 테이블.

``ServiceBudget``이 하루·한 달 카운터를 어디에 둘지 정하는 최소 인터페이스다.

- ``MemoryBudgetStore``: 프로세스 메모리. ``DATABASE_URL``이 없을 때(테스트·개발) 쓴다.
- ``PgBudgetStore(pool)``: PostgreSQL ``usage_budget_counters`` 테이블. 다중 워커와 재시작 뒤에도
  같은 날·같은 달의 사용량이 이어진다. 한 번에 여러 (기간·종류) 항목을 확인하고 더하는 일을
  한 트랜잭션·행 잠금으로 처리해, 여러 워커가 동시에 호출해도 한도를 넘지 않는다.

항목(entry) 표기
- ``add_many``: ``(period, period_key, kind, units, limit)`` — limit 0이면 막지 않음(사후 집계)
- ``check_many``: ``(period, period_key, kind, limit)`` — 이미 쓴 양이 한도 이상이면 막음
- 실패하면 ``(False, (period, period_key, kind, used, limit))``, 성공하면 ``(True, None)``
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any, Protocol

SCOPE_SERVICE = "service"
SCOPE_USER = "user"
PERIOD_DAY = "day"
PERIOD_MONTH = "month"

AddEntry = tuple[str, str, str, int, int]  # (period, period_key, kind, units, limit)
CheckEntry = tuple[str, str, str, int]  # (period, period_key, kind, limit)
Failure = tuple[str, str, str, int, int]  # (period, period_key, kind, used, limit)

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_budget_counters (
    scope text NOT NULL,
    subject text NOT NULL,
    period text NOT NULL,
    period_key text NOT NULL,
    kind text NOT NULL,
    units bigint NOT NULL DEFAULT 0 CHECK (units >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, subject, period, period_key, kind)
)
"""


class BudgetStore(Protocol):
    def add_many(
        self, scope: str, subject: str, entries: Sequence[AddEntry]
    ) -> tuple[bool, Failure | None]: ...

    def check_many(
        self, scope: str, subject: str, entries: Sequence[CheckEntry]
    ) -> tuple[bool, Failure | None]: ...

    def read(self, scope: str, subject: str, period: str, period_key: str) -> dict[str, int]: ...

    def reset(self, *, scope: str | None = None, subject: str | None = None) -> None: ...


class MemoryBudgetStore:
    """프로세스 메모리 카운터 (테스트·키 없는 시연). 워커마다 따로라 공유되지 않는다."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: dict[tuple[str, str, str, str], dict[str, int]] = {}

    def _counts(self, scope: str, subject: str, period: str, period_key: str) -> dict[str, int]:
        return self._data.setdefault((scope, subject, period, period_key), {})

    @staticmethod
    def _aggregate(entries: Sequence[AddEntry]) -> list[AddEntry]:
        merged: dict[tuple[str, str, str], tuple[int, int]] = {}
        for period, period_key, kind, units, limit in entries:
            key = (period, period_key, kind)
            prev_units, prev_limit = merged.get(key, (0, 0))
            merged[key] = (
                prev_units + max(0, int(units)),
                max(prev_limit, int(limit or 0)),
            )
        return [
            (period, period_key, kind, units, limit)
            for (period, period_key, kind), (units, limit) in merged.items()
        ]

    def add_many(
        self, scope: str, subject: str, entries: Sequence[AddEntry]
    ) -> tuple[bool, Failure | None]:
        items = self._aggregate(entries)
        with self._lock:
            used = {
                item[:3]: self._counts(scope, subject, item[0], item[1]).get(item[2], 0)
                for item in items
            }
            for period, period_key, kind, units, limit in items:
                now_used = used[(period, period_key, kind)]
                if limit > 0 and now_used + units > limit:
                    return False, (period, period_key, kind, now_used, limit)
            for period, period_key, kind, units, _ in items:
                counts = self._counts(scope, subject, period, period_key)
                counts[kind] = counts.get(kind, 0) + units
        return True, None

    def check_many(
        self, scope: str, subject: str, entries: Sequence[CheckEntry]
    ) -> tuple[bool, Failure | None]:
        with self._lock:
            for period, period_key, kind, limit in entries:
                limit = int(limit or 0)
                now_used = self._counts(scope, subject, period, period_key).get(kind, 0)
                if limit > 0 and now_used >= limit:
                    return False, (period, period_key, kind, now_used, limit)
        return True, None

    def read(self, scope: str, subject: str, period: str, period_key: str) -> dict[str, int]:
        with self._lock:
            return dict(self._counts(scope, subject, period, period_key))

    def reset(self, *, scope: str | None = None, subject: str | None = None) -> None:
        with self._lock:
            for key in list(self._data):
                if (scope is None or key[0] == scope) and (subject is None or key[1] == subject):
                    self._data.pop(key, None)


class PgBudgetStore:
    """PostgreSQL 공유 테이블 (``DATABASE_URL``이 있을 때). 여러 워커가 같은 카운터를 본다."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        with pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('usage-budget-schema', 0))")
            conn.execute(SCHEMA)

    @staticmethod
    def _aggregate(entries: Sequence[AddEntry]) -> list[AddEntry]:
        merged: dict[tuple[str, str, str], tuple[int, int]] = {}
        for period, period_key, kind, units, limit in entries:
            key = (period, period_key, kind)
            prev_units, prev_limit = merged.get(key, (0, 0))
            merged[key] = (
                prev_units + max(0, int(units)),
                max(prev_limit, int(limit or 0)),
            )
        return [
            (period, period_key, kind, units, limit)
            for (period, period_key, kind), (units, limit) in sorted(merged.items())
        ]

    def add_many(
        self, scope: str, subject: str, entries: Sequence[AddEntry]
    ) -> tuple[bool, Failure | None]:
        items = self._aggregate(entries)
        with self.pool.connection() as conn:
            for period, period_key, kind, _, _ in items:
                conn.execute(
                    "INSERT INTO usage_budget_counters"
                    " (scope, subject, period, period_key, kind, units)"
                    " VALUES (%s, %s, %s, %s, %s, 0)"
                    " ON CONFLICT (scope, subject, period, period_key, kind) DO NOTHING",
                    (scope, subject, period, period_key, kind),
                )
            used: dict[tuple[str, str, str], int] = {}
            for period, period_key, kind, _, _ in items:
                row = conn.execute(
                    "SELECT units FROM usage_budget_counters"
                    " WHERE scope = %s AND subject = %s AND period = %s"
                    " AND period_key = %s AND kind = %s FOR UPDATE",
                    (scope, subject, period, period_key, kind),
                ).fetchone()
                used[(period, period_key, kind)] = int(row[0]) if row is not None else 0
            for period, period_key, kind, units, limit in items:
                now_used = used[(period, period_key, kind)]
                if limit > 0 and now_used + units > limit:
                    return False, (period, period_key, kind, now_used, limit)
            for period, period_key, kind, units, _ in items:
                conn.execute(
                    "UPDATE usage_budget_counters SET units = units + %s, updated_at = now()"
                    " WHERE scope = %s AND subject = %s AND period = %s"
                    " AND period_key = %s AND kind = %s",
                    (units, scope, subject, period, period_key, kind),
                )
        return True, None

    def check_many(
        self, scope: str, subject: str, entries: Sequence[CheckEntry]
    ) -> tuple[bool, Failure | None]:
        with self.pool.connection() as conn:
            for period, period_key, kind, limit in entries:
                limit = int(limit or 0)
                if limit <= 0:
                    continue
                row = conn.execute(
                    "SELECT units FROM usage_budget_counters"
                    " WHERE scope = %s AND subject = %s AND period = %s"
                    " AND period_key = %s AND kind = %s",
                    (scope, subject, period, period_key, kind),
                ).fetchone()
                now_used = int(row[0]) if row is not None else 0
                if now_used >= limit:
                    return False, (period, period_key, kind, now_used, limit)
        return True, None

    def read(self, scope: str, subject: str, period: str, period_key: str) -> dict[str, int]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT kind, units FROM usage_budget_counters"
                " WHERE scope = %s AND subject = %s AND period = %s AND period_key = %s",
                (scope, subject, period, period_key),
            ).fetchall()
        return {str(kind): int(units) for kind, units in rows}

    def reset(self, *, scope: str | None = None, subject: str | None = None) -> None:
        clauses: list[str] = []
        params: list[Any] = []
        if scope is not None:
            clauses.append("scope = %s")
            params.append(scope)
        if subject is not None:
            clauses.append("subject = %s")
            params.append(subject)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.pool.connection() as conn:
            conn.execute(f"DELETE FROM usage_budget_counters{where}", tuple(params))

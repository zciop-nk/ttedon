"""Postgres 저장소. InMemoryStore와 같은 메서드를 세션 하나 범위로 (docs/postgres-scope.md P0).

- 행은 JSON(jsonb) 본문 + 조회·제약에 필요한 컬럼만. 모든 테이블에 session_id, 모든 조회에 조건
- `with store.lock:` = 한 트랜잭션. 같은 프로세스에서는 RLock, 프로세스 사이는 세션별 advisory lock.
  안에서 다시 잡으면(RLock처럼) 같은 트랜잭션을 이어 쓰고, 가장 바깥에서 커밋한다
- 구간 안에서 예외가 나면 그때까지 쓴 것을 되돌린다. 의도한 결과를 알리는 예외(KeepWrites:
  StaleDraft — 승인 직전 확인에서 무효로 바꾸고 409)만 남긴다 (나경 QA 12/18)
- 승인: 요청서를 구간 안에서 읽으면 SELECT … FOR UPDATE, 발송함은 UNIQUE(session_id, draft_id)
- 진행 이벤트(SSE)는 저장하지 않는다. 이 프로세스 메모리에만 둔다 (재시작 시 사라져도 됨)
- 스키마는 시작할 때 CREATE TABLE IF NOT EXISTS
- 처리 중(running) 작업에는 맡은 워커(owner)를 적고, 워커는 workers 표에 살아 있다는 표시를
  주기적으로 남긴다. 표시가 STALE_S 넘게 끊긴 워커(또는 owner 없음)의 처리 중 작업만 error로 정리.
  살아 있는 다른 워커(무중단 배포로 겹친 옛 인스턴스)의 작업은 건드리지 않는다 (나경 QA 12/18)
"""

import json
import logging
import os
import socket
import threading
import uuid
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ValidationError

from app.schemas import (
    Case,
    Draft,
    DraftStatus,
    Notice,
    OutboxItem,
    Pass,
    ProgressEvent,
    ProgressStep,
    Record,
    RecordKind,
)

from .store import KeepWrites, RunStatus, VersionConflict, new_id, now

log = logging.getLogger(__name__)

RESTART_DETAIL = "서버가 다시 시작돼 처리가 멈췄어요. 공지를 다시 보내 주세요"
# 이 프로세스(워커)의 ID. 처리 중 작업의 owner로 적는다
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
HEARTBEAT_S = 10.0  # 살아 있다는 표시 간격
STALE_S = 45.0  # 이만큼 표시가 없으면 죽은 워커로 본다

_S = "session_id text NOT NULL REFERENCES sessions ON DELETE CASCADE"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS sessions (
    session_id text PRIMARY KEY,
    created_at double precision NOT NULL,
    last_seen double precision NOT NULL,
    used boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS passes (
    {_S},
    pass_id text NOT NULL,
    seq bigserial,
    contract_version integer NOT NULL,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, pass_id)
);
CREATE TABLE IF NOT EXISTS notices (
    {_S},
    notice_id text NOT NULL,
    seq bigserial,
    pass_id text,
    case_id text,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, notice_id)
);
ALTER TABLE notices ADD COLUMN IF NOT EXISTS pass_id text;
ALTER TABLE notices ADD COLUMN IF NOT EXISTS case_id text;
CREATE TABLE IF NOT EXISTS notice_dedup (
    {_S},
    pass_id text NOT NULL,
    notice_hash text NOT NULL,
    case_id text NOT NULL,
    UNIQUE (session_id, pass_id, notice_hash)
);
CREATE TABLE IF NOT EXISTS pass_state (
    {_S},
    pass_id text NOT NULL,
    relevant_notice_id text,
    PRIMARY KEY (session_id, pass_id)
);
CREATE TABLE IF NOT EXISTS cases (
    {_S},
    case_id text NOT NULL,
    seq bigserial,
    pass_id text NOT NULL,
    notice_id text NOT NULL,
    supersedes_case_id text,
    created_at timestamptz NOT NULL,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, case_id)
);
CREATE INDEX IF NOT EXISTS cases_by_pass ON cases (session_id, pass_id);
CREATE TABLE IF NOT EXISTS drafts (
    {_S},
    draft_id text NOT NULL,
    seq bigserial,
    case_id text NOT NULL,
    status text NOT NULL,
    supersedes_draft_id text,
    row_version integer NOT NULL DEFAULT 1,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, draft_id)
);
CREATE INDEX IF NOT EXISTS drafts_by_case ON drafts (session_id, case_id);
CREATE TABLE IF NOT EXISTS outbox (
    {_S},
    draft_id text NOT NULL,
    seq bigserial,
    outbox_id text NOT NULL,
    body jsonb NOT NULL,
    UNIQUE (session_id, draft_id)
);
CREATE TABLE IF NOT EXISTS records (
    {_S},
    seq bigserial,
    record_id text NOT NULL,
    case_id text,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, record_id)
);
CREATE TABLE IF NOT EXISTS runs (
    {_S},
    case_id text NOT NULL,
    pass_id text,
    status text NOT NULL,
    detail text NOT NULL DEFAULT '',
    PRIMARY KEY (session_id, case_id)
);
ALTER TABLE runs ADD COLUMN IF NOT EXISTS owner text;
CREATE TABLE IF NOT EXISTS docs (
    {_S},
    kind text NOT NULL,
    doc_id text NOT NULL,
    seq bigserial,
    version integer NOT NULL,
    body jsonb NOT NULL,
    PRIMARY KEY (session_id, kind, doc_id)
);
CREATE TABLE IF NOT EXISTS workers (
    worker_id text PRIMARY KEY,
    seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS users (
    user_id text PRIMARY KEY,
    email text,
    name text,
    provider text NOT NULL DEFAULT 'google',
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    body jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_accounts (
    provider text NOT NULL,
    subject text NOT NULL,
    user_id text NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    email text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    body jsonb NOT NULL,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS oauth_accounts_by_user ON oauth_accounts (user_id);
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS user_id text;
CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions (user_id);
CREATE TABLE IF NOT EXISTS session_logins (
    token_hash text PRIMARY KEY,
    {_S},
    created_at double precision NOT NULL,
    last_seen double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS session_logins_by_session ON session_logins (session_id);
"""


def merge_sessions(pool: ConnectionPool, src_session_id: str, dst_session_id: str) -> None:
    """게스트 세션 데이터를 로그인한 사용자의 기준 세션으로 승계하고 게스트 행을 지운다.

    같은 이용권·문서는 계정 쪽 버전이 더 높을 때만 덮어쓴다 (기준 세션 보호).
    """
    if not src_session_id or not dst_session_id or src_session_id == dst_session_id:
        return
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO passes (session_id, pass_id, contract_version, body)"
            " SELECT %s, pass_id, contract_version, body FROM passes WHERE session_id = %s"
            " ON CONFLICT (session_id, pass_id) DO UPDATE SET"
            " contract_version = EXCLUDED.contract_version, body = EXCLUDED.body"
            " WHERE EXCLUDED.contract_version > passes.contract_version",
            (dst_session_id, src_session_id),
        )
        conn.execute(
            "INSERT INTO docs (session_id, kind, doc_id, version, body)"
            " SELECT %s, kind, doc_id, version, body FROM docs WHERE session_id = %s ORDER BY seq"
            " ON CONFLICT (session_id, kind, doc_id) DO UPDATE SET"
            " version = EXCLUDED.version, body = EXCLUDED.body"
            " WHERE EXCLUDED.version > docs.version",
            (dst_session_id, src_session_id),
        )
        for table, cols, conflict, ordered in (
            (
                "notices",
                "notice_id, body, pass_id, case_id",
                "(session_id, notice_id)",
                True,
            ),
            (
                "pass_state",
                "pass_id, relevant_notice_id",
                "(session_id, pass_id)",
                False,
            ),
            (
                "notice_dedup",
                "pass_id, notice_hash, case_id",
                "(session_id, pass_id, notice_hash)",
                False,
            ),
            (
                "cases",
                "case_id, pass_id, notice_id, supersedes_case_id, created_at, body",
                "(session_id, case_id)",
                True,
            ),
            (
                "drafts",
                "draft_id, case_id, status, supersedes_draft_id, row_version, body",
                "(session_id, draft_id)",
                True,
            ),
            (
                "outbox",
                "draft_id, outbox_id, body",
                "(session_id, draft_id)",
                True,
            ),
            (
                "records",
                "record_id, case_id, body",
                "(session_id, record_id)",
                True,
            ),
        ):
            order = " ORDER BY seq" if ordered else ""
            conn.execute(
                f"INSERT INTO {table} (session_id, {cols})"
                f" SELECT %s, {cols} FROM {table} WHERE session_id = %s{order}"
                f" ON CONFLICT {conflict} DO NOTHING",
                (dst_session_id, src_session_id),
            )
        conn.execute(
            "INSERT INTO runs (session_id, case_id, pass_id, status, detail, owner)"
            " SELECT %s, case_id, pass_id, status, detail, owner FROM runs"
            " WHERE session_id = %s AND status <> 'running'"
            " ON CONFLICT (session_id, case_id) DO NOTHING",
            (dst_session_id, src_session_id),
        )
        conn.execute("DELETE FROM sessions WHERE session_id = %s", (src_session_id,))


def open_pool(url: str, max_size: int = 10) -> ConnectionPool:
    """DATABASE_URL(postgres:// 또는 postgresql://)로 연결 풀을 연다.

    check=ConnectionPool.check_connection: 풀에서 꺼낸 연결에 빈 쿼리로 헬스체크를 건다.
    PostgreSQL이 재시작돼 풀에 남은 연결이 끊겨 있어도(AdminShutdown, 57P01) 그 연결을 버리고
    새 연결로 요청을 처리한다 — 재시작 직후 첫 요청이 stale 연결로 500이 나지 않는다 (평가 2.3).
    """
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        open=True,
        name="kch",
        check=ConnectionPool.check_connection,
    )
    pool.wait(timeout=10)
    return pool


def init_db(pool: ConnectionPool, worker_id: str = WORKER_ID, stale_s: float = STALE_S) -> int:
    """테이블을 만들고 이 워커를 등록한 뒤, 죽은 워커가 남긴 처리 중 작업을 정리한다 (정리한 수)."""
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('kch-schema', 0))")
        conn.execute(SCHEMA)
    beat(pool, worker_id)
    return recover_abandoned(pool, worker_id, stale_s)


def beat(pool: ConnectionPool, worker_id: str = WORKER_ID) -> None:
    """이 워커가 살아 있다는 표시."""
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO workers (worker_id, seen_at) VALUES (%s, now())"
            " ON CONFLICT (worker_id) DO UPDATE SET seen_at = now()",
            (worker_id,),
        )


def recover_abandoned(
    pool: ConnectionPool, worker_id: str = WORKER_ID, stale_s: float = STALE_S
) -> int:
    """owner가 없거나, owner 워커의 표시가 stale_s 넘게 끊긴 처리 중 작업만 error로 바꾼다.

    내 작업과 살아 있는 다른 워커의 작업은 건드리지 않는다. 오래된 워커 행도 지운다.
    """
    with pool.connection() as conn:
        cur = conn.execute(
            "UPDATE runs SET status = 'error', detail = %s WHERE status = 'running'"
            " AND (owner IS NULL OR (owner <> %s AND owner NOT IN ("
            "  SELECT worker_id FROM workers"
            "  WHERE seen_at > now() - make_interval(secs => %s))))",
            (RESTART_DETAIL, worker_id, stale_s),
        )
        conn.execute(
            "DELETE FROM workers WHERE worker_id <> %s"
            " AND seen_at < now() - make_interval(secs => %s)",
            (worker_id, stale_s * 10),
        )
        return cur.rowcount


class Heartbeat:
    """HEARTBEAT_S마다 살아 있다는 표시를 남기고 죽은 워커의 처리 중 작업을 정리한다 (데몬)."""

    def __init__(self, pool: ConnectionPool, worker_id: str = WORKER_ID) -> None:
        self.pool, self.worker_id = pool, worker_id
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="kch-heartbeat", daemon=True)

    def start(self) -> "Heartbeat":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(HEARTBEAT_S):
            try:
                beat(self.pool, self.worker_id)
                if n := recover_abandoned(self.pool, self.worker_id):
                    log.warning("멈춘 워커가 남긴 처리 중 사건 %d건을 오류로 정리했습니다", n)
            except Exception:  # DB가 잠깐 안 돼도 스레드는 계속
                log.exception("heartbeat 실패")


def _j(model: BaseModel) -> Jsonb:
    return Jsonb(model.model_dump(mode="json"))


class _TxLock:
    """`with store.lock:` 한 번 = 트랜잭션 하나. 같은 스레드가 다시 잡으면 이어 쓴다."""

    def __init__(self, store: "PgStore") -> None:
        self._store = store
        self._rlock = threading.RLock()
        self._local = threading.local()

    @property
    def conn(self) -> psycopg.Connection | None:
        return getattr(self._local, "conn", None)

    def __enter__(self) -> "_TxLock":
        self._rlock.acquire()
        try:
            depth = getattr(self._local, "depth", 0)
            if depth == 0:
                cm = self._store.pool.connection()
                conn = cm.__enter__()
                try:
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (self._store.session_id,),
                    )
                except BaseException as e:
                    cm.__exit__(type(e), e, e.__traceback__)
                    raise
                self._local.cm, self._local.conn = cm, conn
            self._local.depth = depth + 1
        except BaseException:
            self._rlock.release()
            raise
        return self

    def __exit__(self, et, ev, tb) -> None:
        try:
            self._local.depth -= 1
            if self._local.depth == 0:
                cm, conn = self._local.cm, self._local.conn
                self._local.cm = self._local.conn = None
                if et is not None and not issubclass(et, KeepWrites):
                    conn.rollback()  # 예상하지 못한 예외는 무조건 되돌린다
                cm.__exit__(None, None, None)  # 커밋하고 풀에 돌려준다
        finally:
            self._rlock.release()


class PgStore:
    """세션 하나의 저장소. 같은 세션이면 프로세스가 달라도 같은 데이터를 본다."""

    def __init__(self, pool: ConnectionPool, session_id: str) -> None:
        self.pool = pool
        self.session_id = session_id
        self.lock = _TxLock(self)
        self.closed = False  # 세션 삭제·만료 시 True. 이후 쓰기는 버린다 (메모리 저장소와 같게)
        self._events: dict[str, list[ProgressEvent]] = defaultdict(list)

    # --- 연결 ---
    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection]:
        """lock 구간 안이면 그 트랜잭션, 밖이면 풀에서 하나 (블록 끝에 커밋)."""
        conn = self.lock.conn
        if conn is not None:
            yield conn
        else:
            with self.pool.connection() as conn:
                yield conn

    def _one(self, sql: str, *args: Any) -> tuple | None:
        with self._conn() as conn:
            return conn.execute(sql, (self.session_id, *args)).fetchone()

    def _all(self, sql: str, *args: Any) -> list[tuple]:
        with self._conn() as conn:
            return conn.execute(sql, (self.session_id, *args)).fetchall()

    def _write(self, sql: str, *args: Any) -> None:
        if self.closed:
            return
        with self._conn() as conn:
            conn.execute(sql, (self.session_id, *args))

    # --- 읽기 ---
    def get_pass(self, pass_id: str) -> Pass | None:
        row = self._one("SELECT body FROM passes WHERE session_id = %s AND pass_id = %s", pass_id)
        return Pass.model_validate(row[0]) if row else None

    def list_passes(self) -> list[Pass]:
        rows = self._all("SELECT body FROM passes WHERE session_id = %s ORDER BY seq")
        return [Pass.model_validate(r[0]) for r in rows]

    def get_notice(self, notice_id: str) -> Notice | None:
        row = self._one(
            "SELECT body FROM notices WHERE session_id = %s AND notice_id = %s", notice_id
        )
        return Notice.model_validate(row[0]) if row else None

    def get_case(self, case_id: str) -> Case | None:
        row = self._one("SELECT body FROM cases WHERE session_id = %s AND case_id = %s", case_id)
        return Case.model_validate(row[0]) if row else None

    def get_draft(self, draft_id: str) -> Draft | None:
        """lock 구간 안에서는 행을 잠근다 (동시 승인 S06: FOR UPDATE)."""
        sql = "SELECT body FROM drafts WHERE session_id = %s AND draft_id = %s"
        if self.lock.conn is not None:
            sql += " FOR UPDATE"
        row = self._one(sql, draft_id)
        return Draft.model_validate(row[0]) if row else None

    def drafts_of(self, case: Case) -> list[Draft]:
        rows = self._all(
            "SELECT draft_id, body FROM drafts WHERE session_id = %s AND draft_id = ANY(%s)",
            case.draft_ids,
        )
        by_id = {i: Draft.model_validate(b) for i, b in rows}
        return [by_id[i] for i in case.draft_ids if i in by_id]

    def pending_drafts_for_pass(self, pass_id: str) -> list[Draft]:
        rows = self._all(
            "SELECT d.body FROM drafts d JOIN cases c"
            " ON c.session_id = d.session_id AND c.case_id = d.case_id"
            " WHERE d.session_id = %s AND d.status = %s AND c.pass_id = %s ORDER BY d.seq",
            DraftStatus.PENDING_APPROVAL.value,
            pass_id,
        )
        return [Draft.model_validate(r[0]) for r in rows]

    def list_cases(self, pass_id: str | None = None) -> list[Case]:
        if pass_id is None:
            rows = self._all(
                "SELECT body FROM cases WHERE session_id = %s ORDER BY created_at DESC, seq DESC"
            )
        else:
            rows = self._all(
                "SELECT body FROM cases WHERE session_id = %s AND pass_id = %s"
                " ORDER BY created_at DESC, seq DESC",
                pass_id,
            )
        return [Case.model_validate(r[0]) for r in rows]

    def get_doc(self, kind: str, doc_id: str) -> tuple[int, dict] | None:
        sql = "SELECT version, body FROM docs WHERE session_id = %s AND kind = %s AND doc_id = %s"
        if self.lock.conn is not None:
            sql += " FOR UPDATE"
        row = self._one(sql, kind, doc_id)
        return (row[0], dict(row[1])) if row else None

    def list_docs(self, kind: str) -> list[tuple[str, int, dict]]:
        rows = self._all(
            "SELECT doc_id, version, body FROM docs WHERE session_id = %s AND kind = %s"
            " ORDER BY seq",
            kind,
        )
        return [(r[0], r[1], dict(r[2])) for r in rows]

    def put_doc(
        self, kind: str, doc_id: str, body: dict, expected_version: int | None = None
    ) -> int:
        with self.lock:  # 읽고 쓰기를 한 트랜잭션으로 (버전 확인이 경쟁에 지지 않게)
            cur = self.get_doc(kind, doc_id)
            version = cur[0] if cur else 0
            if expected_version is not None and expected_version != version:
                raise VersionConflict(version)
            self._write(
                "INSERT INTO docs (session_id, kind, doc_id, version, body)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (session_id, kind, doc_id)"
                " DO UPDATE SET version = EXCLUDED.version, body = EXCLUDED.body",
                kind,
                doc_id,
                version + 1,
                Jsonb(body),
            )
            return version + 1

    def delete_doc(self, kind: str, doc_id: str) -> bool:
        """문서 하나를 지운다 (기억 삭제 등 즉시 제외). 지웠으면 True."""
        with self.lock:
            with self._conn() as conn:
                cur = conn.execute(
                    "DELETE FROM docs WHERE session_id = %s AND kind = %s AND doc_id = %s",
                    (self.session_id, kind, doc_id),
                )
                return cur.rowcount > 0

    def merge_into(self, other: "PgStore") -> None:
        """이 세션(게스트) 데이터를 다른 세션(계정 기준)으로 승계한다."""
        merge_sessions(self.pool, self.session_id, other.session_id)

    def list_records(self, case_id: str | None = None) -> list[Record]:
        if case_id is None:
            rows = self._all("SELECT body FROM records WHERE session_id = %s ORDER BY seq")
        else:
            rows = self._all(
                "SELECT body FROM records WHERE session_id = %s AND case_id = %s ORDER BY seq",
                case_id,
            )
        return [Record.model_validate(r[0]) for r in rows]

    def list_outbox(self) -> list[OutboxItem]:
        rows = self._all("SELECT body FROM outbox WHERE session_id = %s ORDER BY seq")
        return [OutboxItem.model_validate(r[0]) for r in rows]

    def events_of(self, case_id: str) -> list[ProgressEvent]:
        return list(self._events.get(case_id, []))

    def run_status(self, case_id: str) -> tuple[RunStatus, str] | None:
        row = self._one(
            "SELECT status, detail FROM runs WHERE session_id = %s AND case_id = %s", case_id
        )
        return (row[0], row[1]) if row else None

    def relevant_notice_of(self, pass_id: str) -> str | None:
        row = self._one(
            "SELECT relevant_notice_id FROM pass_state WHERE session_id = %s AND pass_id = %s",
            pass_id,
        )
        return row[0] if row else None

    def seen_case(self, pass_id: str, notice_hash: str) -> str | None:
        """같은 내용의 공지를 이 이용권에서 이미 처리했으면 그 사건 ID (S02). 재시작 뒤에도."""
        row = self._one(
            "SELECT case_id FROM notice_dedup"
            " WHERE session_id = %s AND pass_id = %s AND notice_hash = %s",
            pass_id,
            notice_hash,
        )
        return row[0] if row else None

    # --- 쓰기 (lock 안에서) ---
    def save_pass(self, p: Pass) -> None:
        self._write(
            "INSERT INTO passes (session_id, pass_id, contract_version, body)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (session_id, pass_id)"
            " DO UPDATE SET contract_version = EXCLUDED.contract_version, body = EXCLUDED.body",
            p.pass_id,
            p.contract.version,
            _j(p),
        )

    def save_case(self, case: Case) -> None:
        self._write(
            "INSERT INTO cases (session_id, case_id, pass_id, notice_id, supersedes_case_id,"
            " created_at, body) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (session_id, case_id) DO UPDATE SET pass_id = EXCLUDED.pass_id,"
            " notice_id = EXCLUDED.notice_id, supersedes_case_id = EXCLUDED.supersedes_case_id,"
            " created_at = EXCLUDED.created_at, body = EXCLUDED.body",
            case.case_id,
            case.pass_id,
            case.notice_id,
            case.supersedes_case_id,
            case.created_at,
            _j(case),
        )

    def save_draft(self, d: Draft) -> None:
        self._write(
            "INSERT INTO drafts (session_id, draft_id, case_id, status, supersedes_draft_id, body)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (session_id, draft_id) DO UPDATE SET"
            " case_id = EXCLUDED.case_id, status = EXCLUDED.status,"
            " supersedes_draft_id = EXCLUDED.supersedes_draft_id, body = EXCLUDED.body,"
            " row_version = drafts.row_version + 1",
            d.draft_id,
            d.case_id,
            d.status.value,
            d.supersedes_draft_id,
            _j(d),
        )

    def add_outbox(self, item: OutboxItem) -> OutboxItem:
        """요청서 1건당 발송함 1건 (UNIQUE). 이미 있으면 기존 것을 돌려준다 (동시 승인 S06)."""
        self._write(
            "INSERT INTO outbox (session_id, draft_id, outbox_id, body) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (session_id, draft_id) DO NOTHING",
            item.draft_id,
            item.outbox_id,
            _j(item),
        )
        row = self._one(
            "SELECT body FROM outbox WHERE session_id = %s AND draft_id = %s", item.draft_id
        )
        return OutboxItem.model_validate(row[0]) if row else item

    def set_run(self, case_id: str, status: RunStatus, detail: str = "") -> None:
        self._write(
            "INSERT INTO runs (session_id, case_id, status, detail) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (session_id, case_id)"
            " DO UPDATE SET status = EXCLUDED.status, detail = EXCLUDED.detail",
            case_id,
            status,
            detail,
        )

    def set_relevant_notice(self, pass_id: str, notice_id: str) -> None:
        self._write(
            "INSERT INTO pass_state (session_id, pass_id, relevant_notice_id) VALUES (%s, %s, %s)"
            " ON CONFLICT (session_id, pass_id)"
            " DO UPDATE SET relevant_notice_id = EXCLUDED.relevant_notice_id",
            pass_id,
            notice_id,
        )

    def mark_seen(self, pass_id: str, notice_hash: str, case_id: str) -> None:
        self._write(
            "INSERT INTO notice_dedup (session_id, pass_id, notice_hash, case_id)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (session_id, pass_id, notice_hash)"
            " DO UPDATE SET case_id = EXCLUDED.case_id",
            pass_id,
            notice_hash,
            case_id,
        )

    # --- 읽기 도우미 ---
    def latest_case_for_pass(self, pass_id: str, exclude: str | None = None) -> Case | None:
        row = self._one(
            "SELECT body FROM cases WHERE session_id = %s AND pass_id = %s"
            " AND case_id IS DISTINCT FROM %s ORDER BY created_at DESC, seq DESC LIMIT 1",
            pass_id,
            exclude,
        )
        return Case.model_validate(row[0]) if row else None

    def successor_case(self, case_id: str) -> Case | None:
        row = self._one(
            "SELECT body FROM cases WHERE session_id = %s AND supersedes_case_id = %s"
            " ORDER BY seq LIMIT 1",
            case_id,
        )
        return Case.model_validate(row[0]) if row else None

    def successor_draft(self, draft_id: str) -> Draft | None:
        row = self._one(
            "SELECT body FROM drafts WHERE session_id = %s AND supersedes_draft_id = %s"
            " ORDER BY seq LIMIT 1",
            draft_id,
        )
        return Draft.model_validate(row[0]) if row else None

    def is_latest_relevant(self, pass_id: str, notice_id: str) -> bool:
        """이 공지가 지금 기준 공지보다 나중에 접수됐거나 같은가."""
        row = self._one(
            "SELECT n.seq >= cur.seq FROM pass_state s, notices cur, notices n"
            " WHERE s.session_id = %s AND s.pass_id = %s"
            " AND cur.session_id = s.session_id AND cur.notice_id = s.relevant_notice_id"
            " AND n.session_id = s.session_id AND n.notice_id = %s",
            pass_id,
            notice_id,
        )
        return row is None or bool(row[0])

    def case_for_notice(self, pass_id: str, notice_id: str) -> Case | None:
        row = self._one(
            "SELECT body FROM cases WHERE session_id = %s AND pass_id = %s AND notice_id = %s"
            " ORDER BY seq LIMIT 1",
            pass_id,
            notice_id,
        )
        return Case.model_validate(row[0]) if row else None

    def prior_notice_case_id(
        self, pass_id: str, target: str, current: str | None = None
    ) -> str | None:
        """정정 대상 공지가 같은 이용권에 먼저 접수됐으면 그 사건 ID (S03 상태 전이)."""
        if current is None:
            row = self._one(
                "SELECT case_id FROM notices"
                " WHERE session_id = %s AND notice_id = %s AND pass_id = %s",
                target,
                pass_id,
            )
            return row[0] if row and row[0] else None
        row = self._one(
            "SELECT t.case_id FROM notices t"
            " JOIN notices c ON c.session_id = t.session_id"
            " WHERE t.session_id = %s AND t.notice_id = %s AND c.notice_id = %s"
            " AND t.pass_id = %s AND c.pass_id = %s AND t.seq < c.seq",
            target,
            current,
            pass_id,
            pass_id,
        )
        return row[0] if row and row[0] else None

    def running_for_pass(self, pass_id: str) -> bool:
        row = self._one(
            "SELECT EXISTS (SELECT 1 FROM runs"
            " WHERE session_id = %s AND pass_id = %s AND status = 'running')",
            pass_id,
        )
        return bool(row and row[0])

    # --- 쓰기 도우미 ---
    def accept_notice(self, notice: Notice, pass_id: str) -> str:
        """공지를 접수 순서(seq)와 함께 저장하고 처리 중 사건 ID를 만든다."""
        case_id = new_id("case")
        self._write(
            "INSERT INTO notices (session_id, notice_id, pass_id, case_id, body)"
            " VALUES (%s, %s, %s, %s, %s)",
            notice.notice_id,
            pass_id,
            case_id,
            _j(notice),
        )
        self._write(
            "INSERT INTO runs (session_id, case_id, pass_id, status, owner)"
            " VALUES (%s, %s, %s, 'running', %s)",
            case_id,
            pass_id,
            WORKER_ID,
        )
        return case_id

    def record(self, kind: RecordKind, message: str, case_id: str | None = None) -> None:
        r = Record(record_id=new_id("rec"), case_id=case_id, kind=kind, at=now(), message=message)
        self._write(
            "INSERT INTO records (session_id, record_id, case_id, body) VALUES (%s, %s, %s, %s)",
            r.record_id,
            r.case_id,
            _j(r),
        )

    def close(self) -> None:
        """이 프로세스의 객체만 닫는다. 데이터 삭제는 세션 등록부가 한다 (PgSessionRegistry)."""
        with self.lock._rlock:
            self.closed = True

    def emit(self, case_id: str, step: ProgressStep, detail: str = "") -> None:
        self._events[case_id].append(
            ProgressEvent(step=step, case_id=case_id, at=now(), detail=detail)
        )

    # --- 시드 ---
    def load_passes(self, folder: Path) -> int:
        """folder의 *.json 중 Pass 모양인 것만 읽는다 (공지 예제 등은 건너뜀)."""
        count = 0
        with self.lock:
            for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
                try:
                    p = Pass.model_validate(json.loads(path.read_text(encoding="utf-8")))
                except (ValidationError, json.JSONDecodeError):
                    continue
                self.save_pass(p)
                count += 1
        if count == 0:
            log.warning("이용권 데이터가 없습니다: %s", folder)
        return count

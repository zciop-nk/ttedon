"""메모리 저장소. 서버가 다시 켜지면 사라진다 (같은 메서드의 Postgres 구현은 pg_store.py).

모든 쓰기는 lock 안에서 한다 (승인 버튼 연속 클릭 S06).

저장소 밖(app/의 다른 모듈)은 아래 메서드로만 읽고 쓴다. 필드(dict)를 직접 만지지 않는다
(tests/test_store_interface.py가 검사). 꺼낸 객체를 고쳤으면 save_*로 다시 저장한다:
메모리에서는 같은 객체라 차이가 없지만 Postgres에서는 저장 호출이 있어야 반영된다.
"""

import json
import logging
import threading
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import ValidationError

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

KST = ZoneInfo("Asia/Seoul")
log = logging.getLogger(__name__)

RunStatus = Literal["running", "done", "error"]


def now() -> datetime:
    return datetime.now(KST)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class KeepWrites:
    """이 표시가 붙은 예외는 던지기 전에 쓴 것을 남긴다 (의도한 결과, 예: StaleDraft의 무효 처리).

    그 밖의 예외는 Postgres에서 lock 구간의 쓰기를 모두 되돌린다 (나경 QA 12/18).
    """


class VersionConflict(Exception):
    """저장된 version이 기대와 다름 (409). current = 지금 저장된 version."""

    def __init__(self, current: int) -> None:
        super().__init__(current)
        self.current = current


class SessionClosed(Exception):
    """세션이 지워져 저장소가 닫힘. 진행 중인 작업은 조용히 멈춘다."""


class InMemoryStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.closed = False  # 세션 삭제·만료 시 True (app/session.py)
        self.passes: dict[str, Pass] = {}
        self.notices: dict[str, Notice] = {}
        self.cases: dict[str, Case] = {}
        self.drafts: dict[str, Draft] = {}
        self.records: list[Record] = []
        self.outbox: dict[str, OutboxItem] = {}  # draft_id → 1건
        self.events: dict[str, list[ProgressEvent]] = defaultdict(list)
        self.runs: dict[str, tuple[RunStatus, str]] = {}  # case_id → (상태, 오류 이유)
        self.notice_seq: dict[str, int] = {}  # notice_id → 접수 순서
        self.notice_acceptance: dict[str, tuple[str, str]] = {}  # notice_id → (pass_id, case_id)
        self.relevant_notice: dict[str, str] = {}  # pass_id → 기준 공지 (종료·승계·정정)
        self.run_pass: dict[str, str] = {}  # case_id → pass_id (처리 중 확인용)
        self.seen_hashes: dict[tuple[str, str], str] = {}  # (pass_id, notice_hash) → case_id
        # v1.5 범용 문서 (차용·이름·알림 상태 등): (kind, doc_id) → (version, body). 넣은 순서 유지
        self.docs: dict[tuple[str, str], tuple[int, dict]] = {}

    # --- 읽기 ---
    def get_pass(self, pass_id: str) -> Pass | None:
        return self.passes.get(pass_id)

    def list_passes(self) -> list[Pass]:
        return list(self.passes.values())

    def get_notice(self, notice_id: str) -> Notice | None:
        return self.notices.get(notice_id)

    def get_case(self, case_id: str) -> Case | None:
        return self.cases.get(case_id)

    def get_draft(self, draft_id: str) -> Draft | None:
        return self.drafts.get(draft_id)

    def drafts_of(self, case: Case) -> list[Draft]:
        return [self.drafts[i] for i in case.draft_ids]

    def pending_drafts_for_pass(self, pass_id: str) -> list[Draft]:
        return [
            d
            for d in self.drafts.values()
            if d.status == DraftStatus.PENDING_APPROVAL and self.cases[d.case_id].pass_id == pass_id
        ]

    def list_records(self, case_id: str | None = None) -> list[Record]:
        return [r for r in self.records if case_id is None or r.case_id == case_id]

    def list_cases(self, pass_id: str | None = None) -> list[Case]:
        """판단이 끝난 사건. 최근 것이 먼저."""
        cases = [c for c in self.cases.values() if pass_id is None or c.pass_id == pass_id]
        order = {cid: i for i, cid in enumerate(self.cases)}
        return sorted(cases, key=lambda c: (c.created_at, order[c.case_id]), reverse=True)

    # --- v1.5 범용 문서 ---
    def get_doc(self, kind: str, doc_id: str) -> tuple[int, dict] | None:
        """(version, body). 없으면 None."""
        hit = self.docs.get((kind, doc_id))
        return (hit[0], dict(hit[1])) if hit else None

    def list_docs(self, kind: str) -> list[tuple[str, int, dict]]:
        """(doc_id, version, body), 넣은 순서."""
        return [(i, v, dict(b)) for (k, i), (v, b) in self.docs.items() if k == kind]

    def put_doc(
        self, kind: str, doc_id: str, body: dict, expected_version: int | None = None
    ) -> int:
        """저장하고 새 version을 돌려준다. expected_version이 다르면 VersionConflict.

        expected_version=None은 버전을 보지 않는다(서버 내부 갱신). 0은 '아직 없어야 함'.
        """
        cur = self.docs.get((kind, doc_id))
        version = cur[0] if cur else 0
        if expected_version is not None and expected_version != version:
            raise VersionConflict(version)
        if self.closed:
            return version
        self.docs[(kind, doc_id)] = (version + 1, dict(body))
        return version + 1

    def delete_doc(self, kind: str, doc_id: str) -> bool:
        """문서 하나를 지운다 (기억 삭제 등 즉시 제외). 지웠으면 True."""
        with self.lock:
            if self.closed:
                return False
            return self.docs.pop((kind, doc_id), None) is not None

    def merge_into(self, other: "InMemoryStore") -> None:
        """게스트 세션 데이터를 로그인한 사용자의 기준 세션으로 승계한다.

        다른 사용자의 데이터를 덮지 않는다. 같은 이용권·문서가 양쪽에 있고 버전이 같으면
        이미 있던 기준 세션(계정) 쪽을 남긴다.
        """
        with other.lock, self.lock:
            for pid, p in self.passes.items():
                cur = other.passes.get(pid)
                if cur is None or p.contract.version > cur.contract.version:
                    other.passes[pid] = p
            for (kind, doc_id), (version, body) in self.docs.items():
                cur = other.docs.get((kind, doc_id))
                if cur is None or version > cur[0]:
                    other.docs[(kind, doc_id)] = (version, dict(body))
            for nid, n in self.notices.items():
                if nid not in other.notices:
                    other.notices[nid] = n
                    other.notice_seq[nid] = len(other.notice_seq)
            for key, cid in self.seen_hashes.items():
                other.seen_hashes.setdefault(key, cid)
            for pid, nid in self.relevant_notice.items():
                other.relevant_notice.setdefault(pid, nid)
            for cid, c in self.cases.items():
                other.cases.setdefault(cid, c)
            for did, d in self.drafts.items():
                other.drafts.setdefault(did, d)
            for did, item in self.outbox.items():
                other.outbox.setdefault(did, item)
            known = {r.record_id for r in other.records}
            for r in self.records:
                if r.record_id not in known:
                    other.records.append(r)
            for cid, (status, detail) in self.runs.items():
                if cid not in other.runs and status != "running":
                    other.runs[cid] = (status, detail)
                    if pid := self.run_pass.get(cid):
                        other.run_pass[cid] = pid

    def list_outbox(self) -> list[OutboxItem]:
        return list(self.outbox.values())

    def events_of(self, case_id: str) -> list[ProgressEvent]:
        return list(self.events.get(case_id, []))

    def run_status(self, case_id: str) -> tuple[RunStatus, str] | None:
        return self.runs.get(case_id)

    def relevant_notice_of(self, pass_id: str) -> str | None:
        return self.relevant_notice.get(pass_id)

    def seen_case(self, pass_id: str, notice_hash: str) -> str | None:
        """같은 내용의 공지를 이 이용권에서 이미 처리했으면 그 사건 ID (S02)."""
        return self.seen_hashes.get((pass_id, notice_hash))

    # --- 쓰기 (lock 안에서) ---
    # 닫힌(삭제·만료된) 세션에는 쓰지 않는다 — Postgres 저장소 _write와 같은 규칙 (AUTH-06)
    def save_pass(self, p: Pass) -> None:
        if self.closed:
            return
        self.passes[p.pass_id] = p

    def save_case(self, case: Case) -> None:
        if self.closed:
            return
        self.cases[case.case_id] = case

    def save_draft(self, d: Draft) -> None:
        if self.closed:
            return
        self.drafts[d.draft_id] = d

    def add_outbox(self, item: OutboxItem) -> OutboxItem:
        """요청서 1건당 발송함 1건. 이미 있으면 기존 것을 돌려준다 (동시 승인 S06)."""
        if self.closed:
            return item
        return self.outbox.setdefault(item.draft_id, item)

    def set_run(self, case_id: str, status: RunStatus, detail: str = "") -> None:
        if self.closed:
            return
        self.runs[case_id] = (status, detail)

    def set_relevant_notice(self, pass_id: str, notice_id: str) -> None:
        if self.closed:
            return
        self.relevant_notice[pass_id] = notice_id

    def mark_seen(self, pass_id: str, notice_hash: str, case_id: str) -> None:
        if self.closed:
            return
        self.seen_hashes[(pass_id, notice_hash)] = case_id

    # --- 읽기 도우미 ---
    def latest_case_for_pass(self, pass_id: str, exclude: str | None = None) -> Case | None:
        # 같은 시각(Windows 시계 해상도 등)이면 나중에 저장한 사건이 최신 (Postgres seq와 같은 규칙)
        order = {cid: i for i, cid in enumerate(self.cases)}
        cases = [c for c in self.cases.values() if c.pass_id == pass_id and c.case_id != exclude]
        return max(cases, key=lambda c: (c.created_at, order[c.case_id]), default=None)

    def successor_case(self, case_id: str) -> Case | None:
        return next((c for c in self.cases.values() if c.supersedes_case_id == case_id), None)

    def successor_draft(self, draft_id: str) -> Draft | None:
        return next((d for d in self.drafts.values() if d.supersedes_draft_id == draft_id), None)

    def is_latest_relevant(self, pass_id: str, notice_id: str) -> bool:
        """이 공지가 지금 기준 공지보다 나중에 접수됐거나 같은가."""
        cur = self.relevant_notice.get(pass_id)
        return cur is None or self.notice_seq[notice_id] >= self.notice_seq[cur]

    def case_for_notice(self, pass_id: str, notice_id: str) -> Case | None:
        return next(
            (c for c in self.cases.values() if c.pass_id == pass_id and c.notice_id == notice_id),
            None,
        )

    def prior_notice_case_id(
        self, pass_id: str, target: str, current: str | None = None
    ) -> str | None:
        """정정 대상 공지가 같은 이용권에 먼저 접수됐으면 그 사건 ID (S03 상태 전이).

        원본 그래프가 아직 사건을 저장하기 전에 정정이 들어와도 접수 기록에서 찾는다.
        current를 주면 그 공지보다 먼저 접수된 경우만 (같은 이용권·역순 연결 금지).
        """
        accepted = self.notice_acceptance.get(target)
        if accepted is None or accepted[0] != pass_id:
            return None
        if current is not None:
            cur = self.notice_acceptance.get(current)
            if cur is None or cur[0] != pass_id:
                return None
            if self.notice_seq[target] >= self.notice_seq[current]:
                return None
        return accepted[1]

    def running_for_pass(self, pass_id: str) -> bool:
        return any(
            st == "running" and self.run_pass.get(cid) == pass_id
            for cid, (st, _) in self.runs.items()
        )

    # --- 쓰기 도우미 ---
    def accept_notice(self, notice: Notice, pass_id: str) -> str:
        """공지를 접수 순서와 함께 저장하고 처리 중 사건 ID를 만든다."""
        self.notices[notice.notice_id] = notice
        self.notice_seq[notice.notice_id] = len(self.notice_seq)
        case_id = new_id("case")
        self.runs[case_id] = ("running", "")
        self.run_pass[case_id] = pass_id
        self.notice_acceptance[notice.notice_id] = (pass_id, case_id)
        return case_id

    def record(self, kind: RecordKind, message: str, case_id: str | None = None) -> None:
        if self.closed:
            return
        self.records.append(
            Record(record_id=new_id("rec"), case_id=case_id, kind=kind, at=now(), message=message)
        )

    def close(self) -> None:
        with self.lock:
            self.closed = True

    def emit(self, case_id: str, step: ProgressStep, detail: str = "") -> None:
        if self.closed:
            return
        self.events[case_id].append(
            ProgressEvent(step=step, case_id=case_id, at=now(), detail=detail)
        )

    # --- 시드 ---
    def load_passes(self, folder: Path) -> int:
        """folder의 *.json 중 Pass 모양인 것만 읽는다 (공지 예제 등은 건너뜀)."""
        count = 0
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                p = Pass.model_validate(json.loads(path.read_text(encoding="utf-8")))
            except (ValidationError, json.JSONDecodeError):
                continue
            self.passes[p.pass_id] = p
            count += 1
        if count == 0:
            log.warning("이용권 데이터가 없습니다: %s", folder)
        return count

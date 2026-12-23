"""F01-07 휴회·연장 — 상태와 기간 이력을 남긴다.

예전처럼 만료일(`contract.expires_on`)만 미는 대신, 휴회·연장 기록을 `pass_pause` 문서로
저장하고 같은 lock 안에서 만료일을 갱신한다(계약 version +1). 상태는 저장하지 않고
오늘 날짜로 계산한다: scheduled(예정) · active(휴회 중) · ended(끝남) · canceled(중도 종료).

- 휴회(pause): [starts_on, ends_on] 기간(양끝 포함) 동안 기간이 흐르지 않는다.
  그 날수만큼 만료일을 뒤로 민다. 겹치는 휴회는 409(pause_overlap).
- 연장(extension): 이용 기간을 `days`만큼 늘린다.
- 휴회를 예정일 전에 끝내면(early end) 남은 날수만큼 만료일을 되돌린다.
- 시작 전인 휴회를 취소하면 미룬 날수를 모두 되돌린다.
- 중도 종료한 휴회도 실제로 쉰 날은 남는다: 그 기간과 겹치는 휴회는 다시 기록할 수 없다.

외부 발송·결제·유료 API 호출은 없다. 저장소 밖에서는 store의 doc 메서드만 쓴다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.approval.store import new_id, now
from app.v15.common import as_date

PASS_PAUSE = "pass_pause"  # doc_id = pause_id
MAX_DAYS = 365

PAUSE_RULE = (
    "휴회 기간에는 이용 기간이 흐르지 않아요. 휴회·연장 기록을 남기면 "
    "그 날수만큼 만료일을 뒤로 미루고, 기록은 이력으로 그대로 남아요."
)


class PauseError(Exception):
    """의도한 거절 (HTTP 코드 + code + detail + extra)."""

    def __init__(
        self, status: int, code: str, detail: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


class PauseIn(BaseModel):
    """휴회·연장 기록 입력. 휴회는 days 또는 ends_on, 연장은 days가 필요하다."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["pause", "extension"] = "pause"
    starts_on: date | None = None
    ends_on: date | None = None
    days: int | None = Field(default=None, ge=1, le=MAX_DAYS)
    note: str = Field(default="", max_length=200)
    expected_version: int | None = Field(default=None, ge=0)


class PauseEndIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ended_on: date | None = None
    note: str = Field(default="", max_length=200)


def _iso(dt=None) -> str:
    return (dt or now()).isoformat()


def _as_date_or_today(value: date | None, today: date) -> date:
    return as_date(value) or today


def _status_of(row: dict[str, Any], today: date) -> str:
    if row.get("canceled_at"):
        return "canceled"
    if row.get("kind") == "extension":
        return "applied"
    start = as_date(row.get("starts_on"))
    end = as_date(row.get("ends_on"))
    if start is None or end is None:
        return "ended"
    if today < start:
        return "scheduled"
    if today <= end:
        return "active"
    return "ended"


STATUS_LABEL = {
    "scheduled": "휴회 예정",
    "active": "휴회 중",
    "ended": "휴회 끝남",
    "canceled": "중도 종료",
    "applied": "연장 적용됨",
}

KIND_LABEL = {"pause": "휴회", "extension": "연장"}


def _credited_days(row: dict[str, Any]) -> int:
    """만료일을 실제로 민 날수(중도 종료·취소로 되돌린 날은 뺀다)."""
    return max(int(row.get("days") or 0) - int(row.get("returned_days") or 0), 0)


def _view(row: dict[str, Any], today: date) -> dict[str, Any]:
    status = _status_of(row, today)
    start = as_date(row.get("starts_on"))
    end = as_date(row.get("ends_on"))
    return {
        "pause_id": row["pause_id"],
        "pass_id": row.get("pass_id"),
        "kind": row.get("kind"),
        "kind_label": KIND_LABEL.get(str(row.get("kind")), "휴회"),
        "status": status,
        "status_label": (
            "예정 취소됨"
            if status == "canceled" and not row.get("ended_on")
            else STATUS_LABEL.get(status, status)
        ),
        "starts_on": start.isoformat() if start else None,
        "ends_on": end.isoformat() if end else None,
        "days": int(row.get("days") or 0),
        "expires_on_before": row.get("expires_on_before"),
        "expires_on_after": row.get("expires_on_after"),
        "note": row.get("note") or "",
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "ended_on": row.get("ended_on"),
        "canceled_at": row.get("canceled_at"),
        "returned_days": int(row.get("returned_days") or 0),
    }


def _rows(store, pass_id: str) -> list[dict[str, Any]]:
    rows = [body for _id, _v, body in store.list_docs(PASS_PAUSE) if body.get("pass_id") == pass_id]
    rows.sort(key=lambda r: (str(r.get("starts_on") or ""), str(r.get("created_at") or "")))
    return rows


def pause_state(store, pass_id: str, *, as_of: date | None = None) -> dict[str, Any]:
    """오늘 기준 휴회 상태와 전체 이력. 저장된 값을 믿지 않고 매번 날짜로 계산한다."""
    today = as_date(as_of) or now().date()
    rows = _rows(store, pass_id)
    views = [_view(r, today) for r in rows]
    active = next((v for v in views if v["status"] == "active"), None)
    scheduled = [v for v in views if v["status"] == "scheduled"]
    history = sorted(
        views,
        key=lambda v: (str(v.get("starts_on") or ""), str(v.get("created_at") or "")),
        reverse=True,
    )
    p = store.get_pass(pass_id)
    expires_on = p.contract.expires_on if p is not None else None
    return {
        "pass_id": pass_id,
        "as_of": today.isoformat(),
        "paused": active is not None,
        "current": active,
        "scheduled": scheduled,
        "history": history,
        "count": len(views),
        "pause_days_total": sum(_credited_days(r) for r in rows if r.get("kind") == "pause"),
        "extension_days_total": sum(v["days"] for v in views if v["kind"] == "extension"),
        "expires_on": expires_on.isoformat() if expires_on else None,
        "rule": PAUSE_RULE,
    }


def _fail_stale(cur_version: int, p) -> PauseError:
    return PauseError(
        409,
        "stale",
        "이용권이 그새 바뀌었어요. 최신 내용을 확인해 주세요",
        {"current_version": cur_version, "latest": p.model_dump(mode="json")},
    )


def _overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    return not (a_end < b_start or a_start > b_end)


def create_pause(
    store,
    pass_id: str,
    body: PauseIn,
    *,
    as_of: date | None = None,
    at=None,
) -> dict[str, Any]:
    """휴회·연장 기록을 저장하고 같은 lock 안에서 만료일을 갱신한다."""
    today = as_date(as_of) or now().date()
    stamp = at or now()
    with store.lock:
        p = store.get_pass(pass_id)
        if p is None:
            raise PauseError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        if body.expected_version is not None and body.expected_version != p.contract.version:
            raise _fail_stale(p.contract.version, p)
        if p.contract.expires_on is None:
            raise PauseError(
                422,
                "expires_on_required",
                "만료일이 적혀 있어야 휴회·연장을 기록할 수 있어요. "
                "이용권 정보에서 만료일을 먼저 적어 주세요",
            )
        before = p.contract.expires_on
        start = _as_date_or_today(body.starts_on, today)
        if body.kind == "pause":
            if body.days is None and body.ends_on is None:
                raise PauseError(422, "period_required", "휴회 기간(days 또는 ends_on)이 필요해요")
            end = body.ends_on or (start + timedelta(days=int(body.days or 1) - 1))
            if end < start:
                raise PauseError(
                    422, "invalid_period", "휴회 끝나는 날은 시작일보다 먼저일 수 없어요"
                )
            days = (end - start).days + 1
            if body.days is not None and body.days != days:
                raise PauseError(
                    422,
                    "period_mismatch",
                    f"적어 주신 기간({body.days}일)과 날짜({days}일)가 달라요",
                    {"days": days},
                )
            if days < 1 or days > MAX_DAYS:
                raise PauseError(
                    422, "invalid_period", f"휴회 기간은 1~{MAX_DAYS}일까지 적을 수 있어요"
                )
            if start > before:
                raise PauseError(
                    422,
                    "pause_after_expiry",
                    f"이 이용권은 {before.isoformat()}에 끝나요. 그 뒤에 시작하는 휴회는 "
                    "기록할 수 없어요",
                    {"expires_on": before.isoformat()},
                )
            for row in _rows(store, pass_id):
                if row.get("kind") != "pause" or _credited_days(row) == 0:
                    continue  # 시작 전에 취소한 휴회는 쉰 날이 없다
                o_start = as_date(row.get("starts_on"))
                o_end = as_date(row.get("ended_on") or row.get("ends_on"))
                if o_start and o_end and _overlaps(start, end, o_start, o_end):
                    raise PauseError(
                        409,
                        "pause_overlap",
                        f"이미 기록된 휴회({o_start.isoformat()}~{o_end.isoformat()})와 겹쳐요",
                        {"pause_id": row.get("pause_id")},
                    )
        else:  # extension
            if body.days is None:
                raise PauseError(422, "days_required", "연장할 날수(days)가 필요해요")
            days = int(body.days)
            start = before + timedelta(days=1)
            end = before + timedelta(days=days)
        if days < 1 or days > MAX_DAYS:
            raise PauseError(
                422, "invalid_period", f"휴회·연장 기간은 1~{MAX_DAYS}일까지 적을 수 있어요"
            )
        after = before + timedelta(days=days)
        pause_id = new_id("pause")
        row = {
            "pause_id": pause_id,
            "pass_id": pass_id,
            "kind": body.kind,
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "days": days,
            "expires_on_before": before.isoformat(),
            "expires_on_after": after.isoformat(),
            "note": (body.note or "").strip(),
            "created_at": _iso(stamp),
            "updated_at": _iso(stamp),
            "ended_on": None,
            "canceled_at": None,
            "returned_days": 0,
        }
        merged = p.model_dump()
        merged["contract"]["expires_on"] = after
        merged["contract"]["version"] = p.contract.version + 1
        from app.schemas import Pass

        new_pass = Pass.model_validate(merged)
        store.put_doc(PASS_PAUSE, pause_id, row)
        store.save_pass(new_pass)
        return {
            "pause": _view(row, today),
            "pass": new_pass.model_dump(mode="json"),
            "state": pause_state(store, pass_id, as_of=today),
        }


def end_pause(
    store,
    pass_id: str,
    pause_id: str,
    *,
    ended_on: date | None = None,
    note: str = "",
    as_of: date | None = None,
    at=None,
) -> dict[str, Any]:
    """진행 중인 휴회를 끝내거나 예정된 휴회를 취소한다. 쉬지 않은 날만큼 만료일을 되돌린다."""
    today = as_date(as_of) or now().date()
    stamp = at or now()
    with store.lock:
        p = store.get_pass(pass_id)
        if p is None:
            raise PauseError(404, "pass_not_found", f"이용권 없음: {pass_id}")
        hit = store.get_doc(PASS_PAUSE, pause_id)
        if hit is None or hit[1].get("pass_id") != pass_id:
            raise PauseError(404, "pause_not_found", f"휴회 기록 없음: {pause_id}")
        row = dict(hit[1])
        if row.get("kind") != "pause":
            raise PauseError(422, "not_pause", "연장 기록은 중도 종료할 수 없어요")
        status = _status_of(row, today)
        if status in ("ended", "canceled"):
            raise PauseError(409, "pause_not_active", "이미 끝난 휴회예요")
        start = as_date(row.get("starts_on"))
        end = as_date(row.get("ends_on"))
        assert start is not None and end is not None
        if status == "scheduled":  # 시작도 안 했으니 전부 되돌린다
            stop = None
            returned = int(row.get("days") or 0)
        else:
            stop = as_date(ended_on) or today
            if stop < start:
                raise PauseError(
                    422, "invalid_ended_on", "끝낸 날은 휴회 시작일보다 먼저일 수 없어요"
                )
            stop = min(stop, end)
            returned = (end - stop).days
        cur_exp = p.contract.expires_on
        if cur_exp is None:
            raise PauseError(422, "expires_on_required", "만료일이 없는 이용권이에요")
        after = cur_exp - timedelta(days=returned)
        merged = p.model_dump()
        merged["contract"]["expires_on"] = after
        merged["contract"]["version"] = p.contract.version + 1
        from app.schemas import Pass

        new_pass = Pass.model_validate(merged)
        row.update(
            ended_on=stop.isoformat() if stop else None,
            canceled_at=_iso(stamp),
            returned_days=returned,
            expires_on_after=after.isoformat(),
            note=(note or row.get("note") or "").strip(),
            updated_at=_iso(stamp),
        )
        store.put_doc(PASS_PAUSE, pause_id, row)
        store.save_pass(new_pass)
        return {
            "pause": _view(row, today),
            "pass": new_pass.model_dump(mode="json"),
            "state": pause_state(store, pass_id, as_of=today),
        }


def list_pauses(store, pass_id: str, *, as_of: date | None = None) -> dict[str, Any]:
    return pause_state(store, pass_id, as_of=as_of)


__all__ = [
    "KIND_LABEL",
    "MAX_DAYS",
    "PASS_PAUSE",
    "PAUSE_RULE",
    "STATUS_LABEL",
    "PauseEndIn",
    "PauseError",
    "PauseIn",
    "create_pause",
    "end_pause",
    "list_pauses",
    "pause_state",
]

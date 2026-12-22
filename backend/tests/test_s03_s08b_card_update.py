"""S03 · S08-B-new: 정정·새 사실은 새 카드를 만들지 않고 기존 카드를 갱신한다.

- 정책 유지: 정정 우선, 오래된 승인 무효(409 stale · 발송 0), 중복 발송 금지, 접수 순서 보호.
- 상태 전이: 목록(GET /api/cases)에서 기존 카드 한 장에 최신 내용을 담고 latest_case_id로
  최신 개정 사건을 가리킨다. 목록의 카드 행이 바뀌므로 action_card_update 1 · action_card 0.
- 원본 공지가 아직 처리 중이어도 같은 이용권의 정정은 접수 기록으로 연결된다 (in-flight).
"""

import asyncio
from datetime import datetime

from app.approval.store import InMemoryStore, now
from app.graph import notice_graph
from app.main import app
from app.schemas import Resolution, ResolutionKind, Route
from tests.test_flow import CLOSURE, CORRECTION, drafts, notice

WINDOW = "A필라테스 연남점: 환급 신청 접수 창구가 변경되었습니다."


def _snapshot(client):
    cases = {x["case_id"]: x for x in client.get("/api/cases").json()}
    draft_ids = set()
    for case_id in cases:
        draft_ids |= {d["draft_id"] for d in client.get(f"/api/cases/{case_id}/drafts").json()}
    outbox = {x["outbox_id"] for x in client.get("/api/outbox").json()}
    return {"cases": cases, "drafts": draft_ids, "outbox": outbox}


def _effects(before, after):
    new = [row for key, row in after["cases"].items() if key not in before["cases"]]
    updated = sum(
        1
        for key, row in before["cases"].items()
        if row.get("decision") == "ACTION" and after["cases"].get(key) != row
    )
    return {
        "action_card": sum(row.get("decision") == "ACTION" for row in new),
        "hold_card": sum(row.get("decision") == "HOLD" for row in new),
        "action_card_update": updated,
        "artifact": len(after["drafts"] - before["drafts"]),
        "outbox": len(after["outbox"] - before["outbox"]),
    }


def test_s03_correction_updates_existing_card_and_keeps_stale_approval_blocked(client):
    first = notice(client, body=CLOSURE)
    old = drafts(client, first["case_id"])["business"]
    before = _snapshot(client)
    fix = notice(client, body=CORRECTION, corrects_notice_id=first["notice_id"])["case"]
    after = _snapshot(client)

    assert fix["decision"] == "ACTION"
    assert fix["supersedes_case_id"] == first["case_id"]
    assert fix["routes"] == ["successor"]
    # 기존 카드 한 장이 갱신된다 (새 ACTION 카드 0 · 기존 카드 행 변경 1 · 새 초안 노출 0)
    assert _effects(before, after) == {
        "action_card": 0,
        "hold_card": 0,
        "action_card_update": 1,
        "artifact": 0,
        "outbox": 0,
    }
    listed = {c["case_id"]: c for c in client.get("/api/cases").json()}
    assert set(listed) == {first["case_id"]}
    card = listed[first["case_id"]]
    assert card["summary"] == fix["summary"] and card["routes"] == ["successor"]
    assert card["latest_case_id"] == fix["case_id"]
    # 원본 사건의 대기 요청서는 모두 무효, 발송함 0
    old_rows = client.get(f"/api/cases/{first['case_id']}/drafts").json()
    assert old_rows and all(d["status"] == "invalidated" for d in old_rows)
    assert client.get("/api/outbox").json() == []
    # 옛 승인은 409 stale, 이 확인만으로 카드·기록이 바뀌지 않는다
    before_stale = _snapshot(client)
    r = client.post(f"/api/drafts/{old['draft_id']}/approve")
    assert r.status_code == 409 and r.json()["error"] == "stale"
    assert r.json()["new_case_id"] == fix["case_id"]
    assert _effects(before_stale, _snapshot(client)) == {
        "action_card": 0,
        "hold_card": 0,
        "action_card_update": 0,
        "artifact": 0,
        "outbox": 0,
    }
    # 새 요청서는 새 토큰으로 승인된다 (발송함 정확히 1건 · 중복 발송 금지)
    new_draft = drafts(client, fix["case_id"])["successor"]
    assert client.post(f"/api/drafts/{new_draft['draft_id']}/approve").status_code == 200
    assert [o["draft_id"] for o in client.get("/api/outbox").json()] == [new_draft["draft_id"]]
    assert client.post(f"/api/drafts/{new_draft['draft_id']}/approve").status_code == 200
    assert len(client.get("/api/outbox").json()) == 1


def test_s08b_new_refund_window_updates_existing_closure_card(client):
    first = notice(client, body=CLOSURE)
    store = app.state.store
    p = store.passes["pass-a"]
    store.passes["pass-a"] = p.model_copy(
        update={
            "resolutions": [
                *p.resolutions,
                Resolution(
                    kind=ResolutionKind.INSTALLMENT_STOPPED,
                    route=Route.CARD_COMPANY,
                    recorded_at=datetime.now(notice_graph.KST),
                ),
            ]
        }
    )
    before = _snapshot(client)
    upd = notice(client, body=WINDOW, channel="group_chat")["case"]
    after = _snapshot(client)

    assert upd["decision"] == "ACTION" and upd["reasons"] == ["closure_with_remaining"]
    assert upd["routes"] == ["business"] and upd["draft_ids"] == []
    assert upd["supersedes_case_id"] == first["case_id"]
    assert _effects(before, after) == {
        "action_card": 0,
        "hold_card": 0,
        "action_card_update": 1,
        "artifact": 0,
        "outbox": 0,
    }
    listed = {c["case_id"]: c for c in client.get("/api/cases").json()}
    assert set(listed) == {first["case_id"]}
    card = listed[first["case_id"]]
    assert card["summary"] == upd["summary"] and card["routes"] == ["business"]
    assert card["latest_case_id"] == upd["case_id"]
    # 같은 접수 안내를 다시 받으면 중복으로 조용히 지나간다 (새 카드 0)
    again = notice(client, body=WINDOW, channel="group_chat")["case"]
    assert again["decision"] == "SILENT" and again["reasons"] == ["duplicate_notice"]
    action_ids = [
        c["case_id"] for c in client.get("/api/cases").json() if c["decision"] == "ACTION"
    ]
    assert action_ids == [first["case_id"]]


def test_s03_inflight_correction_links_accepted_original_before_its_graph_finishes():
    """원본이 접수만 되고 사건 저장 전이어도 같은 이용권 정정이 먼저 처리되면 연결된다."""
    store = InMemoryStore()
    assert store.load_passes(__import__("pathlib").Path(__file__).with_name("fixtures"))
    original_body = "안녕하세요 A필라테스 연남점입니다. 사정으로 12월 15일부로 운영을 종료합니다."
    correction_body = "연남점은 폐업하지 않습니다. 정상 운영합니다."
    from app.schemas import Notice

    def _n(nid: str, body: str, target: str | None = None) -> Notice:
        return Notice(
            notice_id=nid,
            body=body,
            channel="manual",
            received_at=now(),
            business_id="biz-a-yeonnam",
            branch_text="연남점",
            corrects_notice_id=target,
        )

    original = _n("notice-original", original_body)
    correction = _n("notice-correction", correction_body, original.notice_id)
    first_case_id = store.accept_notice(original, "pass-a")
    second_case_id = store.accept_notice(correction, "pass-a")
    # 다른 이용권·역순 연결은 막는다
    assert store.prior_notice_case_id("pass-b", original.notice_id) is None
    assert store.prior_notice_case_id("pass-a", correction.notice_id, original.notice_id) is None
    assert store.prior_notice_case_id("pass-a", original.notice_id, correction.notice_id) == (
        first_case_id
    )

    async def scenario():
        # 정정 그래프가 먼저, 원본 그래프가 나중에 끝난다
        await notice_graph.run(store, second_case_id, correction.notice_id, "pass-a", 0)
        await notice_graph.run(store, first_case_id, original.notice_id, "pass-a", 0)

    asyncio.run(scenario())
    corrected = store.get_case(second_case_id)
    original_case = store.get_case(first_case_id)
    assert corrected is not None and original_case is not None
    assert corrected.decision == "HOLD" and "correction_received" in corrected.reasons
    assert corrected.supersedes_case_id == first_case_id and corrected.card_update is True
    assert original_case.decision == "SILENT"
    assert original_case.reasons[0].value == "newer_notice_exists"
    assert store.relevant_notice_of("pass-a") == correction.notice_id
    assert not store.list_outbox() and not store.pending_drafts_for_pass("pass-a")
    # 목록에는 기존 카드(first_case_id) 한 장으로 합쳐 보인다
    from app.api.cases import _card_views

    views = _card_views(store.list_cases("pass-a"))
    assert [c.case_id for c in views] == [first_case_id]
    assert views[0].latest_case_id == second_case_id


def test_s03_inflight_links_survive_postgres_store(new_pg_store):
    """PG 저장소에서도 접수 기록(notices.pass_id·case_id)으로 진행 중 원본을 찾는다."""
    from app.schemas import Notice

    store = new_pg_store("s03-inflight-pg")
    original = Notice(
        notice_id="notice-original",
        body="영업 종료",
        channel="manual",
        received_at=now(),
        business_id="biz-a",
    )
    correction = Notice(
        notice_id="notice-correction",
        body="영업 종료 철회",
        channel="manual",
        received_at=now(),
        business_id="biz-a",
        corrects_notice_id=original.notice_id,
    )
    first_case = store.accept_notice(original, "pass-a")
    second_case = store.accept_notice(correction, "pass-a")
    assert store.prior_notice_case_id("pass-a", original.notice_id) == first_case
    assert store.prior_notice_case_id("pass-a", original.notice_id, correction.notice_id) == (
        first_case
    )
    assert store.prior_notice_case_id("pass-a", correction.notice_id, original.notice_id) is None
    assert store.prior_notice_case_id("pass-b", original.notice_id) is None
    assert second_case != first_case

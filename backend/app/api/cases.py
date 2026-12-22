"""사건 · 이용권 · 처리 기록 · 모의 발송함 조회."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from app.schemas import Case, Draft, OutboxItem, Pass, Record

from .deps import Store

router = APIRouter(prefix="/api", tags=["cases"])


@router.get("/passes", response_model=list[Pass])
def list_passes(store: Store) -> list[Pass]:
    return store.list_passes()


def _card_views(cases: list[Case]) -> list[Case]:
    """정정·새 사실로 갱신된 카드는 기존 카드 한 장으로 합쳐 보여 준다 (S03 · S08-B-new).

    저장된 사건은 감사·추적을 위해 모두 남기고, 목록 응답에서만 대체된 카드를 숨긴 뒤
    기존 카드(case_id)에 최신 개정 내용을 담아 돌려준다. 최신 개정 사건 자체는
    GET /api/cases/{id}로 그대로 읽고, 목록의 latest_case_id로 가리킨다.
    """
    by_id = {c.case_id: c for c in cases}
    latest: dict[str, Case] = {}
    for c in cases:  # store.list_cases는 최신이 먼저라 처음 만난 대체 사건이 최신
        if c.card_update and c.supersedes_case_id in by_id and c.supersedes_case_id not in latest:
            latest[c.supersedes_case_id] = c
    replaced = {c.case_id for c in latest.values()}
    out: list[Case] = []
    for c in cases:
        if c.case_id in replaced:
            continue
        cur, seen = c, {c.case_id}
        while cur.case_id in latest and latest[cur.case_id].case_id not in seen:
            cur = latest[cur.case_id]
            seen.add(cur.case_id)
        if cur is c:
            out.append(c)
            continue
        out.append(
            cur.model_copy(
                update={
                    "case_id": c.case_id,
                    "created_at": c.created_at,
                    "supersedes_case_id": c.supersedes_case_id,
                    "latest_case_id": cur.case_id,
                }
            )
        )
    return out


@router.get("/cases", response_model=list[Case])
def list_cases(store: Store, pass_id: str | None = None) -> list[Case]:
    """판단이 끝난 사건 목록 (최근 것이 먼저). 처리 중인 사건은 GET /api/cases/{id}가 202."""
    from app.p0b import preferences_ext

    cases = _card_views(store.list_cases(pass_id))
    return [preferences_ext.filter_case(store, c) for c in cases]


@router.get(
    "/cases/{case_id}",
    response_model=Case,
    responses={202: {"description": '처리 중 {"status": "running"}'}, 500: {}},
)
def get_case(case_id: str, store: Store):
    """처리 중이면 202 {"status":"running"}. 폴링은 2초마다, 200이 오면 멈춘다."""
    if (case := store.get_case(case_id)) is not None:
        # 03-10 추천 끄기: 설정이 꺼져 있으면 추천 문구만 숨긴다 (판단·경로는 그대로)
        from app.p0b import preferences_ext

        return preferences_ext.filter_case(store, case)
    status, detail = store.run_status(case_id) or (None, "")
    if status == "running":
        return JSONResponse({"status": "running", "case_id": case_id}, status_code=202)
    if status == "error":
        return JSONResponse({"status": "error", "detail": detail}, status_code=500)
    raise HTTPException(404, f"사건 없음: {case_id}")


@router.get("/cases/{case_id}/drafts", response_model=list[Draft])
def case_drafts(case_id: str, store: Store) -> list[Draft]:
    case = store.get_case(case_id)
    if case is None:
        raise HTTPException(404, f"사건 없음: {case_id}")
    return store.drafts_of(case)


@router.get("/cases/{case_id}/correction-impact")
def correction_impact(case_id: str, store: Store):
    """N06 정정 영향 범위: 이 사건이 대체한 이전 사건에서 무엇이 무효가 됐고 무엇이 그대로인지.

    무관한 사건(다른 이용권·다른 공지)은 건드리지 않았음을 함께 보여 준다. 읽기 전용.
    """
    case = store.get_case(case_id)
    if case is None:
        raise HTTPException(404, f"사건 없음: {case_id}")
    prev_id = case.supersedes_case_id
    prev = store.get_case(prev_id) if prev_id else None
    if prev is None:
        return {"case_id": case_id, "is_correction": False}
    old_drafts = store.drafts_of(prev)
    sent = {o.draft_id for o in store.list_outbox()}
    from app.passes.refund_check import get_check
    from app.tasks import lifecycle as lc

    goals = [
        {"goal_id": g["goal_id"], "plan_version": g["plan_version"], "status": g["status"]}
        for g in lc.list_goals(store)
        if prev_id in g.get("case_ids", [])
    ]
    old_check = get_check(store, prev_id)
    others = [
        c.case_id
        for c in store.list_cases()
        if c.case_id not in (case_id, prev_id) and c.pass_id == case.pass_id
    ]
    return {
        "case_id": case_id,
        "is_correction": True,
        "previous_case_id": prev_id,
        "decision": {"before": str(prev.decision.value), "after": str(case.decision.value)},
        "drafts": [
            {
                "draft_id": d.draft_id,
                "route": str(d.route.value),
                "status": str(d.status.value),
                "already_in_mock_outbox": d.draft_id in sent,
            }
            for d in old_drafts
        ],
        "goals_replanned": goals,
        "refund_check": None
        if old_check is None
        else {
            "status": str(old_check.status.value),
            "expected_refund_on": str(old_check.expected_refund_on),
        },
        "untouched_cases_same_pass": others,
    }


def claim_conflicts(claims: list[dict]) -> list[dict]:
    """대체되지 않은·분류된 주장만 비교. 공식끼리 다르면 보류, 미검증이 다르면 공식 유지."""
    live = [x for x in claims if not x["superseded"] and x["claim"]]
    verified = {x["claim"] for x in live if x["source_trust"] == "official"}
    unverified = {x["claim"] for x in live if x["source_trust"] != "official"}
    out = []
    if len(verified) > 1:
        out.append(
            {
                "kind": "official_vs_official",
                "claims": sorted(verified),
                "action": "공식 공지끼리 다름 — 판단을 보류하고 원문 확인",
            }
        )
    if verified and unverified - verified:
        out.append(
            {
                "kind": "unverified_differs",
                "claims": sorted(unverified - verified),
                "action": "미검증 주장이 공식과 다름 — 공식 기준 유지, 미검증은 근거로 쓰지 않음",
            }
        )
    if not verified and len(unverified) > 1:
        out.append(
            {
                "kind": "unverified_only",
                "claims": sorted(unverified),
                "action": "공식 공지 없이 주장이 엇갈림 — 공식 확인 전까지 보류",
            }
        )
    return out


@router.get("/passes/{pass_id}/source-claims")
def source_claims(pass_id: str, store: Store):
    """N07 출처별 주장 지도: 이 이용권에 들어온 공지들이 무엇을 주장하는지 출처 신뢰도별로.

    검증된 출처(official)와 미검증(sms·community)을 나누고, 서로 다른 주장이면 충돌로 표시한다.
    판단은 바꾸지 않는다(각 사건의 판단은 기존 정책 그대로, 공식 근거 없으면 HOLD).
    """
    if store.get_pass(pass_id) is None:
        raise HTTPException(404, f"이용권 없음: {pass_id}")
    superseded = {c.supersedes_case_id for c in store.list_cases(pass_id) if c.supersedes_case_id}
    claims = []
    for c in store.list_cases(pass_id):
        n = store.get_notice(c.notice_id)
        cls = getattr(c, "classification", None)
        claims.append(
            {
                "case_id": c.case_id,
                "notice_id": c.notice_id,
                "source_trust": str(n.source_trust.value) if n is not None else None,
                "claim": str(cls.notice_type.value) if cls is not None else None,
                "effective_on": str(cls.effective_on)
                if cls is not None and cls.effective_on
                else None,
                "decision": str(c.decision.value),
                "superseded": c.case_id in superseded,
                "received_at": n.received_at.isoformat() if n is not None else None,
            }
        )
    conflicts = claim_conflicts(claims)
    return {"pass_id": pass_id, "claims": claims, "conflicts": conflicts}


def _record_source_kind(store, record: Record) -> str | None:
    """이 기록이 나온 사건의 출처: manual(직접 입력) · replay(예제 재생) · internal(자동 점검)."""
    cid = record.case_id
    if not cid:
        return None
    if cid.startswith("loancase-"):
        hit = store.get_doc("loan_case", cid)
        meta = (hit[1].get("meta") or {}) if hit else {}
        if not meta:
            return None
        if meta.get("replay_id"):
            return "replay"
        return "manual" if meta.get("kind") == "message" else "internal"
    case = store.get_case(cid)
    if case is None:
        return None
    notice = store.get_notice(case.notice_id)
    if notice is None:
        return None
    return "manual" if str(notice.channel) == "manual" else "internal"


@router.get("/records", response_model=list[Record])
def records(store: Store, case_id: str | None = None):
    rows = store.list_records(case_id)
    return [r.model_copy(update={"source_kind": _record_source_kind(store, r)}) for r in rows]


@router.get("/outbox", response_model=list[OutboxItem])
def outbox(store: Store) -> list[OutboxItem]:
    return store.list_outbox()

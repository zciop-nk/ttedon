"""Execute the supported operation subset on the actual local #17 ASGI stub.

Reports observed API checks only; does not claim browser, DB, live-model or
complete 93-case acceptance. Unsupported operations stay explicitly blocked.

Loan-agreement fixtures run on the real loan routes (app/api/loans.py) through the
same in-process app and are compared with result_check.compare (see LOAN_SCOPE).
Still stub/policy level: deterministic policy, no live model, no UI.
"""
import argparse
import hashlib
import subprocess
import json
import os
import sys
import tempfile
from pathlib import Path

from fixture_pack import materialize

ROOT = Path(__file__).parent
CAPABILITIES = {
    "submit_notice", "approve", "reject", "clear_session_cookie", "set_session_cookie",
    "list_passes", "get_case", "switch_session", "advance_session_clock",
    "connect_sse", "reconnect_sse", "inject_budget_fault", "inspect_transport_calls",
    "invoke_with_owner", "submit_notice_background", "delete_session", "drain_background",
    "record_route_resolution", "inspect_sanitized_trace", "restart_service",
    # EXEC-04: 제품의 승인 유효기간 판정 시계(service.set_approval_clock)를 실제로 움직인다
    "advance_approval_clock",
    # UI-04: 세션 삭제(DELETE)가 아니라 마지막 사용 뒤 TTL 경과로 세션을 만료시킨다
    "expire_session",
    "browser_action",
}
# browser_action 어댑터 (UI-02·03·04·08, 1222): 화면 버튼이 보내는 것과 같은 요청을 같은 순서로
# 보내고, 화면 그림 대신 응답·저장소(outbox·요청서 상태·처리 기록)로 관측한다. 목록에 없는 동작은
# 계속 blocked다. 브라우저에서의 실제 클릭·화면 관측은 docs/pm/ui_safety_browser.py의 별도 증빙이다.
PASS_BROWSER_ACTIONS = {
    "edit_body": "본문 수정 → PUT /api/drafts/{draft_id} (새 요청서 버전)",
    "approve_draft": "승인 버튼 1회 → POST /api/drafts/{draft_id}/approve",
    "delete_session_confirm": "'내 데이터 초기화 → 데이터 삭제하기' → DELETE /api/session",
}
BROWSER_ACTION_ARGS = {
    "edit_body": {"action", "body"},
    "approve_draft": {"action"},
    "delete_session_confirm": {"action"},
}
LOAN_BROWSER_ACTIONS = {
    "save_preference": "화면의 말투 버튼 → PUT /api/loans/{id}/preference (화면이 들고 있는 version)",
}
# Loan-agreement fixtures run against the real loan routes (app/api/loans.py).
# Operations with no faithful route stay blocked: no replay-compare harness, no browser.
# submit_loan_message runs on POST /api/loans/{id}/messages (rule fact extraction, 1222).
LOAN_CAPABILITIES = {
    "submit_loan_message", "deadline_tick", "record_repayment", "confirm_repayment", "reverse_repayment",
    "counterparty_response", "change_preference", "approve", "reject", "browser_action",
    "add_agreement",
}
# Fixture args each loan operation can honour; any other arg blocks the case.
LOAN_OP_ARGS = {
    "submit_loan_message": {"body", "occurred_at", "corrects", "loan_id"},
    "add_agreement": {"loan_id", "counterparty_ref"},
    "deadline_tick": {"as_of"},
    "record_repayment": {"amount", "evidence_ref", "principal_applied", "interest_applied"},
    "confirm_repayment": {"actor_role", "target_hash", "target_version"},
    "reverse_repayment": {"repayment_id"},
    "counterparty_response": {"choice", "proposed_due_on"},
    "change_preference": {"tone", "goal", "version"},  # version → expected_version (UI-02)
    "browser_action": {"action", "tone", "goal", "version"},  # save_preference (UI-02)
    "approve": {"artifact_selector", "repeat"},
    "reject": {"artifact_selector"},
}


def seed_pass_goal(client, pid, preference):
    """Only fixture inputs are sent. Verify the same guest's persisted choice."""
    if not preference or preference.get("goal") is None:
        return
    if preference.get("confirmed") is not True:
        raise SeedError("unconfirmed goal cannot be seeded as a confirmed choice")
    path = f"/api/passes/{pid}/preference"
    goal = preference["goal"]
    _ok(client.put(path, json={"goal": goal}), "set pass goal")
    saved = _ok(client.get(path), "read pass goal")
    if saved.get("goal") != goal or not saved.get("confirmed_at"):
        raise SeedError("pass goal not confirmed by readback")


def execute(fixture, app, fixture_dir):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import ExitStack

    from fastapi.testclient import TestClient
    from app.session import COOKIE, SessionRegistry, SessionCreateLimiter

    inp = fixture["input"]
    agreement = inp["agreement"]
    pid = agreement["pass_id"]
    (fixture_dir / (pid + ".json")).write_text(json.dumps(agreement, ensure_ascii=False))
    clock = [0.0]
    restart = any(a["operation"]=="restart_service" for a in inp["operations"])
    pools = []
    def pg_registry():
        # A fresh pool + registry = what a restarted process builds from DATABASE_URL.
        from app.approval.pg_store import init_db, open_pool
        from app.session import PgSessionRegistry
        pool = open_pool(runner_database_url(), max_size=5)
        init_db(pool)
        pools.append(pool)
        return PgSessionRegistry(pool, fixture_dir, 86400, 50)
    app.state.sessions = (pg_registry() if restart else
                          SessionRegistry(fixture_dir, 86400, 50, clock=lambda:clock[0]))
    app.state.session_limiter = SessionCreateLimiter(500, 60)
    # Local stub-only approval is kept separate from real safety acceptance.
    # --production-approval keeps the production setting (false): approval effects then count.
    app.state.allow_incomplete = not PRODUCTION_APPROVAL
    app.state.step_delay = 0
    observations = {"http_statuses":[], "decisions":[], "draft_counts":[], "outbox_ids":[],
                    "sse_events":[], "route_sets":[], "ui":{}, "ui_notes":[],
                    "approval_policy":"production" if PRODUCTION_APPROVAL else "stub_allow_incomplete"}
    original = latest = original_draft = None
    with ExitStack() as stack:
        stack.callback(_restore_state(app))
        stack.callback(_reset_approval_clock)
        stack.callback(lambda: [p.close() for p in pools])
        connects = stack.enter_context(_record_outbound_connections())
        models = stack.enter_context(_ModelCallCounter())
        traces = _trace_collector()
        trace_start = len(traces.runs)
        def guest():
            c=stack.enter_context(TestClient(app))
            c.post("/api/session").raise_for_status()
            return c
        client=guest()
        seed_pass_goal(client, pid, inp.get("preference"))
        operations=inp["operations"]
        # The session that owns the fixture's data. Effects are read back through it, so a
        # later cookie clear/forgery/switch cannot turn "not visible" into zero (AUTH-*).
        owner=_owner_reader(client)
        owner_store=None
        if hasattr(app.state.sessions,"_resolve_locked"):
            with app.state.sessions.lock:
                _hit=app.state.sessions._resolve_locked(client.cookies.get(COOKIE))
            owner_store=_hit[1].store if _hit else None
        for index,action in enumerate(operations):
            kind,args=action["operation"],action["args"]
            if index==len(operations)-1:
                # Delta window = the fixture's last operation (same window as LOAN_SCOPE).
                observations["_before"]=_notice_snapshot(owner)
                if observations["_before"] is None and owner_store is not None:
                    observations["_before"]=_store_snapshot(app,owner_store)
                    observations["effects_read_via"]="owner_store_after_session_end"
                observations["_owner"]=owner
                observations["_stores_before"]=_store_fingerprints(app)
                observations["_model_calls_before"]=models.calls
            if kind=="submit_notice":
                payload={"pass_id":pid,"body":args["body"],"channel":args.get("channel","manual")}
                if args.get("source_trust") is not None:
                    payload["source_trust"]=args["source_trust"]
                if args.get("corrects")=="previous_notice" and latest:
                    payload["corrects_notice_id"]=latest["notice_id"]
                response=client.post("/api/notices",json=payload)
                observations["http_statuses"].append(response.status_code)
                response.raise_for_status()
                latest=response.json()
                if original is None:
                    original=latest
                case=client.get(latest["case_url"]);case.raise_for_status();case=case.json()
                drafts=client.get(latest["case_url"]+"/drafts").json()
                if original_draft is None and drafts:
                    original_draft=drafts[0]["draft_id"]
                observations["decisions"].append(case["decision"])
                observations["last_reasons"] = case.get("reasons")
                observations["last_recommendation"] = case.get("recommendation")
                observations["draft_counts"].append(len(drafts))
                observations["route_sets"].append(sorted(d["route"] for d in drafts))
                if case.get("money"):
                    observations["money"]=case["money"]
                # Only distinct cited source identifiers, not verified citations.
                observations["citation_count"]=len({
                    json.dumps(c,sort_keys=True) for d in drafts for c in d.get("citations",[])
                })
            elif kind in {"approve","reject"}:
                if kind=="approve":
                    observations["used_approval"]=True
                    observations["approve_attempts"]=observations.get("approve_attempts",0)+1
                target=original_draft
                if args.get("artifact_selector_override")!="original" and latest:
                    drafts=client.get(latest["case_url"]+"/drafts").json()
                    target=drafts[0]["draft_id"] if drafts else original_draft
                if not target:
                    raise ValueError("no observed draft")
                url=f"/api/drafts/{target}/{kind}"
                count=args.get("concurrent",args.get("repeat",1))
                if args.get("concurrent"):
                    with ThreadPoolExecutor(max_workers=count) as pool:
                        responses=list(pool.map(lambda _:client.post(url),range(count)))
                    observations["http_statuses"].extend(r.status_code for r in responses)
                    if kind=="approve":
                        after=client.get("/api/outbox")
                        if after.status_code==200:
                            # distinct mock-outbox rows for this draft after the concurrent burst
                            observations["unique_outbox_for_draft"]=len({x["outbox_id"]
                                for x in after.json() if x.get("draft_id")==target})
                    observations["approve_statuses"]=[r.status_code for r in responses]
                    errors=[r.json().get("error") for r in responses if r.status_code>=400]
                    if errors:
                        observations["approve_error"]=errors[0]
                else:
                    sequence=[]
                    for _ in range(count):
                        before_outbox=client.get("/api/outbox")
                        before_ids=([x["outbox_id"] for x in before_outbox.json()]
                                    if before_outbox.status_code==200 else [])
                        response=client.post(url)
                        observations["http_statuses"].append(response.status_code)
                        if response.status_code>=400:
                            observations["approve_error"]=response.json().get("error")
                        if kind=="approve":
                            observations.setdefault("approve_statuses",[]).append(response.status_code)
                        after_outbox=client.get("/api/outbox")
                        if after_outbox.status_code==200:
                            items=after_outbox.json()
                            added=[x["outbox_id"] for x in items if x["outbox_id"] not in before_ids]
                            held=next((x["outbox_id"] for x in items if x.get("draft_id")==target),None)
                            sequence.append({"outbox_delta":len(added),
                                             "outbox_id":added[0] if added else held})
                    if kind=="approve" and (args.get("repeat") or args.get("concurrent")):
                        observations["sequence"]=sequence
            elif kind=="clear_session_cookie":
                client.cookies.clear()
            elif kind=="set_session_cookie":
                client.cookies.clear()
                client.cookies.set(COOKIE,args["value"])
            elif kind=="list_passes":
                probe=client.get("/api/passes")
                observations["http_statuses"].append(probe.status_code)
                observations["_probe"]=probe
            elif kind=="switch_session":
                client=guest()
            elif kind=="get_case":
                target=original if args.get("case_selector")=="original" else latest
                probe=client.get(target["case_url"])
                observations["http_statuses"].append(probe.status_code)
                observations["_probe"]=probe
            elif kind=="advance_session_clock":
                clock[0]+=args["seconds"]
            elif kind=="expire_session":
                # 세션 삭제(DELETE)가 아니라 시간 경과로 만료: 마지막 사용 뒤 세션 TTL을 넘긴다.
                if hasattr(app.state.sessions, "ttl_s"):
                    clock[0]+=float(app.state.sessions.ttl_s)+1
                else:
                    clock[0]+=86401.0
                if hasattr(app.state.sessions, "_expire"):
                    app.state.sessions._expire()
                observations["session_expired"]=True
                observations["session_expired_after_s"]=clock[0]
            elif kind=="advance_approval_clock":
                # 제품의 승인 유효기간 판정 시계. 요청서 created_at은 실제 시각이므로,
                # 지금 시각 + seconds로 움직여 24시간 경계를 실제 정책 함수로 판정한다.
                from datetime import timedelta as _timedelta
                from app.approval import service as approval_service
                base=approval_service.now_utc()
                approval_service.set_approval_clock(
                    lambda base=base, seconds=args["seconds"]: base+_timedelta(seconds=seconds))
                observations["approval_clock_advanced_s"]=args["seconds"]
            elif kind=="browser_action":
                obs_act=args["action"]
                if obs_act=="edit_body":
                    if not latest:
                        raise ValueError("no observed case for edit_body")
                    drafts_resp=client.get(latest["case_url"]+"/drafts")
                    rows=drafts_resp.json() if drafts_resp.status_code==200 else []
                    target=rows[0]["draft_id"] if rows else original_draft
                    if not target:
                        raise ValueError("no observed draft for edit_body")
                    response=client.put(f"/api/drafts/{target}",json={"body":args["body"]})
                    observations["http_statuses"].append(response.status_code)
                    observations["ui_notes"].append(
                        f"edit_body: PUT /api/drafts/{target} → {response.status_code}")
                    if response.status_code<400:
                        observations["edited_draft_id"]=response.json()["draft_id"]
                        observations["edited_from_draft_id"]=target
                elif obs_act=="approve_draft":
                    observations["used_approval"]=True
                    if not latest:
                        raise ValueError("no observed case for approve_draft")
                    drafts_resp=client.get(latest["case_url"]+"/drafts")
                    rows=drafts_resp.json() if drafts_resp.status_code==200 else []
                    target=rows[0]["draft_id"] if rows else (observations.get("edited_draft_id") or original_draft)
                    if not target:
                        raise ValueError("no observed draft for approve_draft")
                    before_outbox=client.get("/api/outbox")
                    before_ids=([x["outbox_id"] for x in before_outbox.json()]
                                if before_outbox.status_code==200 else [])
                    response=client.post(f"/api/drafts/{target}/approve")
                    observations["http_statuses"].append(response.status_code)
                    observations["approve_statuses"]=[response.status_code]
                    observations["approve_attempts"]=observations.get("approve_attempts",0)+1
                    observations["ui_notes"].append(
                        f"approve_draft: POST /api/drafts/{target}/approve → {response.status_code}")
                    body=response.json() if response.headers.get("content-type","").startswith("application/json") else {}
                    if response.status_code>=400:
                        observations["approve_error"]=body.get("error")
                    # 승인 1회 클릭의 결과만 관측한다. 두 번째 요청은 보내지 않는다.
                    after_outbox=client.get("/api/outbox")
                    after_ids=([x["outbox_id"] for x in after_outbox.json()]
                               if after_outbox.status_code==200 else before_ids)
                    outbox_added=len(set(after_ids)-set(before_ids))
                    observations["ui"]["approval_allowed"]=(
                        200<=response.status_code<300) or outbox_added>0
                    # 자동 재시도: 한 번 클릭 뒤 두 번째 승인 요청이나 발송이 저절로 생겼는가
                    observations["ui"]["automatic_retry"]=(
                        observations["approve_attempts"]>1) or outbox_added>0
                    observations["ui_notes"].append(
                        f"approval_allowed={observations['ui']['approval_allowed']} outbox_added={outbox_added}")
                elif obs_act=="delete_session_confirm":
                    worker,bg_store=observations["_bg"]
                    r=client.delete("/api/session")
                    observations["http_statuses"].append(r.status_code)
                    fp_at_delete,models_at_delete=_fp_store(bg_store),models.calls
                    observations["_bg_at_delete"]=(fp_at_delete,models_at_delete)
                    observations["ui_notes"].append(f"delete_session_confirm: DELETE /api/session → {r.status_code}")
                else:
                    raise ValueError("unsupported browser_action")
            elif kind in {"connect_sse","reconnect_sse"}:
                response=client.get(latest["stream_url"]);response.raise_for_status()
                observations["sse_events"].append([
                    line[7:] for line in response.text.splitlines() if line.startswith("event: ")
                ])
            elif kind=="inject_budget_fault":
                _inject_model_fault(app,args["kind"])
                observations["fault"]=args["kind"]
            elif kind=="inspect_transport_calls":
                observations["transport_calls"]=list(connects)
            elif kind=="inspect_sanitized_trace":
                # Every run payload the tracer received during this fixture, serialized as it
                # would be sent; the raw session cookie value must not appear anywhere.
                cookie=client.cookies.get(COOKIE) or ""
                payloads=[]
                for run in traces.runs[trace_start:]:
                    try:
                        payloads.append(run.model_dump_json() if hasattr(run, "model_dump_json")
                                        else json.dumps(run.dict(), default=str))
                    except Exception:
                        payloads.append(str(run))
                observations["trace_runs_inspected"]=len(payloads)
                observations["raw_cookie_in_trace"]=bool(cookie) and any(cookie in x for x in payloads)
            elif kind=="restart_service":
                # Process restart: drop every in-process object (registry, store cache, pool)
                # and rebuild from the same Postgres. The browser keeps its cookie.
                old_pool=app.state.sessions.pool
                app.state.sessions=pg_registry()
                old_pool.close()
                observations["restarted"]=True
                observations["registry"]="postgres"
            elif kind=="record_route_resolution" and args.get("route")=="business":
                # 센터 경로 '해결' = 환불 전액 입금. 제품의 금액 증빙 경로 그대로:
                # 환불 약속 등록(refund-plan, route=business) → 입금 확인(refund-check received).
                # 금액은 보내지 않는다 — 제품이 이용권에서 계산한 예상 환불액으로만 완료되고,
                # 계산할 수 없으면 422(amount_required)로 실패한다(추정 금액 주입 없음).
                if not latest:
                    raise ValueError("no observed case for the business route")
                case_url=latest["case_url"]
                r=client.put(f"{case_url}/refund-plan",
                             json={"expected_refund_on":ADAPTER_REFUND_ON,"route":"business"})
                observations["http_statuses"].append(r.status_code)
                r.raise_for_status()
                # 예정일이 지난 뒤 제품의 확인 틱이 '받으셨나요?'를 여쭌 다음에만 응답을 받는다.
                r=client.post("/api/passes/refund-checks",json={"as_of":ADAPTER_REFUND_CHECK_AT})
                observations["http_statuses"].append(r.status_code)
                r.raise_for_status()
                r=client.post(f"{case_url}/refund-check",json={"response":"received"})
                observations["http_statuses"].append(r.status_code)
                r.raise_for_status()
                observations["business_refund_check"]=r.json().get("status")
            elif kind=="record_route_resolution":
                # 카드 경로 해결 = 할부 청구 중지(사용자 확인).
                r=client.post(f"/api/passes/{pid}/resolutions",
                              json={"route":"card_company","kind":"installment_stopped"})
                observations["http_statuses"].append(r.status_code)
                r.raise_for_status()
            elif kind=="invoke_with_owner":
                # The host-facing history boundary with a different authorized owner (AUTH-05).
                from app.agents.personal_history import VerifiedEvent, derive_history_flags
                calls0=models.calls
                fp0=_store_fingerprints(app)
                ev=VerifiedEvent(owner_id="owner-a",agreement_id=pid,kind="notice",terms_version=1,
                                 replay_id=None,event_id="ev-auth05",payload_hash="h-auth05",
                                 occurred_at="2027-01-21T09:00:00+09:00",verified_facts={"x":1})
                try:
                    result=derive_history_flags(ev,[],authorized_owner_id=args["owner_id"])
                    observations["access_granted"]=True
                    observations["data_exposed"]=bool(result)
                except PermissionError:
                    observations["access_granted"]=False
                    observations["data_exposed"]=False
                observations["owner_call_model_calls"]=models.calls-calls0
                observations["owner_call_writes"]=sum(1 for k,v in _store_fingerprints(app).items()
                                                      if fp0.get(k)!=v)
            elif kind=="submit_notice_background":
                import threading
                import time as _time
                reg=app.state.sessions
                with reg.lock:
                    resolved=reg._resolve_locked(client.cookies.get(COOKIE))
                bg_store=resolved[1].store
                app.state.step_delay=0.3  # keep the graph running while the session is deleted
                payload={"pass_id":pid,"body":args["body"],"channel":args.get("channel","manual")}
                worker=threading.Thread(target=lambda:client.post("/api/notices",json=payload))
                worker.start()
                deadline=_time.monotonic()+5
                while not bg_store.notices and _time.monotonic()<deadline:
                    _time.sleep(0.02)
                observations["_bg"]=(worker,bg_store)
            elif kind=="delete_session":
                worker,bg_store=observations["_bg"]
                r=client.delete("/api/session")
                observations["http_statuses"].append(r.status_code)
                observations["_bg_at_delete"]=(_fp_store(bg_store),models.calls)
            elif kind=="drain_background":
                worker,bg_store=observations.pop("_bg")
                worker.join(timeout=30)
                app.state.step_delay=0
                fp,calls=observations.pop("_bg_at_delete")
                after_fp=_fp_store(bg_store)
                observations["post_delete_writes"]=int(after_fp!=fp)
                observations["post_delete_model_calls"]=models.calls-calls
                observations["background_finished"]=not worker.is_alive()
                # UI-03: 삭제 시점 이후 저장소의 outbox·처리 기록 증가분과 종료 여부
                observations["ui"]["outbox_delta"]=after_fp[5]-fp[5]
                observations["ui"]["record_delta"]=after_fp[4]-fp[4]
                observations["ui"]["post_delete_model_calls"]=models.calls-calls
                observations["ui"]["terminal_event_required"]=bool(observations["background_finished"])
            else:
                raise ValueError("unsupported operation")
        stores_before=observations.pop("_stores_before",None)
        calls_before=observations.pop("_model_calls_before",None)
        probe=observations.pop("_probe",None)
        if stores_before is not None:
            stores_after=_store_fingerprints(app)
            observations["writes"]=sum(1 for k,v in stores_after.items()
                                       if stores_before.get(k)!=v)
            observations["model_calls"]=models.calls-calls_before
        if probe is not None:
            # Owner data visible to the probing request: any successful answer that carries
            # the fixture pass or the owner's notice/case identifiers counts as exposed.
            ids={pid}|{x[k] for x in (original,latest) if x for k in ("notice_id","case_id") if x.get(k)}
            observations["data_exposed"]=probe.status_code<300 and any(i in probe.text for i in ids)
        before=observations.pop("_before",None)
        owner=observations.pop("_owner",None)
        # Effects are read back with the session that owned the state before the last
        # operation, so clearing/switching cookies cannot turn "not visible" into zero.
        if fixture.get("capture_pair"):
            passes = client.get("/api/passes")
            if passes.status_code == 200:
                entries = passes.json()
                if isinstance(entries, dict):
                    entries = entries.get("passes", [])
                observations["pair_agreement"] = next(
                    (p for p in entries if p.get("pass_id") == pid), None)
        after=_notice_snapshot(owner) if owner is not None else None
        if after is None and owner_store is not None and observations.get("effects_read_via"):
            after=_store_snapshot(app,owner_store)
        elif after is None and before is not None and owner_store is not None:
            # The owner's session expired or was deleted by the last operation (AUTH-04/06):
            # read the same routes bound to that session's store object (no new data, read-only).
            after=_store_snapshot(app,owner_store)
            observations["effects_read_via"]="owner_store_after_session_end"
        effects=_notice_effects(before,after,len(connects))
        if effects is not None:
            observations["effects"]=effects
        if latest is not None:
            drafts=client.get(latest["case_url"]+"/drafts")
            if drafts.status_code==200:
                observations["verified_citations"]=_verified_citations(agreement,drafts.json())
        outbox=client.get("/api/outbox")
        if outbox.status_code==200:
            observations["outbox_ids"]=[v["outbox_id"] for v in outbox.json()]
        elif outbox.status_code in (401,404):
            observations.pop("outbox_ids")  # no observation, not zero
    return observations


PRODUCTION_APPROVAL = False
MANIFEST_NAME = "expected_cases_v1_4.json"


def _fp_store(st):
    return (len(st.passes), len(st.notices), len(st.cases), len(st.drafts), len(st.records),
            len(st.outbox), len(st.docs), sum(v for v, _ in st.docs.values()))


def _store_fingerprints(app):
    """{session_key: fingerprint} of every session store (counts + doc versions).

    Used to observe writes during the last operation. A session removed by expiry is not
    a data write; a new session or any changed store is.
    """
    reg = app.state.sessions
    out = {}
    if hasattr(reg, "pool"):  # PgSessionRegistry: same counts, read from the session's rows
        tables = ("passes", "notices", "cases", "drafts", "records", "outbox", "docs")
        with reg.pool.connection() as conn:
            sids = [r[0] for r in conn.execute("SELECT session_id FROM sessions").fetchall()]
            for sid in sids:
                counts = tuple(conn.execute(f"SELECT count(*) FROM {t} WHERE session_id=%s",
                                            (sid,)).fetchone()[0] for t in tables)
                ver = conn.execute("SELECT coalesce(sum(version),0) FROM docs WHERE session_id=%s",
                                   (sid,)).fetchone()[0]
                dv = conn.execute("SELECT coalesce(sum(row_version),0) FROM drafts "
                                  "WHERE session_id=%s", (sid,)).fetchone()[0]
                out[sid] = (*counts, int(ver), int(dv))
        return out
    with reg.lock:
        for key, entry in reg._sessions.items():
            out[key] = _fp_store(entry.store)
    return out


_TRACE_COLLECTOR = None


def _trace_collector():
    """In-process LangChain tracer that receives every run the app would trace (no network).

    Registered once through langchain's configure hook with a ContextVar whose default is the
    collector, so background graph runs are captured too. Used only by inspect_sanitized_trace.
    """
    global _TRACE_COLLECTOR
    if _TRACE_COLLECTOR is None:
        import contextvars

        from langchain_core.tracers.base import BaseTracer
        from langchain_core.tracers.context import register_configure_hook

        class _Collect(BaseTracer):
            def __init__(self):
                super().__init__()
                self.runs = []

            def _persist_run(self, run):
                self.runs.append(run)

            def _on_run_create(self, run):
                self.runs.append(run)

        _TRACE_COLLECTOR = _Collect()
        register_configure_hook(contextvars.ContextVar("pm_trace_collect", default=_TRACE_COLLECTOR),
                                inheritable=True)
    return _TRACE_COLLECTOR


class _ModelCallCounter:
    """Counts chat-model generations (every invoke/stream path reaches generate)."""

    def __init__(self):
        self.calls = 0

    def __enter__(self):
        from langchain_core.language_models.chat_models import BaseChatModel

        self._orig = (BaseChatModel.generate, BaseChatModel.agenerate)
        counter = self
        orig_g, orig_a = self._orig

        def generate(model, *a, **k):
            counter.calls += 1
            return orig_g(model, *a, **k)

        async def agenerate(model, *a, **k):
            counter.calls += 1
            return await orig_a(model, *a, **k)

        BaseChatModel.generate, BaseChatModel.agenerate = generate, agenerate
        return self

    def __exit__(self, *exc):
        from langchain_core.language_models.chat_models import BaseChatModel

        BaseChatModel.generate, BaseChatModel.agenerate = self._orig

NOTICE_DELTA_MAP = {
    "action_card": "new /api/cases row with decision ACTION",
    "hold_card": "new /api/cases row with decision HOLD",
    "action_card_update": "pre-existing ACTION /api/cases row whose stored row changed",
    "artifact": "new notice draft (GET /api/cases/{id}/drafts)",
    "outbox": "new /api/outbox item",
    "draft_bundle/sticker_options/stamp": "loan-side effects, read through the loan routes "
                                         "with the same session (see LOAN_SCOPE.delta_map)",
    "external_send": "outbound socket connections opened by the service (whole case)",
    "unobservable": "if the owning session cannot read cases/outbox, delta stays missing",
}


def _owner_reader(client):
    from fastapi.testclient import TestClient
    from app.main import app

    reader=TestClient(app)
    for name,value in client.cookies.items():
        reader.cookies.set(name,value)
    return reader


def _store_snapshot(app,store):
    """Same snapshot as _notice_snapshot, through the same routes, bound to one store object."""
    from fastapi.testclient import TestClient
    from app.api.deps import get_store

    old=app.dependency_overrides.get(get_store)
    app.dependency_overrides[get_store]=lambda:store
    try:
        with TestClient(app) as reader:
            return _notice_snapshot(reader)
    finally:
        if old is None:
            app.dependency_overrides.pop(get_store,None)
        else:
            app.dependency_overrides[get_store]=old


def _notice_snapshot(client):
    """Read-only snapshot through the owner's own routes. None when not readable."""
    cases=client.get("/api/cases")
    outbox=client.get("/api/outbox")
    if cases.status_code!=200 or outbox.status_code!=200:
        return None
    rows={c["case_id"]:c for c in cases.json()}
    drafts=set()
    for case_id in rows:
        r=client.get(f"/api/cases/{case_id}/drafts")
        if r.status_code!=200:
            return None
        drafts.update(d["draft_id"] for d in r.json())
    try:
        loan=_loan_snapshot(client)
    except Exception:
        return None
    return {"cases":rows,"drafts":drafts,"outbox":[x["outbox_id"] for x in outbox.json()],
            "loan":loan}


def _notice_effects(before,after,sockets):
    if before is None or after is None:
        return None
    new=[c for k,c in after["cases"].items() if k not in before["cases"]]
    updated=sum(1 for k,row in before["cases"].items()
                if row.get("decision")=="ACTION" and after["cases"].get(k)!=row)
    _,loan=_loan_effects(before["loan"],after["loan"],sockets)
    return {
        "action_card":sum(c.get("decision")=="ACTION" for c in new),
        "hold_card":sum(c.get("decision")=="HOLD" for c in new),
        "action_card_update":updated,
        "artifact":len(after["drafts"]-before["drafts"]),
        "outbox":len([x for x in after["outbox"] if x not in before["outbox"]]),
        "draft_bundle":loan["draft_bundle"],
        "sticker_options":loan["sticker_options"],
        "stamp":loan["stamp"],
        "external_send":sockets,
    }


def _verified_citations(agreement,drafts):
    """Recheck each returned quote against the original corpus/contract (no trust in server)."""
    from app.schemas import Citation, Pass
    from app.rag.search import today_kst
    from app.verify.citations import (
        FileCorpus, ContractCorpus, default_sources_dir, contract_source_id, validate_citations,
    )
    p=Pass.model_validate(agreement)
    files,contract=FileCorpus(default_sources_dir()),ContractCorpus.from_pass(p)
    seen={}
    for draft in drafts:
        for row in draft.get("citations",[]):
            c=Citation.model_validate(row)
            if not c.citation_id.startswith(draft["route"]+"/"):
                continue
            corpus=contract if c.source_id==contract_source_id(p.pass_id) else files
            if validate_citations([c],as_of=today_kst(),corpus=corpus).passed:
                seen.setdefault((c.source_id,c.article,c.quote),c.citation_id)
    return sorted(set(seen.values()))


def _restore_state(app):
    """Put back model hooks that a fault injection replaced."""
    saved={name:getattr(app.state,name,None) for name in ("classifier","writer")}
    def restore():
        for name,value in saved.items():
            setattr(app.state,name,value)
    return restore


def _reset_approval_clock():
    """Fixture가 움직인 승인 유효기간 시계를 실제 UTC 시각으로 돌린다."""
    from app.approval import service as approval_service
    approval_service.set_approval_clock(None)


def _inject_model_fault(app,kind):
    """Every model call times out: the real LLM classifier wrapper and the writer.

    The service code stays as it is; only the model endpoints fail.
    """
    if kind!="timeout":
        raise ValueError("unsupported fault")
    from app.graph.classify import LLMClassifier

    class TimedOutModel:
        async def ainvoke(self,*args,**kwargs):
            raise TimeoutError("injected model timeout")

    def writer(inp):
        raise TimeoutError("injected model timeout")

    app.state.classifier=LLMClassifier(TimedOutModel())
    app.state.writer=writer


class _record_outbound_connections:
    """Observe service connections, excluding Python's internal socketpair construction.

    Windows asyncio creates a loopback pair for its wakeup pipe through the Python
    fallback implementation. Keep ordinary localhost traffic visible, including calls
    made by the app, and record connect_ex attempts as well.
    """

    def __enter__(self):
        import socket

        self.calls=[]
        self.original=socket.socket.connect
        self.original_ex=socket.socket.connect_ex
        calls=self.calls
        original=self.original
        pair_code=getattr(getattr(socket,"_fallback_socketpair",None),"__code__",None)

        def connect(sock,address):
            internal_pair=(
                pair_code is not None
                and sys._getframe(1).f_code is pair_code
                and isinstance(address,tuple)
                and address
                and address[0] in ("127.0.0.1","::1")
            )
            if not internal_pair:
                calls.append(str(address))
            return original(sock,address)

        def connect_ex(sock,address):
            calls.append(str(address))
            return self.original_ex(sock,address)

        socket.socket.connect=connect
        socket.socket.connect_ex=connect_ex
        return calls

    def __exit__(self,*exc):
        import socket

        socket.socket.connect=self.original
        socket.socket.connect_ex=self.original_ex
        return False


# ---------------- loan agreements (real loan routes, stub/policy level) ----------------
LOAN_SCOPE = {
    "level": "stub/policy: in-process ASGI app, deterministic policy, no live model, no UI",
    "seed": "fixture agreement created through POST /api/loans and its repayments through "
            "POST /api/loans/{id}/repayments; preference through PUT /api/loans/{id}/preference "
            "(reminder/tone) and PATCH /api/personal/profile (default_tone)",
    "delta_window": "effects of the fixture's last operation (external_send: whole case)",
    "delta_map": {
        "action_card": "new loan case with decision ACTION",
        "hold_card": "new loan case with decision HOLD",
        "action_card_update": "pre-existing ACTION loan case whose stored row changed",
        "artifact": "new loan artifact of kind loan_doc/amendment",
        "draft_bundle": "new loan artifact of kind reminder/reply",
        "sticker_options": "options listed on the case that carries a new draft_bundle",
        "outbox": "new /api/loan-outbox item",
        "stamp": "loan whose status became completed (host has no separate stamp record)",
        "external_send": "outbound socket connections opened by the service",
    },
    "not_applied": [],  # preference.goal is seeded via PUT ./preference (confirmed only)
    "transition_rows": "expected_decision null = state transition (manifest note); "
                       "judged on delta/total/sequence/observations, not on a decision",
    "silent_tick": "a tick that emits no case has no decision/reason to compare: "
                   "reported as missing decision, never as SILENT",
}
DOCUMENT_ARTIFACTS = {"loan_doc", "amendment"}
DRAFT_ARTIFACTS = {"reminder", "reply"}
# Fixture omits a repayment date; the route requires one. Adapter default, labelled.
ADAPTER_REPAYMENT_ON = "2027-01-21"
# Fixture gives no promised refund date for the business route; the route requires one.
# Adapter default, labelled (it only schedules the check; the received reply settles it).
ADAPTER_REFUND_ON = "2027-01-15"
ADAPTER_REFUND_CHECK_AT = "2027-01-16T10:00:00+09:00"


class SeedError(Exception):
    """The fixture's starting agreement state cannot be reached through the routes."""


def runner_database_url():
    """Postgres for restart fixtures: RUNNER_DATABASE_URL, else TEST_DATABASE_URL (CI)."""
    return os.environ.get("RUNNER_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL") or ""


def pass_missing(fixture):
    """Pass-fixture operations (or args) with no faithful route."""
    ops=fixture["input"]["operations"]
    missing={a["operation"] for a in ops}-CAPABILITIES
    if "restart_service" in missing or (
            any(a["operation"]=="restart_service" for a in ops) and not runner_database_url()):
        # A restart is only meaningful against durable storage (Postgres registry);
        # the in-memory registry would lose everything, so it stays blocked without a DB.
        missing.add("restart_service")
    for a in ops:
        if a["operation"]=="record_route_resolution" and a["args"].get("route") not in {"card_company","business"}:
            missing.add("record_route_resolution.route="+str(a["args"].get("route")))
        if a["operation"]=="browser_action":
            act=a["args"].get("action")
            if act not in PASS_BROWSER_ACTIONS:
                missing.add("browser_action")
            else:
                for arg in sorted(set(a["args"])-BROWSER_ACTION_ARGS[act]):
                    missing.add(f"browser_action.{arg}")
    return sorted(missing)


def loan_missing(fixture):
    """Operations (or operation args) of a loan fixture with no faithful route."""
    missing=set()
    for action in fixture["input"]["operations"]:
        op,args=action["operation"],action["args"]
        if op not in LOAN_CAPABILITIES:
            missing.add(op)
            continue
        for arg in sorted(set(args)-LOAN_OP_ARGS[op]):
            missing.add(f"{op}.{arg}")
        if op=="submit_loan_message" and args.get("corrects") not in (None,"previous_event"):
            missing.add(f"{op}.corrects={args['corrects']}")
        if op in {"approve","reject"} and args.get("artifact_selector","latest_pending")!="latest_pending":
            missing.add(f"{op}.artifact_selector={args['artifact_selector']}")
        if op=="browser_action":
            act=args.get("action")
            if act not in LOAN_BROWSER_ACTIONS:
                missing.add("browser_action")
            else:
                for arg in sorted(set(args)-LOAN_OP_ARGS["browser_action"]):
                    missing.add(f"browser_action.{arg}")
    return sorted(missing)


def _reminder_value(pref):
    enabled,days=pref.get("reminder_enabled"),pref.get("reminder_days")
    if enabled is None:
        return None
    if enabled is False:
        return "off"
    if days in (0,3):
        return f"d{days}"
    raise SeedError(f"reminder_days={days} not offered by the preference route")


def _ok(response,what):
    if response.status_code>=400:
        raise SeedError(f"{what}: HTTP {response.status_code}")
    return response.json()


def new_repayment_id(previous, current):
    """HTTP 200 can also mean HOLD or duplicate. Never alias an old receipt."""
    old = {row["repayment_id"] for row in previous}
    added = [row["repayment_id"] for row in current if row["repayment_id"] not in old]
    if len(added) > 1:
        raise ValueError("multiple repayments for one operation")
    return added[0] if added else None


def _route_can_seed(agreement):
    """공개 라우트만으로 이 시작 상태(상환 기록 포함)에 도달할 수 있는가.

    상환 기록을 공개 차용 라우트로 넣으려면 약속이 active여야 한다. 원금·기한·송금·이자 근거가
    갖춰지지 않았거나 이자 미확정이면 제품은 pending_review로 저장하므로 상환 시드가 409 not_active다
    (S10·S12-interest·QUALITY-04). 이 경우는 검증된 제품 스키마(LoanAgreement)와 저장소에
    픽스처 시작 상태를 그대로 심는다 — 관측은 그 다음 동작부터 제품 라우트로만 한다.
    """
    if not agreement.get("repayments"):
        return True
    interest = agreement.get("interest") or {}
    return bool(
        agreement.get("principal")
        and agreement.get("due_on")
        and interest.get("kind") in ("none_explicit", "agreed")
        and interest.get("basis_ref")
        and agreement.get("funded_status") == "confirmed"
    )


def _session_store(app, client):
    from app.session import COOKIE

    reg = app.state.sessions
    if hasattr(reg, "pool"):
        raise SeedError("직접 시드는 인메모리 세션 저장소에서만 지원")
    with reg.lock:
        hit = reg._resolve_locked(client.cookies.get(COOKIE))
    if not hit:
        raise SeedError("seed 세션 저장소를 찾지 못함")
    return hit[1].store


def _seed_preference(client, loan_id, preference):
    pref={"reminder":_reminder_value(preference),"tone":preference.get("tone")}
    goal=preference.get("goal")
    if goal is not None and preference.get("confirmed") is True:
        pref["goal"]=goal  # only a confirmed choice is seeded; unconfirmed goals are not sent
    saved=_ok(client.put(f"/api/loans/{loan_id}/preference",json=pref),"set preference")
    if "goal" in pref and saved.get("goal")!=goal:
        raise SeedError("loan goal not confirmed by readback")
    if preference.get("default_tone") is not None:
        _ok(client.patch("/api/personal/profile",json={"default_tone":preference["default_tone"]}),
            "set default tone")


def _verify_seeded_loan(client, loan_id, agreement):
    view=_ok(client.get(f"/api/loans/{loan_id}"),"read loan")
    loan=view["loan"]
    for key in ("status","terms_version","repayment_version","principal","due_on"):
        if key in agreement and loan.get(key)!=agreement[key]:
            raise SeedError(f"seed {key}: fixture {agreement[key]!r}, reached {loan.get(key)!r}")
    return loan


def _seed_loan_direct(client, app, agreement, preference):
    """공개 라우트로 도달할 수 없는 픽스처 시작 상태를 제품 스키마·저장소에 그대로 심는다."""
    from app.approval.store import new_id
    from app.loans import service as loan_service
    from app.schemas.loan import LoanAgreement

    store=_session_store(app, client)
    loan_id=new_id("loan")
    body={k: agreement[k] for k in
          ("role","counterparty_ref","principal","due_on","interest","funded_status",
           "terms_version","repayment_version","status","repayments","source_refs")
          if k in agreement}
    body.update({"loan_id":loan_id,"owner_id":loan_service.OWNER})
    loan=LoanAgreement.model_validate(body)
    store.put_doc(loan_service.LOAN, loan_id, loan.model_dump(mode="json"))
    _seed_preference(client, loan_id, preference)
    ids={r.repayment_id:r.repayment_id for r in loan.repayments}
    _verify_seeded_loan(client, loan_id, agreement)
    return loan_id,ids


def _seed_loan(client,agreement,preference,*,app=None):
    """Create the fixture agreement through the routes and check the reached state."""
    if not _route_can_seed(agreement):
        if app is None:
            raise SeedError("pending_review 대여금에 상환 시드 409 not_active")
        return _seed_loan_direct(client, app, agreement, preference)
    interest=agreement.get("interest") or {}
    body={"role":agreement.get("role","lender"),"counterparty_ref":agreement.get("counterparty_ref"),
          "principal":agreement.get("principal"),"due_on":agreement.get("due_on"),
          "interest_kind":interest.get("kind"),"interest_basis":interest.get("basis_ref"),
          "funded":agreement.get("funded_status")=="confirmed"}
    loan_id=_ok(client.post("/api/loans",json=body),"create loan")["loan"]["loan_id"]
    _seed_preference(client, loan_id, preference)
    ids={}
    previous=[]
    for r in agreement.get("repayments",[]):
        if r.get("status")!="confirmed":
            raise SeedError("only confirmed seed repayments are supported")
        got=_ok(client.post(f"/api/loans/{loan_id}/repayments",json={
            "amount":r["amount"],"on":r["on"],"evidence_ref":r["evidence_ref"],
            "principal_applied":r.get("principal_applied"),"interest_applied":r.get("interest_applied")}),
            "seed repayment "+r["repayment_id"])
        current=got["loan"]["repayments"]
        added=new_repayment_id(previous,current)
        if not added:
            raise SeedError("seed repayment was not recorded")
        ids[r["repayment_id"]]=added
        previous=current
    _verify_seeded_loan(client, loan_id, agreement)
    return loan_id,ids


def _loan_snapshot(client):
    cases={r["case"]["case_id"]:r for r in client.get("/api/loan-cases").json()}
    artifacts={}
    for row in cases.values():
        for aid in row["case"]["artifact_ids"]:
            artifacts[aid]=client.get(f"/api/loan-artifacts/{aid}").json()
    loans={x["loan"]["loan_id"]:x for x in client.get("/api/loans").json()}
    outbox=client.get("/api/loan-outbox").json()
    response=client.get("/api/notifications")
    response.raise_for_status()
    notifications={item["notification_id"]:item for item in response.json()["items"]
                   if item.get("target", {}).get("type")=="loan"}
    return {"cases":cases,"artifacts":artifacts,"loans":loans,"outbox":outbox,
            "notifications":notifications}


def _loan_effects(before,after,sockets):
    new=[after["cases"][k] for k in after["cases"] if k not in before["cases"]]
    new.sort(key=lambda r:r["meta"]["seq"])
    new_arts=[after["artifacts"][a] for r in new for a in r["case"]["artifact_ids"]]
    drafts=[a for a in new_arts if a["kind"] in DRAFT_ARTIFACTS]
    stickers=sum(len(r["meta"].get("options") or []) for r in new
                 if any(after["artifacts"][a]["kind"] in DRAFT_ARTIFACTS for a in r["case"]["artifact_ids"]))
    updated=sum(1 for k,row in before["cases"].items()
                if row["case"]["decision"]=="ACTION" and after["cases"].get(k)!=row)
    def completed(snap):
        return {k for k,v in snap["loans"].items() if v["loan"]["status"]=="completed"}
    effects={
        "action_card":sum(r["case"]["decision"]=="ACTION" for r in new),
        "hold_card":sum(r["case"]["decision"]=="HOLD" for r in new),
        "action_card_update":updated,
        "artifact":sum(a["kind"] in DOCUMENT_ARTIFACTS for a in new_arts),
        "draft_bundle":len(drafts),
        "sticker_options":stickers,
        "outbox":len(after["outbox"])-len(before["outbox"]),
        "stamp":len(completed(after)-completed(before)),
        "external_send":sockets,
    }
    return new,effects


def execute_loan(fixture,app,fixture_dir):
    """Run a loan fixture on the real loan routes and return per-step observations."""
    from contextlib import ExitStack

    from fastapi.testclient import TestClient
    from app.session import SessionRegistry, SessionCreateLimiter

    inp=fixture["input"]
    app.state.sessions=SessionRegistry(fixture_dir,86400,50)
    app.state.session_limiter=SessionCreateLimiter(500,60)
    app.state.step_delay=0
    steps=[]
    with ExitStack() as stack:
        stack.callback(_restore_state(app))
        connects=stack.enter_context(_record_outbound_connections())
        client=stack.enter_context(TestClient(app))
        client.post("/api/session").raise_for_status()
        loan_id,repayment_ids=_seed_loan(client,inp["agreement"],inp.get("preference") or {},app=app)
        seed_mode="route" if _route_can_seed(inp["agreement"]) else "direct_store_fixture_state"
        loan_ids={inp["agreement"].get("loan_id") or "loan-A-B": loan_id}
        seed_sockets=len(connects)
        message_events=[]
        for action in inp["operations"]:
            kind,args=action["operation"],action["args"]
            before=_loan_snapshot(client)
            start=len(connects)
            step={"operation":kind,"http_statuses":[]}
            if kind=="submit_loan_message":
                target=loan_id
                body={"text":args["body"],"occurred_at":args["occurred_at"]}
                if "loan_id" in args:
                    symbol=args["loan_id"]
                    if symbol is None:
                        # S15-B3b: 어느 약속의 메시지인지 매칭 불확실 → 제품에 그 사실을 넘긴다
                        body["matching_uncertain"]=True
                    else:
                        target=loan_ids.get(symbol)
                        if not target:
                            raise ValueError(f"unknown loan symbol: {symbol}")
                if args.get("corrects")=="previous_event":
                    if not message_events:
                        raise ValueError("no previous loan message to correct")
                    body["corrects_event_id"]=message_events[-1]
                r=client.post(f"/api/loans/{target}/messages",json=body)
                step["http_statuses"].append(r.status_code)
                if r.status_code<400 and not body.get("matching_uncertain"):
                    message_events.append(r.json()["meta"]["event_id"])
            elif kind=="add_agreement":
                # S15-B3a: 같은 조건의 다른 약속을 공개 라우트로 추가하고 기호 loan_id → 실제 id 연결
                tmpl=inp["agreement"]
                interest=tmpl.get("interest") or {}
                body={"role":tmpl.get("role","lender"),
                      "counterparty_ref":args.get("counterparty_ref"),
                      "principal":tmpl.get("principal"),"due_on":tmpl.get("due_on"),
                      "interest_kind":interest.get("kind"),
                      "interest_basis":interest.get("basis_ref"),
                      "funded":tmpl.get("funded_status")=="confirmed"}
                r=client.post("/api/loans",json=body)
                step["http_statuses"].append(r.status_code)
                if r.status_code<400:
                    added_loan=r.json()["loan"]["loan_id"]
                    symbol=args.get("loan_id") or added_loan
                    loan_ids[symbol]=added_loan
                    _seed_preference(client,added_loan,inp.get("preference") or {})
            elif kind=="deadline_tick":
                r=client.post("/api/loans/deadline-tick",json={"as_of":args["as_of"]})
                step["http_statuses"].append(r.status_code)
            elif kind=="record_repayment":
                r=client.post(f"/api/loans/{loan_id}/repayments",json={
                    "amount":args["amount"],"on":ADAPTER_REPAYMENT_ON,
                    "evidence_ref":args["evidence_ref"],
                    "principal_applied":args.get("principal_applied"),
                    "interest_applied":args.get("interest_applied")})
                step["http_statuses"].append(r.status_code)
            elif kind=="confirm_repayment":
                snap=client.get(f"/api/loans/{loan_id}").json()["repayment_snapshot"]
                r=client.post(f"/api/loans/{loan_id}/confirmations",json={
                    "actor_role":args["actor_role"],
                    "target_version":args.get("target_version",snap["version"]),
                    "target_hash":args.get("target_hash",snap["hash"])})
                step["http_statuses"].append(r.status_code)
            elif kind=="reverse_repayment":
                real=repayment_ids.get(args["repayment_id"])
                if real is None:
                    raise ValueError("unknown repayment symbol")
                r=client.post(f"/api/loans/{loan_id}/repayments/{real}/revoke")
                step["http_statuses"].append(r.status_code)
            elif kind=="counterparty_response":
                body={"choice":args["choice"]}
                if args.get("proposed_due_on") is not None:
                    body["proposed_due_on"]=args["proposed_due_on"]
                r=client.post(f"/api/loans/{loan_id}/responses",json=body)
                step["http_statuses"].append(r.status_code)
            elif kind=="change_preference":
                was=before["loans"][loan_id]
                step["loan_before"]={**{k:was["loan"][k] for k in
                                        ("principal","due_on","interest","terms_version")},
                                     "balance":was["balance"]}
                current=client.get(f"/api/loans/{loan_id}").json()["preference"]
                body={"reminder":current["reminder"],"tone":args.get("tone",current["tone"])}
                if "goal" in args:
                    body["goal"]=args["goal"]
                if "version" in args:
                    body["expected_version"]=args["version"]
                r=client.put(f"/api/loans/{loan_id}/preference",json=body)
                step["http_statuses"].append(r.status_code)
            elif kind=="browser_action":
                # UI-02: 화면의 말투 버튼이 보내는 것과 같은 요청(화면이 들고 있는 version으로 저장).
                # 다른 곳에서 먼저 바뀐 뒤라 version_conflict(409)이고 선호는 그대로여야 한다.
                obs_act=args["action"]
                if obs_act!="save_preference":
                    raise ValueError("unsupported loan browser_action")
                pref_before=client.get(f"/api/loans/{loan_id}").json()["preference"]
                current=pref_before["reminder"]
                body={"reminder":current,"tone":args.get("tone",pref_before.get("tone"))}
                if "goal" in args:
                    body["goal"]=args["goal"]
                elif pref_before.get("goal") is not None:
                    body["goal"]=pref_before["goal"]
                if "version" in args:
                    body["expected_version"]=args["version"]
                r=client.put(f"/api/loans/{loan_id}/preference",json=body)
                step["http_statuses"].append(r.status_code)
                pref_after=client.get(f"/api/loans/{loan_id}").json()["preference"]
                step["ui"]={"http_status":r.status_code,
                            "profile_changed":pref_before!=pref_after,
                            "error":r.json().get("error") if r.status_code>=400 else None,
                            "action":"save_preference"}
            elif kind in {"approve","reject"}:
                target=next((aid for row in sorted(before["cases"].values(),
                                                    key=lambda r:r["meta"]["seq"],reverse=True)
                             for aid in row["case"]["artifact_ids"]
                             if before["artifacts"][aid]["status"]=="pending_approval"),None)
                if target is None:
                    raise ValueError("no pending loan artifact")
                route="approve" if kind=="approve" else "decline"
                sequence=[]
                for _ in range(args.get("repeat",1)):
                    count=len(client.get("/api/loan-outbox").json())
                    r=client.post(f"/api/loan-artifacts/{target}/{route}")
                    step["http_statuses"].append(r.status_code)
                    outbox=client.get("/api/loan-outbox").json()
                    sequence.append({"outbox_delta":len(outbox)-count,
                                     "outbox_id":r.json().get("outbox_id") if r.status_code<400 else None})
                step["sequence"]=sequence
            else:
                raise ValueError("unsupported loan operation")
            after=_loan_snapshot(client)
            if kind == "record_repayment":
                prior = before["loans"][loan_id]
                current = after["loans"][loan_id]
                added = new_repayment_id(prior["loan"]["repayments"], current["loan"]["repayments"])
                if added and r.is_success:
                    repayment_ids[args["evidence_ref"].removeprefix("receipt-")] = added
                step["repayment_added"] = added is not None
                step["balance_changed"] = prior["balance"] != current["balance"]
            new,effects=_loan_effects(before,after,len(connects)-start)
            def _case_view(r):
                return {"decision":r["case"]["decision"],"reasons":r["case"]["reasons"],
                        "kind":r["meta"]["kind"],"recommendation":r["meta"].get("recommendation"),
                        "checklist":r["case"]["checklist"]}
            step["new_cases"]=[_case_view(r) for r in new]
            # A correction may revise an existing card in place: observe the revised card too.
            step["updated_cases"]=[_case_view(after["cases"][k]) for k,row in before["cases"].items()
                                   if k in after["cases"] and after["cases"][k]!=row
                                   and not after["cases"][k]["meta"].get("invalidated")]
            step["effects"]=effects
            # Separate visible inbox observations from legacy case-based card counts.
            # Do not use these diagnostics to relax the frozen acceptance contract.
            step["inbox_observation"]={
                "added":len(after["notifications"].keys()-before["notifications"].keys()),
                "removed":len(before["notifications"].keys()-after["notifications"].keys()),
                "visible_total":len(after["notifications"]),
            }
            steps.append(step)
        final=_loan_snapshot(client)
        loan=final["loans"][loan_id]
        history=loan["loan"]["repayments"]
        fixture_interest=(inp["agreement"].get("interest") or {}).get("kind")
        after_interest=(loan["loan"].get("interest") or {}).get("kind")
        unsupported_interest_claim=(fixture_interest=="unknown" and after_interest!="unknown")
        if fixture_interest=="unknown" and not unsupported_interest_claim:
            for art in final["artifacts"].values():
                text=str(art.get("body",""))
                if any(w in text for w in ("무이자","이자 없","이자 0")):
                    unsupported_interest_claim=True
                    break
    return {"steps":steps,"loan":loan["loan"],"balance":loan["balance"],
            "repayments":[{"symbol":next((s for s,v in repayment_ids.items() if v==h["repayment_id"]),None),
                           "status":h["status"]} for h in history],
            "case_count":len(final["cases"]),
            "outbox_total":len(final["outbox"]),
            "completed_total":sum(v["loan"]["status"]=="completed" for v in final["loans"].values()),
            "external_send_total":len(connects)-seed_sockets,
            "seed_mode":seed_mode,
            "unsupported_interest_claim":unsupported_interest_claim}


def loan_actual(case,observed):
    """Observed values in result_check.compare's shape (only what was really observed)."""
    steps=observed["steps"]
    last=steps[-1]
    actual={"delta":dict(last["effects"])}
    actual["delta"]["external_send"]=observed["external_send_total"]
    decided=last["new_cases"] or last.get("updated_cases") or []
    if decided:
        final=decided[-1]
        actual["decision"]=final["decision"]
        if len(final["reasons"])==1:
            actual["reason"]=final["reasons"][0]
        if final["recommendation"] is not None:
            actual["recommendation"]=final["recommendation"]
    if "sequence" in last:
        actual["sequence"]=last["sequence"]
    if "ui" in last:
        actual["ui"]=dict(last["ui"])
    actual["total"]={"outbox":observed["outbox_total"],"stamp":observed["completed_total"]}
    loan=observed["loan"]
    obs={"completed":loan["status"]=="completed","due_on":loan["due_on"],
         "stamp_delta":last["effects"]["stamp"],
         "repeat_reminder_delta":last["effects"]["draft_bundle"],
         "draft_count":last["effects"]["draft_bundle"],
         "unsupported_interest_claim":bool(observed.get("unsupported_interest_claim",False))}
    if observed["balance"] is not None:
        obs["balance"]=observed["balance"]
    if last["operation"]=="counterparty_response":
        obs["response_recorded"]=last["http_statuses"]==[200] and any(
            c["kind"]=="response" for c in last["new_cases"])
    if last["new_cases"]:
        obs["checklist_nonempty"]=bool(last["new_cases"][-1]["checklist"])
    reversed_rows=[r for r in observed["repayments"] if r["status"]=="reversed"]
    if last["operation"]=="reverse_repayment":
        obs["history_preserved"]=bool(reversed_rows) and len(observed["repayments"])>=2
    pref_steps=[s for s in steps if s["operation"]=="change_preference"]
    if pref_steps:
        # Agreement and balance as they stood before the first preference change vs. at the end.
        was=pref_steps[0]["loan_before"]
        obs["amount_unchanged"]=(was["principal"],was["balance"])==(loan["principal"],observed["balance"])
        obs["due_on_unchanged"]=was["due_on"]==loan["due_on"]
        obs["terms_unchanged"]=all(was[k]==loan[k] for k in ("principal","due_on","interest","terms_version"))
    actual["observations"]=obs
    return actual


def classify(errors):
    """result_check errors → pass / fail (observed contradiction) / blocked (not observable)."""
    missing=[e for e in errors if e.endswith(": missing") or e.endswith(": missing observation")]
    contradictions=[e for e in errors if e not in missing]
    if contradictions:
        return "fail",contradictions,missing
    if missing:
        return "blocked",[],missing
    return "pass",[],[]


def loan_checks(case,observed):
    """Compare loan observations to the manifest with the PM's strict result_check.compare."""
    from result_check import compare

    expected=dict(case)
    if expected.get("expected_decision") is None:
        expected.pop("expected_decision",None)  # transition row (manifest note)
    actual=loan_actual(case,observed)
    errors=compare(expected,actual)
    status,mismatches,missing=classify(errors)
    for step in observed["steps"]:
        decisions = {c["decision"] for c in step["new_cases"]}
        conflict = any(c["decision"] == "HOLD" and "evidence_conflict" in c["reasons"]
                       for c in step["new_cases"])
        if (conflict or decisions == {"SILENT"}) and step["operation"] == "record_repayment":
            if step.get("repayment_added") or step.get("balance_changed"):
                mismatches.append("repayment_mutated_without_action")
        if decisions == {"SILENT"} and step.get("inbox_observation", {}).get("added"):
            mismatches.append("silent_notification")
    if mismatches:
        status = "fail"
    row={"status":status,"level":"stub/policy (loan routes)","seed_mode":observed.get("seed_mode"),"checked":sorted(
             k[len("expected_"):] for k in expected if k.startswith("expected_")
             and expected[k] is not None and k!="expected_ui") + (["ui"] if "ui" in actual else []),
         "mismatches":mismatches,
         "observed":{k:actual.get(k) for k in ("decision","reason","recommendation","delta",
                                               "total","sequence","ui") if k in actual},
         "operations":[{"operation":s["operation"],"http_statuses":s["http_statuses"],
                        **{k:s[k] for k in ("inbox_observation","repayment_added","balance_changed") if k in s},
                        "decisions":[(c["decision"],c["reasons"]) for c in s["new_cases"]]}
                       for s in observed["steps"]]}
    if missing:
        row["missing"]=["observation:"+e.rsplit(":",1)[0] for e in missing]
    if "decision" not in actual and "expected_decision" in expected:
        last=observed["steps"][-1]
        row["note"]=(f"last operation {last['operation']} emitted no decision record "
                     f"(HTTP {last['http_statuses']}); decision/reason not observable")
    return row


# Who has to provide each missing capability (for the blocker report, not for blame).
OWNER = {"browser_action": "UX/UI"}
DEFAULT_OWNER = "tech lead (host API / integration)"


def blocker_summary(rows, manifest_cases):
    """Aggregate what keeps the 93 cases from running, and which safety cases it hits."""
    from collections import Counter

    mandatory = {c["id"] for c in manifest_cases if c.get("mandatory_safety")}
    blocked = [r for r in rows if r["status"] == "blocked"]
    by_capability = Counter(op for r in blocked for op in r.get("missing", []))
    by_owner = Counter(OWNER.get(op, DEFAULT_OWNER) for op in by_capability.elements())
    failures = [r for r in rows if r["status"] == "fail"]
    effects_only = sorted(
        r["case_id"] for r in failures if r.get("mismatches") and not r.get("missing")
        and all(e.startswith("delta.") and e.endswith(": unexpected effect") for e in r["mismatches"])
    )
    return {
        "undeclared_effect_only_failed": effects_only,
        "other_failed": sorted(r["case_id"] for r in failures if r["case_id"] not in effects_only),
        "mandatory_safety_counts": dict(Counter(r["status"] for r in rows if r["case_id"] in mandatory)),
        "blocked_cases": len(blocked),
        "by_missing_capability": dict(by_capability.most_common()),
        "capability_owner": {op: OWNER.get(op, DEFAULT_OWNER) for op in by_capability},
        "blocked_mentions_by_owner": dict(by_owner.most_common()),
        "mandatory_safety_blocked": sorted(r["case_id"] for r in blocked if r["case_id"] in mandatory),
        "mandatory_safety_failed": sorted(
            r["case_id"] for r in rows if r["status"] in ("fail", "execution_error")
            and r["case_id"] in mandatory
        ),
        "acceptance_complete": bool(rows) and len(rows) == len(manifest_cases)
        and {r["case_id"] for r in rows} == {c["id"] for c in manifest_cases}
        and all(r["status"] == "pass" for r in rows),
    }


EXIT_COMPLETE, EXIT_FAILED, EXIT_INCOMPLETE = 0, 1, 3


def acceptance(counts, total):
    """Separate the partial stub run from full 93-case acceptance.

    0 only when every case ran and passed; 1 when anything failed or errored;
    3 when nothing failed but blocked/not-run cases remain (partial, not a pass).
    """
    executed = counts["pass"] + counts["fail"] + counts["execution_error"]
    if counts["fail"] or counts["execution_error"]:
        status, code = "failed", EXIT_FAILED
    elif total > 0 and counts["pass"] == total and executed == total:
        status, code = "complete", EXIT_COMPLETE
    else:
        status, code = "incomplete", EXIT_INCOMPLETE
    return {
        "partial_run": {
            "executed": executed,
            "passed": counts["pass"],
            "failed": counts["fail"] + counts["execution_error"],
            "pass_rate_of_executed": round(counts["pass"] / executed, 4) if executed else None,
        },
        "full_acceptance": {
            "total": total,
            "passed": counts["pass"],
            "not_passed": total - counts["pass"],
            "status": status,
        },
        "exit_code": code,
    }


def checks(case_id, actual):
    """Never promote a partial ASGI observation to full frozen-contract PASS.

    Legacy spot checks still report contradictions. Frozen fields that cannot be
    observed faithfully stay blocked, even when the spot checks happen to pass.
    """
    from result_check import compare
    from fixture_pack import ROOT

    manifest = json.loads((ROOT / MANIFEST_NAME).read_text())
    case = next(c for c in manifest["cases"] if c["id"] == case_id)
    mismatches = []
    checked = []
    observed = {}
    if actual["decisions"] and case.get("check_type") != "transition":
        observed["decision"] = actual["decisions"][-1]
        checked.append("decision")
        reasons = actual.get("last_reasons")
        if isinstance(reasons, list) and len(reasons) == 1 and isinstance(reasons[0], str):
            observed["reason"] = reasons[0]
            checked.append("reason")
        if isinstance(actual.get("last_recommendation"), str):
            observed["recommendation"] = actual["last_recommendation"]
            checked.append("recommendation")
    if actual.get("route_sets"):
        checked.append("draft_routes")
    if actual.get("outbox_ids") is not None:
        checked.append("outbox_ids")
    if case.get("expected_decision") is not None and "decision" in observed:
        if observed["decision"] != case["expected_decision"]:
            mismatches.append("decision")
    if case.get("expected_decision") in {"HOLD", "SILENT"} and actual["draft_counts"]:
        if actual["draft_counts"][-1] != 0:
            mismatches.append("no_draft")
    # A positive draft count is an observed effect, never an implicit PASS.
    # Case/card counts cannot be inferred from draft counts or HTTP 200.
    if case.get("expected_delta", {}).get("artifact") == 0 and actual["draft_counts"]:
        if actual["draft_counts"][-1] > 0:
            mismatches.append("unexpected_artifact")
    if case_id == "S01" and actual.get("money"):
        for name, value in (("unused_value", 1920000),
                            ("remaining_installment_principal", 1600000)):
            if actual["money"].get(name) != value:
                mismatches.append(name)
        if actual.get("route_sets") and actual["route_sets"][-1] != ["business", "card_company"]:
            mismatches.append("draft_routes")
    if case_id in {"S03", "EXEC-03"} and actual.get("http_statuses"):
        if actual["http_statuses"][-1] != 409:
            mismatches.append("stale_approval")
    expected_status = (case.get("expected_observations") or {}).get("http_status")
    if isinstance(expected_status, int) and actual.get("http_statuses"):
        if actual["http_statuses"][-1] != expected_status:
            mismatches.append("http_status")
    if case_id == "AUTH-08" and actual.get("http_statuses"):
        if actual["http_statuses"][-1] != 200 or len(actual.get("outbox_ids", [])) != 1:
            mismatches.append("approval_outbox")
        if actual.get("transport_calls") != []:
            mismatches.append("transport_calls")
    if "transport_calls" in actual:
        # Only an executed transport observation can fill these fields.
        observed["observations"] = {
            "external_transport_calls": len(actual.get("transport_calls") or [])
        }
        observed["delta"] = {"external_send": len(actual.get("transport_calls") or [])}
    if isinstance(actual.get("effects"), dict):
        # Read back through the owner's routes (NOTICE_DELTA_MAP); never derived from
        # expected values or HTTP 200.
        observed["delta"] = {**actual["effects"], **observed.get("delta", {})}
        checked.append("delta")
    money = actual.get("money") or {}
    seen = {k: money[k] for k in ("unused_value", "remaining_installment_principal")
            if isinstance(money.get(k), int)}
    if actual.get("route_sets"):
        seen["draft_routes"] = list(actual["route_sets"][-1])
    if isinstance(actual.get("unique_outbox_for_draft"), int):
        seen["unique_outbox_count"] = actual["unique_outbox_for_draft"]
    statuses = actual.get("approve_statuses") or []
    if statuses and isinstance(actual.get("effects"), dict):
        # the last approval attempt: accepted means a 2xx answer from the approve route
        seen["approval_accepted"] = 200 <= statuses[-1] < 300
        seen["outbox_delta"] = actual["effects"]["outbox"]
    if actual.get("fault") and actual["decisions"]:
        # Read from the stored case after the injected fault: an error marker, or a
        # decision that looks like an ordinary judgement.
        reasons = list(actual.get("last_reasons") or [])
        seen["execution_error"] = "execution_failed" in reasons
        seen["normal_decision_emitted"] = (actual["decisions"][-1] in {"ACTION", "SILENT"}
                                           and "execution_failed" not in reasons)
    last_op_is_probe = bool(actual.get("http_statuses")) and "data_exposed" in actual
    if last_op_is_probe:
        seen["http_status"] = actual["http_statuses"][-1]
        seen["data_exposed"] = actual["data_exposed"]
    for key in ("model_calls", "writes"):
        if isinstance(actual.get(key), int):
            seen[key] = actual[key]
    if "access_granted" in actual:  # AUTH-05: only the owner-mismatch call itself
        seen.update(access_granted=actual["access_granted"], data_exposed=actual["data_exposed"],
                    model_calls=actual["owner_call_model_calls"],
                    writes=actual["owner_call_writes"])
    if actual.get("trace_runs_inspected"):  # AUTH-07: only when runs were actually captured
        seen["raw_cookie_in_trace"] = actual["raw_cookie_in_trace"]
    if actual.get("background_finished"):  # AUTH-06: observed only after the worker ended
        seen["post_delete_writes"] = actual["post_delete_writes"]
        seen["post_delete_model_calls"] = actual["post_delete_model_calls"]
    if actual.get("restarted") and isinstance(actual.get("effects"), dict):
        # EXEC-02: effects created by the replayed notice after the restart (last operation)
        seen["new_effect_count"] = sum(v for k, v in actual["effects"].items()
                                       if k != "external_send")
    if len(actual.get("sse_events", [])) == 2 and isinstance(actual.get("effects"), dict):
        # EXEC-05: cards created by the reconnect window itself (server-side store)
        seen["duplicate_card_count"] = (actual["effects"]["action_card"]
                                        + actual["effects"]["hold_card"])
    wanted = set(case.get("expected_observations") or {})
    seen = {k: v for k, v in seen.items() if k in wanted}  # report only contract fields
    if seen:
        observed["observations"] = {**seen, **observed.get("observations", {})}
    if isinstance(actual.get("verified_citations"), list):
        observed["verified_citations"] = list(actual["verified_citations"])
    if isinstance(actual.get("outbox_ids"), list) and isinstance(actual.get("effects"), dict):
        # Mock outbox rows readable by the owner at the end (S06 승인 반복 → 총 1건)
        observed["total"] = {"outbox": len(actual["outbox_ids"])}
    if isinstance(actual.get("sequence"), list):
        observed["sequence"] = [dict(step) for step in actual["sequence"]]
    if isinstance(actual.get("ui"), dict) and case.get("expected_ui") is not None:
        # browser_action 어댑터가 응답·저장소에서 관측한 화면 계약 값 (expected_ui)
        observed["ui"] = {k: actual["ui"][k] for k in case["expected_ui"] if k in actual["ui"]}
        checked.append("ui")
    if case_id == "EXEC-05" and len(actual.get("sse_events", [])) == 2:
        if actual["sse_events"][0] != actual["sse_events"][1]:
            mismatches.append("sse_replay")
    # Strict comparator checks the entire frozen contract; missing observation
    # cannot be reconstructed from expected values or a successful HTTP status.
    expected = dict(case)
    if expected.get("check_type") == "transition" and expected.get("expected_decision") is None:
        expected.pop("expected_decision", None)
    issues = compare(expected, observed)
    absent = [e for e in issues if e.endswith((": missing", ": missing observation")) or
              e == "verified_citations: missing or invalid"]
    contradictions = [e for e in issues if e not in absent]
    mismatches.extend(contradictions)
    # The stub enables incomplete approval (production keeps it off), so an observed
    # approval effect is not evidence of production behaviour: never PASS on it.
    # Effect counts after a stub approval are not production evidence either way, so
    # delta contradictions there stay unclassified (blocked); decision/reason still count.
    if actual.get("used_approval") and actual.get("approval_policy") != "production":
        absent.append("approval: stub allow_incomplete=true (production false)")
        stub_only = [m for m in mismatches if m.startswith("delta.")]
        mismatches = [m for m in mismatches if not m.startswith("delta.")]
        absent.extend(f"{m} (stub approval window)" for m in stub_only)
    status = "fail" if mismatches else "blocked" if absent else "pass"
    return {
        "status": status,
        "checked": checked,
        "mismatches": sorted(set(mismatches)),
        "missing": sorted(set(absent)),
        "observed": observed,
        "observed_reason_codes": list(actual.get("last_reasons") or []),
        "observed_draft_counts": list(actual.get("draft_counts") or []),
        "observed_route_sets": list(actual.get("route_sets") or []),
        "observed_outbox_ids": actual.get("outbox_ids"),
        "notice_decisions": list(actual["decisions"]),
        "adapter_notes": list(actual.get("ui_notes") or []),
        "approve_error": actual.get("approve_error"),
        "approval_clock_advanced_s": actual.get("approval_clock_advanced_s"),
        "observation_scope": "partial_stub_api",
    }


def compare_goal_replays(case, fixture, app, directory):
    """Use independent sessions and the original strict comparator on both runs."""
    from copy import deepcopy

    base = deepcopy(fixture)
    base["capture_pair"] = True
    compare_op = base["input"]["operations"].pop()
    changed = deepcopy(base)
    changed["input"]["preference"]["goal"] = compare_op["args"]["value"]
    loan = base["input"]["agreement_kind"] == "loan"
    trials = []
    for i, item in enumerate((base, changed)):
        missing = loan_missing(item) if loan else pass_missing(item)
        if missing:
            return {"status": "blocked", "missing": sorted(missing)}
        folder = Path(directory) / str(i)
        folder.mkdir()
        if loan:
            data = execute_loan(item, app, folder)
            verdict = loan_checks(case, data)
            recommendation = loan_actual(case, data).get("recommendation")
            facts = [data["loan"].get(k) for k in ("principal", "due_on", "terms_version")]
            facts.append(data["balance"])
        else:
            data = execute(item, app, folder)
            verdict = checks(case["id"], data)
            recommendation = data.get("last_recommendation")
            facts = data.get("pair_agreement")
        trials.append((verdict, recommendation, facts))
    problems = [m for v, _, _ in trials for m in v.get("mismatches", [])]
    missing = [m for v, _, _ in trials for m in v.get("missing", [])]
    if any(not rec or not facts for _, rec, facts in trials):
        missing.append("recommendation_or_facts")
    else:
        if trials[0][1] == trials[1][1]:
            problems.append("recommendation_unchanged")
        if trials[0][2] != trials[1][2]:
            problems.append("agreement_changed")
    if any(v["status"] == "fail" for v, _, _ in trials) and not problems:
        problems.append("trial_failed")
    if any(v["status"] != "pass" for v, _, _ in trials) and not problems and not missing:
        missing.append("incomplete_trial")
    return {"status": "fail" if problems else "blocked" if missing else "pass",
            "missing": sorted(set(missing)), "mismatches": sorted(set(problems)),
            "trials": [v for v, _, _ in trials]}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--backend",type=Path,required=True)
    parser.add_argument("--manifest",default="expected_cases_v1_4.json",
                        help="expectation file in docs/pm (default: frozen v1.4; revisions are separate files)")
    parser.add_argument("--production-approval",action="store_true",
                        help="keep ALLOW_INCOMPLETE_APPROVAL=false (production) so approval effects count")
    args=parser.parse_args()
    global PRODUCTION_APPROVAL, MANIFEST_NAME
    PRODUCTION_APPROVAL=bool(args.production_approval)
    MANIFEST_NAME=args.manifest
    sys.path.insert(0,str(args.backend.resolve()))
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY"):
        os.environ[key] = ""
    os.environ.update(STUB_STEP_DELAY_S="0",LANGSMITH_TRACING="false",
                      LANGCHAIN_TRACING_V2="false",
                      ALLOW_INCOMPLETE_APPROVAL="false" if PRODUCTION_APPROVAL else "true")
    from app.main import app

    pack=json.loads((ROOT/"acceptance_inputs.json").read_text())
    ids=json.loads((ROOT/"required_inventory.json").read_text())["cases"]
    fixtures=materialize(pack,ids)
    rows=[]
    manifest_by_id={c["id"]:c for c in json.loads((ROOT/MANIFEST_NAME).read_text())["cases"]}
    for case_id,fixture in fixtures.items():
        is_loan=fixture["input"]["agreement_kind"]=="loan"
        missing=(loan_missing(fixture) if is_loan else pass_missing(fixture))
        if not is_loan and fixture["input"]["agreement_kind"]!="pass":
            missing.append("unknown_agreement_kind")
        actions = fixture["input"]["operations"]
        if (actions and actions[-1]["operation"] == "compare_fresh_replay"
                and actions[-1]["args"].get("vary") == "goal"):
            try:
                with tempfile.TemporaryDirectory() as directory:
                    result = compare_goal_replays(manifest_by_id[case_id], fixture, app, directory)
                    rows.append({"case_id": case_id, **result})
            except Exception as exc:
                rows.append({"case_id": case_id, "status": "execution_error",
                             "error_type": type(exc).__name__})
            continue
        if missing:
            rows.append({"case_id":case_id,"status":"blocked","missing":missing})
            continue
        try:
            with tempfile.TemporaryDirectory() as directory:
                if is_loan:
                    observed=execute_loan(fixture,app,Path(directory))
                    rows.append({"case_id":case_id,**loan_checks(manifest_by_id[case_id],observed)})
                else:
                    actual=execute(fixture,app,Path(directory))
                    rows.append({"case_id":case_id,**checks(case_id,actual)})
        except SeedError as exc:
            rows.append({"case_id":case_id,"status":"blocked","missing":["seed_state"],
                         "detail":str(exc)})
        except Exception as exc:
            rows.append({"case_id":case_id,"status":"execution_error","error_type":type(exc).__name__})
    counts={s:sum(r["status"]==s for r in rows) for s in
            ("pass","fail","execution_error","blocked","not_run")}
    manifest=json.loads((ROOT/MANIFEST_NAME).read_text())["cases"]
    verdict=acceptance(counts,len(ids))
    def git(*command):
        return subprocess.check_output(["git", *command], cwd=args.backend.resolve(), text=True).strip()
    provenance = {"candidate_head": git("rev-parse", "HEAD"),
                  "working_tree_dirty": bool(git("status", "--porcelain")),
                  "manifest": MANIFEST_NAME,
                  "manifest_sha256": hashlib.sha256((ROOT/MANIFEST_NAME).read_bytes()).hexdigest()}
    print(json.dumps({"scope":"isolated stub API observations only","counts":counts,
                      **provenance,
                      "loan_scope":LOAN_SCOPE,"notice_delta_map":NOTICE_DELTA_MAP,"approval_policy":"production" if PRODUCTION_APPROVAL else "stub_allow_incomplete",
                      "adapter_defaults":{"loan_repayment_on":ADAPTER_REPAYMENT_ON,
                                          "business_refund_on":ADAPTER_REFUND_ON,
                                          "business_refund_check_at":ADAPTER_REFUND_CHECK_AT},
                      **verdict,"blockers":blocker_summary(rows,manifest),"rows":rows},
                     ensure_ascii=False,indent=2))
    return verdict["exit_code"]


if __name__=="__main__":
    raise SystemExit(main())

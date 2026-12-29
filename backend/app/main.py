import logging
import os
from functools import partial

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agents.main_agent import make_main_model
from app.api import (
    analytics,
    approvals,
    auth,
    billing,
    bizstatus,
    briefings,
    cases,
    check,
    connectors,
    cooldowns,
    event_log,
    family,
    goals,
    ingest,
    internal,
    law,
    loans,
    market,
    market_ext,
    memory,
    notices,
    notifications,
    opportunity,
    p0b,
    pass_tools,
    passes,
    personal,
    preferences,
    prepay,
    profile,
    publicdata,
    push,
    receipt,
    reconciliation,
    refunds,
    session,
    share_loan,
    stream,
    support,
    tasks_ext,
    twin,
    usage,
    v15,
    voice,
)
from app.auth import make_kakao_provider, make_provider
from app.award import api as award_api
from app.billing.store import BillingRegistry
from app.bizstatus import get_provider as make_status_provider
from app.check import service as check_service
from app.check.limiter import CheckAnalyzeRateLimiter
from app.check.store import CheckRegistry, GuestCheckCache
from app.config import get_settings
from app.connectors.google import make_workspace_provider
from app.connectors.tokens import ConnectorKeyMissing
from app.events.event_log import EventLogRegistry
from app.family.store import FamilyRegistry
from app.graph.classify import make_classifier
from app.graph.drafting import make_writer
from app.graph.evidence import EvidenceFinder
from app.graph.personal_step import make_personal_model
from app.ingest import service as ingest_service
from app.ingest.store import IngestRegistry
from app.market.registry import MarketRegistry
from app.passes.ocr import make_parser
from app.scheduler.runner import install as install_scheduler
from app.session import SessionCreateLimiter, expired_hooks, make_registry
from app.share.store import LoanShareRegistry
from app.support import service as support_service
from app.support.store import SupportRegistry
from app.usage.request_scope import UserBudgetScopeMiddleware
from app.voice.provider import make_voice_provider

settings = get_settings()
settings.validate_deployment()
# LangSmith: .env 값은 설정 객체에만 들어온다.
# 추적이 켜져 있으면 LangChain이 읽는 환경 변수로 넘긴다
if settings.langsmith_tracing and settings.langsmith_api_key:
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)
from app.usage.service_budget import (  # noqa: E402
    SERVICE_BUDGET,
    PgBudgetStore,
    ServiceBudgetExceeded,
)

app = FastAPI(title="langsmith-kch")


@app.exception_handler(ConnectorKeyMissing)
def _connector_key_missing(_request: Request, _exc: ConnectorKeyMissing) -> JSONResponse:
    """운영에서 암호화 키가 없으면 토큰을 저장·복호화하지 않고 503 (대체 키로 저장하지 않음)."""
    return JSONResponse(
        {"error": "connector_key_missing", "detail": "외부 연결 암호화 키가 설정되지 않았어요"},
        status_code=503,
    )


@app.exception_handler(ServiceBudgetExceeded)
def _service_budget_exceeded(_request: Request, exc: ServiceBudgetExceeded) -> JSONResponse:
    """서비스 전체 하루 AI 사용 한도를 넘었다. 세션을 새로 만들어도 같은 응답이다."""
    return JSONResponse(
        {
            "error": "service_budget_exceeded",
            "kind": exc.kind,
            "detail": "오늘 서비스 전체 AI 사용 한도에 도달했어요. 내일 다시 시도해 주세요",
        },
        status_code=429,
        headers={"Retry-After": "3600"},
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,  # 세션 쿠키. 화면 fetch는 credentials: "include"
    allow_methods=["*"],
    allow_headers=["*"],
)

# 요청 세션 쿠키 → 사용자 LLM 한도 subject(contextvar). 앱 시작 때 만든 공용 모델도
# 요청마다 그 사용자의 일·월 한도로 차감·차단되게 한다 (app/usage/request_scope.py)
app.add_middleware(UserBudgetScopeMiddleware)

# DATABASE_URL이 있으면 Postgres 세션·저장소(재시작해도 남음), 없으면 메모리 (app/session.py)
app.state.sessions = make_registry(settings)
_pool = getattr(app.state.sessions, "pool", None)
# 비회원 안심 점검 기록·공유 토큰 저장소(세션과 별개). DATABASE_URL이 있으면 Postgres에 영속
app.state.check_registry = CheckRegistry(_pool)
# 비회원 점검 임시 캐시(TTL) — DATABASE_URL이 있으면 PostgreSQL 공유 테이블(다중 워커·재시작 일관),
# 없으면 프로세스 메모리
app.state.guest_check_cache = GuestCheckCache(ttl_s=int(settings.guest_check_ttl_s), pool=_pool)
# 비회원 점검이 만료돼 지워지면 그 점검의 공유 링크도 같이 파기한다 (S-16)
app.state.guest_check_cache.on_expired = lambda check_ids: check_service.purge_owned_shares(
    app.state.check_registry, check_ids=check_ids
)
# 비회원 점검(/api/check/analyze) 남용 방지 레이트리밋 — 세션/IP당 분당·시간당 결정형.
# DATABASE_URL이 있으면 PostgreSQL 공유 테이블로 다중 워커 한도를 일관되게 센다
app.state.check_analyze_limiter = CheckAnalyzeRateLimiter(pool=_pool)
# 서비스·사용자별 LLM 사용 한도: DATABASE_URL이 있으면 Postgres 공유 테이블, 없으면 메모리 유지
if _pool is not None:
    SERVICE_BUDGET.bind_store(PgBudgetStore(_pool))
# UI-06 차용 상대방 공유 링크 · UI-12 장기 업무 이벤트 로그 저장소(같은 pool 사용)
app.state.share_registry = LoanShareRegistry(_pool)
app.state.event_log_registry = EventLogRegistry(_pool)
try:  # 예전에 지워진 세션이 남긴 이벤트(차용 링크 주소·잔액)를 정리한다
    app.state.event_log_registry.delete_orphans()
except Exception:
    logging.getLogger(__name__).exception("남은 진행 이벤트를 정리하지 못했습니다")
# Phase 5: 가족 이용권 공유·결제 상태 머신 저장소(계정 간 레코드, 같은 pool에 영속)
app.state.family_registry = FamilyRegistry(_pool)
app.state.billing_registry = BillingRegistry(_pool)
# 자동 수집(수신 토큰·이벤트·사람별 타임라인) 저장소 — 세션·계정이 지워지면 바로 파기한다
app.state.ingest_registry = IngestRegistry(_pool)
try:  # 보관 기간이 지난 기록 정리. 스케줄러가 켜져 있으면 한 시간마다, 꺼져 있으면 시작할 때만 한다
    ingest_service.purge_expired(app.state.ingest_registry)
except Exception:
    logging.getLogger(__name__).exception("자동 수집 기록을 정리하지 못했습니다")
# 고객 문의·신고 접수(B17) 저장소 — 세션과 별도의 공용 저장소
app.state.support_registry = SupportRegistry(_pool)
# 게스트 세션이 만료되면 문의·신고는 식별자와 내용을, 차용·점검 공유 링크는 통째로 지운다
app.state.sessions.on_guest_expired = expired_hooks(
    partial(support_service.anonymize_sessions, app.state.support_registry),
    lambda session_ids: app.state.share_registry.delete_owned(session_ids=session_ids),
    lambda session_ids: check_service.purge_owned_shares(
        app.state.check_registry, session_ids=session_ids
    ),
    lambda session_ids: ingest_service.purge_owner(
        app.state.ingest_registry, session_ids=session_ids
    ),
    lambda session_ids: app.state.event_log_registry.delete_scopes(session_ids),
)
# 장터 매물·신청·대화·협의·인계 — 두 사용자가 함께 보는 공용 저장소
app.state.market_registry = MarketRegistry(_pool)
app.state.session_limiter = SessionCreateLimiter(
    settings.session_create_limit, settings.session_create_window_s
)
app.state.step_delay = settings.stub_step_delay_s
# 공지 분류기: OPENAI_API_KEY가 있으면 LLM, 없으면 단어 규칙 (app/graph/classify.py)
# E03: settings를 넘겨 공지 본문 난도별 모델 선택(OPENAI_MODEL_* 미설정 시 OPENAI_MODEL 폴백)
app.state.classifier = make_classifier(
    settings.openai_api_key, settings.openai_model, settings=settings
)
# 요청서 작성기: 키가 있으면 요청서 작성 AI(#15), 없으면 같은 검사를 거치는 규칙 문장
app.state.writer = make_writer(settings.openai_api_key)
# 근거 조항 검색(#30) + 인용 검증(#29). 처음 쓸 때 색인을 만든다. 승인 직전 확인에도 쓴다
app.state.evidence = EvidenceFinder(settings.rag_sources_dir)
app.state.allow_incomplete = settings.allow_incomplete_approval
# #20 Personal 판단 보조: 키가 있으면 공지 경로에서 부른다 (낮추기만, app/graph/personal_step.py)
app.state.personal_model = make_personal_model(
    settings.openai_api_key, settings.openai_model, settings=settings
)
# Deep Agents 메인 + 하위 3역할: 키가 있고 DEEP_AGENT_NOTICE_REVIEW가 켜져 있으면 폐업 공지 흐름에서
# 요청서를 만들기 직전에 교차 검토한다 (실패하면 HOLD로 낮추기만, app/graph/notice_graph.py)
app.state.main_model = (
    make_main_model(settings.openai_api_key, settings.openai_model, settings=settings)
    if settings.deep_agent_notice_review
    else None
)
# 사업자 상태 조회: NTS_SERVICE_KEY가 있으면 국세청, 없으면 가짜 명부 (app/bizstatus)
app.state.status_provider = make_status_provider()
app.state.status_as_of = None  # 시연·시험용 고정 날짜 (YYYY-MM-DD). None이면 오늘(KST)
# OAuth provider: Google 키가 있으면 Google, 없으면 로컬·테스트용 stub (app/auth/provider.py)
app.state.oauth_provider = make_provider(settings)
app.state.kakao_provider = make_kakao_provider(settings)
# 문서 인식: OPENAI_API_KEY가 있으면 Vision, 없으면 규칙 추출 stub (app/passes/ocr.py)
app.state.pass_parser = make_parser(settings)
# 음성 STT·TTS: OPENAI_API_KEY가 있으면 OpenAI, 없으면 stub (app/voice/provider.py)
app.state.voice_provider = make_voice_provider(settings)
# Google Workspace 연동: GOOGLE_OAUTH_*가 있으면 Google, 없으면 stub (app/connectors/google.py)
app.state.workspace_provider = make_workspace_provider(settings)
# Wave 3: 설정·Web Push transport (기본은 pywebpush, 테스트는 바꿔 끼운다)
app.state.settings = settings
app.state.push_transport = None
# 스케줄러 실행기 + POST /api/internal/tick 토큰 (Wave 2). SCHEDULER_ENABLED일 때만 백그라운드 루프
install_scheduler(app, settings)
for r in (
    session.router,
    auth.router,
    notices.router,
    cases.router,
    # /api/passes/refund-checks · prepay-deadlines가 /api/passes/{pass_id}에 먹히지 않도록 먼저 둔다
    refunds.router,
    prepay.router,
    passes.router,
    approvals.router,
    stream.router,
    loans.router,
    notifications.router,
    opportunity.router,
    bizstatus.router,
    cooldowns.router,
    push.router,
    briefings.router,
    profile.router,
    personal.router,
    memory.router,
    preferences.router,
    internal.router,
    voice.router,
    goals.router,
    law.router,
    connectors.router,
    p0b.router,
    publicdata.router,
    award_api.router,
    # /api/evidence-items/search가 v15의 /api/evidence-items/{evidence_id}보다 먼저 잡히게 앞에 둔다
    pass_tools.router,
    v15.router,
    check.router,
    twin.router,
    market.router,
    market_ext.router,
    support.router,
    usage.router,
    share_loan.router,
    event_log.router,
    family.router,
    receipt.router,
    billing.router,
    tasks_ext.router,
    analytics.router,
    ingest.router,
    reconciliation.router,
):
    app.include_router(r)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "openai_configured": bool(settings.openai_api_key),
        "langsmith_tracing": settings.langsmith_tracing,
        "scheduler_enabled": settings.scheduler_enabled,
    }


@app.get("/health/ready")
def health_ready() -> dict:
    """운영 준비 상태 (G05). 비밀값 없이 저장소·스케줄러·연동 설정 상태만 돌려준다."""
    from datetime import UTC, datetime

    from app.publicdata import service as publicdata_service

    registry = app.state.sessions
    pool = getattr(registry, "pool", None)
    db: dict = {"kind": "postgres" if pool is not None else "memory"}
    db_ok = True
    if pool is not None:
        try:
            with pool.connection() as conn:
                row = conn.execute("SELECT 1").fetchone()
            db["ping"] = "ok" if row and row[0] == 1 else "unexpected"
            db_ok = db["ping"] == "ok"
        except Exception as e:  # noqa: BLE001
            db["ping"] = "error"
            db["error"] = type(e).__name__
            db_ok = False
    else:
        db["ping"] = "skipped"
        db["durable"] = False
    pd_status = publicdata_service.get_status(settings)
    ws = getattr(app.state, "workspace_provider", None)
    guest_cache = getattr(app.state, "guest_check_cache", None)
    runner = getattr(app.state, "tick_runner", None)
    last_tick = getattr(runner, "last_report", None) or {}
    return {
        "status": "ok" if db_ok else "degraded",
        "checks": {
            "database": db,
            "scheduler": {
                "enabled": bool(settings.scheduler_enabled),
                "runner_installed": runner is not None,
                "consecutive_failures": getattr(runner, "consecutive_failures", 0),
                "last_failure_at": getattr(runner, "last_failure_at", None),
                "state_scope": "process",
                "last_failed_sessions": last_tick.get("failed_sessions", 0),
                "last_deferred_sessions": last_tick.get("deferred_sessions", 0),
                "last_state_write_failures": last_tick.get("state_write_failures", 0),
            },
            "connectors": {
                "google_mode": getattr(ws, "mode", "stub"),
                "google_configured": bool(getattr(ws, "configured", True)),
                "oauth_mode": getattr(getattr(app.state, "oauth_provider", None), "mode", None)
                or type(getattr(app.state, "oauth_provider", None)).__name__,
            },
            "public_data": {
                "connected": pd_status["connected"],
                "connection_pending": pd_status["connection_pending"],
            },
            "config": {
                "production_mode": bool(settings.production_mode),
                "session_cookie_secure": bool(settings.session_cookie_secure),
                "cors_origin_count": len(settings.cors_origins),
                "approval_ttl_s": settings.approval_ttl_s,
            },
            # 운영 안전 스위치 — 켜짐/설정 여부만 보여 준다. 비밀값(토큰·시크릿 원문)은 싣지 않는다
            "guards": {
                "payment_test_mode": bool(settings.payment_test_mode),
                "voice_allow_paid_fallback": bool(settings.voice_allow_paid_fallback),
                "seed_demo_fixtures": bool(settings.seed_demo_fixtures),
                "demo_fixtures_enabled": bool(settings.demo_fixtures_enabled),
                "billing_webhook_secret_set": bool(settings.billing_webhook_secret.strip()),
                "internal_tick_token_set": bool(settings.internal_tick_token.strip()),
            },
            # 비회원 점검 임시 캐시 저장 위치 (DATABASE_URL이 있으면 PostgreSQL 공유 테이블)
            "guest_cache": {
                "kind": "postgres" if getattr(guest_cache, "pool", None) is not None else "memory",
                "ttl_s": int(getattr(guest_cache, "ttl_s", settings.guest_check_ttl_s)),
            },
        },
        "checked_at": datetime.now(UTC).isoformat(),
    }

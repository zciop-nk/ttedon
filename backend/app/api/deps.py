from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.approval.store import InMemoryStore
from app.events.event_log import EventLogRegistry
from app.ingest.store import IngestRegistry
from app.market.registry import MarketRegistry, MarketStore
from app.session import COOKIE
from app.share.store import LoanShareRegistry
from app.support.store import SupportRegistry

NO_SESSION = "세션이 없거나 만료됐어요. POST /api/session으로 다시 시작해 주세요"


def get_store(request: Request) -> InMemoryStore:
    """쿠키의 세션 저장소. 없거나 만료면 401. 다른 세션의 사건·요청서는 404로만 보인다."""
    store = request.app.state.sessions.get(request.cookies.get(COOKIE))
    if store is None:
        raise HTTPException(401, NO_SESSION)
    return store


Store = Annotated[InMemoryStore, Depends(get_store)]


def market_registry(request: Request) -> MarketRegistry:
    """장터 공용 저장소. 앱 시작 때 만들지 않았으면(테스트 등) 세션과 같은 pool로 만든다."""
    reg = getattr(request.app.state, "market_registry", None)
    if reg is None:
        pool = getattr(request.app.state.sessions, "pool", None)
        reg = request.app.state.market_registry = MarketRegistry(pool)
    return reg


def support_registry(request: Request) -> SupportRegistry:
    """문의·신고 공용 저장소. 앱 시작 때 만들지 않았으면(테스트 등) 세션과 같은 pool로 만든다."""
    reg = getattr(request.app.state, "support_registry", None)
    if reg is None:
        pool = getattr(request.app.state.sessions, "pool", None)
        reg = request.app.state.support_registry = SupportRegistry(pool)
    return reg


def share_registry(request: Request) -> LoanShareRegistry:
    """차용 공유 링크 저장소. 앱 시작 때 만들지 않았으면(테스트 등) 세션과 같은 pool로 만든다."""
    reg = getattr(request.app.state, "share_registry", None)
    if reg is None:
        pool = getattr(request.app.state.sessions, "pool", None)
        reg = request.app.state.share_registry = LoanShareRegistry(pool)
    return reg


def event_log_registry(request: Request) -> EventLogRegistry:
    """차용 진행·공유 이벤트 로그. 없으면 세션과 같은 pool로 만든다."""
    reg = getattr(request.app.state, "event_log_registry", None)
    if reg is None:
        pool = getattr(request.app.state.sessions, "pool", None)
        reg = request.app.state.event_log_registry = EventLogRegistry(pool)
    return reg


def ingest_registry(request: Request) -> IngestRegistry:
    """자동 수집(수신 토큰·이벤트·타임라인) 저장소. 없으면 세션과 같은 pool로 만든다."""
    reg = getattr(request.app.state, "ingest_registry", None)
    if reg is None:
        pool = getattr(request.app.state.sessions, "pool", None)
        reg = request.app.state.ingest_registry = IngestRegistry(pool)
    return reg


def get_market(request: Request, store: Store) -> MarketStore:
    """지금 사용자가 볼 수 있는 장터. 세션이 없으면 Store에서 먼저 401."""
    sessions = request.app.state.sessions
    session_id = sessions.session_id_for_cookie(request.cookies.get(COOKIE))
    if session_id is None:
        raise HTTPException(401, NO_SESSION)
    return MarketStore(market_registry(request), sessions, session_id, store)


Market = Annotated[MarketStore, Depends(get_market)]

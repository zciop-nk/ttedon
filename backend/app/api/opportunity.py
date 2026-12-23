"""기회 탐색 API (F12-03 거래 기회 · E09 기회 탐색).

- GET /api/opportunities — 양도·환불·가격 기회를 결정형 규칙으로 먼저 찾아 알려 준다
  · 장터 공개 매물도 함께 보기 위해 세션 저장소 + MarketStore를 같이 쓴다
  · 기본으로 찾은 기회를 알림함에 한 번만 저장한다(notify=false로 끌 수 있다)
"""

from datetime import date

from fastapi import APIRouter

from app.opportunity import service as opportunity_service

from .deps import Market

router = APIRouter(prefix="/api", tags=["opportunities"])


@router.get("/opportunities")
def list_opportunities(store: Market, as_of: date | None = None, notify: bool = True):
    return opportunity_service.scan_opportunities(store, as_of=as_of, notify=notify)

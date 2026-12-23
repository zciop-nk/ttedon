"""게스트 세션 시작 · 끝내기. 화면은 처음 열 때 POST /api/session을 한 번 부른다."""

import ipaddress
import logging

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.config import get_settings
from app.ingest import service as ingest_service
from app.market.registry import identities_of, purge_identities
from app.session import COOKIE, CapacityFull
from app.support import service as support_service

from .deps import (
    event_log_registry,
    ingest_registry,
    market_registry,
    share_registry,
    support_registry,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["session"])

TOO_MANY = "잠시 뒤 다시 시도해 주세요 (새 세션을 너무 자주 만들었어요)"
FULL = "지금 사용자가 많아요. 잠시 뒤 다시 시도해 주세요"


class SessionOut(BaseModel):
    created: bool  # True = 새 세션(예제 데이터로 시작), False = 기존 세션 계속
    expires_in_s: int  # 마지막 사용 후 이 시간이 지나면 서버에서 만료


def _check_registry(request: Request):
    from app.check.store import CheckRegistry

    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


def _trusted(ip: str, cidrs: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(c, strict=False) for c in cidrs)


_PROXY_WARNED = False


def _warn_unconfigured_proxy(request: Request, peer: str) -> None:
    """프록시 뒤인데 신뢰 설정이 없으면, 모든 사용자가 프록시 IP 하나로 묶여 IP 제한이 공유된다.

    운영자가 TRUSTED_PROXY_CIDRS를 정할 수 있게 **프록시(peer) 대역과 헤더 칸 수만** 한 번 남긴다.
    클라이언트 IP(헤더 값)는 로그에 넣지 않는다.
    """
    global _PROXY_WARNED
    xff = request.headers.get("x-forwarded-for", "")
    if _PROXY_WARNED or not xff:
        return
    _PROXY_WARNED = True
    try:
        net = ipaddress.ip_network(f"{peer}/24", strict=False) if ":" not in peer else None
    except ValueError:
        net = None
    log.warning(
        "x-forwarded-for present but proxy not trusted: peer_net=%s hops_in_header=%d "
        "trusted_proxy_hops=%d — set TRUSTED_PROXY_HOPS/TRUSTED_PROXY_CIDRS (docs/deploy.md)",
        net or "ipv6",
        len([x for x in xff.split(",") if x.strip()]),
        get_settings().trusted_proxy_hops,
    )


def client_key(request: Request) -> str:
    """생성 제한에 쓸 클라이언트 IP.

    - 접속한 쪽(peer)이 믿는 프록시 대역이 아니면 헤더를 무시하고 peer (직접 접속 우회 차단)
    - 헤더는 오른쪽부터 최대 hops칸, 믿는 프록시 주소를 건너뛴 첫 주소를 클라이언트로 본다
      → 홉 수를 실제보다 크게 잡아도 클라이언트가 넣은 왼쪽 값까지 가지 않는다 (리뷰 006 라운드 3)
    """
    s = get_settings()
    peer = request.client.host if request.client else "unknown"
    if s.trusted_proxy_hops == 0 or not _trusted(peer, s.trusted_proxy_cidrs):
        _warn_unconfigured_proxy(request, peer)
        return peer
    chain = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
    client = peer
    for ip in reversed(chain[-s.trusted_proxy_hops :]):
        client = ip
        if not _trusted(ip, s.trusted_proxy_cidrs):
            break
    return client


@router.post(
    "/session",
    response_model=SessionOut,
    responses={201: {"description": "새 세션"}, 429: {}, 503: {}},
)
def start(request: Request, response: Response) -> SessionOut:
    """쿠키가 살아 있으면 그대로 이어 쓰고(200), 없거나 만료면 새로 만든다(201).

    쿠키에는 Max-Age를 두지 않는다(브라우저를 닫을 때까지). 수명은 서버가 마지막 사용 기준으로
    정하고, 만료되면 401 → 화면이 이 API를 다시 부른다 (리뷰 006: 쿠키·서버 수명 불일치 제거).
    """
    reg, s = request.app.state.sessions, get_settings()
    if reg.get(request.cookies.get(COOKIE)) is not None:
        return SessionOut(created=False, expires_in_s=int(reg.ttl_s))
    if not request.app.state.session_limiter.allow(client_key(request)):
        raise HTTPException(429, TOO_MANY, headers={"Retry-After": "60"})
    try:
        session_id, _ = reg.create()
    except CapacityFull:
        raise HTTPException(503, FULL, headers={"Retry-After": "60"}) from None
    response.status_code = 201
    response.set_cookie(
        COOKIE,
        session_id,
        httponly=True,
        samesite=s.session_cookie_samesite,
        secure=s.session_cookie_secure,
        path="/",
    )
    return SessionOut(created=True, expires_in_s=int(reg.ttl_s))


@router.delete("/session", status_code=204)
def end(request: Request, response: Response) -> Response:
    """세션 데이터를 지우고 쿠키를 없앤다 (내 데이터 삭제). 진행 중인 처리도 멈춘다."""
    s = get_settings()
    sessions = request.app.state.sessions
    cookie = request.cookies.get(COOKIE)
    store = sessions.get(cookie)
    if store is not None:
        purge_identities(market_registry(request), identities_of(store))
        user = sessions.user_for_session(cookie)
        data_sid = sessions.session_id_for_cookie(cookie)
        check_ids = [doc_id for doc_id, _v, _b in store.list_docs("check_report")]
        support_service.anonymize_owner(
            support_registry(request),
            principals=[f"user:{user.user_id}"] if user else [],
            session_ids=[data_sid],
        )
        # 상대에게 보낸 차용 확인 링크도 닫고 내용을 지운다
        share_registry(request).delete_owned(
            user_ids=[user.user_id if user else None], session_ids=[data_sid]
        )
        # 자동 수집 수신 토큰·이벤트·타임라인도 즉시 파기한다
        ingest_service.purge_owner(
            ingest_registry(request),
            user_ids=[user.user_id if user else None],
            session_ids=[data_sid],
        )
        # 차용 진행·공유 이벤트(링크 주소·잔액)도 지운다
        event_log_registry(request).delete_scopes([data_sid])
        # 점검 공유 링크(/r/{token})도 즉시 파기한다 (S-16)
        from app.check import service as check_service

        check_service.purge_owned_shares(
            _check_registry(request),
            user_ids=[user.user_id if user else None],
            session_ids=[data_sid],
            check_ids=check_ids,
        )
    sessions.drop(cookie)
    response.status_code = 204
    response.delete_cookie(
        COOKIE,
        path="/",
        httponly=True,
        samesite=s.session_cookie_samesite,
        secure=s.session_cookie_secure,
    )
    return response

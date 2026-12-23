"""계정 로그인 (Wave 1 / 06).

흐름:
  GET  /api/auth/google/login     → provider 동의 화면(로컬은 stub)으로 302
  GET  /api/auth/google/callback  → 코드 교환 → 계정 연결 → 게스트 데이터 승계 → 세션 쿠키
  GET  /api/auth/kakao/login      → 카카오 동의 화면 (KAKAO_LOGIN_ENABLED·REST API 키가 있을 때만)
  GET  /api/auth/kakao/callback   → Google과 같은 흐름 (state·PKCE 확인 → 계정 연결 → 세션 쿠키)
  GET  /api/auth/providers        → 화면이 어떤 로그인 버튼을 실제로 켤지 (키 값은 내보내지 않음)
  POST /api/auth/logout           → 쿠키 끊기 (사용자 데이터는 계정에 남음)
  DELETE /api/account             → 로그인한 계정과 연결된 모든 데이터 삭제 (되돌릴 수 없음)
  GET  /api/me                    → 지금 로그인한 사용자 (게스트면 authenticated=false)

게스트 흐름은 그대로다. 로그인하지 않으면 예전처럼 kch_session 쿠키 하나로 동작한다.
"""

import logging
import secrets

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from app.auth import (
    OAuthError,
    StubOAuthProvider,
    make_kakao_provider,
    make_provider,
    new_pkce_pair,
)
from app.billing import service as billing_service
from app.billing.store import BillingRegistry
from app.config import get_settings
from app.connectors import tokens as connector_tokens
from app.family import service as family_service
from app.family.store import FamilyRegistry
from app.ingest import service as ingest_service
from app.market.registry import identities_of, purge_identities
from app.session import COOKIE
from app.support import service as support_service

from .deps import (
    Store,
    event_log_registry,
    ingest_registry,
    market_registry,
    share_registry,
    support_registry,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])

STATE_COOKIE = "kch_oauth_state"
NOT_CONFIGURED = {"error": "oauth_not_configured", "detail": "로그인 설정이 아직 없어요"}


def split_state_cookie(raw: str) -> tuple[str, str]:
    """state 쿠키 = "<state>.<PKCE verifier>". 둘 다 token_urlsafe라 '.'이 들어가지 않는다."""
    state, _, verifier = raw.partition(".")
    return state, verifier


def _base_url(request: Request) -> str:
    s = get_settings()
    return (s.app_base_url or str(request.base_url)).rstrip("/")


def _callback_url(request: Request, name: str = "google") -> str:
    """로그인 OAuth redirect_uri. 운영에서는 https·APP_BASE_URL origin만 허용한다."""
    from app.connectors.google import validate_redirect_uri

    s = get_settings()
    url = f"{_base_url(request)}/api/auth/{name}/callback"
    return validate_redirect_uri(
        url, production=bool(s.production_mode), app_base_url=s.app_base_url
    )


def _provider(request: Request):
    return getattr(request.app.state, "oauth_provider", None) or make_provider(get_settings())


def _kakao_provider(request: Request):
    """카카오는 꺼져 있으면 None. app.state.kakao_provider가 있으면 그것(테스트 주입)을 쓴다."""
    st = request.app.state
    if hasattr(st, "kakao_provider"):
        return st.kakao_provider
    return make_kakao_provider(get_settings())


def _real(provider, name: str) -> bool:
    """stub이 아닌 실제 provider가 설정돼 있는가 (화면 버튼을 켤지)."""
    return bool(
        provider is not None
        and getattr(provider, "configured", True)
        and not isinstance(provider, StubOAuthProvider)
        and getattr(provider, "name", "") == name
    )


def _set_cookie(response: Response, key: str, value: str, *, max_age: int | None = None) -> None:
    s = get_settings()
    response.set_cookie(
        key,
        value,
        max_age=max_age,
        httponly=True,
        samesite=s.session_cookie_samesite,
        secure=s.session_cookie_secure,
        path="/",
    )


def _clear_cookie(response: Response, key: str) -> None:
    s = get_settings()
    response.delete_cookie(
        key,
        path="/",
        httponly=True,
        samesite=s.session_cookie_samesite,
        secure=s.session_cookie_secure,
    )


@router.get("/auth/providers")
def providers(request: Request):
    """로그인 버튼 상태. true = 누르면 실제 회사 로그인으로 간다. stub·꺼짐은 false(데모)."""
    kakao = _kakao_provider(request)
    return {
        "google": _real(_provider(request), "google"),
        "kakao": _real(kakao, "kakao"),
        "stub": isinstance(_provider(request), StubOAuthProvider),
    }


@router.get("/auth/google/login")
def google_login(request: Request):
    return _login(request, _provider(request), "google")


@router.get("/auth/kakao/login")
def kakao_login(request: Request):
    return _login(request, _kakao_provider(request), "kakao")


@router.get("/auth/google/callback")
def google_callback(request: Request):
    return _callback(request, _provider(request), "google")


@router.get("/auth/kakao/callback")
def kakao_callback(request: Request):
    return _callback(request, _kakao_provider(request), "kakao")


def _login(request: Request, provider, name: str):
    """OAuth 동의 화면으로 보낸다. state·PKCE verifier는 HttpOnly 쿠키에 (CSRF·코드 주입 방지)."""
    if provider is None or not getattr(provider, "configured", True):
        return JSONResponse(NOT_CONFIGURED, status_code=503)
    state = secrets.token_urlsafe(24)
    verifier, challenge = new_pkce_pair()
    from app.connectors.google import WorkspaceError

    try:
        callback = _callback_url(request, name)
    except WorkspaceError as e:
        return JSONResponse({"error": e.code, "detail": str(e)}, status_code=e.status)
    url = provider.authorization_url(state, callback, challenge)
    response = RedirectResponse(url, status_code=302)
    _set_cookie(response, STATE_COOKIE, f"{state}.{verifier}", max_age=600)
    return response


def _callback(request: Request, provider, name: str):
    """provider 콜백. state 확인 → 코드 교환 → 계정 연결 → 기준 세션 쿠키 설정."""
    q = request.query_params
    if err := q.get("error"):
        return JSONResponse(
            {"error": "oauth_denied", "detail": f"로그인이 취소됐거나 거부됐어요: {err}"},
            status_code=400,
        )
    state = q.get("state") or ""
    cookie_state, verifier = split_state_cookie(request.cookies.get(STATE_COOKIE) or "")
    if (
        not state
        or not cookie_state
        or not verifier
        or not secrets.compare_digest(state, cookie_state)
    ):
        return JSONResponse(
            {"error": "invalid_state", "detail": "로그인 요청이 만료됐거나 올바르지 않아요"},
            status_code=400,
        )
    code = q.get("code")
    if not code:
        return JSONResponse(
            {"error": "missing_code", "detail": "인가 코드가 없어요"}, status_code=400
        )
    if provider is None or not getattr(provider, "configured", True):
        return JSONResponse(NOT_CONFIGURED, status_code=503)
    from app.connectors.google import WorkspaceError

    try:
        identity = provider.exchange_code(code, _callback_url(request, name), verifier)
    except WorkspaceError as e:
        return JSONResponse({"error": e.code, "detail": str(e)}, status_code=e.status)
    except OAuthError as e:
        return JSONResponse({"error": "oauth_failed", "detail": str(e)}, status_code=e.status)

    reg = request.app.state.sessions
    cookie = request.cookies.get(COOKIE)
    guest_sid = None if reg.user_for_session(cookie) else reg.session_id_for_cookie(cookie)
    try:
        user, session_id = reg.login_with_oauth(cookie, identity)
    except Exception as e:  # CapacityFull 등
        code_name = "capacity_full" if type(e).__name__ == "CapacityFull" else "login_failed"
        return JSONResponse(
            {"error": code_name, "detail": "지금은 로그인 세션을 만들 수 없어요"},
            status_code=503,
        )
    if guest_sid:
        try:
            support_service.transfer_guest(
                support_registry(request),
                guest_session_id=guest_sid,
                principal=f"user:{user.user_id}",
                session_id=reg.session_id_for_cookie(session_id) or guest_sid,
            )
        except Exception:  # 로그인은 이미 끝났으므로 막지 않는다
            log.exception("게스트 문의·신고를 계정으로 옮기지 못했습니다")
        try:
            share_registry(request).transfer_guest(
                guest_session_id=guest_sid,
                user_id=user.user_id,
                session_id=reg.session_id_for_cookie(session_id) or guest_sid,
            )
        except Exception:
            log.exception("게스트 차용 공유 링크를 계정으로 옮기지 못했습니다")
        try:
            _check_registry(request).transfer_guest_shares(
                guest_session_id=guest_sid,
                user_id=user.user_id,
                session_id=reg.session_id_for_cookie(session_id) or guest_sid,
            )
        except Exception:
            log.exception("게스트 점검 공유 링크를 계정으로 옮기지 못했습니다")
        try:
            ingest_service.transfer_guest(
                ingest_registry(request),
                guest_session_id=guest_sid,
                user_id=user.user_id,
                session_id=reg.session_id_for_cookie(session_id) or guest_sid,
            )
        except Exception:
            log.exception("게스트 자동 수집 기록을 계정으로 옮기지 못했습니다")
        try:
            # 기존 계정에 합쳐지면 게스트 세션은 사라진다. 그 번호로 쌓인 이벤트는 아무도 못 읽는다
            if reg.session_id_for_cookie(session_id) != guest_sid:
                event_log_registry(request).delete_scopes([guest_sid])
        except Exception:
            log.exception("게스트 진행 이벤트를 지우지 못했습니다")

    s = get_settings()
    target = s.auth_success_redirect or f"{_base_url(request)}/api/me"
    response = RedirectResponse(target, status_code=302)
    _set_cookie(response, COOKIE, session_id)
    _clear_cookie(response, STATE_COOKIE)
    return response


@router.post("/auth/logout")
def logout(request: Request):
    """로그아웃. 사용자 데이터는 계정에 남겨 두고 쿠키만 끊는다."""
    sid = request.cookies.get(COOKIE)
    if sid:
        sessions = request.app.state.sessions
        if sessions.user_for_session(sid) is None and (store := sessions.get(sid)) is not None:
            # 게스트는 로그아웃하면 세션 데이터가 지워지므로 장터 데이터도 함께 정리한다
            purge_identities(market_registry(request), identities_of(store))
            # 문의·신고도 접수 번호·분류·처리 상태·시각만 남긴다
            support_service.anonymize_owner(support_registry(request), session_ids=[sid])
            # 상대에게 보낸 차용 확인 링크도 닫고 내용을 지운다
            share_registry(request).delete_owned(session_ids=[sid])
            # 점검 공유 링크(/r/{token})도 함께 지운다 (S-16)
            from app.check import service as check_service

            check_service.purge_owned_shares(_check_registry(request), session_ids=[sid])
            # 자동 수집 토큰·이벤트·타임라인도 게스트 세션과 함께 버린다
            ingest_service.purge_owner(ingest_registry(request), session_ids=[sid])
            # 차용 진행·공유 이벤트(링크 주소·잔액)도 지운다
            event_log_registry(request).delete_scopes([sid])
        sessions.logout(sid)
    response = JSONResponse({"logged_out": True})
    _clear_cookie(response, COOKIE)
    return response


def _revoke_stored_tokens(request: Request, sid: str | None) -> tuple[bool, bool]:
    """계정 삭제 전에 저장된 외부 연결 토큰(Google Workspace)의 권한 철회를 시도한다.

    반환: (철회할 토큰이 있었는지, 권한 철회에 성공했는지). 로그인용 Google 액세스 토큰은
    저장하지 않으므로(access_type=online) 저장된 연결 토큰만 철회한다. 철회가 실패해도 삭제는
    계속한다 (로컬 토큰 문서는 세션 삭제와 함께 사라진다).
    """
    store = request.app.state.sessions.get(sid)
    if store is None:
        return False, False
    settings = get_settings()
    try:
        key = connector_tokens.connector_key(settings)
        bundle = connector_tokens.load_token(store, "google", key)
    except Exception:  # 암호화 키 없음·손상된 문서 — 철회할 토큰을 읽지 못해도 삭제는 계속
        bundle = None
    if bundle is None:
        return False, False
    ws = getattr(request.app.state, "workspace_provider", None)
    if ws is None:
        from app.connectors.google import make_workspace_provider

        ws = make_workspace_provider(settings)
    token = bundle.refresh_token or bundle.access_token
    try:
        return True, bool(ws.revoke(token))
    except Exception:  # revoke 실패가 계정 삭제를 막지 않는다
        return True, False


def _family_registry(request: Request) -> FamilyRegistry:
    reg = getattr(request.app.state, "family_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = FamilyRegistry(pool)
        request.app.state.family_registry = reg
    return reg


def _check_registry(request: Request):
    from app.check.store import CheckRegistry

    reg = getattr(request.app.state, "check_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = CheckRegistry(pool)
        request.app.state.check_registry = reg
    return reg


def _billing_registry(request: Request) -> BillingRegistry:
    reg = getattr(request.app.state, "billing_registry", None)
    if reg is None:
        pool = getattr(getattr(request.app.state, "sessions", None), "pool", None)
        reg = BillingRegistry(pool)
        request.app.state.billing_registry = reg
    return reg


@router.delete("/account")
def delete_account(request: Request):
    """로그인한 계정과 연결된 모든 데이터를 서버에서 지운다 (되돌릴 수 없음).

    - 게스트는 대상이 아니다(DELETE /api/session). 로그인하지 않았으면 401 login_required
    - 저장된 Google 연결 토큰의 권한 철회(revoke)를 먼저 시도하고, 성공 여부와 무관하게
      본인 소유 세션 데이터 전부와 계정(users)·OAuth 연결(oauth_accounts)·로그인 토큰을 지운다
    - 세션 저장소 밖의 가족(family_store) 데이터는 그룹 해체·구성원 익명화·공유 철회로 정리,
      결제(billing_store) 기록은 거래 기록 보존을 위해 남기되 개인식별자를 익명화한다
    - 장터(market_store)의 내 매물·희망·메시지는 지우고, 상대방의 거래 기록에서는 식별자를 뺀다
    - 문의·신고(support_store)는 접수 번호·분류·처리 상태·시각만 남기고 식별자와 내용을 지운다
    - 차용 공유 링크(loan_share_links)는 상대 별칭·답과 함께 지워 더 열리지 않는다
    - 차용 진행·공유 이벤트 로그(sse_events)도 지운다. 링크 주소와 잔액이 들어 있다
    - 자동 수집(ingest)의 수신 토큰·이벤트·사람별 타임라인도 즉시 파기한다
    - 점검 공유 링크(check_registry의 share)도 즉시 지워 더 열리지 않는다 (S-16)
    - 음성 등록(F11-05) 문서는 세션 저장소와 함께 지워지고, 지운 개수를 응답에 남긴다
    - 다른 사용자의 데이터는 건드리지 않는다
    """
    sid = request.cookies.get(COOKIE)
    reg = request.app.state.sessions
    user = reg.user_for_session(sid)
    if user is None:
        return JSONResponse(
            {"error": "login_required", "detail": "로그인한 계정만 삭제할 수 있어요"},
            status_code=401,
        )
    attempted, revoked = _revoke_stored_tokens(request, sid)
    store = reg.get(sid)
    market_ids = identities_of(store) if store is not None else []
    check_ids = [doc_id for doc_id, _v, _b in store.list_docs("check_report")] if store else []
    voice_registrations = 0
    if store is not None:
        from app.voice import registration as voice_registration

        voice_registrations = voice_registration.count_registrations(store)
    data_sid = reg.session_id_for_cookie(sid)
    result = reg.delete_account(sid)
    if result is None:  # 그사이 로그아웃·만료됨
        return JSONResponse(
            {"error": "login_required", "detail": "로그인한 계정만 삭제할 수 있어요"},
            status_code=401,
        )
    principal = f"user:{result['user_id']}"
    family_summary = family_service.purge_principal(_family_registry(request), principal=principal)
    billing_summary = billing_service.anonymize_principal(
        _billing_registry(request), principal=principal
    )
    market_summary = purge_identities(market_registry(request), market_ids)
    support_summary = support_service.anonymize_owner(
        support_registry(request), principals=[principal], session_ids=[data_sid]
    )
    links_deleted = share_registry(request).delete_owned(
        user_ids=[result["user_id"]], session_ids=[data_sid]
    )
    ingest_purged = ingest_service.purge_owner(
        ingest_registry(request), user_ids=[result["user_id"]], session_ids=[data_sid]
    )
    # 차용 진행·공유 이벤트(링크 주소·잔액)도 지운다
    event_log_registry(request).delete_scopes([data_sid])
    from app.check import service as check_service

    check_shares = check_service.purge_owned_shares(
        _check_registry(request),
        user_ids=[result["user_id"]],
        session_ids=[data_sid],
        check_ids=check_ids,
    )
    response = JSONResponse(
        {
            "deleted": True,
            "user_id": result["user_id"],
            "sessions": result["sessions"],
            "oauth_accounts": result["oauth_accounts"],
            "revoke_attempted": attempted,
            "tokens_revoked": revoked,
            "family": family_summary,
            "billing": billing_summary,
            "market": market_summary,
            "support": support_summary,
            "loan_shares": {"links_deleted": links_deleted},
            "ingest": ingest_purged,
            "check_shares": check_shares,
            "voice_registrations": {"deleted": voice_registrations},
        }
    )
    _clear_cookie(response, COOKIE)
    _clear_cookie(response, STATE_COOKIE)
    return response


@router.get("/me")
def me(request: Request, store: Store):
    """지금 세션의 주인. 게스트도 200을 돌려준다 (화면이 로그인 버튼을 그릴 수 있게)."""
    sid = request.cookies.get(COOKIE)
    user = request.app.state.sessions.user_for_session(sid)
    if user is None:
        return {
            "authenticated": False,
            "user": None,
            "user_id": None,
            "email": None,
            "name": None,
        }
    return {
        "authenticated": True,
        "user": user.public(),
        "user_id": user.user_id,
        "email": user.email,
        "name": user.name,
    }

"""요청별 사용자 LLM 예산 subject를 요청 처리 동안 contextvar로 전파한다.

앱 시작 때 한 번 만드는 모델(``app.state.classifier``·``personal_model``·``main_model``)과
요청 안에서 만드는 모델(``voice.luna.make_chat_model``·``request_writer.default_generator``)
모두 같은 ``service_callbacks()``를 쓴다. 여기서는 HTTP 요청 하나의 세션 쿠키에서 사용자
한도 subject를 구해 contextvar에 넣어 두고, 예산 콜백이 모델 호출 직전에 그 subject로
사용자 일·월 한도를 확인·차감하게 한다.

- 로그인 세션: ``user:{user_id}``
- 게스트 세션: ``guest-{token_hash(쿠키)[:12]}``
- 쿠키가 없으면 None → 사용자 한도 없이 서비스 전체 한도만 적용한다
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.session import COOKIE
from app.usage.service_budget import budget_subject_scope, subject_for_request


class UserBudgetScopeMiddleware(BaseHTTPMiddleware):
    """요청 세션 쿠키로 사용자 예산 subject를 정해 요청 처리 동안 전파한다."""

    async def dispatch(self, request: Request, call_next) -> Response:
        cookie = request.cookies.get(COOKIE)
        subject = None
        if cookie:
            registry = getattr(request.app.state, "sessions", None)
            subject = subject_for_request(registry, cookie)
        with budget_subject_scope(subject):
            return await call_next(request)

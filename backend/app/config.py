"""환경 설정. 값은 레포 루트의 .env 또는 서버 환경변수에서 읽는다.

- ``Settings``(pydantic-settings)는 ``.env``를 자기 필드로 읽는다. 이 객체의 값은 프로세스 환경에
  쓰이지 않으므로, ``os.environ``을 직접 읽는 값(음성 모델 캐시·VAD·PDF 폰트·LangSmith SDK 별칭
  등)은 ``load_env_file()``로 따로 올린다(``app/__init__.py``가 import 시 한 번 부른다).
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]


def load_env_file(path: Path | None = None) -> bool:
    """레포 루트 ``.env``를 프로세스 환경변수로도 올린다.

    override=False · encoding="utf-8-sig"(Windows 메모장 BOM 허용).
    ``Settings``는 ``.env``를 직접 읽지만, 코드가 ``os.environ``에서 바로 읽는 아래 값들은 이 호출이
    없으면 ``.env``에 적어도 보이지 않는다:
    ``VOICE_MODEL_CACHE``·``VOICE_VAD_BACKEND``·``VOICE_OPENVOICE_REFERENCE``·
    ``VOICE_OPENVOICE_CHECKPOINTS``·``TTEDON_PDF_FONT``·``PERSONAL_SKILL_ROOT``·``MELO_CACHE_DIR``·
    ``LIVE_PRICE_PER_MTOK``·``LANGSMITH_ENDPOINT``·SDK 별칭(``LANGCHAIN_PROJECT`` 등)·
    ``LAW_API_OC``(CLI).
    이미 프로세스에 있는 환경변수(빈 문자열 포함)는 덮어쓰지 않는다 — 테스트·QA가 키를 비워 두는
    것을 존중한다.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        # python-dotenv는 pydantic-settings의 의존성. 없으면 Settings만 .env를 읽는다
        return False
    env_path = path or (ROOT_DIR / ".env")
    if not env_path.is_file():
        return False
    return bool(load_dotenv(env_path, override=False, encoding="utf-8-sig"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    openai_api_key: str = ""
    # 학원 API 허용 모델: gpt-6-luna · text-embedding-3-small · text-embedding-3-large
    openai_model: str = "gpt-6-luna"
    # E03 요청 난도별 모델 라우팅(app/llm_routing.py). 비어 있으면 OPENAI_MODEL 하나로 폴백한다.
    openai_model_simple: str = ""
    openai_model_standard: str = ""
    openai_model_complex: str = ""
    # 폐업 공지 흐름의 Deep Agents 교차 검토 (키가 있을 때만 돈다). false면 끈다
    deep_agent_notice_review: bool = True
    openai_embedding_model: str = "text-embedding-3-small"

    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "ttedon-v2"

    # 국세청 사업자 상태조회 (공공데이터포털, 무료). 비우면 가짜 명부로 돈다 (app/bizstatus)
    nts_service_key: str = ""
    # G02 공개 데이터 연동. 키가 없으면 '연결 대기'로 표시하고 가짜 응답으로 완료 처리하지 않는다
    # (국세청 조회만 로컬·테스트 시연용 가짜 명부를 쓰며, 상태 API에서 source=fake 로 구분한다)
    consumer_agency_api_url: str = ""  # 공공데이터포털 활용신청 후 받은 odcloud URL 전체
    consumer_agency_key: str = ""  # 비우면 NTS_SERVICE_KEY(같은 포털 키)를 쓴다
    kakao_rest_api_key: str = ""
    kakao_local_search_url: str = "https://dapi.kakao.com/v2/local/search/keyword.json"
    # 카카오 로그인. REST API 키(위 kakao_rest_api_key)를 client_id로 같이 쓴다.
    # 키가 있어도 KAKAO_LOGIN_ENABLED=true 일 때만 켠다 (콘솔에서 로그인·Redirect URI 등록 뒤)
    kakao_login_enabled: bool = False
    kakao_client_secret: str = ""
    public_data_cache_ttl_s: int = Field(default=300, ge=0, le=86400)
    public_data_consumer_cache_ttl_s: int = Field(default=21600, ge=0, le=604800)
    public_data_rate_limit_per_min: int = Field(default=30, ge=1, le=1000)
    public_data_timeout_s: float = Field(default=8.0, ge=1.0, le=30.0)

    database_url: str = ""

    # OAuth 로그인 (Wave 1 / 06). 키가 없으면 로컬·테스트용 stub provider로 돈다
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    app_base_url: str = ""  # 비우면 요청의 base_url을 쓴다. 예: https://api.example.com
    auth_provider: Literal["auto", "google", "stub"] = "auto"
    auth_success_redirect: str = ""  # 로그인 뒤 보낼 화면 주소. 비우면 /api/me
    stub_oauth_subject: str = "stub-user"
    stub_oauth_email: str = "stub@example.local"
    stub_oauth_name: str = "테스트 사용자"

    # 이용권 문서 인식 (Wave 1 / 05)
    max_upload_bytes: int = 10 * 1024 * 1024  # 10MB
    openai_vision_model: str = "gpt-6-luna"
    # OCR 엔진 선택: auto(키 있으면 Vision → 설치된 PaddleOCR → 규칙 stub)
    # · openai_vision · paddleocr · rule
    ocr_engine: Literal["auto", "openai_vision", "paddleocr", "rule"] = "auto"
    ocr_paddle_lang: str = "korean"
    # 촬영 이미지 보정·품질 (앱/passes/image_prep.py)
    ocr_max_image_dim: int = 2000
    ocr_blur_threshold: float = 80.0
    ocr_max_pdf_pages: int = 20
    # 외부 Vision으로 원본을 보내기 전 사용자 동의 게이트 (끄면 안 됨, 테스트 전용)
    ocr_external_consent_required: bool = True
    # 01-12 OCR 비용 한도 (세션=사용자별, 하루·월). 유료 Vision 호출만 차감하고 규칙 stub은 무료
    ocr_daily_call_limit: int = 20
    ocr_monthly_call_limit: int = 100
    ocr_cost_per_call_usd: float = 0.01
    # N08 근거 정기 재검증 주기 (일)
    evidence_revalidation_interval_days: int = 7

    # 법·규정 코퍼스 폴더 (app/rag). <category>/<source_id>.json
    rag_sources_dir: Path = ROOT_DIR / "data" / "sources"

    # 이용권 데이터 폴더 (Pass 모양 *.json). 비어 있으면 backend/tests/fixtures로 지정해 쓸 수 있다
    fixtures_dir: Path = ROOT_DIR / "data" / "fixtures"
    stub_step_delay_s: float = 0.4  # 그래프 단계 사이 쉬는 시간 (화면에서 진행 단계 확인용)
    # 근거 인용 없는 요청서도 승인 허용. 가짜 파이프라인으로 화면 만들 때만 켠다 (배포 금지)
    allow_incomplete_approval: bool = False
    # 승인 유효기간 (PM 확정 24시간, EXEC-04). 서버 판정은 UTC, 화면 표시는 KST.
    # 시험·브라우저 검증에서만 짧게 줄인다 (기본값이 정책값)
    approval_ttl_s: int = 24 * 3600

    cors_origins: list[str] = ["http://localhost:3000"]

    # 게스트 세션 (app/session.py). 배포(https)에서는 SESSION_COOKIE_SECURE=true
    session_ttl_s: int = 24 * 3600  # 마지막 사용 후 이 시간이 지나면 세션 삭제
    session_fresh_ttl_s: int = 600  # 만들고 한 번도 안 쓴 세션은 이만큼만 유지
    max_sessions: int = 500  # 꽉 차면 새 세션을 거절(503). 쓰는 세션은 밀어내지 않음
    session_create_limit: int = 10  # 같은 IP에서 session_create_window_s 동안 만들 수 있는 수
    session_create_window_s: int = 600
    # 비회원 안심 점검(/api/check/analyze) 남용 방지 — 세션/IP당 분당·시간당 슬라이딩 창.
    # 넘으면 429 rate_limited. 환경변수 CHECK_ANALYZE_RATE_LIMIT_PER_MIN/HOUR로 조절한다
    check_analyze_rate_limit_per_min: int = Field(default=20, ge=1, le=10_000)
    check_analyze_rate_limit_per_hour: int = Field(default=120, ge=1, le=100_000)
    # 앞단 프록시 수(최대 몇 칸까지 X-Forwarded-For를 거슬러 볼지). 0 = 직접 노출(접속 IP 사용)
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)
    # 믿는 프록시 주소 대역 (예: ["10.0.0.0/8"]). 접속한 쪽이 이 대역일 때만 헤더를 보고,
    # 헤더도 오른쪽부터 이 대역 주소를 건너뛴 첫 주소를 클라이언트로 본다
    # → 홉 수를 크게 잡아도, 앱에 직접 접속해도 위조 헤더가 먹지 않는다 (리뷰 006 라운드 3)
    trusted_proxy_cidrs: list[str] = []
    session_cookie_secure: bool = False
    # 화면과 API가 다른 사이트(도메인)면 "none" + secure=true. 같은 사이트면 "lax"
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    max_requests_per_session: int = 30
    max_tokens_per_session: int = 200_000

    # 능동 실행 스케줄러 (Wave 2 / 03)
    # true면 웹 프로세스 안에서 asyncio 백그라운드 tick을 주기적으로 돌린다
    # (Render Cron과 둘 중 하나만)
    scheduler_enabled: bool = False
    scheduler_interval_s: int = 300
    # POST /api/internal/tick 헤더 검증 토큰. 비우면 로컬·테스트로 보고 허용한다
    internal_tick_token: str = ""
    # 여러 인스턴스가 동시에 tick을 호출해도 한 번만 돌게 하는 Postgres advisory lock 이름
    scheduler_pg_lock_key: str = "kch-scheduler-tick"

    # 음성 에이전트 (Wave 4 / 07)
    # OPENAI_API_KEY가 있으면 OpenAI STT/TTS를 쓰고, 없으면 로컬·테스트용 stub
    voice_max_upload_bytes: int = 10 * 1024 * 1024  # 10MB
    voice_stt_model: str = "gpt-4o-mini-transcribe"
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "alloy"
    # 국가법령정보 Open API (DRF) OC 값. 비우면 호출하지 않고 검증 코퍼스만 쓴다
    law_api_oc: str = ""
    # auto(기본): VOICE_SERVER_URL이 있으면 독립 음성 서버(remote → local → stub, OpenAI 없음)
    #             없으면 로컬(faster-whisper+MeloTTS 설치됨) → OpenAI 키 → stub
    # local: 로컬만 / openai: OpenAI 오디오 API / stub: 로컬·테스트용
    # remote: 독립 음성 서버만(VOICE_SERVER_URL 필요, 실패 시 502 → 화면은 브라우저 음성)
    voice_provider: Literal["auto", "openai", "local", "remote", "supertonic", "stub"] = "auto"
    # 캐릭터 목소리 4종(CPU·무료). 모델 폴더가 비어 있으면 쓰지 않는다
    # 만들기·받기: docs/voice/CHARACTER_VOICES.md
    voice_character_model_dir: str = ""
    voice_character_threads: int = Field(default=2, ge=1, le=16)
    voice_character_steps: int = Field(default=8, ge=2, le=16)
    # 독립 음성 서버(voice_server/) 연결. 서버 간 비밀은 백엔드 환경변수에만 둔다(브라우저 모름)
    voice_server_url: str = ""
    voice_server_token: str = ""
    voice_server_timeout_s: float = 60.0
    # 독립 음성 서버의 API 모양: auto(HF *.hf.space → gradio, 그 외 → fastapi) · fastapi(/v1/*)
    # · gradio(HF 무료 Gradio Space의 REST /synthesize·/transcribe·/health)
    # · gradio_call(HF Gradio REST /gradio_api/call/{api_name} → SSE event_id)
    voice_server_api: Literal["auto", "fastapi", "gradio", "gradio_call"] = "auto"
    # OpenVoice V2 톤 변환: auto(패키지·체크포인트·동의 기준 음성이 모두 있을 때만) · true · false
    # 실패·타임아웃 시 자동으로 MeloTTS 원본 → 브라우저 TTS → 글로 복구(유료 OpenAI 자동 전환 없음)
    openvoice_enabled: Literal["auto", "true", "false"] = "auto"
    # 감정/속도 프리셋 기본값: calm(neutral) · warm(reassuring) · urgent(alert) · thinking(briefing)
    voice_profile_default: str = "calm"
    voice_local_stt_model: str = "small"  # tiny·base·small·medium (CPU int8, CUDA float16)
    voice_local_device: str = "cpu"
    voice_timeout_s: float = 60.0
    # 음성 대화의 GPT-6 Luna 응답 경로 (app/voice/luna.py)
    # auto(기본): OPENAI_API_KEY가 있고 VOICE_PROVIDER != stub이면 Luna, 아니면 규칙 응답
    # true: 키가 있으면 Luna / false: 항상 규칙 응답 (유료 호출 없음)
    voice_llm_enabled: Literal["auto", "true", "false"] = "auto"
    # /api/voice/transcribe의 Silero VAD 게이트 (app/voice/vad.py gate)
    # auto(기본): Silero가 실제로 판정할 때만 게이트(없으면 그대로 통과) / true: 음량 VAD까지 게이트
    # false: 게이트 끔. 게이트는 WAV(PCM16)만 판정하고 다른 형식은 그대로 통과한다
    voice_vad_gate: Literal["auto", "true", "false"] = "auto"
    # 음성 인식·음성 브리핑(TTS) 호출 수 제한 (세션마다 한 시간 창). 넘으면 429
    voice_max_requests_per_hour: int = 60
    # /api/agent/chat의 예산·토큰 제한 (세션마다 한 시간 창)
    agent_chat_max_requests_per_hour: int = 120
    agent_chat_max_tokens_per_hour: int = 60_000
    agent_chat_max_message_chars: int = 2000
    # 서비스 전체 하루(KST) 한도 — 세션을 새로 만들어도 넘을 수 없는 총량. 0이면 끔
    # 기본값은 해커톤·데모 규모. 늘리는 건 PM 승인 사항 (유료 사용 확대)
    service_daily_llm_calls: int = Field(default=2000, ge=0)
    service_daily_llm_tokens: int = Field(default=2_000_000, ge=0)
    service_daily_llm_cost_usd: float = Field(default=2.0, ge=0)
    service_daily_voice_calls: int = Field(default=500, ge=0)
    # 유료 Vision OCR·임베딩 호출의 서비스 전체 하루 한도 (0=끔)
    service_daily_ocr_calls: int = Field(default=200, ge=0)
    service_daily_embedding_calls: int = Field(default=2000, ge=0)
    # 서비스 전체 월간(KST) 한도 — 같은 항목, 0이면 끔 (DATABASE_URL이 있으면 공유 테이블에 누적)
    service_monthly_llm_calls: int = Field(default=20000, ge=0)
    service_monthly_llm_tokens: int = Field(default=20_000_000, ge=0)
    service_monthly_llm_cost_usd: float = Field(default=25.0, ge=0)
    service_monthly_voice_calls: int = Field(default=5000, ge=0)
    service_monthly_ocr_calls: int = Field(default=2000, ge=0)
    service_monthly_embedding_calls: int = Field(default=20_000, ge=0)
    # 사용자별(계정·게스트 세션) LLM 하루·월간 한도 — 호출 수·토큰·추정 비용, 0이면 그 항목은 끔
    user_daily_llm_calls: int = Field(default=200, ge=0)
    user_daily_llm_tokens: int = Field(default=200_000, ge=0)
    user_daily_llm_cost_usd: float = Field(default=1.0, ge=0)
    user_monthly_llm_calls: int = Field(default=2000, ge=0)
    user_monthly_llm_tokens: int = Field(default=2_000_000, ge=0)
    user_monthly_llm_cost_usd: float = Field(default=10.0, ge=0)
    # LLM 토큰 추정 단가(USD / 100만 토큰) — 추정 비용 한도 계산에만 쓰는 가설 단가
    llm_cost_usd_per_mtok: float = Field(default=0.6, ge=0)
    # 새 세션에 데모 이용권(pass-a~d)을 자동으로 넣을지. 기존 테스트 호환을 위해 기본 true.
    # PRODUCTION_MODE=true이거나 false이면 새 세션에 데모 시드를 넣지 않는다
    seed_demo_fixtures: bool = True
    # VOICE_PROVIDER=auto에서 유료 OpenAI 음성 provider 자동 선택 허용 여부.
    # 기본 false: 유료 자동 전환 금지(로컬·서버가 없으면 stub, 운영 API는 503)
    voice_allow_paid_fallback: bool = False
    # /api/check/{id}/unlock 테스트·모의 전용 게이트. 기본 false → 501 payment_not_configured
    payment_test_mode: bool = False
    # 비회원 안심 점검(/api/check) 임시 보관 TTL(초). 비회원 점검은 영속 저장하지 않고
    # 이 시간 동안만 프로세스 메모리에 두며(소유 브라우저 쿠키에 묶음), 지나면 만료(410)로 삭제한다
    guest_check_ttl_s: int = Field(default=1800, ge=30, le=86400)
    # PG 결제 Webhook 서명 검증 비밀값(HMAC-SHA256). 비우면 Webhook을 받지 않는다(fail-closed)
    billing_webhook_secret: str = ""
    # 토스페이먼츠 웹훅 보안 키(개발자센터 > 웹훅). 비우면 /webhook/toss가 503 fail-closed
    toss_payments_webhook_secret: str = ""
    # 포트원 V2 웹훅 시크릿(whsec_...). 비우면 /api/billing/webhook/portone은 503 fail-closed
    portone_webhook_secret: str = ""
    # 실제 PG 결제 어댑터 선택: none(기본·미연결) | toss | portone.
    # none이면 PAYMENT_TEST_MODE=true 모의 결제만 동작하고, 실제 PG 결제 요청은
    # 503 payment_provider_not_configured로 거절한다(가짜 승인 없음).
    billing_provider: Literal["none", "toss", "portone"] = "none"
    # 토스페이먼츠 REST v1 시크릿 키(test_sk_/live_sk_). 서버 전용 — 응답·로그에 내보내지 않는다
    toss_payments_secret_key: str = ""
    # 토스페이먼츠 브라우저 결제창 클라이언트 키(test_ck_/live_ck_)
    toss_payments_client_key: str = ""
    # 포트원 V2 REST API Secret (Authorization: PortOne <secret>). 서버 전용
    portone_api_secret: str = ""
    # 포트원 V2 브라우저 SDK storeId · channelKey
    portone_store_id: str = ""
    portone_channel_key: str = ""
    # 결제창 성공·실패 리다이렉트 주소(비우면 요청 본문의 값을 쓴다)
    billing_success_url: str = ""
    billing_fail_url: str = ""
    # PG REST 호출 타임아웃(초)
    billing_provider_timeout_s: float = Field(default=10.0, ge=1.0, le=60.0)
    # GET /api/usage/summary 관리자 전체 집계용 X-Admin-Token 값. 비우면 관리자 조회 비활성
    usage_admin_token: str = ""
    pending_confirmation_ttl_s: int = 600  # 확인 카드 유효 시간(10분)

    # 외부 데이터 연결 (Wave 4 / 08)
    # 사용자별 연결 토큰 암호화 키. 비우면 GOOGLE_OAUTH_CLIENT_SECRET에서 파생하고,
    # 둘 다 없으면 로컬·테스트용 고정 키를 쓴다 (운영에서는 반드시 따로 넣는다)
    connector_token_key: str = ""
    connector_success_redirect: str = ""  # 연결 뒤 보낼 주소. 비우면 /api/connectors/status
    gmail_sync_max_messages: int = 20
    mcp_max_servers: int = 10
    mcp_max_response_bytes: int = 256 * 1024
    mcp_timeout_s: float = 10.0
    # Web Push (Wave 3 / 09). VAPID 키가 없으면 발송하지 않고 인앱 폴백
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:admin@example.com"

    production_mode: bool = False

    @property
    def demo_fixtures_enabled(self) -> bool:
        """새 세션에 데모 이용권(pass-a~d)을 넣을지. 운영에서는 설정과 무관하게 차단."""
        return bool(self.seed_demo_fixtures and not self.production_mode)

    def validate_deployment(self) -> None:
        """Fail before starting hosted OAuth or persisting tokens with a local key."""
        from urllib.parse import urlsplit

        if not self.production_mode:
            return
        # 비어 있으면 메모리 저장소로 켜져 재시작 때 사용자 기록이 사라진다. 운영에서는 켜지 않는다
        if not self.database_url.strip():
            raise RuntimeError("DATABASE_URL required in production")
        if not self.session_cookie_secure:
            raise RuntimeError("SESSION_COOKIE_SECURE required")
        if self.auth_provider != "google" or not self.google_oauth_client_id.strip():
            raise RuntimeError("Google OAuth client required for secure deployment")
        secret = self.google_oauth_client_secret.strip()
        if not secret:
            raise RuntimeError("GOOGLE_OAUTH_CLIENT_SECRET required")
        key = self.connector_token_key.strip()
        if len(key.encode()) < 32 or key == secret:
            raise RuntimeError("Independent CONNECTOR_TOKEN_KEY required (32+ bytes)")
        origin = urlsplit(self.app_base_url)
        if (
            origin.scheme != "https"
            or not origin.hostname
            or origin.username is not None
            or origin.path not in ("", "/")
            or origin.query
            or origin.fragment
        ):
            raise RuntimeError("APP_BASE_URL must be the public HTTPS origin")
        # 쿠키(allow_credentials)와 함께 쓰는 CORS: '*'면 Starlette가 요청 Origin을 그대로
        # 돌려줘 어느 사이트든 로그인한 사용자의 API를 부를 수 있다. 정확한 origin만 허용한다
        for o in self.cors_origins:
            u = urlsplit(o)
            if (
                o.strip() in ("*", "null")
                or u.scheme not in ("http", "https")
                or not u.hostname
                or "*" in o
                or u.username is not None
                or u.path not in ("", "/")
                or u.query
                or u.fragment
            ):
                raise RuntimeError(f"CORS_ORIGINS must list exact origins: {o!r}")
            if self.session_cookie_samesite == "none" and u.scheme != "https":
                # SameSite=None이면 다른 사이트 요청에도 쿠키가 실린다: https origin만
                raise RuntimeError(f"SameSite=None needs HTTPS CORS origins: {o!r}")
        if self.kakao_login_enabled and not self.kakao_rest_api_key.strip():
            raise RuntimeError("KAKAO_LOGIN_ENABLED needs KAKAO_REST_API_KEY")
        if self.allow_incomplete_approval:
            raise RuntimeError("ALLOW_INCOMPLETE_APPROVAL must be false in production")
        if self.payment_test_mode:
            raise RuntimeError("PAYMENT_TEST_MODE must be false in production")
        # 실제 PG를 켠 채 서버 키가 비어 있으면 운영에서 결제가 영영 실패하므로 시작 시 막는다
        if self.billing_provider == "toss" and not self.toss_payments_secret_key.strip():
            raise RuntimeError("TOSS_PAYMENTS_SECRET_KEY required when BILLING_PROVIDER=toss")
        if self.billing_provider == "portone" and not self.portone_api_secret.strip():
            raise RuntimeError("PORTONE_API_SECRET required when BILLING_PROVIDER=portone")
        # SCHEDULER_ENABLED=true인데 내부 tick 토큰이 없으면 누구나 전체 tick을 부를 수 있다
        if self.scheduler_enabled and len(self.internal_tick_token.strip()) < 16:
            raise RuntimeError("INTERNAL_TICK_TOKEN (16+ chars) required when scheduler is enabled")
        # 연결/로그인 뒤 돌아갈 주소는 설정값만 쓴다. 운영에서는 https 절대 주소만 허용
        for name, target in (
            ("AUTH_SUCCESS_REDIRECT", self.auth_success_redirect),
            ("CONNECTOR_SUCCESS_REDIRECT", self.connector_success_redirect),
        ):
            if not target:
                continue
            u = urlsplit(target)
            if (
                u.scheme != "https"
                or not u.hostname
                or u.username is not None
                or u.password is not None
                or u.fragment
            ):
                raise RuntimeError(f"{name} must be an absolute https URL")
        # VAPID: 공개키·개인키는 둘 다 있거나 둘 다 없거나. 하난만 있으면 발송 설정 오류
        if bool(self.vapid_public_key.strip()) != bool(self.vapid_private_key.strip()):
            raise RuntimeError("VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY must be set together")
        subject = (self.vapid_subject or "").strip()
        if self.vapid_public_key.strip() and not (
            subject.startswith("mailto:") or subject.startswith("https://")
        ):
            raise RuntimeError("VAPID_SUBJECT must be mailto: or https://")
        # 공개 데이터 URL은 https만 (키가 query로 붙는 주소를 http로 보내지 않는다)
        for name, url in (
            ("CONSUMER_AGENCY_API_URL", self.consumer_agency_api_url),
            ("KAKAO_LOCAL_SEARCH_URL", self.kakao_local_search_url),
        ):
            if url and urlsplit(url).scheme != "https":
                raise RuntimeError(f"{name} must use https")

    @model_validator(mode="after")
    def _check_proxy(self) -> "Settings":
        import ipaddress

        for c in self.trusted_proxy_cidrs:
            ipaddress.ip_network(c, strict=False)  # 잘못된 대역이면 시작 실패
        if self.trusted_proxy_hops and not self.trusted_proxy_cidrs:
            raise ValueError(
                "TRUSTED_PROXY_HOPS를 쓰려면 TRUSTED_PROXY_CIDRS(믿는 프록시 대역)가 필요"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

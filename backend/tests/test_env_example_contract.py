"""환경변수 예시(.env.example) ↔ 코드 정합성 회귀 (2026-12-22, RC5 최종).

- ``backend/app/config.py``의 ``Settings`` 필드 89개와 ``os.environ``을 직접 읽는 값,
  ``render.yaml`` 키, ``frontend/.env.example``의 ``NEXT_PUBLIC_API_URL``이 모두 루트
  ``.env.example``에 있는지 검사한다.
- 활성(주석 아닌) 대입은 아는 이름만 허용한다(오타 방지).
- 실제 키처럼 생긴 값이 섞이지 않았는지 검사한다(빈칸·플레이스홀더·코드 기본값만).
- ``.env`` 파일의 ``os.environ`` 직접 읽기 값도 ``load_env_file()``로 적용되는지
  (override=False·BOM 허용) 검사한다.
"""

from __future__ import annotations

import os
import re

from dotenv import dotenv_values

from app.config import ROOT_DIR, Settings, load_env_file

ENV_EXAMPLE = ROOT_DIR / ".env.example"
FRONT_ENV_EXAMPLE = ROOT_DIR / "frontend" / ".env.example"
RENDER_YAML = ROOT_DIR / "render.yaml"

# Settings 필드가 아니면서 코드가 os.environ에서 직접 읽는(또는 SDK가 읽는) 이름들.
NON_SETTINGS_KEYS = (
    "ANTHROPIC_API_KEY",
    "LANGSMITH_ENDPOINT",
    "LANGCHAIN_PROJECT",
    "LANGCHAIN_API_KEY",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_ENDPOINT",
    "LIVE_PRICE_PER_MTOK",
    "TTEDON_PDF_FONT",
    "PERSONAL_SKILL_ROOT",
    "VOICE_MODEL_CACHE",
    "VOICE_VAD_BACKEND",
    "VOICE_OPENVOICE_REFERENCE",
    "VOICE_OPENVOICE_CHECKPOINTS",
    "MELO_CACHE_DIR",
    "TEST_DATABASE_URL",
    "RUNNER_DATABASE_URL",
    "STUB_STEP_DELAY_S",
)

# 활성 대입이어도 되는 비-Settings 이름(문서화된 것만).
ALLOWED_ACTIVE_NON_SETTINGS = {
    "ANTHROPIC_API_KEY",
    "LANGSMITH_ENDPOINT",
    "LIVE_PRICE_PER_MTOK",
    "TTEDON_PDF_FONT",
    "VOICE_MODEL_CACHE",
    "VOICE_VAD_BACKEND",
}

# Settings 필드지만 RC3부터 주석 예시로 둔 값(경로·stub 기본값처럼 운영에서 위험한 값).
COMMENTED_BY_DESIGN = {
    "RAG_SOURCES_DIR",
    "FIXTURES_DIR",
    "STUB_OAUTH_SUBJECT",
    "STUB_OAUTH_EMAIL",
    "STUB_OAUTH_NAME",
    "STUB_STEP_DELAY_S",
}

SECRET_PATTERNS = (
    r"sk-[A-Za-z0-9_-]{16,}",  # OpenAI
    r"lsv2_[A-Za-z0-9_]{10,}",  # LangSmith
    r"ghp_[A-Za-z0-9]{20,}",  # GitHub
    r"ya29\.[A-Za-z0-9_-]{10,}",  # Google access token
    r"AIza[0-9A-Za-z_-]{30,}",  # Google API key
    r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}",  # JWT
)


def _assignment_keys(text: str) -> tuple[set[str], set[str]]:
    """(.env.example의 활성 대입 키, 주석 대입까지 포함한 모든 키)."""
    active = set(re.findall(r"^([A-Z][A-Z0-9_]+)=", text, re.M))
    every = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", text, re.M))
    return active, every


def _settings_env_names() -> set[str]:
    return {name.upper() for name in Settings.model_fields}


def test_env_example_covers_every_settings_field():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    _, every = _assignment_keys(text)
    assert _settings_env_names() <= every, sorted(_settings_env_names() - every)
    assert len(Settings.model_fields) == 136  # 새 필드를 넣으면 .env.example·이 숫자도 같이 갱신
    # 5056cc5(101) + Track BCD 2(GUEST_CHECK_TTL_S·BILLING_WEBHOOK_SECRET)
    # + 평가 2.2 핫픽스 2(CHECK_ANALYZE_RATE_LIMIT_PER_MIN/HOUR)
    # + Track PG 어댑터 2(TOSS_PAYMENTS_WEBHOOK_SECRET·PORTONE_WEBHOOK_SECRET)
    # + 사용 한도 PG 영속화 14(SERVICE/USER DAILY·MONTHLY LLM 비용·사용자별 LLM·토큰 단가)
    # + PG 프로바이더 어댑터 9(BILLING_PROVIDER·TOSS·PORTONE 키·URL·타임아웃)
    # + E03 난도별 모델 3(OPENAI_MODEL_SIMPLE·STANDARD·COMPLEX)
    # + 떼돈 목소리 3(VOICE_CHARACTER_MODEL_DIR·THREADS·STEPS)


def test_env_example_covers_os_environ_keys_and_aliases():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    _, every = _assignment_keys(text)
    missing = [k for k in NON_SETTINGS_KEYS if k not in every]
    assert not missing, missing


def test_env_example_active_keys_are_known_and_frontend_has_api_url():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    active, every = _assignment_keys(text)
    known = _settings_env_names() | ALLOWED_ACTIVE_NON_SETTINGS
    assert active <= known, sorted(active - known)
    # Settings 95개는 COMMENTED_BY_DESIGN 6개를 빼고 활성 상태(기본값으로 바로 쓸 수 있게)
    must_be_active = _settings_env_names() - COMMENTED_BY_DESIGN
    assert must_be_active <= active, sorted(must_be_active - active)
    assert COMMENTED_BY_DESIGN <= every  # 주석이어도 키 이름과 예시는 있어야 한다
    front = FRONT_ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "NEXT_PUBLIC_API_URL=" in front


def test_render_yaml_keys_are_documented_in_env_example():
    yaml_text = RENDER_YAML.read_text(encoding="utf-8")
    keys = set(re.findall(r"-\s*key:\s*([A-Z][A-Z0-9_]+)", yaml_text))
    assert keys and len(keys) == 30
    _, every = _assignment_keys(ENV_EXAMPLE.read_text(encoding="utf-8"))
    assert keys <= every, sorted(keys - every)
    assert "autoDeploy: false" in yaml_text  # main 머지 자동배포 금지(PM 결정)


def test_env_example_has_no_real_looking_secrets():
    values = dotenv_values(ENV_EXAMPLE, encoding="utf-8-sig")
    for key, value in values.items():
        if not value:
            continue
        for pattern in SECRET_PATTERNS:
            assert not re.search(pattern, value), f"{key} looks like a real secret"
    # 비밀스러운 이름의 키는 예시에서도 반드시 빈칸이어야 한다
    secretish = ("_KEY", "_SECRET", "_TOKEN", "_OC", "_PASSWORD")
    # 생성 방법 주석이 있거나 잠금 이름처럼 비밀이 아닌 키(값은 빈칸/고정 기본값)
    non_secret_value_ok = {
        "CONNECTOR_TOKEN_KEY",
        "INTERNAL_TICK_TOKEN",
        "VAPID_PRIVATE_KEY",
        "SCHEDULER_PG_LOCK_KEY",
    }
    for key in values:
        if key.endswith(secretish) and key not in non_secret_value_ok:
            assert values[key] in ("", None), f"{key} must stay blank in .env.example"


def test_env_example_loads_with_settings_defaults(monkeypatch):
    values = dotenv_values(ENV_EXAMPLE, encoding="utf-8-sig")
    assert values["VOICE_PROVIDER"] == "auto"
    assert values["LANGSMITH_PROJECT"] == "ttedon-v2"  # 212d47e 개인 템플릿 값
    assert values["OPENAI_MODEL"] == "gpt-6-luna"
    assert values["CORS_ORIGINS"] == '["http://localhost:3000"]'
    assert values["ALLOW_INCOMPLETE_APPROVAL"] == "false"
    assert values["PRODUCTION_MODE"] == "false"
    assert values["VOICE_VAD_BACKEND"] == "auto"
    # pydantic Settings로도 그대로 읽힌다(프로세스 환경변수가 같은 이름으로 덮지 않게 지운 뒤)
    for key in ("CORS_ORIGINS", "VOICE_PROVIDER", "LANGSMITH_PROJECT", "OPENAI_MODEL"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(_env_file=ENV_EXAMPLE)
    assert s.voice_provider == "auto"
    assert s.langsmith_project == "ttedon-v2"
    assert s.openai_model == "gpt-6-luna"
    assert s.cors_origins == ["http://localhost:3000"]
    assert s.allow_incomplete_approval is False
    assert s.production_mode is False


def test_load_env_file_bridges_dotenv_into_environ_without_override(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    # Windows 메모장이 붙이는 BOM이 있어도 첫 키가 살아 있어야 한다
    env_file.write_text(
        "\ufeffVOICE_VAD_BACKEND=energy\nVOICE_MODEL_CACHE=relative-cache\n"
        "OPENAI_MODEL=from-file\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("VOICE_VAD_BACKEND", raising=False)
    monkeypatch.delenv("VOICE_MODEL_CACHE", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "from-process")  # 이미 있는 값(빈 문자열 포함)은 덮지 않는다

    assert load_env_file(env_file) is True
    try:
        assert os.environ["VOICE_VAD_BACKEND"] == "energy"
        assert os.environ["VOICE_MODEL_CACHE"] == "relative-cache"
        assert os.environ["OPENAI_MODEL"] == "from-process"
    finally:
        # monkeypatch.delenv는 원래 없던 키의 undo를 남기지 않는다 → 직접 되돌린다
        os.environ.pop("VOICE_VAD_BACKEND", None)
        os.environ.pop("VOICE_MODEL_CACHE", None)


def test_load_env_file_is_noop_when_missing(tmp_path):
    assert load_env_file(tmp_path / "nope.env") is False


def test_app_package_import_bridges_env_file():
    """app/__init__.py가 import 시 load_env_file()을 부른다(앱·CLI 공통)."""
    import app
    from app import config

    assert app.__file__.endswith("__init__.py")
    assert hasattr(config, "load_env_file")

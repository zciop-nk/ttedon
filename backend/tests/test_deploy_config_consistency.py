"""모델·임베딩·LangSmith 프로젝트·LIVE 단가·웹훅 안내 일관성 검사(유료 호출 0).

문서·설정·스크립트가 같은 값을 쓰는지만 본다.
"""

from __future__ import annotations

import re

from app.config import ROOT_DIR, Settings

DEPLOY = ROOT_DIR / "deploy" / "aws"


def test_model_embedding_project_and_provisional_price_are_consistent(monkeypatch):
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    env_example = (ROOT_DIR / ".env.example").read_text(encoding="utf-8")
    setup = (DEPLOY / "setup.sh").read_text(encoding="utf-8")
    assert "OPENAI_MODEL=gpt-6-luna" in env_example and "OPENAI_MODEL=gpt-6-luna" in setup
    assert "OPENAI_EMBEDDING_MODEL=text-embedding-3-small" in env_example
    assert "OPENAI_EMBEDDING_MODEL=text-embedding-3-small" in setup
    assert "LANGSMITH_PROJECT=ttedon-v2" in env_example and "LANGSMITH_PROJECT=ttedon-v2" in setup
    assert "LANGSMITH_PROJECT=langsmith-kch" not in setup
    assert "LIVE_PRICE_PER_MTOK=0.10,0.50" in env_example
    assert "잠정 추정 단가" in env_example and "실제 청구 금액이 아니다" in env_example
    assert (
        "VOICE_ALLOW_PAID_FALLBACK=false" in env_example
        and "VOICE_ALLOW_PAID_FALLBACK=false" in setup
    )
    # Settings 기본값도 같은 프로젝트
    assert Settings(_env_file=None).langsmith_project == "ttedon-v2"


def test_deploy_readme_clone_url_and_webhook_secret_templates():
    readme = (DEPLOY / "README.md").read_text(encoding="utf-8")
    assert "git clone https://github.com/zciop-nk/ttedon /opt/ttedon-src" in readme
    assert "KANT-2/langsmith-kch" not in readme

    setup = (DEPLOY / "setup.sh").read_text(encoding="utf-8")
    # 안내 주석/템플릿만 있고 실제 비밀값 하드코딩은 없다
    assert "# BILLING_WEBHOOK_SECRET=" in setup
    assert "TOSS_PAYMENTS_WEBHOOK_SECRET" in setup and "PORTONE_WEBHOOK_SECRET" in setup
    active = [
        line
        for line in setup.splitlines()
        if re.match(
            r"^(BILLING_WEBHOOK_SECRET|TOSS_PAYMENTS_WEBHOOK_SECRET|PORTONE_WEBHOOK_SECRET)=", line
        )
    ]
    assert active == []

    env_example = (ROOT_DIR / ".env.example").read_text(encoding="utf-8")
    for key in ("BILLING_WEBHOOK_SECRET", "TOSS_PAYMENTS_WEBHOOK_SECRET", "PORTONE_WEBHOOK_SECRET"):
        assert re.search(rf"^{key}=\s*$", env_example, re.M), f"{key} must be blank in .env.example"


def test_live_eval_v2_script_and_docs_exist_without_hardcoded_keys():
    script = (ROOT_DIR / "backend" / "scripts" / "run_live_eval_v2.ps1").read_text(encoding="utf-8")
    assert "Read-Host -AsSecureString" in script
    assert "-WhatIf" in script
    assert not re.search(r"sk-[A-Za-z0-9_-]{16,}", script)
    assert not re.search(r"lsv2_[A-Za-z0-9_]{10,}", script)
    for name in ("ENV_CHECKLIST.md", "COST_PROTECTION_AUDIT.md", "TTEDON_LIVE_EVAL_READY_V2.md"):
        assert (DEPLOY / name).is_file(), name

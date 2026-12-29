# AWS 배포 (서버 한 대)

화면은 Vercel, 백엔드와 DB는 AWS EC2 한 대에서 돌려요. 비밀값은 이 저장소에 없어요. 서버의 `/opt/ttedon/.env`에만 있어요.

```
브라우저 → Vercel(화면, /api를 백엔드로 넘김) → Caddy(https) → 백엔드 → Postgres
```

- 서버: 서울 리전, `t3.small`(2 vCPU, 2 GB), Ubuntu 26.04, 디스크 20 GB
- https 주소: 서버 공인 IP로 만든 `<IP를 -로 이은 값>.sslip.io`. 도메인을 사지 않아도 돼요
- 열린 포트: 80·443은 전체, 22는 AWS 콘솔 터미널(EC2 Instance Connect)만. DB 포트는 열지 않아요
- `/api/internal/*`은 바깥에서 부르면 404예요

## 새 서버 만들기

EC2를 만들 때 사용자 데이터에 넣어요. `<SHA>`는 배포할 커밋이에요.

```bash
#!/bin/bash
export HOME=/root
export WEB_ORIGIN=https://<화면 주소>
git clone https://github.com/zciop-nk/ttedon /opt/ttedon-src
cd /opt/ttedon-src && git checkout <SHA>
bash deploy/aws/setup.sh > /var/log/ttedon-setup.log 2>&1
```

5~10분 뒤 AWS 콘솔의 [연결] 터미널에서 키를 직접 입력해요. 입력값은 화면에 안 보여요.

```bash
sudo ttedon-keys
```

`setup.sh`가 만드는 `/opt/ttedon/.env`에는 `LANGSMITH_PROJECT=ttedon-v2`·`OPENAI_MODEL=gpt-6-luna`·
`OPENAI_EMBEDDING_MODEL=text-embedding-3-small`·`VOICE_ALLOW_PAID_FALLBACK=false`가 들어가요.
PG 웹훅 비밀값(`BILLING_WEBHOOK_SECRET`, 토스/포트원 연동 시 `TOSS_PAYMENTS_WEBHOOK_SECRET`·
`PORTONE_WEBHOOK_SECRET`)은 주석 템플릿만 있고 값은 비어 있어요. 비밀값은 저장소에 쓰지 않고
`sudo ttedon-keys`의 선택 입력 또는 서버 `/opt/ttedon/.env`에만 입력해요.
전체 환경변수 표(로컬 LIVE 평가 포함)는 [ENV_CHECKLIST.md](ENV_CHECKLIST.md)를 봐요.

## 화면(Vercel)

운영 환경변수 두 개를 **먼저** 넣고, 최신 `main` 커밋으로 새 배포를 만들어요. 빌드할 때 읽는 값이라 바꾸면 매번 다시 배포해야 해요.
옛 배포의 Redeploy는 그 배포를 다시 빌드하므로 최신 코드가 올라가지 않아요. 자세한 순서는 [배포 런북 §2.3](../../docs/launch/04_OAUTH_AND_DEPLOY_RUNBOOK.md)에 있어요.

| 변수 | 값 |
|---|---|
| `BACKEND_ORIGIN` | `https://<IP를 -로 이은 값>.sslip.io` |
| `NEXT_PUBLIC_API_URL` | `/` |

Google 로그인은 Google Cloud Console의 승인된 리디렉션 URI에 아래 두 개가 있어야 돼요.

- `<화면 주소>/api/auth/google/callback`
- `<화면 주소>/api/connectors/google/callback`

## 새 버전과 떼돈 목소리 올리기

`update.sh`가 모델 묶음(122MB, 풀면 약 160MB)을 받아 확인하고, 새 이미지를 만든 뒤 바꿔요. 켜지지 않으면 이전 버전으로 저절로 돌아가요. 바꿀 때 짧게 응답이 없어요. DB 데이터는 그대로예요.

```bash
sudo bash -c 'cd /opt/ttedon-src && git fetch -q origin && git show <SHA>:deploy/aws/update.sh > /root/update.sh && bash /root/update.sh <SHA>'
```

| 하고 싶은 것 | 명령 |
|---|---|
| 바로 전 버전으로 되돌리기 | `sudo bash /root/update.sh --back` |
| 새 버전은 두고 목소리만 끄기 | `sudo bash /root/update.sh --no-voice` |

메모리를 약 300MB 더 써요(개발 PC에서 잰 값). **이 서버(t3.small)에서는 아직 재지 않았어요.** 스크립트가 마지막에 합성 속도와 남은 메모리를 보여 줘요.

2026-12-23에 이 PC의 가상 서버(RC9 → 새 버전, CPU 2코어)에서 연습했어요: 정상 업데이트, 되돌리기, 켜지지 않는 버전의 자동 복구, 파일이 다르거나 디스크가 모자랄 때 멈춤, 목소리만 끄기, DB 데이터 유지. 작업 중 디스크를 최대 2.2GB 썼어요. https와 실제 서버는 포함하지 않았어요.

모델 묶음은 공개 릴리스 `voice-model-v1`에 있어야 해요. 만드는 법과 이용 조건: [CHARACTER_VOICES.md](../../docs/voice/CHARACTER_VOICES.md)

## 운영

```bash
sudo ttedon ps                      # 상태
sudo ttedon logs --tail 50 backend  # 기록
# 새 버전은 위의 update.sh로 올려요
```

`sudo ttedon-keys`만으로는 새 코드가 반영되지 않아요. 새 버전은 위 마지막 줄처럼 올려요.

### 프록시 신뢰 설정 (S-07)

Caddy 뒤에서 세션 생성 한도·비회원 점검 한도를 **이용자 IP마다** 따로 세려면 서버 `/opt/ttedon/.env`에
아래 값이 있어야 해요. `setup.sh`로 새로 만든 서버에는 이미 들어 있고, 그 전에 만든 서버는 직접 넣어요.

```
TRUSTED_PROXY_HOPS=1
TRUSTED_PROXY_CIDRS=["172.30.0.0/24"]
SESSION_CREATE_LIMIT=10
```

- `172.30.0.0/24`는 `compose.yml`의 기본 망 대역(`TTEDON_SUBNET`, 기본값 `172.30.0.0/24`)이에요. 대역을 바꾸면 `.env`의 `TRUSTED_PROXY_CIDRS`도 같은 값으로 바꿔요.
- `Caddyfile`이 들어오는 `X-Forwarded-For`를 버리고 실제 연결 주소로 다시 채워요. 백엔드로 바로 접속하는 경로가 없으므로 다른 대역에서 온 요청은 헤더를 믿지 않아요.
- 바꾼 뒤 `sudo ttedon up -d`로 다시 띄워요(망 설정이 바뀌어 컨테이너를 다시 만들어요).

**서버를 중지하지 마세요.** 중지했다가 켜면 IP가 바뀌어서 주소와 Vercel 설정을 다시 맞춰야 해요. 재부팅은 괜찮아요.
DB 자동 백업 스크립트와 런북은 [`BACKUP_RUNBOOK.md`](BACKUP_RUNBOOK.md)에 있어요. 서버에 타이머·cron을 설치하기 전까지는 자동 백업이 없고, 서버를 지우면 데이터도 사라져요.

## 환경변수 체크리스트

- 서버(AWS `/opt/ttedon/.env`), Vercel(Production), 로컬 LIVE 평가용으로 나눠 정리: [ENV_CHECKLIST.md](ENV_CHECKLIST.md)
- 모델·임베딩·LangSmith 프로젝트·LIVE 평가 잠정 단가("0.10,0.50")는 `.env.example`·`config.py`·`setup.sh`와 같은 값이에요.
- LIVE 평가 실행 스크립트: `backend/scripts/run_live_eval_v2.ps1` (Windows PowerShell, `-WhatIf` 지원)

첫 배포와 측정 기록: [DEPLOY_LOG_1222.md](DEPLOY_LOG_1222.md)

# 04. Google OAuth 게시 · AWS 배포 · DB 백업 · CI 권한 런북

- 배포할 커밋: **배포 직전에 `main`의 SHA를 직접 확인해 넣습니다(§0).** 이 문서는 특정 커밋에 고정하지 않습니다. (첫 작성 기준 `99a4d78`, 2026-12-23 갱신 때 확인한 코드 `22af43f`)
- 화면 주소(개인 Vercel 프로젝트): **`https://ttedon-dun.vercel.app`** (2026-12-23 `/privacy`·`/terms` 200 확인)
- 예전 문서의 `https://ttedon.vercel.app`은 개인 프로젝트 주소가 아닙니다. 새 설정에는 쓰지 않습니다. 그 주소로 잰 기록은 [`evidence/VERIFICATION_99a4d78.md`](evidence/VERIFICATION_99a4d78.md)에 당시 값 그대로 있습니다.
- 이 문서의 명령은 전부 **고나경님이 직접 실행할 절차**입니다. 이 작업에서는 아무것도 실행·배포·등록하지 않았습니다.
- 각 절차 앞의 시간은 예상치이며, 콘솔 화면·정책은 2026-12-23 (KST) 확인 기준입니다.

---

## 0. 배포할 커밋(SHA) 정하기

서버와 화면에 **같은 SHA**를 씁니다. 본인 PC에서 확인합니다.

```bash
git ls-remote https://github.com/zciop-nk/ttedon refs/heads/main     # 앞의 40자리가 지금 main의 SHA
gh run list -R zciop-nk/ttedon --commit <배포할 SHA>                 # CI · Final integration이 success인지 확인
```

- 아래 명령의 `<배포할 SHA>`를 이 40자리 값으로 바꿔 넣습니다. 꺾쇠(`<`, `>`)도 지웁니다.
- CI가 실패했거나 아직 도는 중이면 배포하지 않습니다.
- 배포한 SHA와 시각을 적어 둡니다. 되돌릴 때 필요합니다.

---

## 1. Google OAuth 프로덕션 게시 — 최종 입력값과 스코프 정당화 초안

### 1.1 Google Auth Platform / OAuth 동의 화면에 넣을 최종 값

| 항목 | 입력값 | 근거·비고 |
|---|---|---|
| 앱 이름(App name) | `떼돈` | 화면 브랜드. 영문 병기 필요하면 `떼돈 (TTEDON)` |
| 사용자 지원 이메일 | `zciop0115@gmail.com` | `/privacy`, `/terms` 문의처와 동일 |
| 앱 로고 | 떼돈 캐릭터/로고 PNG(120×120 이상, 1MB 이하) | Google 브랜딩 검증 요건 |
| 앱 홈페이지 | `https://ttedon-dun.vercel.app` | 200 확인 |
| 개인정보처리방침 URL | `https://ttedon-dun.vercel.app/privacy` | 200 확인. Limited Use 문구 포함 |
| 서비스 약관 URL | `https://ttedon-dun.vercel.app/terms` | 200 확인. **유료 전환 시 개정 필요(L-03)** |
| 승인된 도메인(Authorized domains) | `ttedon-dun.vercel.app` | Search Console 소유 확인이 필요할 수 있음. 2026-12-22 19:16 KST에 받은 안내 메일은 **예전 주소 `ttedon.vercel.app`** 것이므로 이 주소로 새로 확인해야 함(콘솔 미확인) |
| 앱 유형 | 웹 애플리케이션(Web application) | `backend/app/auth/provider.py` 서버 교환 |
| 승인된 자바스크립트 출처 | `https://ttedon-dun.vercel.app` | 리다이렉트만 쓰므로 비워도 되지만 등록 권장 |
| 승인된 리디렉션 URI — 로그인 | `https://ttedon-dun.vercel.app/api/auth/google/callback` | `backend/app/auth/provider.py`·`api/auth.py` |
| 승인된 리디렉션 URI — 연결 | `https://ttedon-dun.vercel.app/api/connectors/google/callback` | Gmail·Calendar·Drive 연결용 (같은 클라이언트 공유) |
| (로컬 개발용, 선택) | `http://localhost:8000/api/auth/google/callback`, `http://localhost:8000/api/connectors/google/callback` | 로컬 검증 때만 |

- `APP_BASE_URL`, `AUTH_SUCCESS_REDIRECT`, `CONNECTOR_SUCCESS_REDIRECT`는 전부 **화면 주소** 기준입니다(Vercel rewrite로 `/api`가 같은 사이트에 보임): `APP_BASE_URL=https://ttedon-dun.vercel.app`, `AUTH_SUCCESS_REDIRECT=https://ttedon-dun.vercel.app/`, `CONNECTOR_SUCCESS_REDIRECT=https://ttedon-dun.vercel.app/settings`. `deploy/aws/setup.sh`가 이 값으로 자동 작성합니다.
- 12-22 배포 기록(`deploy/aws/DEPLOY_LOG_1222.md`)에 **Google 로그인이 `redirect_uri_mismatch`로 막혀 있었음**이 남아 있습니다. 위 두 URI를 추가한 뒤 재확인이 필요합니다.
- 공개 사이트 상태(2026-12-23 15시대 KST 실측): `GET https://ttedon-dun.vercel.app/api/auth/providers` → **404**(화면 HTML). `BACKEND_ORIGIN` 없이 빌드된 배포라 `/api/*`가 백엔드로 넘어가지 않습니다. §2.3을 끝내야 로그인할 수 있습니다. **같은 날 18:01 KST 무렵 다시 재니 200**이고, 로그인 시작 주소의 `redirect_uri`도 위 URI와 같습니다. 로그인 완료는 확인하지 못했습니다. (같은 날 예전 주소 `ttedon.vercel.app`은 200 `{"google":true,"kakao":false,"stub":false}`)
- 예전 주소용 리디렉션 URI만 등록돼 있으면 `redirect_uri_mismatch`가 납니다. 위 두 URI를 **글자까지 똑같이** 추가합니다.

### 1.2 요청 스코프와 Google 분류 (공식 문서 기준)

| 스코프 | 쓰이는 곳 | Google 분류 | 이 앱에서 하는 일 (코드 확인) |
|---|---|---|---|
| `openid`, `email`, `profile` | 로그인 | 비민감 | 계정 식별자(`sub`)·이메일·이름으로 로그인. 로그인 액세스 토큰은 저장하지 않음(`access_type=online`) |
| `https://www.googleapis.com/auth/gmail.readonly` | 설정 > 연결 (기능별 증분 동의 `?capability=gmail`) | **제한(Restricted)** | 사용자가 Gmail 동기화를 누를 때 최근 최대 20건의 목록·본문·보낸이·인증 결과를 읽어 전자상거래법 시행령·약관 등 공지 후보만 추려 이용권과 대조 |
| `https://www.googleapis.com/auth/calendar.readonly` | 연결 (`?capability=calendar`) | **민감(Sensitive)** | 다가오는 기본 캘린더 일정 최대 50건(기본 14일 범위)을 읽어 이용권 만료·상환 기한과 함께 화면에 표시. 서버에 저장하지 않음 |
| `https://www.googleapis.com/auth/drive.readonly` | 연결 (`?capability=drive`) | **제한(Restricted)** | 휴지통 아닌 파일 목록 최대 20개를 읽고, 사용자가 직접 고른 PDF·이미지 1개(최대 10MB)를 이용권 인식 초안으로 가져옴. 원본 파일 저장 안 함, 외부 OCR 거부 |

- 모두 **읽기 전용**이며 쓰기·삭제·전송 스코프는 요청하지 않습니다. 연결 시 `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`, state + PKCE(S256) 사용.
- 공식 문서상 **제한 스코프**(`gmail.readonly`, `drive.readonly`)는 앱 검증과 함께 **보안 평가(security assessment, 연 1회)** 가 필요할 수 있습니다. 민감 스코프 검증 예상 기간은 약 10영업일, 제한 스코프 검증은 약 6주(보장되지 않음)로 안내됩니다. **테스트 게시 상태에서는 등록한 테스트 사용자만 로그인**될 수 있습니다.
- 전략 선택지:
  - **A. 먼저 로그인만 공개**: 로그인 스코프(`openid email profile`, 비민감)만으로 브랜드/민감 스코프 검증 없이 게시하고, Gmail·Calendar·Drive 연결은 검증 완료 전까지 테스트 사용자에게만 제공. 출시가 빠릅니다.
  - **B. 연결까지 한 번에 공개**: 모든 스코프를 Data Access에 선언하고 검증 제출 + 데모 영상 + (필요 시) 보안 평가. 최소 수 주 소요.
  - 권장: **첫 유료 검증(`/check`)은 로그인조차 필요 없는 비회원 흐름**이므로 A로 먼저 게시하고, 연결 기능은 뒤에 검증을 제출합니다.

### 1.3 스코프 정당화 문구 초안 (Data Access / Verification Center 입력용)

> 공식 안내 형식("My app will use … to … so that …")에 맞춘 초안입니다. Google 심사 기준은 "더 좁은 스코프로 왜 안 되는지"를 명시하도록 요구합니다.

**openid / email / profile (로그인, 영문)**
> Our app "떼돈" uses OpenID Connect (`openid`, `email`, `profile`) only to sign the user in, create an account identified by the Google `sub` claim, and display the user's name and email on the account screen. We do not store Google access tokens and do not combine accounts by email address.

**gmail.readonly (한글)**
> 떼돈은 사용자가 설정 화면에서 Gmail 연결을 직접 누르고 '동기화'를 실행할 때만 최근 메일 최대 20건의 목록과 본문을 읽습니다. 목적은 선결제 이용권의 운영 종료·환불·양도·이용 중단 안내(공지) 후보 메일을 찾아 사용자의 이용권과 대조하고, 환불·양도 등 기한을 놓치지 않도록 알려 주는 것입니다. 공지 후보가 아닌 메일은 저장하지 않으며, 메일 발송·수정·삭제는 하지 않습니다. Google 사용자 데이터는 광고나 AI 모델 학습에 사용하지 않습니다.
>
> 왜 더 좁은 스코프로는 안 되는가: `gmail.metadata`는 본문을 읽을 수 없어 폐업·환불·양도 공지인지 판별할 수 없고, `gmail.readonly`는 본문을 읽을 수 있는 가장 좁은 읽기 전용 스코프입니다(쓰기·전송 스코프 없음).

**calendar.readonly (한글)**
> 떼돈은 사용자가 Google 계정 연결을 직접 누른 경우에만 기본 캘린더의 다가오는 일정(최대 50건, 기본 14일)의 제목·시간·설명·장소를 읽어, 이용권 만료일·차용 상환 기한과 함께 화면에 보여 줍니다. 일정 데이터는 서버에 저장하지 않으며, 수정·추가·삭제 권한은 요청하지 않습니다.
>
> 왜 더 좁은 스코프로는 안 되는가: (검토 후 확정) 현재 코드는 `calendar.readonly`로 기본 캘린더 일정 목록을 조회합니다. `calendar.events.readonly`로 대체 가능한지 코드를 확인한 뒤 가장 좁은 스코프를 선언해야 합니다.

**drive.readonly (한글)**
> 떼돈은 사용자가 Google Drive 연결을 직접 누른 경우에만 휴지통이 아닌 파일 목록(최대 20개)을 보여 주고, 사용자가 직접 고른 계약서·이용권 PDF 또는 이미지 파일 1개(최대 10MB)를 이용권 인식 초안으로 가져옵니다. 원본 파일은 저장하지 않고 개인정보를 가린 텍스트·초안만 저장하며, 이 경로는 외부 이미지 AI(OpenAI Vision) 전송을 거부합니다. 파일 업로드·수정·삭제는 하지 않습니다.
>
> 왜 더 좁은 스코프로는 안 되는가: `drive.file`은 앱이 직접 열거나 만든 파일에만 접근하므로 사용자가 이미 보유한 계약서 파일을 고를 수 없습니다. 사용자가 목록에서 직접 선택한 파일을 가져오려면 `drive.readonly`가 필요합니다. (선택 사항: Google Picker + `drive.file` 조합으로 좁힐 수 있는지 검토 예정)

**영문 요약 (Google Picker / 검토자용 한 줄)**
> We request read-only scopes only, on an explicit user click, to compare prepaid pass notices (Gmail), show upcoming deadlines (Calendar), and import a user-selected contract file (Drive). We never send, delete, or modify Google data, do not use it for ads or model training, and store only masked text.

### 1.4 데모 영상 요구사항 대응 (스코프 검증 제출용)

Google 공식 안내 요건: ① OAuth 동의부터 기능 사용까지 end-to-end, ② 제출한 앱과 같은 앱 이름·브랜딩, ③ 동의 화면의 스코프가 제출 스코프와 일치, 동의 화면 언어를 **English**로 전환, ④ 각 민감·제한 스코프가 실제로 쓰이는 기능을 시연, ⑤ YouTube에 Unlisted로 업로드, 브라우저 주소창에 client ID가 보이게.

권장 장면: (1) 로그인 → (2) 설정 > 연결 > Google 계정 연결 클릭 → English 동의 화면(스코프 표시) → (3) Gmail 동기화 → 공지 후보 1건 대조 화면 → (4) Calendar 일정이 내 약속 화면에 표시 → (5) Drive에서 계약서 PDF 1개 선택 → 이용권 초안 → (6) 연결 끊기(Google 권한 철회). 영상에는 개인정보를 모의 데이터로 대체.

### 1.5 게시 전 체크리스트

- [ ] `https://ttedon-dun.vercel.app/privacy`, `/terms`가 로그인 없이 열린다 (확인됨 200)
- [ ] (§2.3 재배포 뒤) `https://ttedon-dun.vercel.app/api/auth/providers` → `google: true`
- [ ] redirect URI 2개 등록 후 `https://ttedon-dun.vercel.app/api/auth/google/login`이 302로 `accounts.google.com`으로 이동
- [ ] 실제 Google 계정으로 로그인 → `https://ttedon-dun.vercel.app/` 복귀
- [ ] 테스트 게시 상태에서 등록된 테스트 계정으로 로그인 확인
- [ ] (공개 게시 시) 브랜딩 검증 제출 → 필요 시 Data Access 검증 제출

---

## 2. AWS 서울 리전 배포 순서 (EC2 기본 / Lightsail 대안)

> **서버가 아직 없으면 §2.1, 이미 만든 서버가 있으면 §2.1-B로 갑니다.** 저장소는 둘 다 `zciop-nk/ttedon`입니다.

### 2.1 EC2 새로 만들기 (권장 — 스크립트가 EC2 메타데이터를 사용)

1. AWS 콘솔 → 리전 **서울(`ap-northeast-2`)**. 루트 계정 MFA·결제 수단·크레딧/예산 알림 확인(비용·무료 한도는 콘솔에서 확인).
2. **EC2 인스턴스 시작**:
   - 이름 `ttedon-prod`
   - AMI: Ubuntu **26.04** (또는 24.04 — `deploy/aws/README.md` 기준 26.04)
   - 인스턴스 유형: `t3.small` (2 vCPU, 2GB) — 512MB급은 검색 색인(약 620MiB)으로 메모리 부족
   - 스토리지: 20GB gp3
   - 키 페어: 없이도 EC2 Instance Connect 사용 가능
   - **고급 세부 정보 > 사용자 데이터**에 아래를 붙여넣기 (`DEPLOY_SHA`를 §0에서 확인한 값으로 바꿈):
     ```bash
     #!/bin/bash
     set -euo pipefail   # SHA가 틀리면 다른 버전을 설치하지 않고 여기서 멈춘다
     export HOME=/root
     export WEB_ORIGIN=https://ttedon-dun.vercel.app
     DEPLOY_SHA="<배포할 SHA>"
     git clone https://github.com/zciop-nk/ttedon /opt/ttedon-src
     cd /opt/ttedon-src
     git checkout "$DEPLOY_SHA"
     bash deploy/aws/setup.sh > /var/log/ttedon-setup.log 2>&1
     ```
3. **보안 그룹(인바운드)**: 80·443 = `0.0.0.0/0`, 22 = **EC2 Instance Connect만**(AWS 관리형 프리픽스 리스트). DB(5432)·백엔드(8000)는 열지 않음.
4. 5~10분 뒤 EC2 콘솔 **[연결] > EC2 Instance Connect** 터미널에서:
   ```bash
   sudo ttedon-keys
   ```
   화면에 보이지 않는 입력으로 `OPENAI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`을 넣고 Enter. 두 Google 값이 없으면 켜지 않습니다(정상 동작).
5. 운영 `.env`(`/opt/ttedon/.env`, `setup.sh`가 자동 작성)에 기본값으로 들어가는 것: `PRODUCTION_MODE=true`, `APP_BASE_URL=https://ttedon-dun.vercel.app`, `CORS_ORIGINS=["https://ttedon-dun.vercel.app"]`, `AUTH_SUCCESS_REDIRECT`, `CONNECTOR_SUCCESS_REDIRECT`, `SESSION_COOKIE_SECURE=true`, `SESSION_COOKIE_SAMESITE=lax`, `SESSION_CREATE_LIMIT=60`, `ALLOW_INCOMPLETE_APPROVAL=false`, `AUTH_PROVIDER=google`, `CONNECTOR_TOKEN_KEY`(랜덤), `INTERNAL_TICK_TOKEN`(랜덤), `LANGSMITH_TRACING=false`, `SERVICE_DAILY_LLM_TOKENS=600000`. `DATABASE_URL`은 `compose.yml`이 DB 비밀번호로 자동 구성.
6. 필요할 때만 아래를 `/opt/ttedon/.env`에 추가하고 `sudo ttedon up -d`:
   ```bash
   BILLING_WEBHOOK_SECRET=...                       # 내부 서명 웹훅용(선택). openssl rand -hex 32 로 만든 값
   # 실제 PG 키는 계약 뒤에 넣는다: deploy/aws/ENV_CHECKLIST.md §2
   USAGE_ADMIN_TOKEN=...                            # openssl rand -hex 24 로 만든 값. 관리자 사용량 조회 쓸 때
   NTS_SERVICE_KEY=...                              # 공공데이터포털 (선택)
   LAW_API_OC=...                                   # 국가법령정보 OC (선택)
   VAPID_PUBLIC_KEY=... / VAPID_PRIVATE_KEY=...     # 웹 푸시 (둘 다 또는 둘 다 없음)
   # PAYMENT_TEST_MODE=true 는 운영에서 절대 넣지 않음(넣으면 시작 실패)
   ```
7. 배포 확인 (아래 2.4 검증 명령).

### 2.1-B 이미 만든 서버를 새 커밋으로 올리기

> ⚠️ **`sudo ttedon-keys`는 코드를 새로 받지 않습니다.** 키를 저장하고 `ttedon up -d`로 이미 만들어 둔 이미지를 켤 뿐입니다. 새 코드는 아래처럼 `git fetch` → `git checkout` → `ttedon up -d --build`까지 해야 반영됩니다.
>
> `setup.sh`를 다시 돌려도 이미 있는 `/opt/ttedon/.env`는 바뀌지 않습니다. 화면 주소는 3번에서 직접 고칩니다.

EC2 Instance Connect 터미널에서 순서대로 실행합니다.

1. 지금 상태를 확인하고 적어 둡니다.
   ```bash
   cd /opt/ttedon-src
   sudo git remote get-url origin     # https://github.com/zciop-nk/ttedon 이어야 함. 다르면 멈추고 어느 서버인지 확인
   sudo git rev-parse HEAD            # 되돌릴 때 쓸 이전 SHA. 적어 둔다
   ```
   지키고 싶은 데이터가 있으면 먼저 백업합니다([`deploy/aws/BACKUP_RUNBOOK.md`](../../deploy/aws/BACKUP_RUNBOOK.md)).
2. 새 코드를 받습니다.
   ```bash
   sudo git fetch origin
   sudo git checkout <배포할 SHA>
   sudo git rev-parse HEAD            # 배포할 SHA와 같은지 확인
   ```
3. 화면 주소 네 줄이 `https://ttedon-dun.vercel.app`인지 봅니다.
   ```bash
   sudo grep -E '^(APP_BASE_URL|CORS_ORIGINS|AUTH_SUCCESS_REDIRECT|CONNECTOR_SUCCESS_REDIRECT)=' /opt/ttedon/.env
   ```
   예전 주소가 남아 있을 때만 바꾸고, 위 명령으로 다시 확인합니다.
   ```bash
   sudo sed -i 's#https://ttedon\.vercel\.app#https://ttedon-dun.vercel.app#g' /opt/ttedon/.env
   ```
4. 새 코드로 이미지를 만들고 켭니다.
   ```bash
   sudo ttedon up -d --build
   sudo ttedon ps
   ```
5. 키를 넣거나 바꿀 때만 `sudo ttedon-keys`를 실행합니다. 입력 항목이 달라졌을 수 있으니 먼저 `sudo install -m 755 deploy/aws/keys.sh /usr/local/bin/ttedon-keys`로 스크립트를 갱신합니다.
6. §2.4로 확인합니다.

### 2.2 Lightsail 대안 (같은 서울 리전)

- Lightsail 콘솔 → 리전 서울 → Linux/Unix → Ubuntu 24.04/26.04, **RAM 2GB 플랜 이상**, 스토리지 넉넉히(20~40GB), 스태틱 IP 할당·연결, 방화벽 80/443 개방, 22는 내 IP로 제한. 비용은 콘솔에서 확인(요금제·고정IP 무료 조건 포함).
- ⚠️ `deploy/aws/setup.sh`는 EC2 메타데이터(`169.254.169.254/latest/meta-data/public-ipv4`)로 공인 IP를 읽고 `compose.env`에 `API_HOST=<IP-dash>.sslip.io`를 씁니다. **Lightsail은 이 메타데이터를 제공하지 않아 그 줄이 실패**합니다. 실행 전에 `compose.env`를 미리 만들어 두면 `setup.sh`의 `[ -f ... ] ||` 조건 때문에 그대로 유지됩니다:
  ```bash
  sudo install -d -m 700 /opt/ttedon
  sudo sh -c 'umask 077; printf "DB_PASSWORD=%s\nAPI_HOST=%s\n" "$(openssl rand -hex 24)" "$(echo <스태틱IP> | tr . -).sslip.io" > /opt/ttedon/compose.env'
  # 그다음 2.1의 4~7 단계와 동일 (git clone → git checkout <배포할 SHA> → WEB_ORIGIN=https://ttedon-dun.vercel.app bash deploy/aws/setup.sh)
  ```
- Lightsail에는 EC2 Instance Connect가 없으므로 브라우저 SSH(키 또는 Lightsail 기본 키)로 `sudo ttedon-keys`를 실행합니다.

### 2.3 Vercel(화면) 설정

**순서가 중요합니다: 환경변수 먼저, 새 배포는 그다음.** 두 값은 빌드할 때 화면에 들어가므로 나중에 넣으면 이미 만든 배포에는 반영되지 않습니다.

1. 백엔드가 먼저 떠 있어야 합니다. `https://<IP-dash>.sslip.io/health/ready`가 `ok`인지 확인합니다.
2. Vercel에서 `ttedon-dun.vercel.app`을 쓰는 **개인 프로젝트** → Settings → Environment Variables(**Production**)에 넣습니다.
   - `BACKEND_ORIGIN` = `https://<IP-dash>.sslip.io` (예: `https://1-2-3-4.sslip.io`, 끝에 경로 없음)
   - `NEXT_PUBLIC_API_URL` = `/`
   - `BACKEND_ORIGIN`이 없으면 `/api/*`가 모두 404이고, `NEXT_PUBLIC_API_URL`이 없으면 화면이 `http://localhost:8000`을 부릅니다. 2026-12-23 15시대의 `ttedon-dun.vercel.app`이 이 상태였고, 18:01 KST 무렵에는 연결돼 있었습니다.
3. **최신 `main` 커밋으로 새 배포를 만듭니다.** Deployments → **Create Deployment** → §0에서 확인한 SHA 입력 → Create Deployment.
   - ⚠️ 옛 배포의 `⋯` → **Redeploy는 쓰지 않습니다.** 고른 기존 배포를 다시 빌드하는 기능이라 옛 커밋이 다시 올라갑니다. 환경변수만 바꾸고 커밋은 그대로일 때만 씁니다.
   - `vercel.json`의 `git.deploymentEnabled.main=false` 때문에 `main`에 푸시·머지해도 자동 배포되지 않습니다.
4. 만들어진 배포의 상세 화면에서 **Source 커밋 = 배포할 SHA**, **Environment = Production**인지 확인합니다. Preview로 만들어졌으면 그 배포를 **Promote to Production** 합니다. Preview 배포를 승격하면 Production 환경변수로 다시 빌드됩니다.
5. ⚠️ Preview 배포에 운영 `BACKEND_ORIGIN`을 주면 시험용 화면이 운영 DB에 씁니다. `BACKEND_ORIGIN`은 Production에만 넣습니다.
6. 이전 팀 배포의 DB·OAuth 클라이언트·키는 재사용하지 않는다는 원칙(개인 배포 가이드)을 유지합니다.

<details><summary>Vercel 공식 문서로 확인한 것 (2026-12-23)</summary>

| 내용 | 문서 |
|---|---|
| 환경변수를 바꿔도 기존 배포는 옛 값을 유지하고, 다시 배포해야 적용된다 | [Environment variables](https://vercel.com/docs/environment-variables) |
| Deployments → Create Deployment에 커밋 SHA나 브랜치를 넣어 새 배포를 만든다 | [Creating a deployment from a Git reference](https://vercel.com/docs/git#creating-a-deployment-from-a-git-reference) |
| Redeploy는 기존 배포를 다시 빌드해 배포한다 | [Managing deployments](https://vercel.com/docs/deployments/managing-deployments), [vercel redeploy](https://vercel.com/docs/cli/redeploy) |
| `git.deploymentEnabled`는 커밋이 자동 배포를 일으키지 않을 브랜치를 정한다 | [Git configuration](https://vercel.com/docs/project-configuration/git-configuration) |
| Preview 승격은 Production 환경변수로 다시 빌드한다 | [Promoting a deployment](https://vercel.com/docs/deployments/promoting-a-deployment) |
| Instant Rollback은 다시 빌드하지 않고 옛 환경변수를 그대로 쓴다 | [Instant Rollback](https://vercel.com/docs/instant-rollback) |

문서에 **명시되지 않은 것**: Redeploy가 쓰는 커밋(기존 배포를 다시 빌드한다는 설명에서 같은 커밋으로 해석), Create Deployment로 만든 배포가 Production인지 Preview인지, `deploymentEnabled=false`일 때 Create Deployment가 되는지. 그래서 4번에서 커밋과 환경을 눈으로 확인합니다. 만들기가 막히면 `vercel.json`을 바꾸지 말고 화면의 오류 문구를 먼저 확인합니다.

</details>

### 2.4 배포 후 검증 명령 (읽기 전용)

서버에서 `sudo git -C /opt/ttedon-src rev-parse HEAD`가 배포한 SHA와 같은지 먼저 보고, 본인 PC에서 아래를 실행합니다.

```bash
# 1) 백엔드 직접 (Vercel에는 /health rewrite가 없어 화면 주소 /health는 404)
curl -sS https://<ip-dash>.sslip.io/health
curl -sS https://<ip-dash>.sslip.io/health/ready     # {"status":"ok","checks":{"database":{"kind":"postgres","ping":"ok"},...}}
# 2) 내부 API 외부 차단
curl -sS -o /dev/null -w '%{http_code}\n' https://<ip-dash>.sslip.io/api/internal/tick   # 404 (Caddy)
# 3) 화면 주소로 API (rewrite 경유)
curl -sS -o /dev/null -w '%{http_code}\n' https://ttedon-dun.vercel.app/api/billing/plans    # 200
curl -sS https://ttedon-dun.vercel.app/api/billing/plans | head -c 400                        # "real_pg_connected":false,"payment_test_mode":false
curl -sS -o /dev/null -w '%{http_code}\n' https://ttedon-dun.vercel.app/api/family/groups    # 401 session_required (404면 아래 "404 구분")
curl -sS -w ' %{http_code}\n' https://ttedon-dun.vercel.app/api/check/none | tail -c 300     # {"error":"check_not_found",...} 404 (본문까지 봐야 구버전과 구분됨)
curl -sS https://ttedon-dun.vercel.app/api/auth/providers                                    # {"google":true,...}
curl -sS -X POST https://ttedon-dun.vercel.app/api/billing/webhook -d '{}' -H 'Content-Type: application/json'  # 503 webhook_not_configured (BILLING_WEBHOOK_SECRET 비었을 때)
# 4) 화면이 localhost를 부르지 않는지: 브라우저 개발자 도구 > Network에서 API 요청이 https://ttedon-dun.vercel.app/api/... 인지 확인
```

- 404 구분: **HTML**이면 `BACKEND_ORIGIN` 없이 빌드된 화면(§2.3을 다시), `{"detail":"Not Found"}`면 백엔드가 옛 코드(§2.1-B를 다시), `{"error":"check_not_found",...}`면 정상입니다.
- 통과 기준: `/health/ready`의 `status=ok`, `database.kind=postgres`, `database.ping=ok`, `config.production_mode=true`, `session_cookie_secure=true`; `/api/billing/plans` 200; `/api/family/groups` 401 `session_required`; `/api/check/none` 404 `check_not_found`; `/api/internal/*` 404.
- 롤백: 백엔드는 `cd /opt/ttedon-src && sudo git checkout <이전 SHA> && sudo ttedon up -d --build`; 화면은 Vercel **Instant Rollback**으로 이전 Production 배포를 고릅니다. 되돌린 배포는 그때의 환경변수를 그대로 쓰므로, §2.3 이전에 만든 배포로 되돌리면 `/api/*`가 다시 404가 됩니다.

---

## 3. DB 자동 백업 · 복구 리허설 절차

스크립트와 설치 절차는 PR #9로 `deploy/aws/`에 들어왔습니다. **[`deploy/aws/BACKUP_RUNBOOK.md`](../../deploy/aws/BACKUP_RUNBOOK.md) 하나만 따릅니다.** 이 폴더의 `scripts/*_draft.sh`는 그 전 초안이라 쓰지 않습니다(저장 경로와 파일 이름이 다름).

- **서버에 타이머나 cron을 설치하기 전까지 자동 백업은 없습니다.** 코드가 있다고 백업이 도는 것이 아닙니다. 서버 설치 여부는 이 문서에서 확인하지 못했습니다.
- 할 일: ① `backup.env` 설치 ② systemd 타이머와 cron 중 하나만 등록 ③ `backup-db.sh` 1회 실행 ④ `verify-backup.sh --scratch-restore`로 임시 DB 복구 확인(운영 DB는 덮어쓰지 않음) ⑤ 날짜·크기·걸린 시간 기록.
- 로컬 백업은 서버와 같은 디스크에 있어 서버를 잃으면 함께 사라집니다. 서버 밖 보관은 런북의 S3 절을 봅니다.
- 백업을 켠 뒤 `/privacy` 4장 마·6장·9장의 "백업 미구축" 문구를 반드시 고칩니다.

---

## 4. `ci.yml` 최소 권한

`.github/workflows/ci.yml`에 최상위 `permissions: contents: read`를 넣었습니다. `patches/ci-permissions.patch`를 따로 적용하지 않습니다.

확인할 것:

```bash
gh run list -R zciop-nk/ttedon --workflow CI --limit 5     # 머지 뒤 CI 통과 확인
```

저장소의 Actions 기본 권한은 2026-12-23 조회에서 이미 `read`였습니다. `main` 브랜치 보호는 꺼져 있었습니다.

---

## 5. 운영 전환 후 남은 외부 설정 (참고)

| 설정 | 어디서 | 비고 |
|---|---|---|
| `main` 보호 규칙 | GitHub Settings | 2026-12-23 조회: 꺼짐. Actions 기본 권한은 이미 Read-only |
| Search Console 소유 확인 | Google Search Console | `ttedon-dun.vercel.app`으로 새로 확인(12-22 메일은 예전 주소 것) |
| Vercel Preview에 운영 `BACKEND_ORIGIN` 넣지 않기 | Vercel Settings > Environment Variables | 운영 DB 오염 방지 |
| DB 백업 cron·S3 | EC2/Lightsail + S3 | 3절 |
| PG 키·웹훅 시크릿 | PG 콘솔 + `/opt/ttedon/.env` | 03 문서 |
| 업타임 확인(선택) | 외부 모니터링 서비스 | 무료 플랜 존재 여부 이용자 확인 |

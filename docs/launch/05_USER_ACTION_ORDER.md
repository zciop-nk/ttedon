# 05. 고나경님 직접 실행표 (1~10번)

> 갱신: 2026-12-23, `main` `97baaf2` 코드와 공개 사이트 응답 기준. 화면 주소는 개인 프로젝트 **`https://ttedon-dun.vercel.app`** 입니다. (첫 작성 기준은 `99a4d78`)
> **배포할 커밋은 배포 직전에 직접 확인합니다**([04 §0](04_OAUTH_AND_DEPLOY_RUNBOOK.md)). 서버와 화면에 같은 SHA를 씁니다.
> 이 표에는 **고나경님이 직접 눌러야 하는 것**만 담았습니다.

## 먼저 알아 둘 것

- `ttedon-dun.vercel.app`은 이제 백엔드에 연결돼 있습니다(2026-12-23 18:01 KST 무렵 확인). **4·5번은 한 번 끝난 상태**이고, 새 커밋을 올릴 때마다 1 → 4 → 5번을 다시 합니다. 2번은 실제 Google 로그인이 되는지로 확인합니다.
- **자동 확인(`SCHEDULER_ENABLED`)은 아직 켜지 마세요.** 켜면 서버가 시작하지 않습니다. PR #27을 머지하고 서버에 올린 뒤에 켭니다. `ttedon-keys`가 "5분마다 자동으로 돌릴까요?"라고 물으면 그 전에는 Enter를 누릅니다.
- 결제 화면·PG 연동·웹훅·동의 기록 코드는 `main`에 있습니다(PR #4·#11·#12·#13). 하지만 **PG 계약과 키가 없어 실제 결제는 받을 수 없고**, 실제 PG로 시험한 적도 없습니다.
- `PAYMENT_TEST_MODE=true`를 운영 서버에 넣으면 서버가 시작하지 않습니다.
- 가장 오래 기다리는 것은 **PG 카드사 심사(최대 10~14영업일)** 와 **사업자·통신판매업 준비**입니다. 3번은 먼저 시작해 둡니다.

## 실행표 (위에서부터)

| # | 고나경님이 할 일 | 어디서 / 방법 | 예상 시간 | 필요 계정·준비물 | 비용 | 끝나면 되는 것 |
|---:|---|---|---:|---|---|---|
| 1 | **배포할 SHA 확인**: `main`의 40자리 SHA를 적고 CI가 success인지 확인 | 본인 PC 터미널(04 §0) | 5분 | GitHub `zciop-nk` (git/gh 로그인) | 0원 | 서버와 화면에 넣을 SHA 하나가 정해짐. `ci-permissions.patch`는 따로 적용하지 않음 |
| 2 | **Google OAuth 정리**: 승인된 리디렉션 URI 2개 추가(`https://ttedon-dun.vercel.app/api/auth/google/callback`, `https://ttedon-dun.vercel.app/api/connectors/google/callback`) + 동의 화면에 앱 홈페이지·개인정보·약관 URL 입력, 앱 게시 상태 확인 | console.cloud.google.com → Google Auth Platform | 15분 | Google Cloud 개인 프로젝트, 필요하면 `ttedon-dun.vercel.app` Search Console 소유 확인(예전 주소로 한 확인은 쓸 수 없음) | 0원 | `redirect_uri_mismatch` 해소. 로그인 스코프로 브랜드/민감 스코프 검증 없이 게시 가능(연결 스코프는 나중 — 04 §1.2 A안) |
| 3 | **사업자 상태 정리**: 사업자등록증 확보(없으면 개인사업자 등록) + **통신판매업 신고번호** 확인·신청 | 홈택스/정부24/구청 (또는 토스페이먼츠 신청 흐름의 통신판매업 바로신청) | 본인 20분 + 외부 1~3영업일 | 본인인증, 사업장 주소, 대표 전화번호, 정산 계좌 | 사업자등록·면허세는 지자체/홈택스 안내 확인(추정 금액 금지) | PG 사이트 심사·국민카드 심사 필수 요건 확보, 하단 사업자 정보 표기용 |
| 4 | **AWS 서버에 배포할 SHA 올리기**<br>**서버가 없으면**: 서울 리전 EC2 `t3.small` 20GB 생성, 사용자 데이터에 04 §2.1 스크립트(1번 SHA) → 5~10분 뒤 `sudo ttedon-keys`<br>**이미 있으면**: 04 §2.1-B대로 `git fetch` → `git checkout <배포할 SHA>` → `.env`의 화면 주소 네 줄 확인 → `sudo ttedon up -d --build`. **`ttedon-keys`만 실행하면 코드는 그대로입니다** | AWS 콘솔(서울) + EC2 Instance Connect | 새 서버 30분 / 기존 서버 15분 | AWS 루트(MFA), 결제 수단. OpenAI 개인 프로젝트 키, Google OAuth 클라이언트 | 크레딧/월 약 $25 수준(콘솔 확인. 크레딧은 만료 시 소멸) | 서버의 `git rev-parse HEAD`가 1번 SHA와 같음. `https://<ip-dash>.sslip.io/health/ready` → `ok`, `postgres/ping: ok` |
| 5 | **Vercel 환경변수를 먼저 넣고 새 배포 만들기**<br>① Production에 `BACKEND_ORIGIN=https://<ip-dash>.sslip.io`, `NEXT_PUBLIC_API_URL=/`<br>② Deployments → **Create Deployment** → 1번 SHA<br>③ Source 커밋과 Environment = Production 확인(Preview면 Promote to Production)<br>**옛 배포의 Redeploy는 누르지 않습니다**(옛 코드가 다시 빌드됨) | vercel.com → 개인 프로젝트 Settings / Deployments (04 §2.3) | 10분 | Vercel 개인 계정 | 무료 공개까지 0원. Hobby는 개인·비상업용이라 유료 공개 전 Pro 전환 필요 | `https://ttedon-dun.vercel.app/api/billing/plans`가 200 JSON, `/api/auth/providers`가 `google: true`, 실제 Google 로그인 성공 |
| 6 | **DB 백업 설치 + 복구 확인 1회**: 타이머 등록 → `backup-db.sh` 1회 → `verify-backup.sh --scratch-restore` | EC2 Instance Connect 터미널 (`deploy/aws/BACKUP_RUNBOOK.md`) | 20분 | 4번 서버 | 0원(로컬만). S3 보관 시 소액 — 콘솔 확인 | 백업 파일과 체크섬 생성, 임시 DB 복구 통과. 끝나면 `/privacy` "백업 미구축" 문구 수정 요청 |
| 7 | **유료 약관·사업자 표기 확정**: `docs/legal/PAID_TERMS_AND_BIZ_FOOTER_TEMPLATE.md`와 03의 환불/청약철회 문구·사업자 정보(상호·번호·대표자·주소·전화·통신판매업 신고번호)와 02의 가족 정책을 검토해 최종본 승인 | 문서 확인(법무 검토 권장) | 40분 | 3번에서 확보한 사업자 정보 | 0원(법무 검토 비용 별도) | 체리가 `/terms`·`/privacy`·하단 푸터에 반영 → 다시 배포 |
| 8 | **PG 신청**: 토스페이먼츠 직접 또는 포트원 경유. 개인사업자 서류 제출 → 사이트 심사 → 계약 → 카드사 심사 | 토스페이먼츠 "이용 신청하기" 또는 포트원 관리자콘솔 "전자결제 신청" | 신청 30분 + 심사 1~2일 + **카드사 최대 10~14영업일** | 사업자등록증, 대표자 신분증, 정산 통장 사본, 인감증명서(요청 시), 통신판매업 신고번호, 테스트 키로 열리는 결제창(화면 코드는 있음. 테스트 키를 넣어 확인 필요) | 수수료·보증보험은 계약 안내 확인(대략 기준요율 안내: 약 0.953% 예시 — 포트원) | 가맹 계약 번호·라이브 키(시크릿 키·채널 키·웹훅 시크릿) 수령. 키는 채팅·GitHub에 쓰지 말고 서버 `/opt/ttedon/.env`에만 입력 |
| 9 | **PG 테스트 키로 먼저 확인 → 라이브 키 입력**: 서버 `/opt/ttedon/.env`에 `BILLING_PROVIDER`와 PG 키·웹훅 비밀값 입력(이름은 `deploy/aws/ENV_CHECKLIST.md` §2) → `sudo ttedon up -d` | EC2 Instance Connect + 브라우저 | 30분 | 8번 키, 4번 서버 | 0원(테스트 키) | `/check`에서 결제 버튼이 열리고 결제창·승인·웹훅·취소가 테스트 키로 동작 |
| 10 | **첫 유료 검증**: 본인 카드로 2,900원 결제 1건 → 잠금 해제·영수증 확인 → 환불 1건 신청 → 카드사 환불 반영 확인 → 문제없으면 공개 | `https://ttedon-dun.vercel.app/check` + 브라우저 | 20분(+카드사 반영 3~5영업일) | 본인 카드(삼성카드 등), PG 상점관리자 계정 | 실제 2,900원 결제 후 환불(수수료 실비 발생 가능) | 첫 유료 전환 1건·환불 1건 검증 완료 → 상용 공개 |

### 9번 전에 코드에서 할 일 (고나경님 작업 아님)

| 항목 | 상태 (`97baaf2`) |
|---|---|
| 결제 화면·PG 어댑터·웹훅 어댑터·동의 기록·운영 결제 게이트 | 코드 있음(PR #4·#11·#12·#13). 실제 PG로는 미확인 |
| 환불 규칙(열람 여부·기간)을 서버에서 강제 | 안 됨 |
| 계정·세션을 지울 때 공유 링크 닫기 | 차용 링크는 PR #30, 점검 공유 링크(`/api/r/`)는 `feat/launch-hardening-privacy-proxy`에서 즉시 파기 |
| 약관·방침·사업자 정보 화면 반영 | 방침 `/privacy`는 가족·장터·PG 예정·삭제 뒤 기록까지 코드 반영(`feat/launch-hardening-privacy-proxy`). 약관·사업자 정보는 7번 확정본이 있어야 함 |
| Caddy 뒤 이용자 IP 구분(`TRUSTED_PROXY_*`) | `setup.sh`·`compose.yml`·`Caddyfile` 기본 포함. 기존 서버는 `.env`에 두 줄 추가(`deploy/aws/README.md`) |

## 순서 요약

1. **먼저**: 1번 SHA 확인 → 2번 Google 주소 2개 → 4번 서버 → 5번 Vercel 새 배포. 3번 사업자 준비는 같이 시작
2. **배포 직후**: 6번 백업 → 7번 약관 확정 → 8번 PG 신청
3. **심사 뒤**: 9번 테스트 키 확인 → 10번 소액 실결제·환불 확인

## 하지 말 것

- API 키·시크릿 키·웹훅 시크릿을 채팅, GitHub 이슈/PR, 문서, 스크린샷에 남기지 않기 (서버 `/opt/ttedon/.env`에만)
- 운영 `.env`에 `PAYMENT_TEST_MODE=true` 넣지 않기 (서버가 시작하지 않음)
- `main`에 머지한 것만으로 배포됐다고 생각하지 않기 (서버는 04 §2.1-B, 화면은 04 §2.3을 직접 해야 함)
- 옛 Vercel 배포의 Redeploy로 최신 코드가 올라간다고 생각하지 않기
- `sudo ttedon-keys`만 실행하고 서버 코드가 갱신됐다고 생각하지 않기
- Preview 배포가 운영 백엔드를 바라보게 두지 않기
- PG·카드사 심사 완료 전에 유료 결제를 공개하지 않기

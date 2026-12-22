# 05. 고나경님 직접 실행표 (1~10번)

> 기준: `zciop-nk/ttedon` `main` `99a4d78`, 공개 화면 `https://ttedon.vercel.app` (2026-12-23 KST)
> 이 표에는 **고나경님이 직접 눌러야 하는 것**만 담았습니다. 코드 변경(PG 어댑터·결제 화면)은 체리가 할 일이라 아래 표에 넣지 않았고, 9번으로 연결만 표시했습니다.

## 먼저 알아 둘 한 가지

현재 코드(`99a4d78`)로는 **실제 결제를 받을 수 없습니다.**
- `PAYMENT_TEST_MODE=false`(운영 기본) → 결제·잠금 해제 API가 전부 `501 payment_not_configured`
- `PAYMENT_TEST_MODE=true` → 운영 모드에서는 서버 시작 자체가 실패
- 토스·포트원 연동 코드 0건, `/check` 화면에 결제 버튼 0개

그래서 **첫 유료 검증 `/check`를 여는 최단 경로**는 두 줄을 동시에 가는 것입니다.
- **고나경님 트랙(아래 1~8)**: GitHub 권한 → Google OAuth → 사업자·통신판매업 → AWS 서버 → Vercel 재배포 → 백업 → 약관·사업자 표기 → PG 신청
- **체리 트랙(같이 진행)**: 8번 PG 계약 전에 결제 화면·PG 어댑터·웹훅 어댑터·청약철회 동의 기록을 `99a4d78` 위에 준비. 9번에서 키만 꽂으면 되게 함.

> 오늘 30분 안에 끝낼 수 있는 것: **1번(5분) + 2번(15분) + 5번(5분, 서버가 이미 있으면)**.
> 가장 큰 대기 시간은 **PG 카드사 심사(최대 10~14영업일)** 와 **사업자·통신판매업 준비**이므로, 3번·8번은 오늘 바로 신청해 두는 게 핵심입니다.

## 실행표 (위에서부터)

| # | 고나경님이 할 일 | 어디서 / 방법 | 예상 시간 | 필요 계정·준비물 | 비용 | 끝나면 되는 것 |
|---:|---|---|---:|---|---|---|
| 1 | **`ci-permissions.patch` 적용** + Actions 기본 권한 Read-only | 본인 PC 터미널 3줄(04 §4) 또는 GitHub 웹에서 `ci.yml`에 `permissions: contents: read` 2줄 추가 | 5분 | GitHub `zciop-nk` (git/gh 로그인) | 0원 | CI 최소 권한 고정, 보안 체크리스트 1개 해소 |
| 2 | **Google OAuth 정리**: 승인된 리디렉션 URI 2개 추가(`https://ttedon.vercel.app/api/auth/google/callback`, `https://ttedon.vercel.app/api/connectors/google/callback`) + 동의 화면에 앱 홈페이지·개인정보·약관 URL 입력, 앱 게시 상태 확인 | console.cloud.google.com → Google Auth Platform | 15분 | Google Cloud 개인 프로젝트, Search Console 소유 확인된 `ttedon.vercel.app` | 0원 | `redirect_uri_mismatch` 해소. 로그인 스코프로 브랜드/민감 스코프 검증 없이 게시 가능(연결 스코프는 나중 — 04 §1.2 A안) |
| 3 | **사업자 상태 정리**: 사업자등록증 확보(없으면 개인사업자 등록) + **통신판매업 신고번호** 확인·신청 | 홈택스/정부24/구청 (또는 토스페이먼츠 신청 흐름의 통신판매업 바로신청) | 본인 20분 + 외부 1~3영업일 | 본인인증, 사업장 주소, 대표 전화번호, 정산 계좌 | 사업자등록·면허세는 지자체/홈택스 안내 확인(추정 금액 금지) | PG 사이트 심사·국민카드 심사 필수 요건 확보, 하단 사업자 정보 표기용 |
| 4 | **AWS 서울 리전 EC2 `t3.small` 20GB 생성** — 사용자 데이터에 `zciop-nk/ttedon` @ `99a4d78` 클론·`setup.sh` (04 §2.1 그대로) → 5~10분 뒤 **`sudo ttedon-keys`**에 OpenAI 키·Google 클라이언트 ID/Secret 입력 | AWS 콘솔(서울) + EC2 Instance Connect | 30분 | AWS 루트(MFA), 결제 수단. OpenAI 개인 프로젝트 키, Google OAuth 클라이언트 | 크레딧/월 약 $25 수준(콘솔 확인. 크레딧은 만료 시 소멸) | `https://<ip-dash>.sslip.io/health/ready` → `ok`, `postgres/ping: ok` |
| 5 | **Vercel 환경변수 변경·수동 Redeploy**: `BACKEND_ORIGIN=https://<ip-dash>.sslip.io`, `NEXT_PUBLIC_API_URL=/` → Deployments에서 **Redeploy**(또는 Promote) | vercel.com → 프로젝트 Settings / Deployments | 5분 | Vercel 개인 계정 | 0원(Hobby 약관의 비상업 조건 확인 필요) | `https://ttedon.vercel.app/api/billing/plans`가 200 JSON(현재 404) → 공개 사이트가 99a4d78로 전환 |
| 6 | **DB 일일 백업 크론 등록 + 복구 리허설 1회** (04 §3 스크립트 검토 후) | EC2 Instance Connect 터미널 | 20분 | — | 0원(로컬만). S3 보관 시 소액 — 콘솔 확인 | 백업 파일 생성·sha256·복구본 행 수 일치 확인. 끝나면 `/privacy` "백업 미구축" 문구 교체 필요(체리 작업 요청) |
| 7 | **유료 약관·사업자 표기 확정**: 03의 환불/청약철회 문구·사업자 정보(상호·번호·대표자·주소·전화·통신판매업 신고번호)와 02의 가족 정책을 검토해 최종본 승인 | 문서 확인(법무 검토 권장) | 40분 | 3번에서 확보한 사업자 정보 | 0원(법무 검토 비용 별도) | 체리가 `/terms`·`/privacy`·하단 푸터에 반영 → 다시 배포 |
| 8 | **PG 신청**: 토스페이먼츠 직접 또는 포트원 경유. 개인사업자 서류 제출 → 사이트 심사 → 계약 → 카드사 심사 | 토스페이먼츠 "이용 신청하기" 또는 포트원 관리자콘솔 "전자결제 신청" | 신청 30분 + 심사 1~2일 + **카드사 최대 10~14영업일** | 사업자등록증, 대표자 신분증, 정산 통장 사본, 인감증명서(요청 시), 통신판매업 신고번호, 테스트 키로 호출되는 결제 화면(체리 작업 완료 후) | 수수료·보증보험은 계약 안내 확인(대략 기준요율 안내: 약 0.953% 예시 — 포트원) | 가맹 계약 번호·라이브 키(시크릿 키·채널 키·웹훅 시크릿) 수령. 키는 채팅·GitHub에 쓰지 말고 서버 `/opt/ttedon/.env`에만 입력 |
| 9 | **체리 작업 확인·키 전달**: PG 키·웹훅 시크릿을 AWS `/opt/ttedon/.env`에 입력(또는 입력 가이드대로 본인 입력) → `sudo ttedon up -d` → 체리가 만든 결제 버튼이 실제로 뜨는지 확인 | EC2 Instance Connect + 브라우저 | 10분 | 8번 라이브 키, 4번 서버 | 0원 | `/check`에서 2,900원 결제 버튼이 보이고 결제창까지 열림 |
| 10 | **첫 유료 검증**: 본인 카드로 2,900원 결제 1건 → 잠금 해제·영수증 확인 → 환불 1건 신청 → 카드사 환불 반영 확인 → 문제없으면 공개 | `https://ttedon.vercel.app/check` + 브라우저 | 20분(+카드사 반영 3~5영업일) | 본인 카드(삼성카드 등), PG 상점관리자 계정 | 실제 2,900원 결제 후 환불(수수료 실비 발생 가능) | 첫 유료 전환 1건·환불 1건 검증 완료 → 상용 공개 |

### 9번을 하기 전에 체리가 미리 준비해 둘 것 (고나경님 작업 아님)

1. `/check` 하단 **결제 버튼 + 2,900원 표시 + 결제 전 청약철회 동의 체크** (현재 `payment_connected: false` 고정)
2. **PG 어댑터**: 토스페이먼츠 v2 또는 포트원 V2 — pending 생성 → 결제창 → 서버 승인 확인 → paid
3. **웹훅 어댑터**: PG별 서명(토스 `tosspayments-webhook-signature`, 포트원 Standard Webhooks) + 5분 timestamp 창 + 결제 조회 재확인 → 기존 `apply_webhook_event` 호출
4. **동의 기록**: 청약철회 제한 고지·동의 시각·문구 버전을 `billing_store`에 저장
5. **`validate_deployment` 정리**: `payment_test_mode`와 실제 PG 설정 플래그 분리(운영에서 실 PG 허용·테스트 모드 금지 유지)
6. **약관·방침·푸터 반영** 및 재배포

## 지금 당장 하면 좋은 3줄 요약

1. **오늘**: 1번 ci 패치(5분) → 2번 Google redirect URI 2개(15분) → 3번 사업자·통신판매업 확인 착수 → 4·5번 서버·Vercel(35분)
2. **이번 주**: 6번 백업 → 7번 약관 확정 → 8번 PG 신청(심사 대기 시작)
3. **심사 기다리는 동안**: 체리가 9번 선행 작업(결제 버튼·PG 어댑터·웹훅) 완료 → 심사 통과 후 10번 소액 실결제·환불 검증

## 하지 말 것

- API 키·시크릿 키·웹훅 시크릿을 채팅, GitHub 이슈/PR, 문서, 스크린샷에 남기지 않기 (서버 `/opt/ttedon/.env`에만)
- 운영 `.env`에 `PAYMENT_TEST_MODE=true` 넣지 않기 (서버가 시작하지 않음)
- `vercel.json`의 `main` 수동 배포 설정을 모르고 `main` push만 하고 "배포됐다"고 착각하지 않기 (Redeploy/Promote 필요)
- Preview 배포가 운영 백엔드를 바라보게 두지 않기
- PG·카드사 심사 완료 전에 유료 결제를 공개하지 않기

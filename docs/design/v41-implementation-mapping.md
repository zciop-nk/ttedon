# 떼돈 v4.1 Next.js 구현 매핑 — 104행 정직 대조 (브랜치 `feat/v41-brand-system-nextjs`)

> 기준: `zciop-nk/ttedon` `main` `73abe10` · v4.1 확정안 `HYBRID SIGNATURE × CHARACTER STUDIO` (2026-12-23)
> 원본: `downloads/design-v41-brand/SCREEN_104_MAPPING_V41.csv` (104행, 무수정). 이 문서는 그 104행이 이 브랜치의 실제 Next.js 코드에서 **어디에 구현됐고 무엇이 아직 대기인지** 1:1로 적은 대조표다.

## 상태 기준

| 상태 | 뜻 | 행 수 |
|---|---|---:|
| 적용 | v4.1 토큰·서체(SUIT Variable)·5탭 셸과 화면별 v4.1 장치(히어로·스티커·번호 목록·seg4·Paper·Seal·탭바 가운데 캐릭터 원 등)를 실제 화면 코드에 넣음. 핵심 화면은 Playwright 390·1440 캡처로 확인 | 34 |
| 토큰 | 라우트는 실제로 있고 v4.1 토큰·서체·셸(워드마크·5탭)을 상속하지만, 화면 전용 v4.1 레이아웃·장치를 따로 손보지는 않음 | 44 |
| 대기 | 이 저장소에 해당 Next.js 라우트·백엔드 API 또는 화면이 없음 — 모의 데이터로 채우지 않았음 | 19 |
| 범위밖 | 운영·검수(관리자·실험실·디자인 확인용) — 소비자 브랜드 장치 미적용 | 7 |

## 이번 브랜치에서 실제로 바꾼 것 (근거 파일)

- `frontend/app/fonts/SUIT-Variable.woff2` + `SUIT-OFL.txt`, `frontend/app/layout.tsx` — Pretendard 정적 4종 → **SUIT Variable(100~900)** 1종. Pretendard 파일은 롤백용으로 보관만 하고 불러오지 않음. Playwright에서 `document.fonts` 로드 확인: `suit 100 900`.
- `frontend/styles/tokens.v41.css` (확정 토큰 그대로) + `frontend/styles/v41.css` (v4.1 적용 층) — 기존 `.td`·`.v2`·`.sj` 클래스 위에 활자(본문 16/600, 제목 26/850, 히어로 32/850), 1.5px 먹 테두리, 하드 섀도, 56px 주 버튼, 종이(#FCFBF6) 면, 4px 간격을 덧씌움. `app/globals.css`에서 모든 기존 스타일 뒤에 import해 `rc5.css`의 색 덮어쓰기를 v4.1 토큰으로 되돌림.
- `frontend/components/td/brand.tsx` — 도장체 **워드마크**(`BrandWordmark`, viewBox 132×48·stroke 6·라임 점)와 **떼콩 심볼**(`BrandSymbol`). 앱바·로그인·공유 점검서 앱바·`app/icon.svg`(파비콘)에 적용.
- `frontend/components/td/v41.tsx` — `Sticker`(화면당 1개)·`NumBadge`(01~)·`Seal`·`Paper`·`SecHead` 프리미티브.
- `frontend/components/product-shell.tsx` — 5탭 IA `홈 · 내 돈 · 떼돈(/agent, 가운데 떼콩 원 58px) · 장터 · 맡긴 일`, 앱바 워드마크·알림·아바타(→`/me`), 본문 최대 740px.
- `frontend/components/v2/V2Shell.tsx` — `/twin`·`/market`·`/check`는 5탭 `ProductShell` 안으로 넣고, `/r/[token]`만 문서용 앱바(워드마크+화면 이름) 유지. "2.0" 배지 제거.
- 홈(`app/page.tsx`) 히어로·스티커·승인 전 안내·01 챙기는 중 / 맡긴 일(`app/goals/page.tsx`) 5상태 범례·상태 묶음·요청서 CTA / 내 돈(`app/twin/twin-client.tsx`) 요약 3열·범례·분야 칩·번호 목록 / 장터(`app/market/market-client.tsx`) seg4·스티커·리스트 / `/check`(`app/check/check-client.tsx`) 뒤로가기 앱바·무료 칩·Paper 장부·결제 초안 유지 / 사진 등록(`app/register/upload/page.tsx`) 스티커·리드 문구 / 로그인·환불 달력·양도 검토 색을 v4.1 토큰으로.

## 아직 대기인 것 (모의 데이터로 채우지 않음)

- **장터 거래 흐름**: 매물 상세·신청·채팅·합의·인계·신고·찜 — 해당 라우트와 API(`/api/market/listings/{id}` 상세·신청 등)가 이 저장소에 없음.
- **가족 기능**: 별칭·공유 문서 — 백엔드 가족 API는 있으나 Next.js 화면 없음.
- **유료 구독·결제 내역·고객 문의**: 화면 없음. `/check` 유료 결제는 초안만 있고 `payment_connected=false`면 버튼 비활성(실제 결제 요청·유료 호출 0회).
- **OCR 원문 좌표**: 현재 응답은 `field_evidence.matched_text`(찾은 글자)까지만 제공 — 정규화 bbox·confidence가 없어 원문 위치 강조는 글자 하이라이트만 함.
- **운영·검수 7행**(`/admin/*`, `/lab`, `/design`): 소비자 브랜드 장치 미적용(범위밖).

## 104행 전체 대조표

| # | 화면ID | 영역 | 화면명 | v4.1 라우트(원본) | Next.js 라우트 | 상태 | 근거·비고 |
|---:|---|---|---|---|---|---|---|
| 1 | UI01-01 | 비회원 /check | 계약 점검 | `/check` | /check | 적용 | 텍스트 입력→분석→무료 결과·공유. 사진→확인 흐름은 /register/upload |
| 2 | UI01-02 | 비회원 /check | 매물 점검 | `/check/listing` | — | 대기 | /check/listing 전용 라우트·매물 점검 API 없음 |
| 3 | UI01-03 | 비회원 /check | 손실 예측 | `/check/risk` | — | 대기 | 손실 예측 전용 화면·API 없음(결과에 주의 건수만 표시) |
| 4 | UI01-04 | 비회원 /check | 입력 | `/check/input` | /check (입력 폼) | 적용 | 계약서·판매글 문장 입력·가리기 체크 |
| 5 | UI01-05 | 비회원 /check | OCR 확인 | `/check/verify` | /register/upload (읽은 내용 확인) | 적용 | 원문↔추출 항목 대조·수정. 실제 OCR bbox 좌표는 API 응답에 없어 위치 강조 없음 |
| 6 | UI01-06 | 비회원 /check | 무료 결과 | `/check/result` | /check (무료 결과) | 적용 | 주의 건수 + 1건 공개 + 나머지 잠김 |
| 7 | UI01-07 | 비회원 /check | 상세 리포트 | `/check/report` | /check (안심 점검 결과 장부) | 토큰 | Paper형 장부·인장 적용. PDF 저장 버튼은 미연결(백엔드 report.pdf만 존재) |
| 8 | UI01-08 | 비회원 /check | 공유 점검서 | `/r/[token]` | /r/[token] | 적용 | 공유 점검서 Paper·Seal·마스킹·noindex |
| 9 | UI01-09 | 비회원 /check | 결제 | `/check/pay` | /check (CheckoutPanel) · /check/payment/success\|[checkId] · /check/payment/fail\|[checkId] | 적용 | 3플랜·청약철회 동의(필수, 문구 버전 전달)·payment_connected=false 비활성 고지. PG 연결 시 payments→checkout→SDK→confirm→unlock |
| 10 | UI01-10 | 비회원 /check | 가입 전환 | `/check/join` | /check → /twin 링크 | 토큰 | 가입 전환 전용 화면 없음 |
| 11 | UI02-01 | 대화 /chat | 오늘의 한 가지 | `/chat` | / (홈 히어로) | 적용 | 오늘의 한 가지 + 스티커 "오늘은 이것만" + 승인 전 안내 |
| 12 | UI02-02 | 대화 /chat | 텍스트 대화 | `/chat` | /agent | 적용 | 말풍선 16/600·아바타 38·확인 카드·결과 카드·스트림/음성 유지 |
| 13 | UI02-03 | 대화 /chat | 음성 대화 | `/chat?voice=1` | /agent (말로 대화하기) | 토큰 | VoiceConversation 5단계 유지, v4.1 토큰 상속 |
| 14 | UI02-04 | 대화 /chat | 첨부 | `/chat/attach` | — | 대기 | 대화 중 파일 첨부 버튼 없음 — 사진·문서 첨부는 /register/upload |
| 15 | UI02-05 | 대화 /chat | 확인 질문 | `/chat/confirm` | /agent (pending_confirmation 카드) | 적용 | 승인 없이는 아무것도 보내지 않음 유지 |
| 16 | UI02-06 | 대화 /chat | 결과 카드 | `/chat/result/[id]` | /agent (ChatCards 결과 카드) | 적용 | 결과 카드 12r·하드 섀도 |
| 17 | UI03-01 | 내 돈 /money | 가치 지도 | `/money` | /twin | 적용 | 내 돈 — 요약 3열·범례·분야 칩·번호 목록·시뮬레이션 |
| 18 | UI03-02 | 내 돈 /money | 이용권 목록 | `/money/passes` | /passes | 적용 | 내 약속 카드 12r·하드 섀도·필터 44px |
| 19 | UI03-03 | 내 돈 /money | 이용권 상세 | `/money/passes/[id]` | /passes/[id] | 적용 | 이용권 상세 |
| 20 | UI03-04 | 내 돈 /money | 등록 | `/money/new` | /register | 적용 | 약속 등록 입구 |
| 21 | UI03-05 | 내 돈 /money | 이용 기록 | `/money/passes/[id]/usage` | /passes/[id] (이용 기록) | 토큰 | 이용 기록 추가·사용 빈도(usage-pace) |
| 22 | UI03-06 | 내 돈 /money | 휴회·연장 | `/money/passes/[id]/pause` | — | 대기 | /money/passes/[id]/pause 화면·API 없음 |
| 23 | UI03-07 | 내 돈 /money | 미래 시뮬레이션 | `/money/simulate` | /twin (시뮬레이션) | 적용 | 30일·90일 손실·본전 주당 횟수 — 서버 /api/twin/simulate |
| 24 | UI03-08 | 내 돈 /money | 대안 비교 | `/money/alternatives` | /twin (대안 비교 표) | 적용 | 계속·휴회·양도·환불 비교(예상) |
| 25 | UI03-09 | 내 돈 /money | 차용 목록 | `/money/loans` | /loans | 토큰 | 차용 목록 |
| 26 | UI03-10 | 내 돈 /money | 차용 상세 | `/money/loans/[id]` | /loans/[id] | 토큰 | 차용 상세·상환 기록·SSE 잔액 유지 |
| 27 | UI03-11 | 내 돈 /money | 상환 | `/money/loans/[id]/repay` | /loans/[id] (상환 추가·되돌리기) | 토큰 | POST /repayments·/revoke 연결 유지 |
| 28 | UI03-12 | 내 돈 /money | 환불 목록 | `/money/refunds` | /refunds | 적용 | 환불 달력 |
| 29 | UI03-13 | 내 돈 /money | 환불 상세 | `/money/refunds/[id]` | /cases/[id]/refund | 토큰 | 환불 확인 화면 |
| 30 | UI03-14 | 내 돈 /money | 환불 달력 | `/money/refund-calendar` | /refunds | 적용 | 환불 달력 — v4.1 토큰·색 재연결 |
| 31 | UI03-15 | 내 돈 /money | 계약 금고 | `/money/vault` | /passes/[id] (조항·원문) | 토큰 | 계약 금고 전용 화면 없음 — 이용권 상세의 조항/원문으로 대신함 |
| 32 | UI03-16 | 내 돈 /money | 원문 비교 | `/money/vault/compare` | /passes/[id] (원문 대조) | 토큰 | 조항·원문 비교 구성요소 유지 |
| 33 | UI03-17 | 내 돈 /money | 가족 별칭 | `/money/family/alias` | — | 대기 | 가족 별칭 화면·구조 없음 |
| 34 | UI03-18 | 내 돈 /money | 가족 공유 | `/money/family/share` | — | 대기 | 가족 공유 문서 화면·구조 없음 |
| 35 | UI04-01 | 맡긴 일 /jobs | 업무 목록 | `/jobs` | /goals | 적용 | 맡긴 일 — 상태 범례 5종·상태별 묶음·내 확인 필요 CTA 56px |
| 36 | UI04-02 | 맡긴 일 /jobs | 목표 설정 | `/jobs/new` | /goals/[id] (맡기기·목표) | 토큰 | goal-entry·goal-screen 유지 |
| 37 | UI04-03 | 맡긴 일 /jobs | 계획 | `/jobs/[id]/plan` | /goals/[id] (계획) | 토큰 |  |
| 38 | UI04-04 | 맡긴 일 /jobs | 진행 | `/jobs/[id]` | /goals/[id] (진행) | 토큰 |  |
| 39 | UI04-05 | 맡긴 일 /jobs | 승인 | `/jobs/[id]/approve` | /cases/[id]?view=drafts (승인 시트) | 적용 | 모의 보낸 편지함 저장 — 실제 발송 없음 유지 |
| 40 | UI04-06 | 맡긴 일 /jobs | 재검증 | `/jobs/[id]/reverify` | /goals/[id] (재검증) | 토큰 |  |
| 41 | UI04-07 | 맡긴 일 /jobs | 대기 | `/jobs/[id]/waiting` | /goals/[id] (대기) | 토큰 |  |
| 42 | UI04-08 | 맡긴 일 /jobs | 복구 | `/jobs/[id]/recover` | /goals/[id] (복구) | 토큰 |  |
| 43 | UI04-09 | 맡긴 일 /jobs | 결과물 | `/jobs/[id]/outputs` | /results | 토큰 | 결과·요청서 모아 보기 |
| 44 | UI04-10 | 맡긴 일 /jobs | 성과 영수증 | `/jobs/[id]/receipt` | — | 대기 | 성과 영수증 전용 Paper·Seal 화면 없음 |
| 45 | UI05-01 | 장터 /market | 지역 탐색 | `/market` | /market (넘겨요) | 적용 | 장터 — seg4 4탭·스티커·리스트·빈 상태 정직 표기 |
| 46 | UI05-02 | 장터 /market | 판매글 | `/market/listings/[id]` | — | 대기 | 판매글 작성·상세 화면 없음(매물 목록 카드만) |
| 47 | UI05-03 | 장터 /market | 구매 희망 | `/market/wanted` | /market (구해요) | 적용 | 구매 희망 등록·목록 |
| 48 | UI05-04 | 장터 /market | 매물 상세 | `/market/listings/[id]/detail` | — | 대기 | 매물 상세·신청 화면·API 없음 |
| 49 | UI05-05 | 장터 /market | 등록 | `/market/new` | /market (구해요 등록) | 토큰 | 매물 등록 폼은 없고 구매 희망 등록만 있음 |
| 50 | UI05-06 | 장터 /market | 찜 | `/market/saved` | — | 대기 | 찜 화면·API 없음 |
| 51 | UI05-07 | 장터 /market | 신청 | `/market/listings/[id]/apply` | — | 대기 | 신청 화면·API 없음 |
| 52 | UI05-08 | 장터 /market | 채팅 | `/market/chats/[id]` | — | 대기 | 장터 채팅 화면·API 없음 |
| 53 | UI05-09 | 장터 /market | 합의 | `/market/deals/[id]` | — | 대기 | 합의 화면·API 없음 |
| 54 | UI05-10 | 장터 /market | 인계 | `/market/deals/[id]/handover` | — | 대기 | 인계 화면·API 없음 |
| 55 | UI05-11 | 장터 /market | 신고 | `/market/report` | — | 대기 | 신고 화면·API 없음 |
| 56 | UI05-12 | 장터 /market | 가격 비교 | `/market/prices` | /market (시세) | 적용 | 지역 시세·표본 부족 시 단정 금지 유지 |
| 57 | UI05-13 | 장터 /market | 계약 정보 | `/market/contract-info` | /transfers · /guide | 토큰 | 계약 정보 전용 화면 없음 — 양도 검토·안내로 안내 |
| 58 | UI05-14 | 장터 /market | 해결 사례 | `/market/cases` | — | 대기 | 장터 '이야기' 탭은 현재 맞춤 비교 목록만 표시 — 해결 사례 콘텐츠 미구현 |
| 59 | UI06-01 | 나의 떼돈 /settings | 첫 만남 | `/welcome` | / (OnboardingChat) | 적용 | 첫 만남 대화 |
| 60 | UI06-02 | 나의 떼돈 /settings | 프로필 | `/settings/profile` | /settings (내 정보·부를 이름) | 토큰 | 설정 한 화면 안 묶음 |
| 61 | UI06-03 | 나의 떼돈 /settings | 알림 | `/settings/notifications` | /settings (챙기는 방식)·/notifications | 토큰 |  |
| 62 | UI06-04 | 나의 떼돈 /settings | 기억 | `/settings/memory` | /memory | 토큰 | 기억하는 것 |
| 63 | UI06-05 | 나의 떼돈 /settings | 목소리 | `/settings/voice` | /settings (목소리) | 토큰 |  |
| 64 | UI06-06 | 나의 떼돈 /settings | 연결 | `/settings/connections` | /settings (연결) | 토큰 |  |
| 65 | UI06-07 | 나의 떼돈 /settings | 구독 | `/settings/subscription` | — | 대기 | 구독 화면·요금제 API 없음 |
| 66 | UI06-08 | 나의 떼돈 /settings | 결제 내역 | `/settings/payments` | — | 대기 | 결제 내역 화면 없음 |
| 67 | UI06-09 | 나의 떼돈 /settings | 고객 문의 | `/settings/support` | — | 대기 | 고객 문의 화면 없음 |
| 68 | UI06-10 | 나의 떼돈 /settings | 개인정보 | `/settings/privacy` | /privacy | 토큰 | 개인정보처리방침 |
| 69 | UI06-11 | 나의 떼돈 /settings | 로그아웃 | `/settings/logout` | /settings (계정·로그아웃) | 토큰 | session-actions 유지 |
| 70 | UI07-01 | 운영 /admin | 신고 처리 | `/admin/reports` | — | 범위밖 | 관리자 라우트 없음 — 소비자 브랜드 장치 미적용 |
| 71 | UI07-02 | 운영 /admin | 결제 확인 | `/admin/payments` | — | 범위밖 | 관리자 라우트 없음 |
| 72 | UI07-03 | 운영 /admin | 비용 분석 | `/admin/costs` | — | 범위밖 | 관리자 라우트 없음 |
| 73 | UI07-04 | 운영 /admin | 오류 관측 | `/admin/observability` | — | 범위밖 | 관리자 라우트 없음 |
| 74 | UI07-05 | 운영 /admin | 정정 요청 | `/admin/corrections` | — | 범위밖 | 관리자 라우트 없음 |
| 75 | SC-C01 | 기존 | 홈(오늘의 한 가지) | `/` | / | 적용 | 홈 — 워드마크·히어로·스티커·빠른 실행 3칸·01 챙기는 중·대화 유지 |
| 76 | SC-C02 | 기존 | 떼돈에게(대화·음성) | `/agent` | /agent | 적용 | 떼돈(중앙 탭) — 캐릭터 원 58px·대화·음성·브리핑 |
| 77 | SC-C03 | 기존 | 내 약속(이용권 목록) | `/passes` | /passes | 적용 | 내 약속(이용권 목록) |
| 78 | SC-C04 | 기존 | 이용권 상세 | `/passes/[id]` | /passes/[id] | 적용 | 이용권 상세 |
| 79 | SC-C05 | 기존 | 이용권 정보 고치기 | `/passes/[id]/edit` | /passes/[id]/edit | 토큰 | 이용권 정보 고치기 |
| 80 | SC-C06 | 기존 | 빌려준 돈 등록 | `/loans/new` | /loans/new | 토큰 | 빌려준 돈 등록 |
| 81 | SC-C07 | 기존 | 빌려준 돈 상세 | `/loans/[id]` | /loans/[id] | 토큰 | 빌려준 돈 상세 |
| 82 | SC-C08 | 기존 | 약속 등록 | `/register` | /register | 적용 | 약속 등록 |
| 83 | SC-C09 | 기존 | 이용권 직접 입력·결제 전 질문 | `/register/pass` | /register/pass | 토큰 | 이용권 직접 입력·결제 전 질문 |
| 84 | SC-C10 | 기존 | 사진·문서 올리기 | `/register/upload` | /register/upload | 적용 | 사진·문서 올리기 — 스티커 "사진에서 찾았어요"·원문 하이라이트 유지 |
| 85 | SC-C11 | 기존 | 대화로 등록 | `/register/talk` | /register/talk | 토큰 | 대화로 등록 |
| 86 | SC-C12 | 기존 | 환불 달력 | `/refunds` | /refunds | 적용 | 환불 달력 |
| 87 | SC-C13 | 기존 | 맡긴 일 목록 | `/goals` | /goals | 적용 | 맡긴 일 목록 |
| 88 | SC-C14 | 기존 | 맡긴 일 | `/goals/[id]` | /goals/[id] | 토큰 | 맡긴 일 상세 |
| 89 | SC-C15 | 기존 | 기록 | `/records` | /records | 토큰 | 기록 |
| 90 | SC-C16 | 기존 | 받은 소식 | `/notices` | /notices | 토큰 | 받은 소식 |
| 91 | SC-C17 | 기존 | 받은 소식 넣기 | `/notices/new` | /notices/new | 토큰 | 받은 소식 넣기 |
| 92 | SC-C18 | 기존 | 사건·요청서 검토 | `/cases/[id]` | /cases/[id] | 적용 | 사건·요청서 검토 — 히어로 금액 32/850·요청서 카드 |
| 93 | SC-C19 | 기존 | 환불 확인 | `/cases/[id]/refund` | /cases/[id]/refund | 토큰 | 환불 확인 |
| 94 | SC-C20 | 기존 | 알림함 | `/notifications` | /notifications | 토큰 | 알림함 |
| 95 | SC-C21 | 기존 | 설정 | `/settings` | /settings | 토큰 | 설정 |
| 96 | SC-C22 | 기존 | 기억하는 것 | `/memory` | /memory | 토큰 | 기억하는 것 |
| 97 | SC-C23 | 기존 | 로그인 | `/login` | /login | 적용 | 로그인 — 워드마크 + 떼콩 심볼 |
| 98 | SC-C24 | 기존 | 내 정보 | `/me` | /me | 토큰 | 내 정보 — 아바타 링크 연결 |
| 99 | SC-C25 | 기존 | 양도 검토 | `/transfers` | /transfers | 토큰 | 양도 검토 — 하드코딩 색을 v4.1 토큰으로 교체 |
| 100 | SC-C26 | 기존 | 결과 | `/results` | /results | 토큰 | 결과 |
| 101 | SC-C27 | 기존 | 안내 | `/guide` | /guide | 토큰 | 안내 |
| 102 | SC-C28 | 기존 | 약관·개인정보 | `/privacy · /terms` | /privacy · /terms | 토큰 | 약관·개인정보 |
| 103 | SC-C29 | 기존 | 실험실 | `/lab` | /lab | 범위밖 | 외부 검수용 — v4.1 소비자 장치 미적용 |
| 104 | SC-C30 | 기존 | 디자인 확인용 | `/design` | /design | 범위밖 | 디자인 확인용 — v4.1 소비자 장치 미적용 |


## Playwright로 실제 캡처한 화면 (390×844 · 1440×900)

홈(`/`) · 내 돈(`/twin`) · 떼돈 대화(`/agent`) · 장터(`/market`) · 맡긴 일(`/goals`, 빈 상태) · 떼돈 체크 입력·결과(`/check`) · 내 약속(`/passes`) · 이용권 상세·정보 고치기(`/passes/[id]`, `/edit`) · 약속 등록(`/register`) · 사진·문서 등록(`/register/upload`) · 안내(`/guide`) · 내 정보(`/me`) · 설정(`/settings`) · 환불 달력(`/refunds`) · 기록(`/records`) · 결과(`/results`) · 기억(`/memory`) · 받은 소식(`/notices`) · 알림함(`/notifications`) · 양도 검토(`/transfers`) · 차용(`/loans`, `/loans/new`) · 로그인(`/login`) · 사건·요청서(`/cases/[id]`, `?view=drafts`) · 공유 점검서(`/r/[token]`).

검수 결과(56회 캡처): 가로 넘침 0 · 44px 미만 터치 0 · 12px 미만 글자 0 · 깨진 이미지 0 · 콘솔/페이지 오류 0 · 소비자 화면 개발 용어 0 · `document.fonts` 로드 `suit 100 900`.

> 검증: 원본 104행의 화면ID 집합과 이 표의 화면ID 집합이 같고, 빈칸 0. 상태 집계는 위 표의 행 수와 일치한다.

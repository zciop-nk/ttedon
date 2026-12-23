# PRD 129개 요구사항 현황표

기준: `main` **`e7fcfcf`**(2026-12-23, PR #36 머지) 코드를 바탕으로 앞선 판정(115/129)을 이어 가고, 이번 작업에서 `B16` 정산 대사 · `B13` 빌링키·자동 갱신 골격 · `F08-02` 가족 구독 연결 버튼 · `E12` 전화 업무 동의 관리 화면 4건을 실제 코드·화면·테스트에 반영한 뒤 그 4건의 판정과 근거를 다시 대조했습니다. 직전 문서값 115/129는 앞선 재판정(111/129, PR #34)과 PR #35의 F06-03·F06-04, PR #36의 B02·E03(+2)를 반영한 값입니다. 요구사항 번호와 이름은 PRD v1.1을 따랐고, 상태는 PRD에 적힌 값이 아니라 **지금 코드**를 보고 판정했습니다.

## 한눈에 보기

| 칸 | ✅ 됨 | 🟡 일부 | ❌ 없음 | – 해당 없음 |
|---|---:|---:|---:|---:|
| 서버 | 116 | 8 | 3 | 2 |
| 화면 | 119 | 3 | 3 | 4 |
| 테스트 | 125 | 0 | 4 | 0 |
| 실제 환경 확인 | 0 | 8 | 121 | 0 |

| 지금 상태 | 개수 | 다음에 할 일 |
|---|---:|---|
| 서버·화면·테스트가 모두 있음 | 117 | 배포 환경에서 확인 |
| 서버는 있고 화면이 없거나 일부 | 0 | – |
| 서버 기능이 일부 | 8 | 빠진 부분 채우기 |
| 실기기 시험만 남음 | 1 | iPhone·Android 실제 기기 시험 |
| 기능이 아직 없음 | 3 | 새로 만들기 (일부는 승인 먼저) |
| **합계** | **129** | |

- **코드·화면·테스트 완료 수: 117 / 129 = 90.70%** (서버·화면·테스트 세 칸이 모두 ✅ 또는 –인 요구사항. 직전 115/129 = 89.15%에서 B16·F08-02 두 항목이 ✅/✅/✅가 되어 +2개)
- **실제 배포 환경 확인 수: 0 / 129 = 0.00%** (실환경 칸이 ✅인 요구사항. 이전 RC9 등 배포 기록으로 🟡인 8개는 그대로이며, 최신 `main`을 배포해 확인한 항목은 없습니다)
- F11-05는 신청·동의 기록·샘플 형식 검증·철회/삭제와 화면·테스트까지 들어갔지만, 실제 음성 복제·합성 모델 연결은 법무 확인 전(`external_pending`)이라 서버를 🟡로 두었고 코드 완료 수에 넣지 않았습니다.
- B13은 빌링키·자동 갱신 어댑터 골격(503 잠금)과 화면·테스트까지 들어갔지만 실제 빌링키 발급·자동 청구는 PG 계약 전이라 서버 🟡, E12는 동의 등록·목록·철회 화면까지 들어갔지만 실제 전화 발신은 법무·통신 승인 전이라 서버 🟡로 두었고 코드 완료 수에 넣지 않았습니다.
- 직전 문서값 89 / 129 = 68.99%에서 지금까지 **+28개**가 ✅/✅/✅로 올라왔습니다(PR #34 재판정 +22개, PR #35 +2개, PR #36 B02·E03 +2개, 이번 B16·F08-02 +2개). 네 칸이 모두 ✅인 요구사항은 아직 0개입니다.

### 이번 재판정에서 ✅/✅/✅로 올라간 항목 (24개)

| 머지 | 요구사항 | 개수 |
|---|---|---:|
| PR #32 (Track A · 이용권·증빙·비교·검색) | F01-04 복합 이용권 · F01-07 휴회·연장 · F03-07 업체 비교 · F04-08 증빙 묶음 · F09-06 검색 · F09-07 증빙 묶음 | 6 |
| PR #33 (Track B · 차용·가격·중복·기회) | F05-02 약정 · F05-03 이자·분할 · F07-04 단위 가격 · F07-06 사업자 상태 · F12-03 거래 기회 · F12-05 중복 구매 · E09 기회 탐색 | 7 |
| PR #31 (Track C · 환불·분석·제휴·운영·음성 위임) | B05 결제·취소·환불 · B09 공유 유입 분석 · B10 전환 실험 · B14 제휴 표시 · B15 제휴 전환 · B18 운영 분석 · F11-06 음성 위임 | 7 |
| PR #24 (차용 상대방 확인 링크) | F05-04 양측 확인 · F05-06 기한 변경 | 2 |
| PR #35 (출시 보완 · 장터 위치·매칭) | F06-03 탐색·찜 · F06-04 자동 매칭 | 2 |
| **합계** | | **24** |

> PR #26·#28·#29에서 이미 ✅로 올라간 18개(B06·B07·B08·B12·B17, E06, F02-01·06·07·08, F07-01·02·05·07·08, F08-03·05, F03-06)는 직전 문서값 89에 이미 포함되어 있어 이번 +24개에 넣지 않았습니다.

### 이번 작업에서 ✅/✅/✅로 올라간 항목 (2개)

| 작업 | 요구사항 | 개수 |
|---|---|---:|
| B16·B13·F08-02·E12 작업 | B16 정산 검토 · F08-02 결제·이용 | 2 |

> B13(B 🟡/✅/✅)과 E12(🟡/✅/✅)는 화면·테스트가 ✅가 됐지만 PG 계약·전화 발신 승인이 먼저라 코드 완료 수에는 넣지 않았습니다.

### 아직 ✅/✅/✅로 못 올린 항목 (12개)과 사유

| 사유 | 항목 | 남은 것 |
|---|---|---|
| PG 계약·실결제 필요 | B13 구독 | 실제 빌링키 발급·자동 갱신 청구(PG 계약). 골격·잠금 화면·테스트는 있음 |
| 법무·PG 승인 먼저 | F06-07 결제·명의 변경, F11-05 음성 등록(복제 모델) | 거래 대금 결제·명의 변경 확인, 실제 음성 복제·합성 모델 연결(지금은 신청·동의·샘플 검증·철회/삭제까지 🟡) |
| 격리 브라우저·외부 사이트 접근 정책 승인 | F10-05, E11 | 격리 브라우저 전체 |
| 음성 서버 배포·실기기 | F11-02 캐릭터 TTS, E13 실시간 음성, F11-08 실기기 접근성 | 음성 서버 배포·음질, iPhone·Android 실기기 시험 |
| 전화 발신 승인 | E12 전화 업무 | 실제 전화 발신(법무·통신 승인). 동의 등록·목록·철회 화면·기록은 있음 |
| 외부 결과 자동 확인 | F10-08, F12-08, E15 성과 검증 | 입금·해결 결과 자동 확인 |

## 칸을 읽는 법

- **서버**: 필요한 API나 처리 코드가 있음. PRD 완료 조건 일부만 되면 🟡
- **화면**: 사용자가 쓰는 화면에서 그 기능을 실제로 부름. API 함수만 있고 부르는 화면이 없으면 ❌
- **테스트**: 관련 자동 테스트가 있음. 실제 외부 서비스 확인은 아님
- **실제 환경 확인**: 배포 주소, 실제 모델이나 외부 서비스에서 확인한 기록이 있음. 이전 버전이거나 일부만 봤으면 🟡

## F01 이용권 관리

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F01-01 | 횟수제 | ✅ | ✅ | ✅ | 🟡 | 현재 버전을 배포해 다시 확인 |
| F01-02 | 기간제 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-03 | 금액제 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-04 | 복합 이용권 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-05 | 결제 및 할부 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-06 | 이용 기록과 잔여 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-07 | 휴회·연장 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-08 | 일정·포트폴리오 | ✅ | ✅ | ✅ | ❌ | 실제 Google 캘린더 연결 |

## F02 이용 예측·시뮬레이션

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F02-01 | 이용 패턴 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-02 | 미래 소진 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-03 | 미사용 예측 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-04 | 생활 변화 시뮬레이션 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-05 | 대안 비교 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-06 | 통합 일정 최적화 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 외부 캘린더에는 쓰지 않고 달력 파일로 받음 |
| F02-07 | 구매 전 과다 지출 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F02-08 | 예측 결과 비교 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F03 계약서·구매 전 확인

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F03-01 | OCR | ✅ | ✅ | ✅ | ❌ | 실제 사진 인식 정확도 확인(유료 호출) |
| F03-02 | 핵심 조항 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F03-03 | 불리한 조건 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F03-04 | 중도 해지 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F03-05 | 휴회·양도 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F03-06 | 확인 질문 | ✅ | ✅ | ✅ | ❌ | 배포 환경에서 확인 |
| F03-07 | 업체 비교 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F03-08 | 등록 전환 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F04 환불·회수

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F04-01 | 예상 환불 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F04-02 | 휴폐업·승계 | ✅ | ✅ | ✅ | 🟡 | 실제 폐업 사례와 현재 배포에서 확인 |
| F04-03 | 할부 권리 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F04-04 | 요청서 | ✅ | ✅ | ✅ | 🟡 | 현재 버전에서 실제 모델 재확인 |
| F04-05 | 접수·협의 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F04-06 | 부분 수령 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F04-07 | 기한 달력 | ✅ | ✅ | ✅ | 🟡 | 현재 버전을 배포해 다시 확인 |
| F04-08 | 증빙 묶음 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 원본 사진·PDF는 저장하지 않아 마스킹 원문만 ZIP에 담김 |

## F05 빌려주고 받기

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F05-01 | 차용 방향 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-02 | 약정 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-03 | 이자·분할 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-04 | 양측 확인 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-05 | 부분 상환 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-06 | 기한 변경 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-07 | 관계별 알림 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-08 | 종료·정정 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F06 양도 장터

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F06-01 | 매물 등록 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F06-02 | 양도 조건 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F06-03 | 탐색·찜 | ✅ | ✅ | ✅ | ❌ | PR #35로 내 위치 반경 검색 추가(≈1km 대략 위치, 가까운 순, lat·lng·radius_km). 배포 환경 확인 |
| F06-04 | 자동 매칭 | ✅ | ✅ | ✅ | ❌ | PR #35로 매칭 정확도 기록(결과 기록·집계·합의 자동 기록) 추가. 배포 환경 확인 |
| F06-05 | 신청·대화 | ✅ | ✅ | ✅ | ❌ | 로그인 계정끼리 화면 확인 |
| F06-06 | A2A 협의 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F06-07 | 결제·명의 변경 | ❌ | ❌ | ❌ | ❌ | 거래 대금 결제·명의 변경 확인. 법무·PG 승인 먼저 |
| F06-08 | 인계·종료 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F07 업체·가격

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F07-01 | 업체 탐색 | ✅ | ✅ | ✅ | ❌ | 카카오 지역 키를 넣고 주변 업체 찾기 확인 |
| F07-02 | 공개 가격 | ✅ | ✅ | ✅ | ❌ | 실제 공개 가격 자료 |
| F07-03 | 희망가·실거래 구분 | ✅ | ✅ | ✅ | ❌ | 실제 거래 자료 |
| F07-04 | 단위 가격 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F07-05 | 가격 알림 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켜고 배포 환경 확인 |
| F07-06 | 사업자 상태 | ✅ | ✅ | ✅ | 🟡 | 배포 환경 확인, 실제 폐업 사례 확인 |
| F07-07 | 개인 조사 | ✅ | ✅ | ✅ | ❌ | 증빙 파일 확인. 지금 화면의 제보는 시세에 넣지 않음 |
| F07-08 | 보고서 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F08 가족

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F08-01 | 별칭 | ✅ | ✅ | ✅ | ❌ | 개인정보 정책 문구 확정 |
| F08-02 | 결제·이용 | ✅ | ✅ | ✅ | ❌ | 가족 구독 연결 버튼과 잠금 게이트(PG 미연결 시 비활성·사유 표시). 실제 결제는 PG 계약 뒤 |
| F08-03 | 일정·만료 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F08-04 | 초대 | ✅ | ✅ | ✅ | ❌ | 개인정보 정책 문구 확정 |
| F08-05 | 동의 공유 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인, 개인정보 정책 문구 확정 |
| F08-06 | 읽기 권한 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F08-07 | 통합 최적화 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F08-08 | 철회 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F09 증빙

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F09-01 | 원문 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F09-02 | 문자·메일 | ✅ | ✅ | ✅ | ❌ | 실제 Gmail 연결 |
| F09-03 | 버전 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F09-04 | 사실·추정 구분 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F09-05 | 변경 감시 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켠 배포 환경 확인 |
| F09-06 | 검색 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F09-07 | 증빙 묶음 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 원본 파일 미보관, 마스킹 원문만 ZIP에 담김 |
| F09-08 | 내보내기·삭제 | ✅ | ✅ | ✅ | ❌ | 삭제 때 문의·신고 정리(PR #20 병합) |

## F10 맡긴 일

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F10-01 | 목표 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F10-02 | 계획 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F10-03 | 백그라운드 | ✅ | – | ✅ | ❌ | 서버에서 스케줄러를 켜고 확인 |
| F10-04 | 진행·결과물 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F10-05 | 격리 브라우저 | ❌ | ❌ | ❌ | ❌ | 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저 |
| F10-06 | 승인 실행 | ✅ | ✅ | ✅ | 🟡 | 현재 버전에서 재확인 |
| F10-07 | 복구 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F10-08 | 성과 검증 | 🟡 | 🟡 | ✅ | ❌ | 입금·해결 결과 자동 확인 |

## F11 음성

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F11-01 | 한국어 STT | ✅ | ✅ | ✅ | ❌ | 배포된 음성 서버에서 확인 |
| F11-02 | 캐릭터 TTS | 🟡 | ✅ | ✅ | ❌ | 캐릭터 음성 서버 배포와 음질 확인 |
| F11-03 | 연속 대화 | ✅ | ✅ | ✅ | ❌ | 실기기 확인 |
| F11-04 | 끼어들기 | ✅ | ✅ | ✅ | ❌ | 실기기 확인 |
| F11-05 | 음성 등록 | 🟡 | ✅ | ✅ | ❌ | 신청·동의 기록·샘플 형식 검증·철회/삭제까지 완료. 실제 음성 복제·합성 모델 연결은 법무 확인 전(`external_pending`) |
| F11-06 | 음성 위임 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F11-07 | 표정 동기화 | – | ✅ | ✅ | ❌ | 실기기 확인 |
| F11-08 | 실기기 접근성 | – | 🟡 | ❌ | ❌ | iPhone·Android 실제 기기 시험 전체 |

## F12 먼저 알려 주기

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F12-01 | 기한 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켠 배포 환경 확인 |
| F12-02 | 미사용 위험 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-03 | 거래 기회 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 기회 알림 자동 생성은 스케줄러를 켜야 함 |
| F12-04 | 계약 변화 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-05 | 중복 구매 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-06 | 다음 행동 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-07 | 정기 보고 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-08 | 성과 검증 | 🟡 | 🟡 | ✅ | ❌ | 외부 결과 자동 확인 |

## B 점검·결제·운영

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| B01 | 비회원 점검 | ✅ | ✅ | ✅ | ❌ | 공개 사이트를 서버에 연결 |
| B02 | 외부 매물 입력 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 글·사진·파일에서 업체·금액·남은 이용을 뽑고 빠진 칸은 물어 다시 점검(외부 링크는 열지 않음) |
| B03 | 무료 안전 정보 | ✅ | ✅ | ✅ | ❌ | 영업 상태 실제 조회 연결 |
| B04 | 유료 상세 리포트 | ✅ | ✅ | ✅ | ❌ | PG 계약, 실제 결제 확인 |
| B05 | 결제·취소·환불 | ✅ | ✅ | ✅ | ❌ | PG 계약·실결제. 환불 규칙은 아직 가설(hypothesis) |
| B06 | 마스킹 공유 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B07 | PDF 재발급 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B08 | 계정 이전 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B09 | 공유 유입 분석 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B10 | 전환 실험 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B11 | 비용·남용 제한 | ✅ | – | ✅ | ❌ | 배포 서버의 프록시 설정(이용자별 한도), 화면 429 안내 확인 |
| B12 | 업무 위임 연결 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B13 | 구독 | 🟡 | ✅ | ✅ | ❌ | 정기 결제(빌링키)·자동 갱신 어댑터 골격(503 잠금 · payment_connected=false). 실제 발급·자동 청구는 PG 계약 뒤 |
| B14 | 제휴 표시 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B15 | 제휴 전환 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B16 | 정산 검토 | ✅ | ✅ | ✅ | ❌ | PG 정산 CSV ↔ 내부 결제 결정형 대조(일치·금액불일치·내부누락·PG누락) · 담당자 화면. 실제 PG 정산 양식·수수료 검토는 PG 계약 뒤 |
| B17 | 고객 문의·신고 | ✅ | ✅ | ✅ | ❌ | 담당자 키를 넣고 배포 환경 확인 |
| B18 | 운영 분석 | ✅ | ✅ | ✅ | ❌ | 담당자 키를 넣고 배포 환경 확인 |

## E 공통 엔진

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| E01 | 작업 공간 격리 | ✅ | – | ✅ | 🟡 | 현재 버전을 배포해 다시 확인 |
| E02 | 영속 실행 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E03 | 모델 라우팅 | ✅ | – | ✅ | ❌ | 배포 환경 확인. simple/standard/complex 결정형 규칙 + OPENAI_MODEL_SIMPLE/STANDARD/COMPLEX(미설정 시 OPENAI_MODEL 폴백) |
| E04 | 장기 기억 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E05 | 기억 정정·삭제 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E06 | 돈 시뮬레이션 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E07 | 최적 대안 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E08 | 계약 감시 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켠 배포 환경 확인 |
| E09 | 기회 탐색 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인. 기회 알림 자동 생성은 스케줄러를 켜야 함 |
| E10 | 거래 매칭 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E11 | 격리 브라우저 | ❌ | ❌ | ❌ | ❌ | 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저 |
| E12 | 전화 업무 | 🟡 | ✅ | ✅ | ❌ | 동의 등록·목록·철회 화면(/settings/phone-consents)과 철회 API. 실제 전화 발신은 법무·통신 승인 먼저 |
| E13 | 실시간 음성 | 🟡 | ✅ | ✅ | ❌ | 음성 서버 배포, 실기기 확인 |
| E14 | 실행 권한 | ✅ | ✅ | ✅ | 🟡 | 현재 버전에서 재확인 |
| E15 | 성과 검증 | 🟡 | ✅ | ✅ | ❌ | 입금·해결 결과 자동 확인 |

## 채우는 순서

### 1. 아직 ✅/✅/✅가 아닌 12개

바로 이어서 만들 수 있는 것:

- F10-08·F12-08·E15 성과 검증: 입금·해결 결과 자동 확인

승인·계약이 먼저 필요한 것:

- F06-07 결제·명의 변경: 거래 대금 결제·명의 변경 확인. 법무·PG 승인 먼저
- B13 구독: 정기 결제(빌링키)·자동 갱신 실제 발급·청구. PG 계약(골격·잠금 화면·테스트는 있음)
- F11-05 음성 등록: 신청·동의·샘플 검증·철회/삭제는 ✅, 실제 음성 복제·합성 모델 연결은 법무 확인 뒤(서버 🟡)
- F10-05·E11 격리 브라우저: 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저
- E12 전화 업무: 실제 전화 발신. 법무·통신 승인 먼저(동의 등록·목록·철회 화면은 있음)

배포·기기 확인이 필요한 것:

- F11-02 캐릭터 TTS: 캐릭터 음성 서버 배포와 음질 확인
- E13 실시간 음성: 음성 서버 배포, 실기기 확인
- F11-08 실기기 접근성: iPhone·Android 실제 기기 시험 전체

### 2. 배포해서 확인하기 (117개)

서버·화면·테스트가 모두 있는 117개는 배포본에서 확인하고 실환경 칸을 채웁니다. 실제 모델 호출, 결제, 배포는 각각 승인을 받고 진행합니다.

## 실제 환경 칸이 🟡인 근거

아래 8개는 이전 배포(RC8·RC9)와 실제 모델 실행에서 남긴 기록입니다. 2026-12-23 19:2x KST 공개 사이트(`https://ttedon-dun.vercel.app`)를 읽기 전용 GET으로 확인한 결과 배포본에는 PR #31~#33의 신규 경로(`/api/opportunities`·`/api/hybrid-balances`·`/api/evidence-bundles`·`/api/admin/analytics/overview`·`/api/billing/payments/.../refund-eligibility`)와 새 화면(`/evidence`·`/market/partners`)이 404였고 `/api/billing/plans`에 `refund_policy_enforced`도 없었습니다. 최신 `main` `05f9583`을 배포해 확인한 항목은 아직 없습니다.

| 번호 | 확인한 것 |
|---|---|
| F01-01 | RC9 배포에서 이용권 조회 200, 데모 이용권 표시 (12/22) |
| F04-02 | 국세청 실제 응답(영업 중·미등록·형식 오류)과 폐업 공지 실제 모델 실행 4회. 실제 폐업 번호는 미확인 |
| F04-04 | 실제 모델 실행 4회에서 요청서 2건씩 승인 대기로 생성 (`8e26861`, `c95f400`) |
| F04-07 | RC9 배포에서 달력 화면 눈으로 확인 (12/22) |
| F07-06 | 국세청 실제 응답 확인. 실제 폐업 번호는 미확인 |
| F10-06 | 실제 모델 실행 4회에서 승인 전 발송 0건. 배포 환경의 승인 조작은 미확인 |
| E01 | RC8 배포에서 계정 분리, 세션 없는 조회 401 확인 (12/22) |
| E14 | 실제 모델 실행 4회에서 승인 전 발송 0건. 배포 환경의 승인 조작은 미확인 |

출처: [README의 실제 모델 확인](../../README.md#실제-모델로-확인한-것), [S01 실행 기록](../traces/S01_LIVE_1222.md), [배포 기록](../../deploy/aws/DEPLOY_LOG_1222.md)

## 판정 방법과 한계

- `main` `05f9583` 소스에서 129개 요구사항의 서버 API 경로(정적 라우트 350개 스캔), 화면 호출(프런트 400개 파일), 테스트 파일(백엔드·프런트 테스트 304개 이름)이 실제로 있는지 스크립트로 다시 대조했습니다. 129개 항목·근거 누락 0건, 번호 129개가 한 번씩 있는지도 확인했습니다.
- ✅와 🟡의 구분은 코드를 읽고 판단한 것입니다. 129개 화면을 하나씩 눌러 보지는 않았습니다.
- 테스트 칸은 테스트가 있다는 뜻이며, PRD 완료 조건을 전부 검사한다는 뜻은 아닙니다. 이 문서를 만들면서 전체 테스트를 새로 돌리지는 않았습니다. `05f9583`의 CI(백엔드 **3,692 passed·3 skipped**, PM 128 passed, 프런트 lint·build)와 Final integration은 통과 상태입니다. PR #33 머지 커밋 `91772ac`은 프런트 타입 오류(`lib/api.ts`의 중복 `invalid_period` 키)로 CI가 실패했고, `05f9583`에서 고친 뒤 통과했습니다.
- PR #35 머지 뒤에는 PR #35의 변경 파일만 다시 대조해 F06-03(내 위치 반경 검색: `backend/app/market/service.py`·`frontend/app/market/market-client.tsx`·`frontend/lib/market-geo.ts`)·F06-04(매칭 정확도 기록: `/api/market/matches/feedback`·`/api/market/matches/accuracy`) 두 항목을 ✅/✅/✅로 올렸습니다. PR #35 PR CI(백엔드 **3,718 passed·3 skipped**, PM 128 passed, 프런트 lint·build)와 Final integration도 통과 상태입니다.
- 이번 F11-05·B02·E03 작업에서는 바뀐 파일만 다시 대조해 판정했습니다. F11-05는 `/api/voice/registrations`(GET·POST)·`/api/voice/registrations/{}`(DELETE)·화면(`frontend/components/voice-registration.tsx`·`frontend/lib/api.ts`)·`test_voice_registration.py`, B02는 `/api/check/analyze`의 `listing` 응답·화면(`frontend/components/check-listing-intake.tsx`·`frontend/lib/check-listing.ts`)·`test_check_listing_b02.py`·`check-listing.test.ts`, E03은 `backend/app/llm_routing.py`·`config.py`의 `OPENAI_MODEL_SIMPLE/STANDARD/COMPLEX`·분류기·Personal·음성 대화·요청서·메인 에이전트 연결·`test_llm_routing.py`를 근거로 판정했습니다.
- 이번 B16·B13·F08-02·E12 작업에서는 바뀐 파일만 다시 대조해 판정했습니다. B16은 `/api/admin/reconciliation`·`/api/admin/reconciliation/settlements`(GET·POST)·`/api/admin/reconciliation/settlements/{}`·`/api/admin/reconciliation/run`·화면(`frontend/app/admin/reconciliation/`·`frontend/lib/admin-reconciliation.ts`)·`test_reconciliation_b16.py`·`admin-reconciliation.test.ts`, F08-02는 `/api/family/groups/{}/billing`의 `connect_gate`·화면(`frontend/app/family/family-client.tsx`·`frontend/lib/family-billing.ts`)·`test_billing_key_b13_f08_02.py`·`family-billing.test.ts`, B13은 `backend/app/billing/billing_key.py`·`/api/billing/billing-key/readiness`·`/api/billing/subscriptions/{}/billing-key`·`/renew`·구독 화면의 잠금 안내·`test_billing_key_b13_f08_02.py`, E12는 `DELETE /api/phone-consents/{}`·화면(`frontend/app/settings/phone-consents/`·`frontend/lib/phone-consents.ts`)·`test_phone_consent_management_e12.py`·`phone-consents.test.ts`를 근거로 판정했습니다.
- 이 작업의 로컬 검증: 백엔드 `ruff check`/`format` 통과, 신규 테스트 21 passed, 관련 테스트 포함 58 passed. 전체 스위트 3,565 passed·224 skipped(동시성 테스트 1건은 실행 환경 스레드 한도로 실패 뒤 단독 재실행에서 통과). 프런트 `npm test` 355 passed, `npm run lint`·`npm run build` 통과. 실제 결제(PG) 호출·전화 발신·실배포는 없습니다.
- 이 PR의 CI(PR #37): 백엔드 **3,787 passed·3 skipped**(PM 128 passed 포함), 프런트 lint·build, Final integration·validate·Vercel 통과, browser skipped.
- F11-05의 서버 🟡 근거: 등록 신청·동의 기록·샘플 형식/메타 검증·철회/삭제는 구현했지만, 실제 음성 복제·합성 모델(`voice-model-v1` 등) 연결은 법무 확인 전이라 연결하지 않았습니다(`external_pending`·`synthesis_ready=false`).
- 실제 환경 칸은 이전 기록 그대로입니다. 이번 작업에서 새로 배포하거나 실제 계정·PG·음성 서버에서 확인하지 않았습니다.
- 화면 디자인 완성도는 [화면 적용표](../design/v41-implementation-mapping.md)에서 따로 봅니다.

<details>
<summary>번호별 근거 (API · 화면 호출 · 테스트)</summary>

| 번호 | 서버 | 화면에서 부르는 것 | 테스트 |
|---|---|---|---|
| F01-01 | `/api/passes`<br>`/api/passes/{}` | `/api/passes`<br>`/api/passes/{}` | `test_passes_api.py` |
| F01-02 | `/api/passes` | `/api/passes` | `test_deadline.py`<br>`test_award_deadlines.py` |
| F01-03 | `/api/cases/{}/recovery-comparison` | `/api/cases/{}/recovery-comparison` | `test_p0b_recovery_prefs.py` |
| F01-04 | `/api/passes/{}/balance`<br>`/api/hybrid-balances` | `/api/passes/{}/balance` | `test_prd129_a_pass_tools.py`<br>`pass-tools.test.ts` |
| F01-05 | `/api/passes/prepay-deadlines`<br>`/api/cases/{}/dispute-routes` | `/api/cases/{}/dispute-routes` | `test_p0b_recovery_prefs.py`<br>`test_prepay_deadline.py` |
| F01-06 | `/api/passes/{}/usage`<br>`/api/passes/{}/usage-pace` | `/api/passes/{}/usage`<br>`/api/passes/{}/usage-pace` | `test_passes_api.py`<br>`test_p0b_prevention.py` |
| F01-07 | `/api/passes/{}/pauses`<br>`/api/passes/{}/pauses/{}/end` | `/api/passes/{}/pauses`<br>`/api/passes/{}/pauses/{}/end` | `test_prd129_a_pass_tools.py`<br>`pass-tools.test.ts` |
| F01-08 | `/api/portfolio`<br>`/api/connectors/calendar/events` | `/api/portfolio` | `test_award_portfolio.py`<br>`test_connectors_api.py` |
| F02-01 | `/api/twin/usage-pattern` | `/api/twin/usage-pattern` | `test_twin_extensions_1223.py` |
| F02-02 | `/api/twin/summary`<br>`/api/twin/simulate` | `/api/twin/summary`<br>`/api/twin/simulate` | `test_twin_api.py` |
| F02-03 | `/api/twin/summary` | `/api/twin/summary` | `test_twin_api.py` |
| F02-04 | `/api/twin/life-scenarios` | `/api/twin/life-scenarios` | `test_twin_extensions_1223.py` |
| F02-05 | `/api/portfolio`<br>`/api/twin/simulate` | `/api/portfolio`<br>`/api/twin/simulate` | `test_award_portfolio.py`<br>`test_twin_api.py` |
| F02-06 | `/api/twin/schedule`<br>`/api/twin/schedule/{}.ics`<br>`/api/goals/{}/calendar-draft` | `/api/twin/schedule`<br>`/api/twin/schedule/{}/approve`<br>`/api/twin/schedule/{}.ics` | `test_twin_extensions_1223.py`<br>`test_p0b_goal_tools.py` |
| F02-07 | `/api/twin/spend-warnings`<br>`/api/twin/prepurchase-warning` | `/api/twin/spend-warnings`<br>`/api/twin/prepurchase-warning` | `test_twin_extensions_1223.py` |
| F02-08 | `/api/twin/predictions`<br>`/api/twin/predictions/match` | `/api/twin/predictions`<br>`/api/twin/predictions/match` | `test_twin_extensions_1223.py` |
| F03-01 | `/api/passes/intake/uploads`<br>`/api/passes/intake/{}/confirm` | `/api/passes/intake/uploads`<br>`/api/passes/intake/{}/confirm` | `test_ocr_complete.py`<br>`test_p0b_ocr.py` |
| F03-02 | `/api/passes/{}/clauses`<br>`/api/check/analyze` | `/api/passes/{}/clauses`<br>`/api/check/analyze` | `test_award_contract_terms.py`<br>`test_check_api.py` |
| F03-03 | `/api/check/analyze` | `/api/check/analyze` | `test_check_api.py` |
| F03-04 | `/api/check/analyze` | `/api/check/analyze` | `test_check_api.py` |
| F03-05 | `/api/award/passes/{}/transfer-review` | `/api/award/passes/{}/transfer-review` | `test_award_scope.py`<br>`test_check_api.py` |
| F03-06 | `/api/check/{}`<br>`/api/prepay/checklist` | `/api/check/{}`<br>`/api/prepay/checklist` | `test_check_extensions_1223.py`<br>`test_p0b_prevention.py` |
| F03-07 | `/api/market/vendors/compare` | `/api/market/vendors/compare` | `test_prd129_a_pass_tools.py`<br>`pass-tools.test.ts` |
| F03-08 | `/api/passes/intake/{}/confirm`<br>`/api/passes` | `/api/passes/intake/{}/confirm`<br>`/api/passes` | `test_passes_api.py`<br>`test_ocr_complete.py` |
| F04-01 | `/api/cases/{}/recovery-comparison` | `/api/cases/{}/recovery-comparison` | `test_p0b_recovery_prefs.py` |
| F04-02 | `/api/notices`<br>`/api/public-data/bizstatus/lookup` | `/api/notices` | `test_bizstatus.py`<br>`test_bizstatus_wiring.py`<br>`test_flow.py` |
| F04-03 | `/api/cases/{}/dispute-routes`<br>`/api/cases/{}/refund-plan` | `/api/cases/{}/dispute-routes`<br>`/api/cases/{}/refund-plan` | `test_p0b_recovery_prefs.py`<br>`test_refund_check.py` |
| F04-04 | `/api/cases/{}/drafts` | `/api/cases/{}/drafts`<br>`/api/drafts/{}` | `test_graph.py`<br>`test_edited_body_check.py`<br>`test_approval_expiry.py` |
| F04-05 | `/api/cases/{}/re-request`<br>`/api/passes/refund-checks` | `/api/cases/{}/re-request`<br>`/api/passes/refund-checks` | `test_award_replies.py`<br>`test_refund_check.py`<br>`test_award_deadlines.py` |
| F04-06 | `/api/cases/{}/refund-check` | `/api/cases/{}/refund-check` | `test_refund_check.py`<br>`test_award_replies.py` |
| F04-07 | `/api/passes/refund-checks` | `/api/passes/refund-checks` | `test_award_deadlines.py` |
| F04-08 | `/api/evidence-bundles`<br>`/api/evidence-bundles/{}/download` | `/api/evidence-bundles`<br>`/api/evidence-bundles/{}/download` | `test_prd129_a_pass_tools.py` |
| F05-01 | `/api/loans` | `/api/loans` | `test_loan_schemas.py`<br>`test_loans_api.py` |
| F05-02 | `/api/loans/{}/terms`<br>`/api/loans/{}` | `/api/loans/{}/terms` | `test_loan_terms_installment.py`<br>`loan-terms.test.ts`<br>`test_loans_api.py` |
| F05-03 | `/api/loans/installment-plan`<br>`/api/loans/{}/installment-plan`<br>`/api/loans/{}/repayments` | `/api/loans/installment-plan`<br>`/api/loans/{}/installment-plan`<br>`/api/loans/{}/repayments` | `test_loan_terms_installment.py`<br>`test_loans_api.py` |
| F05-04 | `/api/loans/{}/confirmations`<br>`/api/share/loan`<br>`/api/share/loan/{}/respond` | `/api/share/loan`<br>`/api/share/loan/{}`<br>`/api/share/loan/{}/respond` | `test_share_loan_api.py`<br>`test_share_loan_owner_purge.py`<br>`loan-share.test.ts` |
| F05-05 | `/api/loans/{}/repayments`<br>`/api/loans/{}/repayments/{}/revoke` | `/api/loans/{}/repayments`<br>`/api/loans/{}/repayments/{}/revoke` | `test_loans_api.py`<br>`test_ui12_balance_sse.py` |
| F05-06 | `/api/loans/{}/messages`<br>`/api/share/loan/{}/respond` | `/api/share/loan/{}/respond` | `test_loan_messages.py`<br>`test_share_loan_api.py`<br>`loan-share.test.ts` |
| F05-07 | `/api/loans/{}/relation`<br>`/api/loans/{}/tone-preview` | `/api/loans/{}/relation` | `test_p0b_recovery_prefs.py`<br>`test_notification_policy.py` |
| F05-08 | `/api/loan-goals`<br>`/api/loans/{}/repayments/{}/revoke` | `/api/loan-goals`<br>`/api/loans/{}/repayments/{}/revoke` | `test_loan_goal.py`<br>`test_loans_api.py` |
| F06-01 | `/api/market/listings`<br>`/api/market/listings/{}/publish` | `/api/market/listings`<br>`/api/market/listings/{}/publish` | `test_market_api.py`<br>`test_market_two_party.py` |
| F06-02 | `/api/market/listings` | `/api/market/listings` | `test_market_api.py` |
| F06-03 | `/api/market/listings`<br>`/api/market/favorites` | `/api/market/listings`<br>`/api/market/favorites` | `test_market_family_extensions.py`<br>`test_market_location_accuracy.py`<br>`market-geo.test.ts`<br>`market-deal-api.test.ts` |
| F06-04 | `/api/market/matches`<br>`/api/market/matches/feedback`<br>`/api/market/matches/accuracy` | `/api/market/matches`<br>`/api/market/matches/feedback`<br>`/api/market/matches/accuracy` | `test_market_api.py`<br>`test_market_location_accuracy.py`<br>`market-deal-api.test.ts` |
| F06-05 | `/api/market/listings/{}/applications`<br>`/api/market/chats/{}/messages` | `/api/market/listings/{}/applications`<br>`/api/market/chats/{}/messages` | `test_market_two_party.py` |
| F06-06 | `/api/market/negotiations`<br>`/api/market/negotiations/{}/approve` | `/api/market/negotiations`<br>`/api/market/negotiations/{}/approve` | `test_market_two_party.py` |
| F06-07 | – | – | – |
| F06-08 | `/api/market/handover`<br>`/api/market/handover/{}/confirm` | `/api/market/handover`<br>`/api/market/handover/{}/confirm` | `test_market_two_party.py` |
| F07-01 | `/api/market/vendors`<br>`/api/public-data/local/search` | `/api/market/vendors`<br>`/api/public-data/local/search` | `test_market_family_extensions.py`<br>`test_g02_publicdata.py` |
| F07-02 | `/api/market/price-samples`<br>`/api/market/prices` | `/api/market/price-samples`<br>`/api/market/prices` | `test_market_family_extensions.py` |
| F07-03 | `/api/market/prices` | `/api/market/prices` | `test_market_api.py` |
| F07-04 | `/api/market/unit-price`<br>`/api/market/prices`<br>`/api/market/price-samples` | `/api/market/unit-price`<br>`/api/market/prices`<br>`/api/market/price-samples` | `test_market_unit_price.py`<br>`unit-price.test.ts` |
| F07-05 | `/api/market/price-alerts`<br>`/api/market/price-alerts/evaluate` | `/api/market/price-alerts`<br>`/api/market/price-alerts/evaluate` | `test_market_family_extensions.py` |
| F07-06 | `/api/passes/{}/business-status`<br>`/api/public-data/bizstatus/lookup`<br>`/api/bizstatus/scan` | `/api/passes/{}/business-status`<br>`biz_status (코드 검색)` | `test_bizstatus_badge.py`<br>`test_bizstatus.py`<br>`test_bizstatus_wiring.py`<br>`biz-status.test.ts` |
| F07-07 | `/api/market/price-reports` | `/api/market/price-reports` | `test_market_family_extensions.py` |
| F07-08 | `/api/market/price-report/pdf` | `/api/market/price-report/pdf` | `test_market_family_extensions.py` |
| F08-01 | `/api/family/groups/{}/members/{}/alias` | `/api/family/groups/{}/members/{}/alias` | `test_family_api.py` |
| F08-02 | `/api/family/groups/{}/billing` | `/api/family/groups/{}/billing`<br>`/api/billing/subscriptions` | `test_market_family_extensions.py`<br>`test_billing_key_b13_f08_02.py`<br>`family-billing.test.ts` |
| F08-03 | `/api/family/groups/{}/alerts`<br>`/api/family/overview` | `/api/family/groups/{}/alerts`<br>`/api/family/overview` | `test_market_family_extensions.py`<br>`test_family_api.py` |
| F08-04 | `/api/family/groups/{}/invites`<br>`/api/family/invites/{}/accept` | `/api/family/groups/{}/invites`<br>`/api/family/invites/{}/accept` | `test_family_api.py` |
| F08-05 | `/api/family/groups/{}/shares`<br>`/api/family/groups/{}/members/{}/minor-policy` | `/api/family/groups/{}/shares`<br>`/api/family/groups/{}/members/{}/minor-policy` | `test_family_api.py`<br>`test_market_family_extensions.py` |
| F08-06 | `/api/family/groups/{}/shares` | `/api/family/groups/{}/shares` | `test_family_api.py` |
| F08-07 | `/api/family/groups/{}/optimization` | `/api/family/groups/{}/optimization` | `test_market_family_extensions.py` |
| F08-08 | `/api/family/shares/{}` | `/api/family/shares/{}` | `test_family_api.py` |
| F09-01 | `/api/evidence-items`<br>`/api/passes/{}/evidence` | `/api/evidence-items`<br>`/api/passes/{}/evidence` | `test_v15_b_evidence_links.py`<br>`test_evidence_wiring.py` |
| F09-02 | `/api/connectors/google/connect`<br>`/api/award/gmail/links` | `/api/award/gmail/links` | `test_connectors_api.py`<br>`test_award_replies.py` |
| F09-03 | `/api/passes/{}/versions`<br>`/api/passes/{}/versions/compare` | `/api/passes/{}/versions`<br>`/api/passes/{}/versions/compare` | `test_p0b_ocr.py` |
| F09-04 | `/api/passes/{}/source-claims`<br>`/api/records` | `/api/passes/{}/source-claims`<br>`/api/records` | `test_source_claims.py`<br>`test_ui09_record_source_badges.py` |
| F09-05 | `/api/evidence/revalidate`<br>`/api/evidence/revalidations` | `/api/evidence/revalidate`<br>`/api/evidence/revalidations` | `test_p0b_evidence.py` |
| F09-06 | `/api/evidence-items/search` | `/api/evidence-items/search` | `test_prd129_a_pass_tools.py` |
| F09-07 | `/api/evidence-bundles`<br>`/api/evidence-bundles/{}/download` | `/api/evidence-bundles`<br>`/api/evidence-bundles/{}/download` | `test_prd129_a_pass_tools.py` |
| F09-08 | `/api/account`<br>`/api/goals/{}/export` | `deleteAccount (코드 검색)`<br>`/api/goals/{}/export` | `test_account_delete.py`<br>`test_p0b_goal_export_pdf.py` |
| F10-01 | `/api/goals`<br>`/api/goals/{}` | `/api/goals`<br>`/api/goals/{}` | `test_goal_lifecycle.py` |
| F10-02 | `/api/goals/{}/policy`<br>`/api/goals/{}/give-up-criteria`<br>`/api/replan-bundles/dispatch` | `/api/goals/{}/give-up-criteria` | `test_goal_lifecycle.py`<br>`test_p0b_goal_tools.py` |
| F10-03 | `/api/internal/tick` | – | `test_scheduler_tick.py`<br>`test_goal_lifecycle.py` |
| F10-04 | `/api/goals/{}`<br>`/api/goals/{}/export` | `/api/goals/{}`<br>`/api/goals/{}/export` | `test_p0b_goal_export_pdf.py` |
| F10-05 | – | – | – |
| F10-06 | `/api/drafts/{}/approve`<br>`/api/drafts/{}/reverify` | `/api/drafts/{}/{}`<br>`/api/drafts/{}/reverify` | `test_approval_expiry.py`<br>`test_approval_reverify_guards.py` |
| F10-07 | `/api/goals/{}/resume`<br>`/api/goals/{}/advance` | `/api/goals/{}/{}` | `test_goal_lifecycle.py` |
| F10-08 | `/api/impact/summary`<br>`/api/award/result-report` | `/api/impact/summary`<br>`/api/award/result-report` | `test_award_result_report.py` |
| F11-01 | `/api/voice/transcribe` | `/api/voice/transcribe` | `test_voice_api.py` |
| F11-02 | `/api/voice/briefing` | `/api/voice/briefing` | `test_voice_free_gradio.py`<br>`test_voice_api.py` |
| F11-03 | `/api/agent/chat/stream` | `/api/agent/chat/stream (코드 검색)` | `test_voice_streaming.py` |
| F11-04 | `/api/agent/chat/stream/{}/cancel` | `/cancel (코드 검색)` | `test_voice_streaming.py` |
| F11-05 | `/api/voice/registrations`<br>`/api/voice/registrations/{}` | `/api/voice/registrations`<br>`/api/voice/registrations/{}` | `test_voice_registration.py` |
| F11-06 | `/api/agent/confirmations/{}/confirm` | `/api/agent/confirmations/{}/confirm` | `test_tasks_extensions_1223.py`<br>`delegation.test.ts`<br>`prd129-c-api.test.ts` |
| F11-07 | – | `voice-conversation (코드 검색)` | `voice-agent.test.ts` |
| F11-08 | – | `VoiceSettings (코드 검색)` | – |
| F12-01 | `/api/notifications`<br>`/api/passes/prepay-deadlines` | `/api/notifications` | `test_scheduler_tick.py`<br>`test_prepay_deadline.py` |
| F12-02 | `/api/passes/{}/usage-pace`<br>`/api/notifications` | `/api/passes/{}/usage-pace`<br>`/api/notifications` | `test_p0b_prevention.py`<br>`test_notification_catalog.py` |
| F12-03 | `/api/opportunities`<br>`/api/market/matches` | `/api/opportunities` | `test_opportunities.py`<br>`opportunity.test.ts` |
| F12-04 | `/api/evidence/revalidate`<br>`/api/bizstatus/scan` | `/api/evidence/revalidate` | `test_p0b_evidence.py`<br>`test_bizstatus_wiring.py` |
| F12-05 | `/api/passes/duplicate-check` | `/api/passes/duplicate-check` | `test_duplicate_purchase.py`<br>`duplicate-purchase.test.ts` |
| F12-06 | `/api/voice/proactive` | `/api/voice/proactive` | `test_voice_personalization.py`<br>`test_ui01_declined_home_card.py` |
| F12-07 | `/api/reports/monthly/generate`<br>`/api/briefings/weekly` | `/api/briefings/weekly` | `test_v15_g_monthly_report.py`<br>`test_weekly_briefing.py` |
| F12-08 | `/api/impact/summary`<br>`/api/award/result-report` | `/api/impact/summary`<br>`/api/award/result-report` | `test_award_result_report.py` |
| B01 | `/api/check/analyze`<br>`/api/check/{}/share` | `/api/check/analyze`<br>`/api/check/{}/share` | `test_check_api.py`<br>`test_check_extensions_1223.py` |
| B02 | `/api/check/analyze` | `/api/check/analyze` | `test_check_api.py`<br>`test_check_listing_b02.py`<br>`check-listing.test.ts` |
| B03 | `/api/check/{}` | `/api/check/{}` | `test_check_api.py` |
| B04 | `/api/check/{}/unlock` | `/api/check/{}/unlock` | `test_check_api.py`<br>`test_checkout_pg_unlock_gate.py` |
| B05 | `/api/billing/payments`<br>`/api/billing/payments/{}/confirm`<br>`/api/billing/payments/{}/pg-cancel`<br>`/api/billing/payments/{}/refund-eligibility`<br>`/api/billing/payments/{}/refund-request`<br>`/api/billing/webhook/toss` | `/api/billing/payments`<br>`/api/billing/payments/{}/confirm`<br>`/api/billing/payments/{}/refund-eligibility`<br>`/api/billing/payments/{}/refund-request` | `test_refund_rules_b05.py`<br>`test_billing_state_machine.py`<br>`test_checkout_pg_unlock_gate.py`<br>`test_pg_webhook_adapters.py`<br>`refund-request.test.ts` |
| B06 | `/api/check/{}/share`<br>`/api/check/{}/share/revoke` | `/api/check/{}/share`<br>`/api/check/{}/share/revoke`<br>`/api/r/{}` | `test_check_extensions_1223.py` |
| B07 | `/api/check/{}/report.pdf` | `/api/check/{}/report.pdf` | `test_check_api.py` |
| B08 | `/api/check/{}/claim` | `/api/check/{}/claim` | `test_check_api.py` |
| B09 | `/api/admin/analytics/share-funnel`<br>`/api/check/{}/funnel`<br>`/api/r/{}/events` | `/api/admin/analytics/share-funnel`<br>`/api/r/{}/events` | `test_admin_analytics_b18.py`<br>`test_check_extensions_1223.py`<br>`share-funnel.test.ts`<br>`visitor.test.ts` |
| B10 | `/api/experiments/{}/assignment`<br>`/api/experiments/{}/exposures`<br>`/api/experiments/{}/conversions`<br>`/api/experiments/{}/metrics` | `/api/experiments/{}/assignment`<br>`/api/experiments/{}/exposures`<br>`/api/experiments/{}/conversions` | `test_check_extensions_1223.py`<br>`experiments.test.ts`<br>`prd129-c-api.test.ts` |
| B11 | `/api/usage/summary` | – | `test_check_extensions_1223.py`<br>`test_track_c_safety.py` |
| B12 | `/api/check/{}/goal-draft` | `/api/check/{}/goal-draft` | `test_check_extensions_1223.py` |
| B13 | `/api/billing/subscriptions`<br>`/api/billing/billing-key/readiness` | `/api/billing/subscriptions`<br>`/api/billing/billing-key/readiness` | `test_billing_state_machine.py`<br>`test_billing_key_b13_f08_02.py` |
| B14 | `/api/market/partner-offers`<br>`/api/market/offers` | `/api/market/partner-offers` | `test_partner_offers_b14_b15.py`<br>`partner-offers.test.ts` |
| B15 | `/api/market/partner-offers/{}/clicks`<br>`/api/market/partner-offers/{}/bookings`<br>`/api/market/partner-offers/{}/stats` | `/api/market/partner-offers/{}/clicks`<br>`/api/market/partner-offers/{}/bookings`<br>`/api/market/partner-offers/{}/stats` | `test_partner_offers_b14_b15.py`<br>`partner-offers.test.ts` |
| B16 | `/api/admin/reconciliation`<br>`/api/admin/reconciliation/settlements`<br>`/api/admin/reconciliation/settlements/{}`<br>`/api/admin/reconciliation/run` | `/api/admin/reconciliation`<br>`/api/admin/reconciliation/settlements`<br>`/api/admin/reconciliation/run` | `test_reconciliation_b16.py`<br>`admin-reconciliation.test.ts` |
| B17 | `/api/support/tickets`<br>`/api/support/tickets/{}/status`<br>`/api/reports` | `/api/support/tickets`<br>`/api/reports`<br>`/api/admin/support` | `test_market_family_extensions.py` |
| B18 | `/api/admin/analytics/daily`<br>`/api/admin/analytics/overview`<br>`/api/admin/analytics/experiments`<br>`/api/admin/analytics/partners` | `/api/admin/analytics/overview`<br>`/api/admin/analytics/daily` | `test_admin_analytics_b18.py`<br>`admin-analytics.test.ts` |
| E01 | `/api/session` | – | `test_sec_isolation.py`<br>`test_closed_store_writes.py` |
| E02 | `/api/goals/{}/advance` | `/api/goals/{}/{}` | `test_goal_lifecycle.py`<br>`test_event_log_sse.py` |
| E03 | `backend/app/llm_routing.py`<br>`backend/app/config.py` | – | `test_llm_routing.py`<br>`test_live_model_request.py`<br>`test_personal_budget.py` |
| E04 | `/api/memories` | `/api/memories` | `test_personal_api.py` |
| E05 | `/api/memories/{}`<br>`/api/cases/{}/correction-impact` | `/api/memories/{}`<br>`/api/cases/{}/correction-impact` | `test_personal_api.py`<br>`test_correction_impact.py` |
| E06 | `/api/twin/simulate`<br>`/api/twin/prepurchase-warning` | `/api/twin/simulate`<br>`/api/twin/prepurchase-warning` | `test_twin_api.py`<br>`test_twin_extensions_1223.py` |
| E07 | `/api/portfolio`<br>`/api/twin/simulate` | `/api/portfolio`<br>`/api/twin/simulate` | `test_award_portfolio.py`<br>`test_twin_api.py` |
| E08 | `/api/internal/tick`<br>`/api/evidence/revalidations` | `/api/evidence/revalidations` | `test_p0b_evidence.py` |
| E09 | `/api/opportunities` | `/api/opportunities` | `test_opportunities.py`<br>`opportunity.test.ts` |
| E10 | `/api/market/matches` | `/api/market/matches` | `test_market_api.py` |
| E11 | – | – | – |
| E12 | `/api/phone-consents`<br>`/api/phone-consents/{}` | `/api/phone-consents`<br>`/api/phone-consents/{}` | `test_tasks_extensions_1223.py`<br>`test_phone_consent_management_e12.py`<br>`phone-consents.test.ts` |
| E13 | `/api/agent/chat/stream` | `/api/agent/chat/stream (코드 검색)` | `test_voice_streaming.py` |
| E14 | `/api/drafts/{}/approve` | `/api/drafts/{}/{}` | `test_approval_expiry.py`<br>`test_approval_reverify_guards.py` |
| E15 | `/api/award/result-report`<br>`/api/impact/summary` | `/api/award/result-report`<br>`/api/impact/summary` | `test_award_result_report.py` |

</details>

# PRD 129개 요구사항 현황표

기준: `main` `22af43f` (2026-12-23)에서 전체를 판정했고, 아래 17개는 `feat/price-forecast-family-screens` 브랜치 기준으로 고쳤습니다: B06·B07·B08·B12·B17, E06, F02-01·06·07·08, F07-01·02·05·07·08, F08-03·05. F03-06과 B02는 `feat/check-questions-upload` 브랜치 기준입니다. 요구사항 번호와 이름은 PRD v1.1을 따랐고, 상태는 PRD에 적힌 값이 아니라 **지금 코드**를 보고 다시 판정했습니다.

## 한눈에 보기

| 칸 | ✅ 됨 | 🟡 일부 | ❌ 없음 | – 해당 없음 |
|---|---:|---:|---:|---:|
| 서버 | 99 | 18 | 10 | 2 |
| 화면 | 90 | 20 | 15 | 4 |
| 테스트 | 110 | 8 | 11 | 0 |
| 실제 환경 확인 | 0 | 8 | 121 | 0 |

| 지금 상태 | 개수 | 다음에 할 일 |
|---|---:|---|
| 서버·화면·테스트가 모두 있음 | 89 | 배포 환경에서 확인 |
| 서버는 있고 화면이 없거나 일부 | 11 | 화면 연결 |
| 서버 기능이 일부 | 19 | 빠진 부분 채우기 |
| 기능이 아직 없음 | 10 | 새로 만들기 (일부는 승인 먼저) |
| **합계** | **129** | |

**네 칸이 모두 ✅인 요구사항은 아직 0개입니다.** 현재 `main`을 배포해 실제 계정·모델·결제로 확인한 기록이 없기 때문입니다.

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
| F01-04 | 복합 이용권 | 🟡 | 🟡 | 🟡 | ❌ | 횟수+기간을 섞은 이용권 전용 계산·표시 규칙 |
| F01-05 | 결제 및 할부 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-06 | 이용 기록과 잔여 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F01-07 | 휴회·연장 | 🟡 | 🟡 | 🟡 | ❌ | 휴회 상태·기간 이력 저장. 지금은 만료일만 미룸 |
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
| F03-07 | 업체 비교 | ❌ | ❌ | ❌ | ❌ | 같은 업종 업체를 나란히 비교하는 기능 전체 |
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
| F04-08 | 증빙 묶음 | 🟡 | 🟡 | 🟡 | ❌ | 사건 증빙을 한 파일로 묶어 받기 |

## F05 빌려주고 받기

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F05-01 | 차용 방향 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-02 | 약정 | ✅ | 🟡 | ✅ | ❌ | 저장한 약정을 화면에서 수정하기 |
| F05-03 | 이자·분할 | 🟡 | 🟡 | ✅ | ❌ | 이자가 있는 약정과 분할 상환 입력 |
| F05-04 | 양측 확인 | ✅ | 🟡 | ✅ | ❌ | 상대방이 여는 확인 링크 화면 |
| F05-05 | 부분 상환 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-06 | 기한 변경 | ✅ | 🟡 | ✅ | ❌ | 상대가 링크에서 날짜 변경을 요청하는 화면 |
| F05-07 | 관계별 알림 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F05-08 | 종료·정정 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F06 양도 장터

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F06-01 | 매물 등록 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F06-02 | 양도 조건 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F06-03 | 탐색·찜 | ✅ | ✅ | ✅ | ❌ | `feat/launch-hardening-privacy-proxy`에서 내 위치 반경 검색 추가(≈1km 대략 위치, 가까운 순). 배포 환경 확인 |
| F06-04 | 자동 매칭 | ✅ | ✅ | ✅ | ❌ | `feat/launch-hardening-privacy-proxy`에서 매칭 정확도 기록(결과 기록·집계·합의 자동 기록) 추가. 배포 환경 확인 |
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
| F07-04 | 단위 가격 | 🟡 | 🟡 | 🟡 | ❌ | 기간제 이용권의 하루 단가 비교. 회당 가격은 있음 |
| F07-05 | 가격 알림 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켜고 배포 환경 확인 |
| F07-06 | 사업자 상태 | ✅ | 🟡 | ✅ | 🟡 | 이용권·양도 화면에 사업자 상태 표시(지금은 선결제 체크리스트만), 실제 폐업 사례 확인 |
| F07-07 | 개인 조사 | ✅ | ✅ | ✅ | ❌ | 증빙 파일 확인. 지금 화면의 제보는 시세에 넣지 않음 |
| F07-08 | 보고서 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |

## F08 가족

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F08-01 | 별칭 | ✅ | ✅ | ✅ | ❌ | 개인정보 정책 문구 확정 |
| F08-02 | 결제·이용 | ✅ | 🟡 | ✅ | ❌ | 가족 구독을 연결하는 버튼(결제 계약 뒤). 결제·이용 보기는 있음 |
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
| F09-06 | 검색 | ❌ | ❌ | ❌ | ❌ | 증빙 원문 키워드 검색. 지금은 이용권별 목록만 |
| F09-07 | 증빙 묶음 | 🟡 | 🟡 | 🟡 | ❌ | 증빙 묶음. 지금은 승인할 문서 묶음만 |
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
| F11-05 | 음성 등록 | ❌ | ❌ | ❌ | ❌ | 내 목소리 등록과 동의 기록. 지금은 목소리 고르기만 |
| F11-06 | 음성 위임 | ✅ | 🟡 | ✅ | ❌ | 확인 카드에서 바로 맡긴 일로 저장 |
| F11-07 | 표정 동기화 | – | ✅ | ✅ | ❌ | 실기기 확인 |
| F11-08 | 실기기 접근성 | – | 🟡 | ❌ | ❌ | iPhone·Android 실제 기기 시험 전체 |

## F12 먼저 알려 주기

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| F12-01 | 기한 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켠 배포 환경 확인 |
| F12-02 | 미사용 위험 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-03 | 거래 기회 | 🟡 | 🟡 | 🟡 | ❌ | 기회를 먼저 찾아 알려 주는 규칙과 알림 |
| F12-04 | 계약 변화 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-05 | 중복 구매 | ❌ | ❌ | ❌ | ❌ | 겹치는 이용권 구매 경고 전체 |
| F12-06 | 다음 행동 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-07 | 정기 보고 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| F12-08 | 성과 검증 | 🟡 | 🟡 | ✅ | ❌ | 외부 결과 자동 확인 |

## B 점검·결제·운영

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| B01 | 비회원 점검 | ✅ | ✅ | ✅ | ❌ | 공개 사이트를 서버에 연결 |
| B02 | 외부 매물 입력 | ✅ | 🟡 | ✅ | ❌ | 업체·금액을 뽑아 보여 주고 빠진 칸 묻기. 글·사진·파일 입력은 있음 |
| B03 | 무료 안전 정보 | ✅ | ✅ | ✅ | ❌ | 영업 상태 실제 조회 연결 |
| B04 | 유료 상세 리포트 | ✅ | ✅ | ✅ | ❌ | PG 계약, 실제 결제 확인 |
| B05 | 결제·취소·환불 | ✅ | 🟡 | ✅ | ❌ | 환불 신청 화면, 환불 규칙, PG 계약·실결제 |
| B06 | 마스킹 공유 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B07 | PDF 재발급 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B08 | 계정 이전 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B09 | 공유 유입 분석 | ✅ | ❌ | ✅ | ❌ | 화면에서 유입 기록 보내기, 관리자 집계 |
| B10 | 전환 실험 | ✅ | ❌ | ✅ | ❌ | 실제 화면에 실험 적용 |
| B11 | 비용·남용 제한 | ✅ | – | ✅ | ❌ | 배포 서버의 프록시 설정(이용자별 한도), 화면 429 안내 확인 |
| B12 | 업무 위임 연결 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| B13 | 구독 | 🟡 | 🟡 | 🟡 | ❌ | 정기 결제(빌링키)·자동 갱신, PG 계약 |
| B14 | 제휴 표시 | ✅ | ❌ | ✅ | ❌ | 제휴 표시 화면 |
| B15 | 제휴 전환 | ❌ | ❌ | ❌ | ❌ | 제휴 클릭·예약 기록 전체 |
| B16 | 정산 검토 | ❌ | ❌ | ❌ | ❌ | 정산 대사 전체. 법무·PG 승인 먼저 |
| B17 | 고객 문의·신고 | ✅ | ✅ | ✅ | ❌ | 담당자 키를 넣고 배포 환경 확인 |
| B18 | 운영 분석 | 🟡 | ❌ | ✅ | ❌ | 관리자 지표 화면과 일별 집계 |

## E 공통 엔진

| 번호 | 요구사항 | 서버 | 화면 | 테스트 | 실환경 | 남은 일 |
|---|---|:-:|:-:|:-:|:-:|---|
| E01 | 작업 공간 격리 | ✅ | – | ✅ | 🟡 | 현재 버전을 배포해 다시 확인 |
| E02 | 영속 실행 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E03 | 모델 라우팅 | 🟡 | – | 🟡 | ❌ | 요청 난도별 모델 선택. 지금은 규칙과 한 모델 |
| E04 | 장기 기억 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E05 | 기억 정정·삭제 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E06 | 돈 시뮬레이션 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E07 | 최적 대안 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E08 | 계약 감시 | ✅ | ✅ | ✅ | ❌ | 스케줄러를 켠 배포 환경 확인 |
| E09 | 기회 탐색 | ❌ | ❌ | ❌ | ❌ | 양도·환불·가격 기회 탐색 전체 |
| E10 | 거래 매칭 | ✅ | ✅ | ✅ | ❌ | 배포 환경 확인 |
| E11 | 격리 브라우저 | ❌ | ❌ | ❌ | ❌ | 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저 |
| E12 | 전화 업무 | 🟡 | ❌ | ✅ | ❌ | 실제 전화 발신과 화면. 법무·통신 승인 먼저. 지금은 동의 기록만 |
| E13 | 실시간 음성 | 🟡 | ✅ | ✅ | ❌ | 음성 서버 배포, 실기기 확인 |
| E14 | 실행 권한 | ✅ | ✅ | ✅ | 🟡 | 현재 버전에서 재확인 |
| E15 | 성과 검증 | 🟡 | ✅ | ✅ | ❌ | 입금·해결 결과 자동 확인 |

## 채우는 순서

### 1. 서버는 있으니 화면만 붙이기 (11개)

- F05-02 약정: 저장한 약정을 화면에서 수정하기
- F05-04 양측 확인: 상대방이 여는 확인 링크 화면
- F05-06 기한 변경: 상대가 링크에서 날짜 변경을 요청하는 화면
- F07-06 사업자 상태: 이용권·양도 화면에 사업자 상태 표시(지금은 선결제 체크리스트만), 실제 폐업 사례 확인
- F08-02 결제·이용: 가족 구독을 연결하는 버튼(결제 계약 뒤). 결제·이용 보기는 있음
- F11-06 음성 위임: 확인 카드에서 바로 맡긴 일로 저장
- B02 외부 매물 입력: 업체·금액을 뽑아 보여 주고 빠진 칸 묻기. 글·사진·파일 입력은 있음
- B05 결제·취소·환불: 환불 신청 화면, 환불 규칙, PG 계약·실결제
- B09 공유 유입 분석: 화면에서 유입 기록 보내기, 관리자 집계
- B10 전환 실험: 실제 화면에 실험 적용
- B14 제휴 표시: 제휴 표시 화면

### 2. 일부만 된 기능 채우기 (19개)

- F01-04 복합 이용권: 횟수+기간을 섞은 이용권 전용 계산·표시 규칙
- F01-07 휴회·연장: 휴회 상태·기간 이력 저장. 지금은 만료일만 미룸
- F04-08 증빙 묶음: 사건 증빙을 한 파일로 묶어 받기
- F05-03 이자·분할: 이자가 있는 약정과 분할 상환 입력
- F06-03 탐색·찜: 내 위치 반경 검색은 `feat/launch-hardening-privacy-proxy`에서 추가
- F06-04 자동 매칭: 매칭 정확도 기록은 `feat/launch-hardening-privacy-proxy`에서 추가
- F07-04 단위 가격: 기간제 이용권의 하루 단가 비교. 회당 가격은 있음
- F09-07 증빙 묶음: 증빙 묶음. 지금은 승인할 문서 묶음만
- F10-08 성과 검증: 입금·해결 결과 자동 확인
- F11-02 캐릭터 TTS: 캐릭터 음성 서버 배포와 음질 확인
- F11-08 실기기 접근성: iPhone·Android 실제 기기 시험 전체
- F12-03 거래 기회: 기회를 먼저 찾아 알려 주는 규칙과 알림
- F12-08 성과 검증: 외부 결과 자동 확인
- B13 구독: 정기 결제(빌링키)·자동 갱신, PG 계약
- B18 운영 분석: 관리자 지표 화면과 일별 집계
- E03 모델 라우팅: 요청 난도별 모델 선택. 지금은 규칙과 한 모델
- E12 전화 업무: 실제 전화 발신과 화면. 법무·통신 승인 먼저. 지금은 동의 기록만
- E13 실시간 음성: 음성 서버 배포, 실기기 확인
- E15 성과 검증: 입금·해결 결과 자동 확인

### 3. 새로 만들기 (10개)

바로 시작할 수 있는 것:

- F03-07 업체 비교: 같은 업종 업체를 나란히 비교하는 기능 전체
- F09-06 검색: 증빙 원문 키워드 검색. 지금은 이용권별 목록만
- F11-05 음성 등록: 내 목소리 등록과 동의 기록. 지금은 목소리 고르기만
- F12-05 중복 구매: 겹치는 이용권 구매 경고 전체
- B15 제휴 전환: 제휴 클릭·예약 기록 전체
- E09 기회 탐색: 양도·환불·가격 기회 탐색 전체

승인이나 계약이 먼저 필요한 것:

- F06-07 결제·명의 변경: 거래 대금 결제·명의 변경 확인. 법무·PG 승인 먼저
- F10-05 격리 브라우저: 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저
- B16 정산 검토: 정산 대사 전체. 법무·PG 승인 먼저
- E11 격리 브라우저: 격리 브라우저 전체. 외부 사이트 접근 정책 승인 먼저

### 4. 배포해서 확인하기 (89개)

화면을 서버에 연결한 배포본에서 확인하고 실환경 칸을 채웁니다. 실제 모델 호출, 결제, 배포는 각각 승인을 받고 진행합니다.

## 실제 환경 칸이 🟡인 근거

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

- 아래 근거의 API 경로, 화면 호출, 테스트 파일이 실제로 있는지 스크립트로 대조했습니다. 번호 129개가 빠짐없이 한 번씩 있는지도 확인했습니다.
- ✅와 🟡의 구분은 코드를 읽고 판단한 것입니다. 129개 화면을 하나씩 눌러 보지는 않았습니다.
- 테스트 칸은 테스트가 있다는 뜻이며, PRD 완료 조건을 전부 검사한다는 뜻은 아닙니다. 이 문서를 만들면서 전체 테스트를 새로 돌리지는 않았습니다. `22af43f`의 CI와 Final integration은 통과 상태입니다.
- 화면 디자인 완성도는 [화면 적용표](../design/v41-implementation-mapping.md)에서 따로 봅니다.

<details>
<summary>번호별 근거 (API · 화면 호출 · 테스트)</summary>

| 번호 | 서버 | 화면에서 부르는 것 | 테스트 |
|---|---|---|---|
| F01-01 | `/api/passes`<br>`/api/passes/{}` | `/api/passes`<br>`/api/passes/{}` | `test_passes_api.py` |
| F01-02 | `/api/passes` | `/api/passes` | `test_deadline.py`<br>`test_award_deadlines.py` |
| F01-03 | `/api/cases/{}/recovery-comparison` | `/api/cases/{}/recovery-comparison` | `test_p0b_recovery_prefs.py` |
| F01-04 | `/api/portfolio` | `/api/portfolio` | `test_award_portfolio.py` |
| F01-05 | `/api/passes/prepay-deadlines`<br>`/api/cases/{}/dispute-routes` | `/api/cases/{}/dispute-routes` | `test_p0b_recovery_prefs.py`<br>`test_prepay_deadline.py` |
| F01-06 | `/api/passes/{}/usage`<br>`/api/passes/{}/usage-pace` | `/api/passes/{}/usage`<br>`/api/passes/{}/usage-pace` | `test_passes_api.py`<br>`test_p0b_prevention.py` |
| F01-07 | `/api/passes/{}` | `휴회 기간만큼 (코드 검색)` | `test_passes_api.py` |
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
| F03-07 | – | – | – |
| F03-08 | `/api/passes/intake/{}/confirm`<br>`/api/passes` | `/api/passes/intake/{}/confirm`<br>`/api/passes` | `test_passes_api.py`<br>`test_ocr_complete.py` |
| F04-01 | `/api/cases/{}/recovery-comparison` | `/api/cases/{}/recovery-comparison` | `test_p0b_recovery_prefs.py` |
| F04-02 | `/api/notices`<br>`/api/public-data/bizstatus/lookup` | `/api/notices` | `test_bizstatus.py`<br>`test_bizstatus_wiring.py`<br>`test_flow.py` |
| F04-03 | `/api/cases/{}/dispute-routes`<br>`/api/cases/{}/refund-plan` | `/api/cases/{}/dispute-routes`<br>`/api/cases/{}/refund-plan` | `test_p0b_recovery_prefs.py`<br>`test_refund_check.py` |
| F04-04 | `/api/cases/{}/drafts` | `/api/cases/{}/drafts`<br>`/api/drafts/{}` | `test_graph.py`<br>`test_edited_body_check.py`<br>`test_approval_expiry.py` |
| F04-05 | `/api/cases/{}/re-request`<br>`/api/passes/refund-checks` | `/api/cases/{}/re-request`<br>`/api/passes/refund-checks` | `test_award_replies.py`<br>`test_refund_check.py`<br>`test_award_deadlines.py` |
| F04-06 | `/api/cases/{}/refund-check` | `/api/cases/{}/refund-check` | `test_refund_check.py`<br>`test_award_replies.py` |
| F04-07 | `/api/passes/refund-checks` | `/api/passes/refund-checks` | `test_award_deadlines.py` |
| F04-08 | `/api/passes/{}/evidence`<br>`/api/goals/{}/export` | `/api/passes/{}/evidence`<br>`/api/goals/{}/export` | `test_evidence_wiring.py`<br>`test_p0b_goal_export_pdf.py` |
| F05-01 | `/api/loans` | `/api/loans` | `test_loan_schemas.py`<br>`test_loans_api.py` |
| F05-02 | `/api/loans/{}/terms`<br>`/api/loans/{}` | `/api/loans/{}` | `test_loans_api.py` |
| F05-03 | `/api/loans` | `무이자로 정함 (코드 검색)` | `test_loan_schemas.py`<br>`test_loan_explain.py` |
| F05-04 | `/api/loans/{}/confirmations`<br>`/api/share/loan`<br>`/api/share/loan/{}/respond` | `/api/loans/{}/confirmations` | `test_share_loan_api.py`<br>`test_loans_api.py` |
| F05-05 | `/api/loans/{}/repayments`<br>`/api/loans/{}/repayments/{}/revoke` | `/api/loans/{}/repayments`<br>`/api/loans/{}/repayments/{}/revoke` | `test_loans_api.py`<br>`test_ui12_balance_sse.py` |
| F05-06 | `/api/loans/{}/messages`<br>`/api/share/loan/{}/respond` | `/api/loans/{}/messages` | `test_loan_messages.py`<br>`test_share_loan_api.py` |
| F05-07 | `/api/loans/{}/relation`<br>`/api/loans/{}/tone-preview` | `/api/loans/{}/relation` | `test_p0b_recovery_prefs.py`<br>`test_notification_policy.py` |
| F05-08 | `/api/loan-goals`<br>`/api/loans/{}/repayments/{}/revoke` | `/api/loan-goals`<br>`/api/loans/{}/repayments/{}/revoke` | `test_loan_goal.py`<br>`test_loans_api.py` |
| F06-01 | `/api/market/listings`<br>`/api/market/listings/{}/publish` | `/api/market/listings`<br>`/api/market/listings/{}/publish` | `test_market_api.py`<br>`test_market_two_party.py` |
| F06-02 | `/api/market/listings` | `/api/market/listings` | `test_market_api.py` |
| F06-03 | `/api/market/listings`<br>`/api/market/favorites` | `/api/market/listings`<br>`/api/market/favorites` | `test_market_family_extensions.py` |
| F06-04 | `/api/market/matches` | `/api/market/matches` | `test_market_api.py` |
| F06-05 | `/api/market/listings/{}/applications`<br>`/api/market/chats/{}/messages` | `/api/market/listings/{}/applications`<br>`/api/market/chats/{}/messages` | `test_market_two_party.py` |
| F06-06 | `/api/market/negotiations`<br>`/api/market/negotiations/{}/approve` | `/api/market/negotiations`<br>`/api/market/negotiations/{}/approve` | `test_market_two_party.py` |
| F06-07 | – | – | – |
| F06-08 | `/api/market/handover`<br>`/api/market/handover/{}/confirm` | `/api/market/handover`<br>`/api/market/handover/{}/confirm` | `test_market_two_party.py` |
| F07-01 | `/api/market/vendors`<br>`/api/public-data/local/search` | `/api/market/vendors`<br>`/api/public-data/local/search` | `test_market_family_extensions.py`<br>`test_g02_publicdata.py` |
| F07-02 | `/api/market/price-samples`<br>`/api/market/prices` | `/api/market/price-samples`<br>`/api/market/prices` | `test_market_family_extensions.py` |
| F07-03 | `/api/market/prices` | `/api/market/prices` | `test_market_api.py` |
| F07-04 | `/api/market/prices` | `/api/market/prices` | `test_market_api.py` |
| F07-05 | `/api/market/price-alerts`<br>`/api/market/price-alerts/evaluate` | `/api/market/price-alerts`<br>`/api/market/price-alerts/evaluate` | `test_market_family_extensions.py` |
| F07-06 | `/api/public-data/bizstatus/lookup`<br>`/api/bizstatus/scan` | `biz_status (코드 검색)` | `test_bizstatus.py`<br>`test_bizstatus_wiring.py` |
| F07-07 | `/api/market/price-reports` | `/api/market/price-reports` | `test_market_family_extensions.py` |
| F07-08 | `/api/market/price-report/pdf` | `/api/market/price-report/pdf` | `test_market_family_extensions.py` |
| F08-01 | `/api/family/groups/{}/members/{}/alias` | `/api/family/groups/{}/members/{}/alias` | `test_family_api.py` |
| F08-02 | `/api/family/groups/{}/billing` | `/api/family/groups/{}/billing` | `test_market_family_extensions.py` |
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
| F09-06 | – | – | – |
| F09-07 | `/api/approval-bundles` | `/api/approval-bundles` | `test_p0b_goal_tools.py` |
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
| F11-05 | – | – | – |
| F11-06 | `/api/agent/confirmations/{}/confirm` | `pending_confirmation (코드 검색)` | `test_tasks_extensions_1223.py` |
| F11-07 | – | `voice-conversation (코드 검색)` | `voice-agent.test.ts` |
| F11-08 | – | `VoiceSettings (코드 검색)` | – |
| F12-01 | `/api/notifications`<br>`/api/passes/prepay-deadlines` | `/api/notifications` | `test_scheduler_tick.py`<br>`test_prepay_deadline.py` |
| F12-02 | `/api/passes/{}/usage-pace`<br>`/api/notifications` | `/api/passes/{}/usage-pace`<br>`/api/notifications` | `test_p0b_prevention.py`<br>`test_notification_catalog.py` |
| F12-03 | `/api/market/matches` | `/api/market/matches` | `test_market_api.py` |
| F12-04 | `/api/evidence/revalidate`<br>`/api/bizstatus/scan` | `/api/evidence/revalidate` | `test_p0b_evidence.py`<br>`test_bizstatus_wiring.py` |
| F12-05 | – | – | – |
| F12-06 | `/api/voice/proactive` | `/api/voice/proactive` | `test_voice_personalization.py`<br>`test_ui01_declined_home_card.py` |
| F12-07 | `/api/reports/monthly/generate`<br>`/api/briefings/weekly` | `/api/briefings/weekly` | `test_v15_g_monthly_report.py`<br>`test_weekly_briefing.py` |
| F12-08 | `/api/impact/summary`<br>`/api/award/result-report` | `/api/impact/summary`<br>`/api/award/result-report` | `test_award_result_report.py` |
| B01 | `/api/check/analyze`<br>`/api/check/{}/share` | `/api/check/analyze`<br>`/api/check/{}/share` | `test_check_api.py`<br>`test_check_extensions_1223.py` |
| B02 | `/api/check/analyze` | `/api/check/analyze` | `test_check_api.py` |
| B03 | `/api/check/{}` | `/api/check/{}` | `test_check_api.py` |
| B04 | `/api/check/{}/unlock` | `/api/check/{}/unlock` | `test_check_api.py`<br>`test_checkout_pg_unlock_gate.py` |
| B05 | `/api/billing/payments`<br>`/api/billing/payments/{}/pg-cancel`<br>`/api/billing/webhook/toss` | `/api/billing/payments`<br>`/api/billing/payments/{}/confirm` | `test_billing_state_machine.py`<br>`test_checkout_pg_unlock_gate.py`<br>`test_pg_webhook_adapters.py` |
| B06 | `/api/check/{}/share`<br>`/api/check/{}/share/revoke` | `/api/check/{}/share`<br>`/api/check/{}/share/revoke`<br>`/api/r/{}` | `test_check_extensions_1223.py` |
| B07 | `/api/check/{}/report.pdf` | `/api/check/{}/report.pdf` | `test_check_api.py` |
| B08 | `/api/check/{}/claim` | `/api/check/{}/claim` | `test_check_api.py` |
| B09 | `/api/check/{}/funnel`<br>`/api/r/{}/events` | – | `test_check_extensions_1223.py` |
| B10 | `/api/experiments/{}/assignment`<br>`/api/experiments/{}/metrics` | – | `test_check_extensions_1223.py` |
| B11 | `/api/usage/summary` | – | `test_check_extensions_1223.py`<br>`test_track_c_safety.py` |
| B12 | `/api/check/{}/goal-draft` | `/api/check/{}/goal-draft` | `test_check_extensions_1223.py` |
| B13 | `/api/billing/subscriptions` | `/api/billing/subscriptions` | `test_billing_state_machine.py` |
| B14 | `/api/market/partner-offers`<br>`/api/market/offers` | – | `test_market_family_extensions.py` |
| B15 | – | – | – |
| B16 | – | – | – |
| B17 | `/api/support/tickets`<br>`/api/support/tickets/{}/status`<br>`/api/reports` | `/api/support/tickets`<br>`/api/reports`<br>`/api/admin/support` | `test_market_family_extensions.py` |
| B18 | `/api/usage/summary`<br>`/api/notifications/queue` | – | `test_track_c_safety.py`<br>`test_notification_wave3.py` |
| E01 | `/api/session` | – | `test_sec_isolation.py`<br>`test_closed_store_writes.py` |
| E02 | `/api/goals/{}/advance` | `/api/goals/{}/{}` | `test_goal_lifecycle.py`<br>`test_event_log_sse.py` |
| E03 | `backend/app/config.py` | – | `test_personal_budget.py`<br>`test_live_model_request.py` |
| E04 | `/api/memories` | `/api/memories` | `test_personal_api.py` |
| E05 | `/api/memories/{}`<br>`/api/cases/{}/correction-impact` | `/api/memories/{}`<br>`/api/cases/{}/correction-impact` | `test_personal_api.py`<br>`test_correction_impact.py` |
| E06 | `/api/twin/simulate`<br>`/api/twin/prepurchase-warning` | `/api/twin/simulate`<br>`/api/twin/prepurchase-warning` | `test_twin_api.py`<br>`test_twin_extensions_1223.py` |
| E07 | `/api/portfolio`<br>`/api/twin/simulate` | `/api/portfolio`<br>`/api/twin/simulate` | `test_award_portfolio.py`<br>`test_twin_api.py` |
| E08 | `/api/internal/tick`<br>`/api/evidence/revalidations` | `/api/evidence/revalidations` | `test_p0b_evidence.py` |
| E09 | – | – | – |
| E10 | `/api/market/matches` | `/api/market/matches` | `test_market_api.py` |
| E11 | – | – | – |
| E12 | `/api/phone-consents` | – | `test_tasks_extensions_1223.py` |
| E13 | `/api/agent/chat/stream` | `/api/agent/chat/stream (코드 검색)` | `test_voice_streaming.py` |
| E14 | `/api/drafts/{}/approve` | `/api/drafts/{}/{}` | `test_approval_expiry.py`<br>`test_approval_reverify_guards.py` |
| E15 | `/api/award/result-report`<br>`/api/impact/summary` | `/api/award/result-report`<br>`/api/impact/summary` | `test_award_result_report.py` |

</details>

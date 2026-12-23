# 글꼴

## 기본 서체 — SUIT Variable (v4.1, 2026-12-23 확정)

| 항목 | 내용 |
|---|---|
| 글꼴 | SUIT Variable (100~900 한 파일) |
| 버전 | sun-typeface/SUIT `main` `fonts/variable/woff2/SUIT-Variable.woff2` (624,536 bytes) |
| 출처 | https://github.com/sun-typeface/SUIT |
| 파일 | `SUIT-Variable.woff2` — 공식 배포본을 **수정 없이** 그대로 복사 |
| 저작권 | Copyright (c) 2022, SUNN (http://sun.fo/suit), with Reserved Font Name SUIT |
| 라이선스 | SIL Open Font License 1.1 — 전문은 같은 폴더의 `SUIT-OFL.txt` |

- `app/layout.tsx`에서 `next/font/local`로 불러와 `--font-suit` 변수로 연결해요(weight `100 900`, `display: swap`).
- v4.1 서체 실측에서 8단계 굵기 구분과 tabular-nums(숫자 폭 고정) 편차 0px로 1순위였다.
- 글꼴 파일을 다시 자르거나 고치면 OFL 예약 이름 규칙에 따라 이름을 바꿔야 하므로, 서브셋이 필요하면 이름을 바꾼 사본을 따로 둡니다.

## 롤백용 보관 — Pretendard (v1.5, 불러오지 않음)

| 항목 | 내용 |
|---|---|
| 글꼴 | Pretendard (Regular·Medium·SemiBold·Bold) |
| 버전 | 1.3.9 (npm `pretendard@1.3.9`) |
| 출처 | https://github.com/orioncactus/pretendard |
| 파일 | `Pretendard-*.subset.woff2` — 공식 배포본 그대로, 지금은 `layout.tsx`에서 불러오지 않음 |
| 라이선스 | SIL Open Font License 1.1 — `OFL.txt` |

## 달력 장식 — Gaegu

`Gaegu-Bold.crayon.woff2` — 달력 월·남은 날 같은 짧은 장식에만 써요 (`--font-crayon`, SIL OFL 1.1, `Gaegu-OFL.txt`).

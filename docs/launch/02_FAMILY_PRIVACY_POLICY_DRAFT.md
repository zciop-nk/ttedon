# 02. 가족 이용권 공유 개인정보 정책 초안

> ⚠️ **법무 검토 전 초안입니다. 효력이 없으며, 화면·약관·방침에 그대로 게시하지 마십시오.**
> 기준 코드: `zciop-nk/ttedon` `99a4d78` — `backend/app/api/family.py`, `backend/app/family/service.py`, `backend/app/family/store.py`
> 작성: 2026-12-23 (KST). 코드에서 확인되는 동작만 적었고, 아직 구현되지 않은 것은 **[구현 필요]**로 표시했습니다.
>
> **구현 반영 (2026-12-23, 브랜치 `feat/launch-hardening-privacy-proxy`)** — 아래 초안 항목 중 다음을 코드로 옮겼습니다.
> - 그룹 해체 API·화면(S-11): `DELETE /api/family/groups/{family_id}`(`POST .../dissolve` 별칭) + `/family` 화면의 "가족 그룹 해체" 버튼(대표만, 확인 창). 공유 즉시 철회·초대 토큰 삭제·구성원 제거 및 별칭/관계/계정 연결 삭제·감사 로그 익명화, 계정과 다른 가족은 유지.
> - 감사 로그 보관 1년 뒤 정리(S-10): `family_service.purge_expired_audits`(기본 365일), `POST /api/internal/tick`에서 실행되고 응답에 `family_audits_purged`.
> - 공개 `/privacy` 갱신(L-06·L-07): 가족 공유(가족 이름·별칭·관계·출생연도, 공유 범위, 감사 로그 1년, 미성년 보호자 동의), 이용자 간 장터 거래·대화·매칭 정확도 기록·대략 위치(≈1km 반올림)·내 위치는 저장 안 함, PG 위탁 **예정** 고지(토스페이먼츠·포트원, 현재 미연결), 계정 삭제 뒤 남는 익명 결제 기록·문의/신고 접수 번호·분류·상태·시각과 즉시 파기되는 차용/점검 공유 링크를 적었습니다.
> - 점검 공유 링크(`/api/r/{token}`)도 계정·세션·비회원 점검 만료 때 즉시 파기합니다(S-16 잔여). 차용 공유 링크는 PR #30에서 이미 즉시 파기합니다.
> - 남은 것: 실제 법정대리인 확인(만 14세 미만 가입 연령 확인 포함), 만료·사용된 초대 레코드의 토큰 값 정리(그룹 해체 시에는 삭제), 게스트 세션 만료 시 공유 상태 일괄 전환 배치, 법무 검토(결제 기록 보존 기간·감사 로그 보존 기간).

## 1. 초안의 목적과 범위

- 대상 기능: "가족 이용권 공유" — 가족 그룹을 만들고, 초대 링크로 구성원을 받고, 이용권(선결제 이용권)의 일부 항목만 골라 구성원에게 공유하며, '사용 기록 가능' 권한이면 받은 구성원이 사용 횟수를 기록하고, 언제든 즉시 철회할 수 있는 기능.
- 이 초안은 가족 기능에서 처리하는 개인정보의 **분리·동의 범위·철회·감사 로그·미성년 보호**를 정리합니다.
- 현재 공개 `/privacy`·`/terms`에는 가족 공유 관련 조항이 전혀 없습니다(확인: `frontend/app/privacy/page.tsx`, `frontend/app/terms/page.tsx`). 유료·가족 기능 공개 전에 방침 개정이 필요합니다.

## 2. 기능 구조 (코드 기준)

`backend/app/api/family.py`가 노출하는 API:

| 구분 | 메서드·경로 | 동작 |
|---|---|---|
| 그룹 | `POST /api/family/groups` | 가족 그룹 생성(요청 계정이 대표) |
| 그룹 | `GET /api/family/groups` | 내가 속한 가족 목록 |
| 그룹 | `GET /api/family/overview` | 내 가족 요약 + 나에게 공유된 이용권(동의 항목만) |
| 그룹 | `GET /api/family/groups/{family_id}` | 가족 개요(구성원·보이는 공유 목록) |
| 초대 | `POST /api/family/groups/{family_id}/invites`, `POST /api/family/invites` | 초대 토큰 발급(대표만, 1회용, 기본 7일·최대 30일) |
| 초대 | `GET /api/family/groups/{family_id}/invites` | 초대 목록(대표만, **토큰 값 포함**) |
| 초대 | `POST /api/family/invites/{token}/accept` | 초대 수락(1회용·만료 검사) |
| 구성원 | `PATCH /api/family/groups/{family_id}/members/{member_id}`, `PUT .../alias` | 별칭·관계 설정(본인 또는 대표) |
| 구성원 | `DELETE /api/family/groups/{family_id}/members/{member_id}`, `DELETE /api/family/members/{member_id}` | 구성원 제거 + 관련 공유 즉시 철회(본인 또는 대표, 대표는 제거 불가) |
| 동의 | `PUT /api/family/members/{member_id}/consent` | 공유 항목·권한 변경. **실제로는 `update_share`를 호출하며 공유 소유자만 호출 가능** — 이름과 달리 수신자는 이 경로를 쓸 수 없음 |
| 공유 | `POST /api/family/groups/{family_id}/shares` | 이용권 공유 생성(기본 `read_only`) |
| 공유 | `GET /api/family/groups/{family_id}/shares`, `GET /api/family/shares/{share_id}` | 공유 목록 / 동의 항목만 투영한 이용권(철회 즉시 403) |
| 공유 | `PATCH`·`PUT /api/family/shares/{share_id}` | 권한·공유 항목 변경(소유자만, 즉시 적용) |
| 철회 | `DELETE /api/family/shares/{share_id}`, `POST /api/family/shares/{share_id}/revoke` | 즉시 철회(소유자 또는 받은 구성원, 멱등) |
| 사용 기록 | `POST /api/family/shares/{share_id}/usage` | `read_usage` 권한을 받은 구성원만 소유자 이용권의 사용 횟수를 기록 |
| 감사 | `GET /api/family/groups/{family_id}/audit` | 감사 로그(대표는 전체, 구성원은 자기 행동만) |

## 3. 처리하는 정보와 분리 원칙

### 3.1 식별자

| 항목 | 저장 위치 | 내용·특징 |
|---|---|---|
| `principal` | `family_store`의 `group.owner_principal`, `member.principal`, `share.owner_principal`, `share.member_principal`, `invite.created_by/accepted_by`, `audit.actor` | 로그인 계정이면 `user:{user_id}`, 게스트면 `guest:{세션 ID}`. **응답에는 원문을 내보내지 않음**(감사 로그는 `actor_member_id`·`actor_label`로 치환) |
| `owner_session_id` | `share` 레코드 | 공유한 사람의 데이터 세션 ID. 공유 이용권을 읽을 때 소유자 세션 저장소에서 살아 있는 이용권을 다시 읽기 위한 내부 값. **응답에 나가지 않음** |
| `family_id`, `member_id`, `share_id`, `invite_id`, `audit_id` | 각 레코드 | `secrets.token_urlsafe` 기반 추측 불가 ID |
| 초대 `token` | `invite` 컬렉션의 key | 24바이트 URL-safe 랜덤, 1회용, 만료 기본 7일. 대표의 초대 목록 응답에 값이 다시 표시됨 |

### 3.2 구성원이 입력하는 정보

- 별칭(`alias`, 최대 30자), 관계(`relationship`, 최대 20자), 가족 이름(`name`, 최대 60자).
- 자유 입력이며, 입구에서 길이만 검사합니다. 주민등록번호·연락처 같은 항목 입력란은 없습니다.
- 초대 수락 시에도 별칭·관계는 선택 입력입니다.

### 3.3 공유할 수 있는 항목(화이트리스트)과 절대 공유하지 않는 항목

`service.py`의 `SCOPE_FIELDS`·`NEVER_SHARED`:

| 구분 | 항목 |
|---|---|
| 공유 가능 scope | `business_name`(업체명 + 지점), `product_name`(상품명), `expires_on`(이용 만료일), `remaining_sessions`(남은 횟수), `used_sessions`(사용 횟수), `last_used_on`(마지막 사용일) |
| 기본값(`DEFAULT_SCOPES`) | `business_name`, `product_name`, `expires_on`, `remaining_sessions` |
| **공유 불가(요청 시 422)** | 가격(`price`), 결제(`payment`), 카드(`card`), 계좌(`account`·`bank`), 증빙(`evidence`), 조항(`clause`·`clauses`), 차용(`loan`), 초안(`draft`), 해결(`resolution`), 구성원(`member`) 등 |

- 원칙: 가족에게는 **"무엇을 얼마나 남았는지"만** 보이고, 결제·카드·계좌·증빙 원문·차용·요청서·조항은 scope로 지정할 수 없으며 응답에도 나가지 않습니다.
- 공유 조회 시 원본을 복제 저장하지 않고, 그때마다 소유자 세션의 이용권에서 동의한 항목만 투영합니다(`_project_pass`).

### 3.4 저장 구조

- `family_store` 테이블(PostgreSQL `jsonb`, `collection` = `group`·`member`·`invite`·`share`·`audit`). `DATABASE_URL`이 없으면 메모리.
- 계정·세션 데이터(`sessions`·`docs`)와 **같은 운영 DB**에 저장되지만 테이블은 분리되어 있습니다.
- 해외 이전·외부 전송 없음. AWS 서울 리전(`ap-northeast-2`) 내 저장.

## 4. 동의의 주체와 범위 (초안)

### 4.1 현재 코드에서 확인되는 동의 구조

1. **공유의 동의 주체는 이용권을 가진 소유자입니다.** 소유자가 `POST /api/family/groups/{family_id}/shares`로 특정 이용권·특정 구성원·scope 목록·권한을 지정해야 공유가 만들어집니다.
2. **받는 구성원의 별도 동의 기록은 없습니다.** 초대 수락은 "가족 그룹 가입"이지 "공유 수락"이 아닙니다. 수신자는 `GET /api/family/overview`에서 공유된 이용권을 보게 되며, 거부 의사는 **철회(`DELETE/POST revoke`)로만** 표현할 수 있습니다(철회 사유 `member_consent_withdrawn`).
3. **`read_usage`(사용 기록 가능) 권한**은 받은 구성원이 **소유자의 이용권 사용 횟수·마지막 사용일을 변경**할 수 있게 합니다. 이는 단순 열람보다 침해 가능성이 크므로 별도의 명시적 위임 동의가 필요합니다.
4. `PUT /api/family/members/{member_id}/consent`는 이름만 "consent"이고 실제로는 소유자만 호출 가능한 권한 변경 API입니다. 수신자의 동의·철회 경로와 이름이 혼동되므로 **UI·API 명칭 정리 필요 [구현 필요]**.

### 4.2 초안이 제안하는 동의 원칙

- **P1. 최소 공유**: 기본 scope(업체명·상품명·만료일·남은 횟수) 외 항목은 소유자가 항목별로 명시 선택해야 공유됩니다.
- **P2. 2단계 동의**: `read_usage` 권한은 (a) 소유자의 부여 동의 + (b) 수신자의 수락(또는 최소한 수신 화면에서 "사용 기록 권한 있음" 고지 확인)을 함께 기록해야 합니다. **[구현 필요 — 현재 수신자 수락 기록 없음]**
- **P3. 동의 철회의 즉시성**: 수신자는 언제든 자기 권한으로 공유를 철회할 수 있고, 철회 즉시 같은 공유 조회·사용 기록은 403입니다(코드 확인). 이미 열람한 내용의 회수는 불가능하므로 화면에 "이미 본 내용은 되돌릴 수 없어요"를 고지해야 합니다.
- **P4. 동의 이력의 버전화**: 공유 `version`이 변경 때마다 +1 되고 `updated_at`이 남습니다. scope·권한 변경 전후 값은 감사 로그 `detail.before/after`에 남습니다(코드 확인).
- **P5. 세션 종속성 고지**: 공유는 소유자 세션이 살아 있는 동안만 열람할 수 있습니다. 소유자 세션이 만료(마지막 사용 후 기본 24시간)·로그아웃·삭제되면 수신자 조회는 `410 share_unavailable`입니다. **방침·화면에 "소유자가 로그인해 있는 동안만 공유가 유지된다"를 반드시 고지**해야 합니다(현재 UI 고지 여부 미확인).
- **P6. 가족 기능의 목적 외 이용 금지**: 가족 그룹 이름·별칭·관계는 가족 내 식별 목적으로만 저장합니다.

## 5. 철회·삭제·보관

### 5.1 즉시 철회 (코드 확인됨)

| 행위 | 주체 | 결과 |
|---|---|---|
| 공유 철회 `DELETE/POST revoke` | 공유 소유자 또는 받은 구성원 | `status=revoked`, `revoked_at`, `revoked_by`, 사유(`owner_revoked` / `member_consent_withdrawn`), 같은 공유 조회·사용 기록 403, 감사 로그 1건 |
| 구성원 제거 | 본인 또는 대표 | 구성원 `status=removed` + 관련 공유(받은 공유, 그 구성원이 소유한 공유) 전부 철회, 감사 로그 |
| 공유 항목·권한 축소 | 소유자 | 다음 요청부터 즉시 적용 |
| 대표 제거 | 불가 | `409 owner_cannot_be_removed` |

### 5.2 삭제 범위의 현재 빈틈 (반드시 보완)

| 빈틈 | 코드 근거 | 제안 |
|---|---|---|
| 계정 삭제(`DELETE /api/account`)가 가족 레코드를 지우지 않음 | `session.py:delete_account()`는 `sessions`·`users`·`oauth_accounts`만 삭제. `family_store`는 그대로 | 계정 삭제 시 (a) 그 principal이 대표인 그룹은 해체, (b) 구성원 레코드는 `status=removed`+`principal` 익명화, (c) 연관 공유 전부 철회·`member_principal` 삭제 **[구현 필요]** |
| 그룹 해체 API 없음 | `family.py`에 그룹 DELETE 없음 | 대표가 그룹을 해체하면 초대·공유 철회 + 구성원·감사 로그 보존기간 적용 **[구현 필요]** |
| 초대 토큰이 만료·사용 후에도 남음 | `invite` 레코드 보존, 만료 상태만 표시 | 만료 후 30일 이내 토큰 값 삭제(토큰은 비밀값) **[구현 필요]** |
| 감사 로그 보존기간 없음 | `audit` 컬렉션 삭제 코드 0건 | 보관 **1년** 제안(법정 보존·분쟁 대응 근거 확인 필요). 보존기간 후 `actor`·`detail` 최소화 **[구현 필요]** |
| 게스트 세션 만료 후 공유 잔존 | 세션은 24시간 뒤 삭제되지만 `share` 레코드·`member` 레코드는 남음 | 소유자 세션 만료 시 관련 공유 상태를 `expired`로 전환하는 배치 또는 조회 시 정리 **[구현 필요]** |
| 결제 레코드도 계정 삭제 시 잔존 | `billing_store`에 `owner_principal`·`owner_session_id`·결제·환불 기록이 남음 | 전자상거래법 시행령상 거래 기록 보존(5년 등)과 충돌 여부를 법무 검토 후, 보존이 필요하면 식별자 최소화·접근 제한 명시 |

## 6. 감사 로그

- 기록되는 행동(코드 상수): `family_created`, `family_invite_created`, `family_invite_accepted`, `family_alias_updated`, `family_member_removed`, `family_share_created`, `family_share_updated`, `family_usage_recorded`, `family_access_revoked`.
- 각 항목: `audit_id`, `family_id`, `actor`(내부 principal), `action`, `target_type`, `target_id`, `detail`(JSON — 예: scope 목록, 전후 별칭, 철회 사유, 철회된 공유 ID), `at`(KST ISO 시각).
- 조회 권한: 대표는 전체, 구성원은 `actor == 나`인 행만. 응답은 `actor`를 `actor_member_id`·`actor_label`로 바꿔 내보내고 내부 principal을 숨깁니다.
- 감사 로그는 가족 구성원이 알 수 있어야 하는 활동(초대·동의 변경·철회)을 투명하게 보여 주는 것이 목적이며, **제3자에게 제공되지 않습니다**.
- **[구현 필요]** 보존기간·삭제 API·대표 외 열람 범위(예: 철회된 공유의 상세를 수신자에게 어디까지 보여 줄지) 확정.

## 7. 미성년 보호 (초안)

현재 코드 사실:
- 서비스는 연령 정보를 수집하지 않으며, 연령 확인 절차도 없습니다.
- `/terms`·`/privacy`는 "만 14세 이상 대상, 만 14세 미만 아동의 개인정보를 의도적으로 수집하지 않음(별도 연령 확인 절차 미구현)"으로 기재.
- 가족 초대는 링크를 받은 사람이면 누구나 수락할 수 있고, 수락 시 연령 확인이 없습니다.

초안 원칙(**[구현 필요]**):
1. **초대 수락 시 연령 자기확인**: "나는 만 14세 이상입니다" 체크를 초대 수락 전에 받고, 체크 시각·문구 버전을 감사 로그에 남깁니다.
2. **만 14세 미만**은 법정대리인 동의 없는 회원가입·초대 수락을 받지 않습니다. 법정대리인 동의를 받는 경우 동의 기록(대리인 성명·관계·동의 일시·동의 문구 버전)을 별도로 보관하고 철회 절차를 제공합니다.
3. 가족 기능에서 미성년자의 정보(별칭·관계·사용 기록)는 최소 수집하며, 미성년자 수신자에게는 `read_usage` 권한 부여를 기본 금지(또는 법정대리인 동의 필수)하는 방안을 검토합니다.
4. 만 14세 미만 아동의 정보가 잘못 수집된 사실을 알게 되면 지체 없이 삭제하고 대리인에게 알립니다.
5. 법정대리인의 열람·정정·삭제 요청 창구(이메일 `zciop0115@gmail.com`)와 처리 절차를 방침에 명시합니다.

## 8. 이용자 고지문 초안 (화면용, 법무 검토 전)

**공유 만들기 전 확인**
> 가족에게 공유할 항목을 직접 골라 주세요. 업체명·상품명·만료일·남은 횟수만 공유할 수 있고, 결제 금액·카드·계좌·증빙 원문·차용 내역·요청서·계약 조항은 공유되지 않아요.
> 공유는 상대가 수락하는 즉시 열리고, 언제든 철회할 수 있어요. 철회하면 곧바로 볼 수 없지만, 이미 본 내용은 되돌릴 수 없어요.
> 공유는 내가 로그인해 있는 동안만 유지돼요. 로그아웃하거나 오래 사용하지 않으면 상대가 볼 수 없어요.

**'사용 기록 가능' 권한을 줄 때**
> 이 권한을 주면 상대가 내 이용권의 사용 횟수와 마지막 사용일을 기록할 수 있어요. 금액이나 결제 정보는 바꿀 수 없어요.

**받는 사람에게**
> ○○님이 이용권 일부를 공유했어요. 필요 없으면 '공유 거부'를 눌러 바로 철회할 수 있어요. 거부하면 더 이상 볼 수 없어요.

## 9. 법무 검토 질문 목록

1. 가족 그룹 이름·별칭·관계가 "가족 간 사적 기록"인지, 제3자 제공/위탁 규정이 적용되는지.
2. 이용권 소유자의 공유 동의만으로 수신자(특히 비계정 게스트)에게 이용 정보를 보여 주는 것이 적법한지, 수신자 고지 의무는 어디까지인지.
3. `read_usage`(타인의 이용권 사용 기록 대리 기재)의 법적 성격과 분쟁 시 책임 소재.
4. 계정 삭제 시 가족·감사·결제 기록의 삭제·보존 범위(전자상거래법 거래 기록 보존과의 충돌).
5. 감사 로그 보존기간(1년 제안)과 정보주체 열람 범위.
6. 만 14세 미만 가족 구성원의 법정대리인 동의 절차와 서비스의 "만 14세 이상" 원칙의 정합성.
7. 공유가 소유자 세션에 종속되어 세션 만료 시 자동으로 끊기는 동작을 방침·약관에 어떻게 고지할지.

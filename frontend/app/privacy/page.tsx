// 개인정보처리방침 — 로그인 없이 누구나 볼 수 있는 공개 페이지예요 (Google OAuth 프로덕션 게시용).
// 내용은 이 저장소의 main 코드(backend/app · frontend · voice_server)에서 확인한 실제 처리 흐름을 기준으로 적었어요.
// 구현되지 않았거나 운영 정책이 아직 확정되지 않은 항목은 "미구현"·"확인 필요"로 표시해요. 확인되지 않은 것을 사실처럼 쓰지 않아요.
import type { Metadata } from "next";
import Link from "next/link";
import { BackLink } from "@/components/td/back-link";
import { TdIcon } from "@/components/td/icon";

export const metadata: Metadata = {
  title: "개인정보처리방침 · 떼돈",
  description:
    "떼돈이 어떤 정보를 어떤 목적으로 수집하고, 어디로 전송하며, 언제 어떻게 파기하는지 정리한 개인정보처리방침입니다. Google API 사용자 데이터의 접근·수집·사용·저장·공유·삭제 정책을 포함합니다.",
};

const TOC = [
  ["s1", "1. 총칙"],
  ["s2", "2. 수집하는 정보"],
  ["s3", "3. 이용 목적"],
  ["s4", "4. 보유 기간과 파기"],
  ["s5", "5. 외부 전송·국외 이전"],
  ["s6", "6. Google 사용자 데이터"],
  ["s7", "7. 쿠키·세션"],
  ["s8", "8. 이용자의 권리"],
  ["s9", "9. 안전성 확보 조치"],
  ["s10", "10. 아동의 개인정보"],
  ["s11", "11. 방침의 변경"],
  ["s12", "12. 문의처"],
] as const;

const CONTACT_EMAIL = "zciop0115@gmail.com";
const GOOGLE_POLICY_URL = "https://developers.google.com/terms/api-services-user-data-policy";

export default function PrivacyPage() {
  return (
    <div className="td td-app">
      <div className="td-col">
        <header className="appbar">
          <BackLink href="/login" />
          <h1>개인정보처리방침</h1>
          <span style={{ width: 44 }} />
        </header>

        <main id="main-content" tabIndex={-1} className="body legal">
          <p className="eyebrow">떼돈 · 공개 정책 문서</p>
          <h2 className="h-xl">개인정보처리방침</h2>
          <p className="sub legal-lead">
            떼돈 팀은 이용자의 정보를 어떻게 다루는지 이 페이지에 정리해 둡니다.
          </p>

          <dl className="legal-meta">
            <div>
              <dt>운영자</dt>
              <dd>떼돈 팀</dd>
            </div>
            <div>
              <dt>시행일</dt>
              <dd>2026년 12월 23일</dd>
            </div>
            <div>
              <dt>문의</dt>
              <dd>
                <a href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>
              </dd>
            </div>
          </dl>

          <p className="legal-note">
            이 방침은 떼돈이 공개한 소스 코드와 문서에서 확인되는 실제 처리
            흐름을 기준으로 작성했습니다. 아직 구현되지 않았거나 운영 환경에서 확인되지 않은 항목은
            &ldquo;미구현&rdquo;·&ldquo;확인 필요&rdquo;로 표시했고, 운영자 이름·시행일은
            확정 전 자리표시자일 수 있습니다.
          </p>

          <nav className="legal-toc mt-20" aria-label="목차">
            <strong>목차</strong>
            <ol>
              {TOC.map(([id, label]) => (
                <li key={id}>
                  <a href={`#${id}`}>{label}</a>
                </li>
              ))}
            </ol>
          </nav>

          <section id="s1" aria-labelledby="h-s1">
            <h2 id="h-s1">1. 총칙</h2>
            <p>
              떼돈(이하 &ldquo;서비스&rdquo;)은 <strong>떼돈 팀</strong>(이하 &ldquo;운영자&rdquo;)이
              운영하는 선결제 이용권·차용금 관리 도우미입니다. 운영자는 「개인정보 보호법」 등 관련 법령을
              따르며, 이 방침으로 서비스가 어떤 개인정보를 어떤 목적으로 수집·이용·보관·파기하고 외부로
              전송하는지 알려 드립니다.
            </p>
            <ul>
              <li>서비스는 랭체인 해커톤 출품·교육 프로젝트에서 출발한 <strong>시험 운영 단계</strong>입니다.</li>
              <li>운영자는 이용자의 비밀번호를 저장하지 않습니다. 로그인은 Google 또는 카카오 OAuth로만 합니다.</li>
              <li>로그인하지 않고도 게스트로 같은 기능을 쓸 수 있으며, 이 경우 세션 쿠키로만 구분합니다.</li>
              <li>
                Google 계정의 Gmail·Calendar·Drive 데이터는 <strong>이용자가 직접 연결을 누르고 동의한
                경우에만, 읽기 전용으로</strong> 다룹니다. 자세한 내용은 <a href="#s6">6장</a>에 있습니다.
              </li>
            </ul>
          </section>

          <section id="s2" aria-labelledby="h-s2">
            <h2 id="h-s2">2. 수집하는 개인정보 항목과 수집 방법</h2>

            <h3>가. 계정 (로그인, 선택)</h3>
            <ul>
              <li>
                <strong>Google 로그인</strong>: Google 계정의 이름, 이메일 주소, 계정 식별자(<code>sub</code>).
                요청 범위는 <code>openid</code>, <code>email</code>, <code>profile</code>이며, 로그인 확인에
                쓴 Google 액세스 토큰은 저장하지 않습니다(<code>access_type=online</code>).
              </li>
              <li>
                <strong>카카오 로그인</strong>(운영 설정으로 켠 경우): 카카오 계정 식별자, 닉네임, 카카오가
                검증한 이메일. 서비스가 저장하는 값은 식별자·이메일·이름이며 프로필 사진은 저장하지 않습니다.
              </li>
              <li>
                <strong>게스트</strong>: 로그인하지 않으면 계정 대신 세션 쿠키(<code>kch_session</code>)로
                구분합니다.
              </li>
            </ul>

            <h3>나. 이용자가 직접 입력하거나 올리는 정보</h3>
            <ul>
              <li>부를 이름(최대 20자)</li>
              <li>
                <strong>이용권·계약 정보</strong>: 업체명, 사업자등록번호, 금액, 결제일·이용 기한, 결제 방식,
                이용 기록, 계약 조항
              </li>
              <li>
                <strong>차용·상환 정보</strong>: 상대방 표시(이름·관계), 금액, 약정일·기한, 이자 약정, 상환
                내역, 증빙 위치
              </li>
              <li>공지·문자: 붙여넣은 공지·문자 본문, 받은 날짜, 출처 신뢰도</li>
              <li>요청서 초안·수정본, 목표, 처리 기록, 모의 발송함, 확인한 기억</li>
              <li>대화·음성: 채팅 입력, 음성 입력의 전사 텍스트</li>
              <li>업로드 문서: 계약서·이용권 사진·PDF (1건 최대 10MB)</li>
            </ul>

            <h3>다. 자동으로 만들어지는 정보</h3>
            <ul>
              <li>
                <strong>쿠키</strong>: <code>kch_session</code>(세션), <code>kch_oauth_state</code>(OAuth
                state·PKCE verifier, 10분)
              </li>
              <li>
                <strong>접속 IP</strong>: 같은 IP에서 세션을 너무 자주 만들지 못하게 제한할 때 창(기본 10분)
                단위로 메모리에서 확인합니다.
              </li>
              <li>
                <strong>브라우저 푸시 구독 정보</strong>: 알림을 켠 경우 endpoint, 구독 키, 만료 시각,
                User-Agent
              </li>
              <li>
                <strong>기기 안 저장소</strong>(localStorage·sessionStorage): 말하기 방식·목소리 설정, 탭을
                닫으면 사라지는 대화 기록 등. 기기를 떠나지 않습니다.
              </li>
            </ul>

            <h3>라. Google 계정 연결 (선택, 별도 동의)</h3>
            <p>
              이용자가 설정에서 &ldquo;Google 계정&rdquo; 연결을 직접 누른 경우에만 다음 <strong>읽기 전용</strong>{" "}
              범위를 요청합니다. 쓰기·삭제·전송 권한은 요청하지 않습니다. 권한별 수집 항목과 사용 목적은{" "}
              <a href="#s6">6장</a>에 자세히 적었습니다.
            </p>
            <ul>
              <li><code>gmail.readonly</code> — 공지 후보 메일 읽기</li>
              <li><code>calendar.readonly</code> — 다가오는 일정 읽기</li>
              <li><code>drive.readonly</code> — 이용자가 직접 고른 PDF·이미지 파일 가져오기</li>
            </ul>

            <h3>마. 가족 이용권 공유 (가족 그룹을 만든 경우)</h3>
            <ul>
              <li>
                <strong>가족 그룹 정보</strong>: 가족 이름(최대 60자), 내 별칭(최대 30자), 관계(최대 20자),
                출생연도(선택 — 만 19세 미만인지 확인하는 데에만 사용)
              </li>
              <li>
                <strong>구성원 정보</strong>: 가족 내 역할(대표·구성원), 가입·수정·제거 시각, 미성년 여부,
                법정대리인(가족 대표)의 동의 여부와 동의 시각
              </li>
              <li>
                <strong>초대</strong>: 1회용 초대 토큰(기본 7일, 최대 30일 유효), 발급·수락 시각. 대표의 초대
                목록 화면에는 토큰 값이 표시됩니다.
              </li>
              <li>
                <strong>공유 범위</strong>: 이용권 소유자가 직접 고른 항목만 공유합니다 — 업체명·지점, 상품명,
                이용 만료일, 남은 횟수, 사용 횟수, 마지막 사용일. 결제 금액·카드·계좌·증빙 원문·차용 내역·요청서·계약
                조항은 공유할 수 없고 공유 응답에도 나가지 않습니다.
              </li>
              <li>
                <strong>공유 이력(감사 로그)</strong>: 그룹 생성·초대·수락·별칭 변경·구성원 제거·공유 생성·권한
                변경·사용 기록·철회·그룹 해체의 행위자(내부 계정 식별자 → 화면에는 구성원 ID·별칭으로 치환),
                대상, 시각, 변경 전후 내용(별칭·공유 항목·권한·철회 사유)
              </li>
              <li>
                <strong>가족 구독 연결</strong>(연결한 경우): 구독 ID, 결제자 구성원, 구성원별 이용 기록 횟수
              </li>
            </ul>

            <h3>바. 장터 거래·대화 (이용자끼리 양도·양수할 때)</h3>
            <ul>
              <li>
                <strong>매물·양수 희망</strong>: 업종, 지역(구·동까지), 시설 이름, 남은 횟수, 희망가·정가·실거래가,
                만료일, 양도 수수료, 연결한 점검 요약, 설명 문구. 설명과 짧은 칸에 연락처 같은 개인정보가 있으면
                가리거나(마스킹) 저장하지 않습니다.
              </li>
              <li>
                <strong>대략 위치</strong>(선택): 매물을 올릴 때 &ldquo;지금 시설에 있어요&rdquo;를 누른 경우 위도·경도를 소수 둘째 자리(약 1km 격자)로
                반올림해 저장합니다. 정확한 주소는 받지 않습니다.
              </li>
              <li>
                <strong>찜·알림</strong>: 찜한 매물·양수 희망 번호, 매칭 알림(업종·지역·점수)
              </li>
              <li>
                <strong>거래</strong>: 신청 문구, 수락·거절, 대화 메시지(연락처 마스킹, 가릴 수 없는 연락처 표현은
                전송 차단), 가격 협의 제안·승인, 인계 확인 내용과 메모
              </li>
              <li>
                <strong>매칭 정확도 기록</strong>: 성립한 매칭 쌍의 번호, 결정형 점수와 항목별 내역, 매칭 시각,
                이용자가 기록한 결과(관심 있음·아니오·합의). 이름·연락처·설명은 넣지 않습니다.
              </li>
              <li>
                <strong>문의·신고</strong>: 접수 번호, 분류, 제목, 내용, 처리 상태와 시각, 답변(이용자가 접수한 경우)
              </li>
            </ul>

            <h3>사. 내 위치 반경 검색</h3>
            <ul>
              <li>
                이용자가 &ldquo;내 위치로 찾기&rdquo;를 누르고 브라우저 위치 권한을 허용한 경우에만, 그 검색 요청에
                위도·경도를 함께 보내 반경 안의 매물을 골라 드립니다. 이 위치는 서버에 저장하지 않고 거리 계산에만
                씁니다.
              </li>
              <li>위치 권한을 허용하지 않아도 지역·업종으로 찾을 수 있습니다.</li>
            </ul>

            <h3>아. 알림 자동 수집 (선택, 이용자가 직접 연결한 경우)</h3>
            <p>
              이용자가 설정의 &ldquo;자동 수집&rdquo;에서 연결 토큰을 만들고, 자기 휴대폰의 단축어 등에 넣어
              문자·이메일·공유한 글을 보내도록 설정한 경우에만 받습니다. 서비스가 휴대폰이나 카카오톡에 직접
              접속해 읽지 않습니다.
            </p>
            <ul>
              <li>
                <strong>받는 정보</strong>: 보낸 사람 이름 또는 번호, 본문, 메시지 시각, 메시지 번호, 받은 통로.
                본문에는 이용자가 아닌 <strong>다른 사람이 보낸 내용</strong>이 들어 있을 수 있습니다.
              </li>
              <li>
                <strong>저장하는 정보</strong>: 돈과 관련된 내용으로 분류된 경우 보낸 사람, 주민등록번호·전화번호·
                카드번호·계좌번호·이메일을 가린 본문 일부(최대 300자), 금액·기한·업체, 시각, 사람별 기록. 보낸
                사람이 전화번호면 끝 네 자리만, 이메일이면 주소의 뒷부분만 남깁니다. 본문 원본은 저장하지
                않습니다.
              </li>
              <li>
                <strong>돈과 관련 없는 알림</strong>: 보낸 사람과 본문을 저장하지 않고 받은 시각, 받은 통로, 분류
                결과만 남깁니다(하루 한도와 중복 확인용).
              </li>
              <li>
                같은 알림과 같은 사람을 알아보도록 원래 값이 바로 보이지 않게 바꾼 값(해시)을 함께 저장합니다.
                연결 토큰도 해시로만 저장합니다.
              </li>
              <li>분류는 정해진 규칙으로 서버 안에서 하며, 이 내용을 외부 AI에 보내지 않습니다.</li>
              <li>이 기능이 상대방에게 답장하거나 돈을 보내지 않습니다.</li>
            </ul>
          </section>

          <section id="s3" aria-labelledby="h-s3">
            <h2 id="h-s3">3. 개인정보의 수집·이용 목적</h2>
            <ol>
              <li>서비스 제공: 이용권·차용 약속 등록과 관리, 일정·기한 알림, 공지 대조, 요청서 초안 작성</li>
              <li>계정 관리: OAuth 로그인 확인, 게스트 데이터의 계정 승계</li>
              <li>AI 판단 참고: 공지 분류, 계약·이용 정보 요약, 요청서 초안 작성, 음성 대화 응답</li>
              <li>안전·남용 방지: 세션 수 제한, AI·음성 호출 한도, 오류 기록</li>
              <li>알림 발송: 앱 안 알림함과 Web Push(이용자가 켠 경우)</li>
              <li>가족 이용권 공유: 가족 그룹·초대 관리, 동의한 항목만 공유, 즉시 철회, 가족 그룹 해체</li>
              <li>알림 자동 수집: 이용자가 보낸 알림에서 돈 약속·결제·환불 내용을 골라 사람별로 정리</li>
              <li>장터 거래 중개: 매물·양수 희망 등록, 매칭·알림, 두 이용자 간 신청·대화·가격 협의·인계</li>
              <li>
                결제·환불 처리(예정): 이용자가 결제·환불을 하는 경우 결제 대행사(PG)를 통한 승인·조회·취소와 웹훅
                검증. 현재는 PG 계약 전이라 실제 결제가 이뤄지지 않습니다.
              </li>
            </ol>
            <p>위 목적과 다른 용도로 개인정보를 이용하지 않으며, 목적이 바뀌면 이 방침을 갱신합니다.</p>
          </section>

          <section id="s4" aria-labelledby="h-s4">
            <h2 id="h-s4">4. 보유 기간과 파기</h2>

            <h3>가. 게스트(로그인하지 않은 이용)</h3>
            <ul>
              <li>마지막 사용 후 <strong>24시간</strong>, 한 번도 쓰지 않고 만든 뒤 <strong>10분</strong>이
                지나면 서버에서 세션 데이터를 자동 삭제합니다.</li>
              <li>설정의 &ldquo;내 데이터 모두 지우기&rdquo;를 누르면 서버에서 세션 데이터를 바로 지웁니다
                (되돌릴 수 없음).</li>
            </ul>

            <h3>나. 로그인 계정</h3>
            <ul>
              <li>로그인한 계정의 데이터는 계정에 남아 다음 로그인에도 이어집니다. 마지막 사용 후 24시간이
                지나면 로그인 토큰(세션 로그인)이 만료됩니다.</li>
              <li>로그아웃하면 로그인 토큰을 서버에서 지우며, 데이터는 계정에 남습니다.</li>
              <li>
                &ldquo;내 데이터 모두 지우기&rdquo;는 세션 데이터(이용권·약속·공지·요청서·기억·연결 토큰 문서
                포함)를 서버에서 지웁니다. 다만 <strong>계정 레코드(이메일·이름 등)와 Google 로그인 연결
                정보는 이 기능으로 지워지지 않습니다.</strong>
              </li>
              <li>
                <strong>계정 자체 삭제</strong>: 설정 &gt; 계정 &gt; &ldquo;계정 삭제&rdquo;를 누르면 서버가{" "}
                <code>DELETE /api/account</code>로 본인 소유 세션 데이터 전체, 모든 기기의 로그인 토큰,
                계정 레코드(<code>users</code>·<code>oauth_accounts</code>)를 실제로 삭제합니다. 저장된 Google
                연결 토큰이 있으면 Google 권한 철회(revoke)를 먼저 시도합니다. 로그인한 본인만 할 수 있으며
                되돌릴 수 없습니다. 자세한 내용은 <a href="#s6">6장 아</a>에 있습니다.
              </li>
              <li>
                운영 환경에서 계정 데이터의 자동 만료·보관 기간 제한은 아직 코드에 구현되어 있지 않습니다
                (확인 필요).
              </li>
            </ul>

            <h3>다. 가족·장터 데이터 보관과 계정·세션 삭제 뒤 남는 기록</h3>
            <ul>
              <li>
                <strong>가족</strong>: 가족 그룹·구성원·초대·공유 레코드는 그룹이 유지되는 동안 보관합니다. 공유는
                소유자가 로그인해 있는 동안만 열리고, 공유 철회·구성원 제거·가족 그룹 해체·계정 삭제 때 바로 닫힙니다.
                가족 감사 로그는 <strong>1년</strong>(365일) 보관한 뒤 정기 정리에서 삭제합니다. 가족 그룹을
                해체하면 공유·초대를 즉시 정리하고 별칭·관계·계정 연결을 지우며, 감사 로그의 자유 입력과 행위자도
                익명화합니다.
              </li>
              <li>
                <strong>장터</strong>: 매물·양수 희망·신청·대화·협의·인계 기록은 거래가 이뤄지는 동안 보관합니다.
                계정을 삭제하거나 세션을 지우면 내 매물·양수 희망·내 메시지를 지우고, 상대방의 거래 기록에서는 내
                식별자와 내가 남긴 문구를 뺍니다. 끝나지 않은 신청·협의는 닫히고 대화방은 차단됩니다. 매칭 정확도
                기록은 내 매물·희망이 지워질 때 함께 지웁니다.
              </li>
              <li>
                <strong>계정을 삭제하면 남는 것</strong>: 결제·환불 기록은 전자상거래법 등 거래 기록 보존 필요
                여부를 검토 중이어서 지금은 금액·상태·시각·환불 내역만 남기고, 계정 식별자·세션 ID·멱등 키·실패
                사유·환불 사유 원문을 익명 값(<code>deleted:…</code>)으로 바꿉니다. 진행 중 구독은 해지로 바꿉니다.
                문의·신고는 <strong>접수 번호·분류·처리 상태·시각</strong>만 남기고 제목·내용·신고 대상·답변·처리
                결과 원문을 지웁니다. 가족 감사 로그는 행위자와 자유 입력만 익명화해 남기고 1년 뒤 삭제합니다.
              </li>
              <li>
                <strong>계정을 삭제하거나 세션을 지우면 바로 지워지는 것</strong>: 본인 세션 데이터, 계정
                레코드(<code>users</code>·<code>oauth_accounts</code>), 로그인 토큰, 차용 확인 공유 링크와 점검
                공유 링크(<code>/api/r/토큰</code>), 차용 진행 기록(링크 주소·잔액). 공유 링크는 삭제 즉시 404가 됩니다. 게스트 세션이 만료될 때도
                같은 공유 링크 정리를 하고, 비회원 점검의 임시 보관이 끝날 때도 그 점검의 공유 링크를 함께 지웁니다.
              </li>
              <li>
                <strong>세션만 지우는 경우(&ldquo;내 데이터 모두 지우기&rdquo;)</strong>: 세션 데이터를 지우고, 장터
                정리·문의·신고 익명화·공유 링크 파기를 합니다. 계정 레코드와 가족·결제 레코드는 계정 삭제
                (<code>DELETE /api/account</code>) 때 정리됩니다.
              </li>
            </ul>

            <h3>라. 알림 자동 수집 기록</h3>
            <ul>
              <li>
                연결 토큰, 받은 알림 기록, 사람별 기록은 계정을 삭제하거나 &ldquo;내 데이터 모두 지우기&rdquo;를
                누르면 바로 지웁니다. 게스트는 로그아웃하거나 세션이 만료될 때도 지웁니다.
              </li>
              <li>
                설정에서 연결 토큰을 폐기하면 그때부터 새 알림을 받지 않습니다. 이미 받은 기록은 위와 같이
                지우거나 아래 기간이 지날 때까지 남습니다.
              </li>
              <li>
                받은 알림 기록과 폐기한 연결 토큰은 <strong>90일</strong>, 사람별 기록은 마지막으로 바뀐 뒤{" "}
                <strong>1년</strong>이 지나면 정기 정리에서 삭제합니다. 계속 쓰는 사람별 기록은 1년이 지난 항목만
                삭제하고 잔액·기한 같은 합계는 남깁니다.
              </li>
            </ul>

            <h3>마. 업로드한 문서</h3>
            <ul>
              <li>원본 파일은 저장하지 않습니다. OCR(문자인식) 결과 원문과 초안은 개인정보를 가린(마스킹)
                형태로만 저장합니다.</li>
              <li>
                마스킹 대상: 주민등록번호, 휴대전화번호, 카드번호, 이메일, 계좌번호. 사업자등록번호는
                개인정보가 아니므로 가리지 않습니다.
              </li>
            </ul>

            <h3>바. 파기 방법</h3>
            <ul>
              <li>
                데이터베이스(Postgres) 또는 메모리 저장소에서 해당 기록을 삭제합니다. 세션을 지우면 그 세션에
                속한 문서가 함께 지워지도록(ON DELETE CASCADE) 되어 있습니다.
              </li>
              <li>
                계정 자체 삭제(<code>DELETE /api/account</code>)는 본인 소유 세션 데이터 전체(이용권·사건·문서·
                요청서·증빙·기록·기억·연결 토큰 문서 포함)와 로그인 토큰·계정 레코드(<code>users</code>·{" "}
                <code>oauth_accounts</code>)를 함께 지웁니다. 문의처로 요청하시면 운영자가 같은 절차로
                처리합니다.
              </li>
            </ul>

            <h3>사. 데이터베이스 백업</h3>
            <ul>
              <li>
                <strong>현재 시점(2026년 12월 22일) 기준으로 운영 데이터베이스(Postgres)의 자동 백업·스냅샷은
                아직 구축되어 있지 않습니다.</strong> 운영 데이터베이스는 AWS 서울 리전(<code>ap-northeast-2</code>)에서
                운영하며, 현재 별도의 백업 사본을 보관하지 않습니다.
              </li>
              <li>
                <strong>향후 계획</strong>: 자동 스냅샷과 백업으로부터의 복구 절차를 도입할 예정입니다. 도입 시
                백업의 보관 기간·암호화·삭제(파기) 절차를 이 방침에 반영하겠습니다.
              </li>
              <li>
                현재는 백업 사본이 없으므로, 삭제한 데이터는 복구할 수 없습니다. 백업을 도입한 뒤에도 삭제한
                데이터가 백업 보존 기간이 지나면 함께 파기되도록 설계할 계획입니다.
              </li>
            </ul>
          </section>

          <section id="s5" aria-labelledby="h-s5">
            <h2 id="h-s5">5. 외부 서비스로의 전송(처리 위탁·국외 이전)</h2>
            <p>
              서비스는 아래 서비스를 이용하며, 해당 정보는 아래 범위에서 국외(또는 외부)로 전송됩니다. 표에
              적은 것은 모두 <strong>코드에서 확인되는 것</strong>만 정리했습니다.
            </p>
            <div className="legal-table-wrap">
              <table>
                <caption>외부 전송 현황 (2026년 12월 23일 현재 코드 기준)</caption>
                <thead>
                  <tr>
                    <th scope="col">받는 곳</th>
                    <th scope="col">국가</th>
                    <th scope="col">시기</th>
                    <th scope="col">전송·처리 내용</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th scope="row">OpenAI</th>
                    <td>미국</td>
                    <td>
                      <code>OPENAI_API_KEY</code>가 설정된 경우
                    </td>
                    <td>
                      AI 모델 호출(채팅·구조화 출력·임베딩·음성). 공지 원문, 계약·이용·차용 정보 일부, 대화·음성
                      전사 텍스트, 요청서 작성 입력, 임베딩용 텍스트. OpenAI Vision을 쓰고 이용자가 업로드 화면에서
                      외부 전송에 동의한 경우에만 <strong>원본 이미지</strong> 전송. OpenAI 음성 API를 쓰는 설정인
                      경우 <strong>음성 원본</strong> 전송.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">LangSmith</th>
                    <td>미국</td>
                    <td>
                      <code>LANGSMITH_TRACING=true</code>와 <code>LANGSMITH_API_KEY</code>가 설정된 경우(기본 꺼짐)
                    </td>
                    <td>
                      LangChain·LangGraph 실행 추적. 모델 호출의 입력·출력과 도구 조회 결과가 트레이스로 기록되어
                      이용자 입력·계약·공지 발췌가 포함될 수 있습니다. 추적 메타데이터에는 식별자·버전·개수만 넣도록
                      작성했지만, LangChain 자동 추적은 프롬프트와 결과를 함께 보냅니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">Google</th>
                    <td>미국</td>
                    <td>Google 로그인·계정 연결·사용 시</td>
                    <td>
                      OAuth 로그인(이메일·이름), Gmail·Calendar·Drive 읽기 전용 API 조회, 연결 해제 시 토큰
                      철회(revoke)
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">Vercel</th>
                    <td>미국</td>
                    <td>항상(프런트 호스팅)</td>
                    <td>화면 제공, <code>/api</code> 요청 중계</td>
                  </tr>
                  <tr>
                    <th scope="row">AWS</th>
                    <td>대한민국 (서울 리전, <code>ap-northeast-2</code>)</td>
                    <td>운영 백엔드·DB (12/22 기준 배포 준비 중)</td>
                    <td>
                      서버 실행, Postgres 저장소. 운영 배포는 <strong>AWS 서울 리전(<code>ap-northeast-2</code>)</strong>을
                      사용합니다. 이전 Render 설정 파일은 이력 보존용입니다. 운영 DB의 자동 백업·스냅샷은 아직
                      구축되어 있지 않습니다(<a href="#s4">4장 바</a>).
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">Web Push 서비스</th>
                    <td>브라우저에 따라 다름</td>
                    <td>푸시 알림을 켠 경우</td>
                    <td>알림 제목·본문 전달(브라우저 제조사·브라우저가 정한 푸시 서비스: Google, Apple, Mozilla 등)</td>
                  </tr>
                  <tr>
                    <th scope="row">자체 음성 서버(voice_server)</th>
                    <td>운영자 운영 서버</td>
                    <td>운영자가 별도로 띄운 경우</td>
                    <td>
                      음성 파일 전사(STT: faster-whisper, Silero VAD)와 합성(TTS: MeloTTS, OpenVoice V2). 운영자가
                      직접 운영하는 서버이며, 상용 외부 음성 API로 자동 전환하지 않습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">브라우저 음성(Web Speech API)</th>
                    <td>브라우저·OS에 따라 다름</td>
                    <td>이용자가 &ldquo;브라우저 음성&rdquo;을 쓰는 경우</td>
                    <td>
                      음성 인식은 브라우저·운영체제가 제공하는 인식 서비스로 음성이 전송될 수 있습니다(완전한
                      오프라인이 아님). 말하기(speechSynthesis)는 기기에 설치된 목소리를 씁니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">국세청 사업자등록 상태조회(공공데이터포털)</th>
                    <td>대한민국</td>
                    <td>사업자 상태 조회를 쓰는 경우</td>
                    <td>사업자등록번호</td>
                  </tr>
                  <tr>
                    <th scope="row">법제처 국가법령정보센터(law.go.kr)</th>
                    <td>대한민국</td>
                    <td>근거 법령 조회를 쓰는 경우</td>
                    <td>검색어(법령명)</td>
                  </tr>
                  <tr>
                    <th scope="row">Kakao 로컬 장소 검색</th>
                    <td>대한민국</td>
                    <td>장소를 찾는 경우</td>
                    <td>검색어</td>
                  </tr>
                  <tr>
                    <th scope="row">토스페이먼츠 (결제 대행, 예정)</th>
                    <td>대한민국</td>
                    <td>
                      <strong>PG 계약 후 실제 결제·환불 시 (현재 미연결)</strong>
                    </td>
                    <td>
                      결제창 승인·조회·취소에 필요한 결제 정보(주문번호, 결제 키, 결제 금액, 상태), 웹훅 서명
                      검증에 필요한 웹훅 본문과 서명 헤더. 코드에는 어댑터만 있고 계약·키·실제 호출은 아직 없습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">포트원 (결제 대행, 예정)</th>
                    <td>대한민국</td>
                    <td>
                      <strong>PG 계약 후 실제 결제·환불 시 (현재 미연결)</strong>
                    </td>
                    <td>
                      결제 조회·취소에 필요한 결제 정보(결제 ID, 금액, 상태), 웹훅 서명 검증에 필요한 웹훅 본문과
                      서명 헤더. 코드에는 어댑터만 있고 계약·키·실제 호출은 아직 없습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">이용자가 직접 등록한 MCP 서버</th>
                    <td>이용자가 지정</td>
                    <td>이용자가 등록한 경우</td>
                    <td>도구 호출에 필요한 인자</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <h3>하지 않는 전송</h3>
            <ul>
              <li>
                원격 음성 서버가 실패해도 유료 OpenAI 음성 API로 자동 전환하지 않습니다(자체 로컬 → 브라우저 TTS
                → 글 순서).
              </li>
              <li>카카오톡 대화·은행 계좌에 대한 자동 연동은 하지 않습니다.</li>
              <li>광고·분석 도구에 이용자 정보를 넘기지 않습니다.</li>
            </ul>
          </section>

          <section id="s6" aria-labelledby="h-s6">
            <h2 id="h-s6">6. Google 사용자 데이터의 접근·수집·사용·저장·공유·삭제</h2>

            <h3>가. Google API Services User Data Policy 및 Limited Use 준수</h3>
            <p>
              떼돈의 Google API 사용은{" "}
              <a href={GOOGLE_POLICY_URL} target="_blank" rel="noopener noreferrer">
                Google API Services User Data Policy
              </a>
              를 따르며, 여기의 <strong>Limited Use</strong> 요구사항을 준수합니다.
            </p>
            <p lang="en">
              떼돈&rsquo;s use and transfer to any other app of information received from Google APIs will
              adhere to the{" "}
              <a href={GOOGLE_POLICY_URL} target="_blank" rel="noopener noreferrer">
                Google API Services User Data Policy
              </a>
              , including the <strong>Limited Use</strong> requirements.
            </p>
            <p>
              (국문) 떼돈이 Google API에서 받은 정보를 다른 앱으로 사용·전송하는 경우, Google API Services
              User Data Policy와 그 안의 Limited Use 요구사항을 따릅니다.
            </p>

            <h3>나. 접근 (Access) — 언제, 어떻게 허용받는가</h3>
            <ul>
              <li>
                이용자가 설정 &gt; 연결 &gt; &ldquo;Google 계정&rdquo; 연결을 <strong>직접 누른 경우에만</strong>{" "}
                Google 동의 화면으로 이동합니다. 서비스가 임의로 연결하거나 동의를 대신 받지 않습니다.
              </li>
              <li>
                로그인만 할 때 요청하는 범위는 <code>openid</code>, <code>email</code>, <code>profile</code>
                이며, Gmail·Calendar·Drive 권한은 로그인과 <strong>별도</strong>로 요청합니다.
              </li>
              <li>
                연결 요청은 <code>access_type=offline</code>·<code>prompt=consent</code>·{" "}
                <code>include_granted_scopes=true</code>로 하며, 기능별 증분 동의(<code>gmail</code>·{" "}
                <code>calendar</code>·<code>drive</code> 중 하나만)를 지원합니다. state와 PKCE(S256)로 요청을
                검증합니다.
              </li>
              <li>
                요청하는 범위는 모두 <strong>읽기 전용</strong>(<code>.readonly</code>)입니다. 메일 발송·삭제,
                일정 추가·수정, 파일 업로드·삭제 권한은 요청하지 않으며, 코드에도 그러한 호출이 없습니다.
              </li>
            </ul>

            <h3>다. 권한(scope)별 수집 항목과 사용 목적</h3>
            <div className="legal-table-wrap">
              <table>
                <caption>Google 권한별 사용 내역 (2026년 12월 23일 현재 코드 기준)</caption>
                <thead>
                  <tr>
                    <th scope="col">권한(scope)</th>
                    <th scope="col">읽는 데이터</th>
                    <th scope="col">사용 목적과 범위</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th scope="row">
                      <code>openid</code>, <code>email</code>, <code>profile</code>
                      <br />
                      (로그인)
                    </th>
                    <td>Google 계정 식별자(<code>sub</code>), 검증된 이메일 주소, 이름</td>
                    <td>
                      계정 생성·로그인 확인, 화면에 로그인한 이름·이메일 표시. 계정은 (제공자, <code>sub</code>)
                      조합으로만 찾고 이메일로 다른 계정과 합치지 않습니다. 로그인 토큰은 저장하지 않습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">
                      <code>gmail.readonly</code>
                    </th>
                    <td>
                      메일 목록과 최근 메일 최대 20건의 본문·제목·보낸이·받은 시각·인증 결과
                      (<code>Authentication-Results</code>)
                    </td>
                    <td>
                      이용자가 Gmail 동기화를 실행할 때, 운영 종료·환불·양도·이용 중단 등 공지 후보로 보이는 메일만
                      골라 해당 이용권과 대조하고 공지 분류·판단 파이프라인에 넣습니다. 공지가 아닌 메일은 저장하지
                      않고 &ldquo;해당 없음&rdquo;으로 셉니다. 같은 메일을 다시 동기화해도 중복 처리하지 않도록 처리한
                      메일 ID·제목·보낸이·연결된 사건 ID만 기록합니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">
                      <code>calendar.readonly</code>
                    </th>
                    <td>
                      기본 캘린더의 향후 일정(최대 50건, 기본 14일·최대 365일 범위)의 제목·시작·종료·종일
                      여부·설명·장소
                    </td>
                    <td>
                      다가오는 일정을 이용권 만료일·차용 상환 기한과 함께 화면에 보여 주기 위해서만 읽습니다.
                      읽은 일정을 서버 데이터베이스에 따로 저장하지 않습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">
                      <code>drive.readonly</code>
                    </th>
                    <td>
                      내 Drive의 휴지통이 아닌 파일 목록(최대 20개: 이름·MIME 형식·수정 시각·크기)과,
                      이용자가 직접 고른 파일 1개의 내용(최대 10MB, PDF·이미지만)
                    </td>
                    <td>
                      이용자가 고른 계약서·이용권 파일을 이용권 인식 초안으로 가져옵니다. 원본 파일은 저장하지
                      않고, 개인정보를 가린 마스킹 텍스트와 확인용 초안만 저장합니다. Drive 가져오기는 외부
                      Vision(OpenAI) OCR을 거부하도록 막혀 있어, Drive 파일이 외부 AI로 전송되지 않습니다.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <h3>라. 사용 (Use)</h3>
            <ul>
              <li>
                Google 사용자 데이터는 이용자가 요청한 기능(공지 메일 대조, 일정 표시, 이용자가 고른 Drive 파일
                가져오기, Google 계정 로그인)을 제공하는 목적으로만 사용합니다.
              </li>
              <li>
                Google 사용자 데이터를 광고 목적으로 사용하지 않으며, 제3자에게 판매·양도하지 않습니다.
              </li>
              <li>
                사람이 읽는 것을 포함해 위 목적 밖의 다른 목적으로 사용하지 않습니다. 다만 공지 분류·판단과
                요청서 작성이라는 <strong>이용자가 요청한 서비스 기능</strong>을 위해 아래 바 항목처럼 외부 처리에
                전달될 수 있습니다.
              </li>
            </ul>

            <h3>마. 저장 (Storage)</h3>
            <ul>
              <li>
                <strong>연결 토큰</strong>: 액세스 토큰과 리프레시 토큰을 HMAC-SHA256 기반 스트림 암호화와 인증
                태그로 암호화해 해당 이용자 세션의 저장소(Postgres 또는 메모리)에 저장합니다. 운영에서는 OAuth
                비밀과 다른 32바이트 이상의 <code>CONNECTOR_TOKEN_KEY</code>가 없으면 저장·복호화를
                거부합니다. 화면·응답·로그에는 마스킹값(<code>ya29…9f2c</code>)만 남기며 원문 토큰을 남기지
                않습니다.
              </li>
              <li>
                <strong>Gmail에서 만든 결과</strong>: 공지 후보로 인정된 메일의 본문(공지), 연결된 사건·판단·요청서
                초안, 처리한 메일의 ID·제목·보낸이·연결 ID가 해당 세션에 저장됩니다.
              </li>
              <li>
                <strong>Calendar</strong>: 요청 시점에 읽어 화면에 돌려주며 서버에 저장하지 않습니다.
              </li>
              <li>
                <strong>Drive</strong>: 원본 파일은 저장하지 않습니다. 마스킹된 텍스트·초안만 세션에 저장합니다.
              </li>
              <li>
                저장 위치: 운영은 Postgres(<code>DATABASE_URL</code>), 개발·시연은 메모리 저장소입니다. 세션을
                지우면 그 세션의 문서(토큰 문서 포함)가 함께 삭제됩니다(ON DELETE CASCADE).
              </li>
            </ul>

            <h3>바. 공유·전송과 AI 모델 학습 이용 여부 (Sharing &amp; Training)</h3>
            <ul>
              <li>
                <strong>Google 사용자 데이터를 AI 모델 학습·파인튜닝 목적으로 저장하거나 전송하지 않습니다.</strong>{" "}
                서비스 코드에는 학습용 데이터셋을 만들거나 학습용으로 전송하는 기능이 없습니다.
              </li>
              <li>
                다만 이용자가 요청한 기능을 처리하기 위해 아래처럼 <strong>처리 목적</strong>으로 외부 서비스에
                전달될 수 있습니다.
                <ul>
                  <li>
                    <strong>OpenAI (미국)</strong>: Gmail 동기화로 공지 후보가 되면 그 메일 본문이 공지 분류·판단을
                    위해 OpenAI 모델(<code>OPENAI_API_KEY</code> 설정 시)로 전송될 수 있습니다. 요청서 작성·대화
                    등 다른 AI 호출에는 저장된 공지·계약 정보 일부가 포함될 수 있습니다.
                  </li>
                  <li>
                    <strong>LangSmith (미국)</strong>: <code>LANGSMITH_TRACING=true</code>와{" "}
                    <code>LANGSMITH_API_KEY</code>가 설정된 경우(기본 꺼짐)에만 LangChain 실행 트레이스로 모델
                    입력·출력과 도구 조회 결과가 전송되어, 그 안에 Google에서 만든 공지·계약 정보가 포함될 수
                    있습니다.
                  </li>
                  <li>
                    <strong>호스팅 사업자</strong>: Vercel(프런트)과 AWS(운영 백엔드·DB, 서울 리전{" "}
                    <code>ap-northeast-2</code>, 준비 중)가 서비스 운영을 위해 데이터를 처리합니다.
                  </li>
                  <li>
                    Calendar 일정과 Drive 파일 내용은 위 AI·LangSmith 경로로 전송되지 않습니다(Drive 가져오기는
                    외부 OCR을 거부).
                  </li>
                </ul>
              </li>
              <li>
                그 밖의 목적으로 Google 사용자 데이터를 제3자에게 공유·판매·양도하지 않습니다.
              </li>
            </ul>

            <h3>사. 보관 기간 (Retention)</h3>
            <ul>
              <li>
                연결 토큰은 이용자가 연결을 유지하는 동안 보관합니다. 액세스 토큰이 만료되면 리프레시 토큰으로
                갱신하며, 갱신에 실패하면 토큰을 지우지 않고 &ldquo;다시 연결 필요&rdquo; 상태로 표시합니다.
              </li>
              <li>
                Gmail·Drive에서 만든 공지·초안·마스킹 텍스트는 해당 세션 데이터와 같은 기간 동안 보관합니다.
                게스트 세션은 마지막 사용 후 24시간, 계정 세션은 계정에 남으며, 계정을 삭제하면 함께
                삭제됩니다.
              </li>
              <li>Calendar 일정은 보관하지 않습니다.</li>
              <li>
                운영 데이터베이스(AWS 서울 리전 <code>ap-northeast-2</code>)의 자동 백업·스냅샷은 현재
                구축되어 있지 않습니다(<a href="#s4">4장 바</a>).
              </li>
            </ul>

            <h3>아. 삭제·동의 철회 (Deletion &amp; Revocation) — 구현 여부 포함</h3>
            <div className="legal-table-wrap">
              <table>
                <caption>Google 데이터 삭제·철회 방법과 현재 구현 상태</caption>
                <thead>
                  <tr>
                    <th scope="col">하려는 일</th>
                    <th scope="col">방법</th>
                    <th scope="col">실제로 일어나는 일</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th scope="row">Google 연결 해제·동의 철회</th>
                    <td>
                      설정 &gt; 연결 &gt; Google 계정 &gt; <strong>&ldquo;연결 끊기&rdquo;</strong> (구현됨)
                    </td>
                    <td>
                      Google 토큰 철회 엔드포인트(<code>oauth2.googleapis.com/revoke</code>)를 먼저 호출하고, 성공
                      여부와 관계없이 서버의 저장 토큰을 삭제합니다. 이미 저장된 공지는 남아 있으므로 함께 지우려면
                      &ldquo;내 데이터 모두 지우기&rdquo;를 사용해야 합니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">서버 데이터 전체 삭제</th>
                    <td>
                      설정 &gt; 계정 &gt; <strong>&ldquo;내 데이터 모두 지우기&rdquo;</strong> (구현됨)
                    </td>
                    <td>
                      <code>DELETE /api/session</code>으로 세션 데이터(연결 토큰 문서·공지·초안·기억 등)를
                      삭제합니다. 다만 이 경로는 Google 쪽 권한 철회(revoke)를 호출하지 않으며, 계정 레코드
                      (<code>users</code>·<code>oauth_accounts</code>: 이메일·이름·Google <code>sub</code>)도
                      지우지 않습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">계정 자체 삭제</th>
                    <td>
                      설정 &gt; 계정 &gt; <strong>&ldquo;계정 삭제&rdquo;</strong> (구현됨)
                    </td>
                    <td>
                      <code>DELETE /api/account</code>. 로그인한 본인 계정만 삭제할 수 있습니다(게스트는 대상이
                      아닙니다). 저장된 Google 연결 토큰이 있으면 Google 토큰 철회(<code>oauth2.googleapis.com/revoke</code>)를
                      먼저 시도하고, 성공 여부와 관계없이 서버에서 계정 레코드(<code>users</code>·{" "}
                      <code>oauth_accounts</code>: 이메일·이름·Google <code>sub</code>), 모든 기기의 로그인 토큰,
                      본인 소유 세션 데이터 전체(이용권·약속·공지·사건·요청서·증빙·기록·기억·문서·연결 토큰
                      문서)를 삭제하고 쿠키를 지웁니다. 되돌릴 수 없습니다.
                    </td>
                  </tr>
                  <tr>
                    <th scope="row">Google 계정에서 직접 철회</th>
                    <td>
                      Google 계정 &gt; 보안 &gt; 서드파티 앱 및 서비스에서 떼돈 연결 해제 (Google 제공 기능)
                    </td>
                    <td>
                      Google이 토큰을 무효화합니다. 이후 서비스는 &ldquo;다시 연결 필요&rdquo;로 표시하며, 저장된
                      토큰은 이용자가 &ldquo;연결 끊기&rdquo;를 누르거나 데이터·계정을 삭제할 때 삭제됩니다.
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="legal-note">
              <strong>정직하게 안내</strong>: 로그인용 Google 액세스 토큰은 저장하지 않으므로({" "}
              <code>access_type=online</code>) 따로 철회할 로그인 토큰은 없습니다. 저장해 둔 Google 연결
              토큰은 &ldquo;연결 끊기&rdquo; 또는 &ldquo;계정 삭제&rdquo;가 Google 권한 철회(revoke)를 먼저
              시도하고, 철회 결과와 무관하게 서버 저장 토큰을 삭제합니다. 다만 &ldquo;내 데이터 모두
              지우기&rdquo;는 Google 권한 철회를 자동으로 호출하지 않으므로, 계정 레코드와 권한까지 완전히
              정리하려면 <strong>&ldquo;계정 삭제&rdquo;</strong>를 사용해 주세요.
            </p>
          </section>

          <section id="s7" aria-labelledby="h-s7">
            <h2 id="h-s7">7. 쿠키·세션 등 접속 정보</h2>
            <ul>
              <li>
                <code>kch_session</code>: 로그인 시에는 무작위 로그인 토큰, 게스트일 때는 세션 ID.{" "}
                <code>HttpOnly</code>, <code>SameSite=Lax</code>(설정으로 변경), <code>Secure</code>(운영
                https에서 필수), <code>Path=/</code>, <code>Max-Age</code> 없음(브라우저를 닫으면 사라짐). 서버에는
                로그인 토큰을 SHA-256 해시로만 저장합니다.
              </li>
              <li>
                <code>kch_oauth_state</code>: OAuth state와 PKCE verifier를 <code>state.verifier</code> 형태로
                10분(600초) 보관. <code>HttpOnly</code>.
              </li>
              <li>
                세션 만료: 마지막 사용 후 24시간이 지나면 서버에서 게스트 세션을 삭제하고 로그인 토큰을
                만료시킵니다. 한 번도 쓰지 않은 게스트 세션은 생성 10분 뒤 지웁니다.
              </li>
              <li>광고·분석용 제3자 쿠키는 쓰지 않습니다.</li>
              <li>
                기기 저장소: localStorage(음성 설정, 첫 만남 표시), sessionStorage(탭 대화 기록{" "}
                <code>td.chat.v1</code> 등 — 탭을 닫으면 삭제). 기기 안에서만 쓰고 서버로 따로 보내지 않습니다.
              </li>
            </ul>
          </section>

          <section id="s8" aria-labelledby="h-s8">
            <h2 id="h-s8">8. 이용자의 권리와 행사 방법</h2>
            <ol>
              <li>
                <strong>열람·확인</strong>: 설정 &gt; 기억하는 것(<Link href="/memory">/memory</Link>)에서 저장된
                기억을 확인하고, 각 화면에서 등록한 정보를 볼 수 있습니다.
              </li>
              <li>
                <strong>정정</strong>: 화면에서 이름·이용권·차용 정보를 직접 고칠 수 있습니다(수정 이력이 남습니다).
              </li>
              <li>
                <strong>삭제</strong>
                <ul>
                  <li>세션 데이터 전체: 설정 &gt; 계정 &gt; &ldquo;내 데이터 모두 지우기&rdquo;</li>
                  <li>기억 하나: <Link href="/memory">/memory</Link>에서 삭제</li>
                  <li>
                    Google 연결: 설정 &gt; 연결 &gt; Google 계정 &ldquo;연결 끊기&rdquo;(Google 권한 철회 + 서버
                    토큰 삭제)
                  </li>
                  <li>푸시 구독: 설정의 알림 설정에서 해제</li>
                  <li>계정 자체 삭제: 설정 &gt; 계정 &gt; &ldquo;계정 삭제&rdquo; (구현됨, 로그인한 본인만, 되돌릴 수 없음)</li>
                </ul>
              </li>
              <li>
                <strong>Google 권한 직접 철회</strong>: Google 계정 &gt; 보안 &gt; 서드파티 앱 및 서비스에서
                떼돈 연결을 해제할 수 있습니다.
              </li>
              <li>
                <strong>가족·장터 거래 정리</strong>: 가족 공유는 소유자 또는 받은 구성원이 바로 철회할 수 있고,
                가족 대표는 가족 화면에서 &ldquo;가족 그룹 해체&rdquo;로 계정을 유지한 채 그룹·공유·초대를 정리할 수
                있습니다. 장터 거래는 계정·세션을 지우면 위 4장 다처럼 정리됩니다.
              </li>
              <li>
                <strong>동의 철회·문의</strong>: 아래 문의처로 요청해 주세요. 계정 삭제는 앱 안에서 직접 할 수
                있으며, 그 밖의 열람·정정·삭제 요청은 문의처에서 처리합니다.
              </li>
            </ol>
          </section>

          <section id="s9" aria-labelledby="h-s9">
            <h2 id="h-s9">9. 개인정보의 안전성 확보 조치</h2>
            <ul>
              <li>
                데이터베이스는 AWS 서울 리전(<code>ap-northeast-2</code>)에서 운영하고, 전송 구간은 https를
                씁니다.
              </li>
              <li>
                연결 토큰(액세스·리프레시)은 HMAC-SHA256 기반 스트림 암호화와 인증 태그로 암호화해 저장하며,
                운영에서는 OAuth 비밀과 다른 32바이트 이상의 <code>CONNECTOR_TOKEN_KEY</code>가 없으면
                저장·복호화를 거부합니다. 화면·응답에는 마스킹값(<code>ya29…9f2c</code>)만 표시합니다.
              </li>
              <li>OAuth 로그인·연결은 state와 PKCE(S256)를 확인합니다.</li>
              <li>
                운영(https)에서는 <code>Secure</code> 쿠키를 필수로 하고, CORS는 정확한 출처만 허용합니다.
              </li>
              <li>
                세션 생성 횟수 제한, AI·음성 호출 한도, 업로드 크기 제한(10MB), OCR 하루·월 호출 한도를 둡니다.
              </li>
              <li>로그에는 토큰·음성 본문을 남기지 않습니다(음성 서버는 요청마다 요청 ID만 남깁니다).</li>
            </ul>
            <p className="legal-note">
              <strong>확인 필요·미구현</strong>: 운영 환경의 접근 통제, 암호화 키 관리, 침해 사고 대응 절차는 아직
              문서로 확정되지 않았습니다. 운영 데이터베이스(Postgres, AWS 서울 리전{" "}
              <code>ap-northeast-2</code>)의 자동 백업·스냅샷은 현재(2026년 12월 22일) 구축되어 있지 않으며,
              향후 자동 스냅샷과 복구 절차를 도입할 계획입니다(<a href="#s4">4장 바</a>).
            </p>
          </section>

          <section id="s10" aria-labelledby="h-s10">
            <h2 id="h-s10">10. 아동의 개인정보</h2>
            <p>
              서비스는 만 14세 이상 이용자를 대상으로 하며, 만 14세 미만 아동의 개인정보를 의도적으로 수집하지
              않습니다. 다만 이를 위한 별도 연령 확인 절차는 아직 구현되어 있지 않습니다(확인 필요).
            </p>
            <p>
              가족 기능에서는 구성원의 출생연도로 만 19세 미만 여부를 확인해 <strong>미성년</strong>으로 표시할 수
              있습니다. 미성년 구성원은 가족 대표가 될 수 없고, 이용권 공유는 법정대리인(가족 대표)이 동의를
              체크한 <strong>읽기 전용</strong>만 열 수 있습니다. 다만 동의한 사람이 실제 법정대리인인지 확인하는
              절차는 아직 구현되어 있지 않습니다(확인 필요).
            </p>
          </section>

          <section id="s11" aria-labelledby="h-s11">
            <h2 id="h-s11">11. 방침의 변경</h2>
            <p>
              이 방침이 바뀌면 시행일 전에 이 페이지에 게시합니다. 중요한 변경은 서비스 화면에서 알리는 것을
              원칙으로 하나, 별도 개별 고지 기능은 아직 구현되어 있지 않습니다(확인 필요).
            </p>
          </section>

          <section id="s12" aria-labelledby="h-s12">
            <h2 id="h-s12">12. 문의처</h2>
            <ul>
              <li>운영자: 떼돈 팀</li>
              <li>
                문의 이메일: <a href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>
              </li>
              <li>시행일: 2026년 12월 23일</li>
            </ul>
          </section>

          <nav className="legal-links" aria-label="관련 문서">
            <Link className="link" href="/terms">
              서비스 이용약관 보기 <TdIcon name="right" />
            </Link>
            <Link className="link" href="/login">
              로그인 화면으로 <TdIcon name="right" />
            </Link>
          </nav>
          <p className="legal-foot">
            떼돈 팀 · 이 문서는 공개 코드 기준으로 작성된 초안이며, 운영자명·시행일은 확정 전
            자리표시자일 수 있습니다.
          </p>
        </main>
      </div>
    </div>
  );
}

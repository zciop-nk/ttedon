// 약속 등록: 종류 → 사진/직접. 이용권 직접 입력(POST /api/passes), 사진·문서 인식(intake → 확인 후 저장),
// 빌려준 돈, 받은 소식, 말로 등록하기(/register/talk) 모두 같은 등록 API로 저장해요.
import Link from "next/link";
import { ProductShell } from "@/components/product-shell";
import { Band, Lead, RowLink } from "@/components/td/flow";
import { TdIcon } from "@/components/td/icon";
import { SCENE } from "@/components/td/ui";

export default function Register() {
  return <ProductShell current="/passes" back="/passes" title="약속 등록">
    <Lead face={SCENE.speak} title={<>계약서 한 장이면<br />시작할 수 있어요.</>}>등록하면 기한과 소식을 떼돈이 챙겨요.</Lead>
    <h2 className="lbl-s">이용권 · 회원권</h2>
    <Link className="btn pri" href="/register/upload"><TdIcon name="camera" />사진 찍기 · 파일 선택</Link>
    <Link className="btn sec mt-8" href="/register/pass">직접 입력하기</Link>
    <Link className="btn sec mt-8" href="/register/talk"><TdIcon name="mic" />말로 등록하기</Link>
    <p className="help mt-8">계약서, 영수증, 결제 문자 캡처를 읽을 수 있어요. 원본 파일은 서버에 남기지 않아요.</p>
    <h2 className="lbl-s">다른 약속</h2>
    <RowLink href="/loans/new" title="빌려준 돈" sub="누구에게, 얼마를, 언제까지" />
    <RowLink href="/notices/new" title="가게에서 받은 소식" sub="등록한 이용권과 맞춰 봐요" />
    <Band label="아직 결제 전">
      <RowLink href="/register/pass?before=1" title="아직 결제 전이에요" sub="계약하기 전에 가게에 물어볼 질문을 챙겨 드려요" />
    </Band>
  </ProductShell>;
}

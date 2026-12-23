// 떼돈이 할 수 있는 일. 되는 일과 하지 않는 일을 나눠 적어요. 줄마다 바로 할 수 있는 화면으로 이어져요.
import { ProductShell } from "@/components/product-shell";
import { Lead, RowLink } from "@/components/td/flow";
import { SCENE } from "@/components/td/ui";

const CAN: { title: string; items: [string, string, string][] }[] = [
  { title: "기억하기", items: [["계약서 읽고 등록하기", "사진이나 PDF에서 읽은 내용을 원문과 나란히 봐요", "/register/upload"], ["말로 등록하기", "“친구 B한테 100만 원 빌려줬어”", "/register/talk"]] },
  { title: "알아차리기", items: [["받은 소식 맞춰 보기", "가게 문자나 공지가 내 약속에 영향을 주는지 봐요", "/notices/new"], ["날짜 챙기기", "청구일, 만료일, 갚기로 한 날을 미리 알려요", "/refunds"]] },
  { title: "준비하기", items: [["요청서 쓰기", "근거를 찾아 카드사와 센터에 낼 글을 준비해요", "/results"], ["끝까지 챙기기", "답장과 일부 입금까지 이어서 확인해요", "/goals"]] },
];
export default function Guide() {
  return <ProductShell current="/guide" back="/" title="떼돈이 할 수 있는 일">
    <Lead face={SCENE.ready} title={<>말만 해요.<br />제가 챙길게요.</>}>약속을 하나만 알려 주면 시작할 수 있어요.</Lead>
    {CAN.map((g) => <section key={g.title}><h2 className="lbl-s">{g.title}</h2>{g.items.map(([t, s, h]) => <RowLink key={t} href={h} title={t} sub={s} />)}</section>)}
    <h2 className="lbl-s">떼돈이 하지 않는 일</h2>
    <ul className="plain"><li>돈을 보내거나 결제하지 않아요.</li><li>카드사나 가게에 직접 보내지 않아요. 준비한 글은 직접 내 주세요.</li><li>받을 수 있는 금액이나 법적 결론을 확정하지 않아요.</li><li>메신저 대화와 은행 계좌를 들여다보지 않아요.</li></ul>
  </ProductShell>;
}

import Link from "next/link";
import PassCalculator from "./pass-calculator";

export const metadata = {
  title: "PT·필라테스 잔여 횟수와 만료 전 소진 계산기 | 떼돈",
  description: "가입 없이 횟수권의 남은 가치와 만료일까지 필요한 주당 이용 횟수를 계산해 보세요.",
};

export default function PassPage() {
  return (
    <main className="mx-auto max-w-lg px-5 py-8">
      <Link className="link" href="/check">← 비회원 안심 점검</Link>
      <h1 className="mt-6 text-2xl font-bold">내 이용권, 만료 전에 다 쓸 수 있을까?</h1>
      <p className="mt-3 mb-5">PT와 필라테스처럼 회당 가격이 같은 횟수권용이에요. 기간권이나 다른 상품을 묶은 계약은 따로 확인해 주세요.</p>
      <PassCalculator />
    </main>
  );
}

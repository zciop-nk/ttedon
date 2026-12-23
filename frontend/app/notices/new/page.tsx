// 받은 소식 전달하기 (v1.5 N1 → 공지 붙여넣기). 기존 NoticeForm(POST /api/notices)을 그대로 써요.
import { NoticeForm } from "@/components/notice-form";
import { ProductShell } from "@/components/product-shell";
import { Lead } from "@/components/td/flow";

export default async function NewNotice({ searchParams }: { searchParams: Promise<{ pass?: string }> }) {
  const { pass } = await searchParams;
  return <ProductShell current="/notices" back="/notices" title="받은 소식 넣기">
    <Lead title="받은 공지를 그대로 붙여 넣어 주세요.">내 이용권과 맞춰 보고 할 일이 있으면 알려 드려요.</Lead>
    <div className="sj"><NoticeForm passId={pass} /></div>
  </ProductShell>;
}

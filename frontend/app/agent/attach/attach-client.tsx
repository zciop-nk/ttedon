"use client";
/**
 * /agent/attach — 떼돈 대화의 '+' 첨부 시트 (UI02-04, v4.1).
 * 대화에 파일을 바로 붙이는 대신, 내용을 먼저 확인하는 등록·공지·음성 화면으로 보낸다.
 * (대화 API에는 파일 첨부 기능이 없어 여기서 가짜 업로드를 만들지 않는다.)
 */
import Link from "next/link";
import { ProductShell } from "@/components/product-shell";
import { Guard } from "@/components/td/ui";
import { TdIcon } from "@/components/td/icon";
import { Sticker } from "@/components/td/v41";

const OPTIONS = [
  {
    href: "/register/upload",
    icon: "camera",
    title: "사진으로 등록",
    sub: "이용권·계약서 사진을 읽어서 항목을 확인해요",
  },
  {
    href: "/notices/new",
    icon: "file",
    title: "계약서·공지 올리기",
    sub: "가게가 보낸 문자나 공지를 이용권과 대조해요",
  },
  {
    href: "/agent",
    icon: "mic",
    title: "말로 말하기",
    sub: "대화 화면에서 마이크를 눌러 말하면 글로 바꿔 보여 줘요",
  },
  {
    href: "/register/talk",
    icon: "msg",
    title: "대화로 등록",
    sub: "떼돈에게 말해서 새 약속을 등록해요",
  },
] as const;

export function AttachClient() {
  return (
    <ProductShell current="/agent" back="/agent" title="첨부하기">
      <div className="v2-row" style={{ marginTop: 4 }}>
        <Sticker tone="lime">무엇을 보낼까요?</Sticker>
      </div>
      <p className="p mt-8">사진·계약서·말 중에서 고르면, 내용을 확인한 뒤 저장하는 화면으로 이어 드려요.</p>

      <div className="mt-16">
        {OPTIONS.map((o) => (
          <Link key={o.href} className="v41-attach-link" href={o.href}>
            <span className="ico" aria-hidden="true"><TdIcon name={o.icon} /></span>
            <span className="t">
              <b>{o.title}</b>
              <span>{o.sub}</span>
            </span>
            <TdIcon name="right" />
          </Link>
        ))}
      </div>

      <div className="mt-16">
        <Guard icon="shield">첨부한 파일은 대화 기록에 남지 않아요. 등록·확인 화면에서 읽은 내용을 먼저 보고 저장해요.</Guard>
      </div>
      <p className="cap mt-12">대화에 파일을 바로 보내는 기능은 아직 없어요. 사진·문서는 각 화면에서 확인한 뒤 저장해요.</p>
    </ProductShell>
  );
}

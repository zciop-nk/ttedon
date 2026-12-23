// v4.1 문서형 에디토리얼(영수증·공유 확인서) 안쪽 행과 종이 밖 캐릭터 안내.
// 종이(P) 안에는 스티커를 붙이지 않고, 캐릭터는 종이 밖 안내에만 한 번 쓴다.
import type { ReactNode } from "react";
import { Face } from "./ui";

export function DocRow({ k, v, small }: { k: ReactNode; v: ReactNode; small?: ReactNode }) {
  return <div className="v41-doc-row">
    <span className="k">{k}</span>
    <span className="v">{v}{small && <small>{small}</small>}</span>
  </div>;
}

export function DocNote({ face, children }: { face: string; children: ReactNode }) {
  return <div className="v41-doc-note">
    <Face k={face} />
    <p>{children}</p>
  </div>;
}

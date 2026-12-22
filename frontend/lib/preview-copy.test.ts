import assert from "node:assert/strict";
import { test } from "node:test";
import { PREVIEW_HELP, PREVIEW_NOTICE, PREVIEW_STICKERS, PREVIEW_TITLE } from "./preview-copy.ts";
import { BANNED_WORDS } from "./copy.ts";

// UI-06 G2b 상대 화면 미리보기: 동결 기대 화면 이름과 실제 전달 주장 금지.
test("상대 화면 미리보기 제목과 시연용 안내", () => {
  assert.equal(PREVIEW_TITLE, "상대 화면 미리보기");
  assert.match(PREVIEW_NOTICE, /실제로 상대방에게 전달되지 않아요/);
  for (const claim of ["실제로 보냈", "전달했어요", "발송했어요", "발송 완료", "전송 완료"]) {
    assert.equal(`${PREVIEW_NOTICE} ${PREVIEW_HELP}`.includes(claim), false, claim);
  }
  for (const word of BANNED_WORDS) {
    assert.equal(`${PREVIEW_TITLE} ${PREVIEW_NOTICE} ${PREVIEW_HELP}`.includes(word), false, word);
    for (const sticker of PREVIEW_STICKERS) assert.equal(sticker.includes(word), false, `${word}/${sticker}`);
  }
});

test("상대가 고를 스티커 선택지가 있다", () => {
  assert.ok(PREVIEW_STICKERS.length >= 3);
  assert.equal(new Set(PREVIEW_STICKERS).size, PREVIEW_STICKERS.length);
});

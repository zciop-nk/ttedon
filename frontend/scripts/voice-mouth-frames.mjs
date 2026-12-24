// 말할 때 쓰는 입 모양 그림을 기존 떼돈 원화에서 만든다. 새로 그리지 않고, 원화에 있는 입을 옮겨 붙인다.
// 결과: public/characters/mouth/{E04,E13,E03}-{0,1,2}.webp (0 다문 입 · 1 반쯤 · 2 크게)
// 실행: node scripts/voice-mouth-frames.mjs
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import sharp from "sharp";

const DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "public", "characters");
const OUT = path.join(DIR, "mouth");
const SIZE = 256;

const raw = async (k) => (await sharp(path.join(DIR, `${k}.webp`)).ensureAlpha().raw().toBuffer());

/** 원화에서 입만 떼어 온다. 초록 천이 아닌 점(어두운 선·붉은 입)만 남긴다. */
async function mouth(k, box, w, h) {
  const src = await raw(k);
  const [x0, y0, x1, y1] = box;
  const bw = x1 - x0, bh = y1 - y0;
  const px = Buffer.alloc(bw * bh * 4);
  for (let y = 0; y < bh; y++) for (let x = 0; x < bw; x++) {
    const i = ((y + y0) * SIZE + x + x0) * 4, o = (y * bw + x) * 4;
    const [r, g, b] = [src[i], src[i + 1], src[i + 2]];
    const green = g - r; // 천은 g가 r보다 뚜렷이 크다
    const dark = Math.max(0, Math.min(1, (95 - g) / 40));
    const red = Math.max(0, Math.min(1, (18 - green) / 18));
    px[o] = r; px[o + 1] = g; px[o + 2] = b; px[o + 3] = Math.round(255 * Math.max(dark, red));
  }
  return sharp(px, { raw: { width: bw, height: bh, channels: 4 } }).resize(w, h, { fit: "fill", kernel: "lanczos3" }).png().toBuffer();
}

/** 바탕 그림의 입 자리를 옆의 천 무늬로 덮는다(가장자리는 흐리게 섞는다). */
async function erase(k, box, dx) {
  const src = await raw(k);
  const out = Buffer.from(src);
  const [x0, y0, x1, y1] = box, f = 7;
  for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
    const edge = Math.min(x - x0, x1 - 1 - x, y - y0, y1 - 1 - y);
    const a = Math.min(1, (edge + 1) / f);
    const i = (y * SIZE + x) * 4, j = (y * SIZE + x + dx) * 4;
    for (let c = 0; c < 3; c++) out[i + c] = Math.round(src[i + c] * (1 - a) + src[j + c] * a);
  }
  return out;
}

const save = (buf, layers, name) => sharp(buf, { raw: { width: SIZE, height: SIZE, channels: 4 } })
  .composite(layers).webp({ quality: 88, alphaQuality: 90 }).toFile(path.join(OUT, name));
const at = (input, w, h, cx, top) => ({ input, left: Math.round(cx - w / 2), top });

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const SMILE = ["E04", [115, 120, 148, 137]], OPEN = ["E23", [116, 110, 151, 149]];
  const ROUND = ["E06", [110, 127, 130, 148]], WIDE = ["E03", [122, 109, 166, 151]];
  // 기본 표정
  const e4 = await erase("E04", [114, 122, 149, 139], -30);
  await save(await raw("E04"), [], "E04-0.webp");
  await save(e4, [at(await mouth(...OPEN, 24, 16), 24, 16, 131.5, 121)], "E04-1.webp");
  await save(e4, [at(await mouth(...OPEN, 27, 27), 27, 27, 131.5, 119)], "E04-2.webp");
  // 걱정·위로·주의
  const e13 = await erase("E13", [127, 126, 159, 145], -30);
  await save(await raw("E13"), [], "E13-0.webp");
  await save(e13, [at(await mouth(...ROUND, 17, 15), 17, 15, 143, 128)], "E13-1.webp");
  await save(e13, [at(await mouth(...ROUND, 21, 23), 21, 23, 143, 126)], "E13-2.webp");
  // 기쁨·반가움
  const e3 = await erase("E03", [121, 109, 167, 153], -43);
  await save(e3, [at(await mouth(...SMILE, 38, 19), 38, 19, 144, 119)], "E03-0.webp");
  await save(e3, [at(await mouth(...WIDE, 38, 24), 38, 24, 144, 115)], "E03-1.webp");
  await save(await raw("E03"), [], "E03-2.webp");
})();

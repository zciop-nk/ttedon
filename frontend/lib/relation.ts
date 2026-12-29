// 카톡 글이나 상대 이름에 있는 호칭으로 관계를 추천해요. 추천일 뿐이고, 저장은 사용자가 누를 때만 해요.
export type RelationValue = "family" | "acquaintance";
export type RelationGuess = { word: string; choices: RelationValue[] };

// 가족으로 볼 만한 호칭
const FAMILY = "시어머니|시아버지|외할머니|외할아버지|할머니|할아버지|어머니|아버지|엄마|아빠|장모님|장인어른|이모|고모|외삼촌|삼촌|사촌|남편|아내|와이프|(?:친|사촌)\\s?(?:언니|오빠|누나|형|동생)";
// 가족이 아닌 사이에서도 흔히 쓰는 호칭 → 가족인지 지인인지 물어봐요
const EITHER = "언니|오빠|누나|형|동생";
// "엄마가 아파서"처럼 다른 사람 얘기를 줄이려고, 부르는 말이거나 "언니한테"처럼 상대로 나온 말만 봐요.
const END = "(?=(?:님|야|아)?(?:$|[\\s,.!?~…ㅋㅎㅠㅜ\\]):]|한테|에게|께))";
const find = (words: string, text: string) => text.match(new RegExp(`(?<![가-힣])(?:${words})${END}`, "m"))?.[0] ?? null;

export function guessRelation(text: string): RelationGuess | null {
  const either = find(EITHER, text.replace(new RegExp(`(?:친|사촌)\\s?(?:${EITHER})`, "g"), " "));
  if (either) return { word: either, choices: ["family", "acquaintance"] };
  const family = find(FAMILY, text);
  return family ? { word: family, choices: ["family"] } : null;
}

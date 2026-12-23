import assert from "node:assert/strict";
import { test } from "node:test";
import { checkFileProblem, questionRows, questionsText, readNote } from "./check-input.ts";
import { createV2Api, describeV2Error, V2ApiError, type CheckView } from "./v2-api.ts";

const raw = {
  check_id: "chk-1",
  source: "upload",
  summary: { overall: "red", headline: "", caution_count: 1, red_count: 1, amber_count: 0, green_count: 0, confirmed_count: 1, estimated_count: 1 },
  items: [
    { id: "penalty", label: "위약금·해지", level: "red", locked: false, headline: "h", summary: "s", evidence: [{ clause_id: "c1", title: "", quote: "위약금 30%" }] },
    { id: "transfer", label: "양도 제한", level: "amber", locked: true, evidence: [] },
  ],
  questions: [
    { id: "q_penalty", question: "위약금이 얼마인가요?", why: "30%로 적혀 있어요", related_item_id: "penalty" },
    { id: "q_transfer", question: "양도할 수 있나요?", why: "잠금 해제 후 확인할 수 있어요", related_item_id: "transfer" },
    { id: "broken" },
  ],
  ocr: { status: "text_layer" },
};

function api(body: unknown, status = 201) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetch = async (url: string, init: RequestInit = {}) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(body), { status });
  };
  return { calls, client: createV2Api({ baseUrl: "http://backend.test", fetch }) };
}

test("파일 점검은 multipart로 보내고, 동의하지 않으면 consent_external을 싣지 않는다", async () => {
  const { calls, client } = api(raw);
  const file = new File(["x"], "contract.pdf", { type: "application/pdf" });
  await client.analyzeCheckFile(file, { mask_pii: false });
  await client.analyzeCheckFile(file, { consentExternal: true });
  const [first, second] = calls.map((c) => c.init.body as FormData);
  assert.equal(calls[0].url, "http://backend.test/api/check/analyze");
  assert.equal((calls[0].init.headers as Record<string, string>)["Content-Type"], undefined);
  assert.equal((first.get("file") as File).name, "contract.pdf");
  assert.equal(first.get("mask_pii"), "false");
  assert.equal(first.has("consent_external"), false);
  assert.equal(second.get("mask_pii"), "true");
  assert.equal(second.get("consent_external"), "true");
});

test("질문은 점검 항목의 문장과 이어지고, 잠긴 항목에는 이유와 문장이 없다", async () => {
  const view: CheckView = await api(raw).client.getCheck("chk-1");
  const rows = questionRows(view);
  assert.deepEqual(rows, [
    { id: "q_penalty", question: "위약금이 얼마인가요?", why: "30%로 적혀 있어요", quote: "위약금 30%", locked: false },
    { id: "q_transfer", question: "양도할 수 있나요?", why: "", quote: "", locked: true },
  ]);
  assert.equal(questionsText(rows), "계약하기 전에 확인하고 싶어요.\n1. 위약금이 얼마인가요?\n2. 양도할 수 있나요?");
});

test("질문이 없는 옛 응답도 열린다", async () => {
  const view = await api({ ...raw, questions: undefined }).client.getCheck("chk-1");
  assert.deepEqual(questionRows(view), []);
});

test("보낼 수 없는 파일은 이유를 알려 준다", () => {
  assert.match(checkFileProblem(null), /골라/);
  assert.match(checkFileProblem({ name: "a.hwp", size: 10 }), /PDF만/);
  assert.match(checkFileProblem({ name: "a.pdf", size: 0 }), /빈 파일/);
  assert.match(checkFileProblem({ name: "a.jpg", size: 10 * 1024 * 1024 + 1 }), /10MB/);
  assert.equal(checkFileProblem({ name: "계약서.PDF", size: 10 }), "");
});

test("읽은 방식을 사실대로 말하고, 못 읽은 쪽을 알려 준다", () => {
  assert.equal(readNote({ source: "text", ocr: {} }), "");
  assert.match(readNote({ source: "upload", ocr: { status: "recognized", external: true } }), /외부 AI/);
  assert.doesNotMatch(readNote({ source: "upload", ocr: { status: "recognized" } }), /외부 AI/);
  assert.match(
    readNote({ source: "upload", ocr: { status: "text_layer", warnings: ["2, 3쪽은 스캔 이미지라 글자를 읽지 못했어요."] } }),
    /2, 3쪽은 읽지 못해서/,
  );
});

test("파일 오류는 서버가 준 이유를 그대로 보여 준다", () => {
  const info = describeV2Error(new V2ApiError(422, "no_text", "더 선명한 문서로 다시 시도해 주세요"));
  assert.equal(info.title, "이 파일은 점검하지 못했어요");
  assert.equal(info.detail, "더 선명한 문서로 다시 시도해 주세요");
});

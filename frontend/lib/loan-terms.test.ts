import assert from "node:assert/strict";
import { test } from "node:test";
import { buildTermsPatch, draftError, draftFromLoan, type LoanTermsLike } from "./loan-terms.ts";

const loan: LoanTermsLike = {
  principal: 1_000_000,
  due_on: "2027-01-25",
  interest: { kind: "none_explicit", annual_rate_pct: null, basis_ref: "메신저 무이자 약속" },
  installment_count: null,
  terms_version: 2,
};

test("저장한 약정을 폼 초안으로 옮긴다", () => {
  assert.deepEqual(draftFromLoan(loan), {
    principal: "1000000",
    dueOn: "2027-01-25",
    interestKind: "none_explicit",
    rate: "",
    basis: "메신저 무이자 약속",
    installmentCount: "",
  });
});

test("바뀐 조건만 expected_terms_version과 함께 보낸다", () => {
  const d = { ...draftFromLoan(loan), principal: "1,200,000", dueOn: "2027-02-10" };
  const { patch, error } = buildTermsPatch(loan, d);
  assert.equal(error, "");
  assert.deepEqual(patch, {
    expected_terms_version: 2,
    principal: 1_200_000,
    due_on: "2027-02-10",
  });
});

test("이자 약정으로 바꾸면 이율·근거를 함께 보낸다", () => {
  const d = { ...draftFromLoan(loan), interestKind: "agreed" as const, rate: "5", basis: "12/20 카톡 연 5%", installmentCount: "4" };
  const { patch, error } = buildTermsPatch(loan, d);
  assert.equal(error, "");
  assert.deepEqual(patch, {
    expected_terms_version: 2,
    installment_count: 4,
    interest_kind: "agreed",
    interest_basis: "12/20 카톡 연 5%",
    annual_rate_pct: 5,
  });
});

test("바뀐 게 없으면 보내지 않는다", () => {
  const { patch, error } = buildTermsPatch(loan, draftFromLoan(loan));
  assert.equal(patch, null);
  assert.equal(error, "바뀐 조건이 없어요.");
});

test("잘못된 입력은 보내기 전에 막는다", () => {
  const base = draftFromLoan(loan);
  assert.match(draftError({ ...base, principal: "0" }), /1원 이상/);
  assert.match(draftError({ ...base, dueOn: "" }), /날/);
  assert.match(draftError({ ...base, interestKind: "agreed", rate: "25", basis: "근거" }), /20%/);
  assert.match(draftError({ ...base, interestKind: "agreed", rate: "5", basis: "" }), /근거/);
  assert.match(draftError({ ...base, basis: "  " }), /무이자/);
  assert.match(draftError({ ...base, installmentCount: "1" }), /2~120/);
  assert.match(draftError({ ...base, installmentCount: "12.5" }), /2~120/);
  assert.equal(buildTermsPatch(loan, { ...base, installmentCount: "1" }).patch, null);
});

test("분할 상환을 비우면 null로 지운다", () => {
  const withPlan = { ...loan, installment_count: 4 };
  const { patch } = buildTermsPatch(withPlan, { ...draftFromLoan(withPlan), installmentCount: "" });
  assert.deepEqual(patch, { expected_terms_version: 2, installment_count: null });
});

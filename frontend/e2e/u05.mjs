// Run against local Next.js and FastAPI with isolated demo data only.
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
import assert from "node:assert/strict";
const UI = process.env.UI_URL || "http://127.0.0.1:13106";
const API = process.env.API_URL || "http://127.0.0.1:18106";
for (const url of [UI, API]) assert.match(url, /^http:\/\/(localhost|127\.0\.0\.1):\d+$/);
const button = (p, name) => p.getByRole("button", {name, exact: true}).first();
// ?view=drafts 주소로 바로 열면 이미 요청서 화면이에요
const drafts = async p => p.url().includes("view=drafts") ? undefined : p.getByRole("button", {name: /^요청서 \d+건 검토하기/}).click();
const review = p => button(p, "내용 확인했어요").click();
const approve = p => button(p, "승인하고 모의 저장").click();
const read = async (p, path) => {
  const r = await p.request.get(API + "/api/" + path);
  assert.equal(r.status(), 200, path);
  return r.json();
};
const box = async (p,n) => assert.equal((await read(p,"outbox")).length,n);
const capture = async (p, name) => {
  if (process.env.U05_SHOTS) await p.screenshot({path:process.env.U05_SHOTS+"/"+name+".png",fullPage:true});
};
const events = new Set();
async function start(browser, mobile=false) {
  const ctx = await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1360,height:900}});
  ctx.setDefaultTimeout(18000);
  const p = await ctx.newPage();
  p.on("response",r=>{if(r.url().endsWith("/stream") && r.status()===200) events.add(r.url())});
  p.on("pageerror",e=>console.error("page error",e.message));
  await p.goto(UI);
  await p.getByRole("link",{name:/받은 소식 넣기/}).click();
  return p;
}
async function submit(p, who, decision, correction) {
  if(correction){
    await p.locator("summary").filter({hasText:"정정 공지"}).click();
    await p.getByRole("textbox",{name:/정정 공지 원문/}).fill(correction);
  }else{
    await p.locator('button[aria-haspopup="listbox"]').first().click();
    await p.getByRole("option",{name:new RegExp("사용자 "+who)}).click();
    await button(p,"가상 공지로 해 보기").click();
  }
  {
    // 출처를 고르기 전에는 전달할 수 없어요
    await p.locator('button[aria-haspopup="listbox"]').last().click();
    await p.getByRole("option",{name:/센터/}).first().click();
  }
  const result=p.waitForResponse(r=>r.url()===API+"/api/notices"&&r.request().method()==="POST");
  await button(p,correction?"정정 공지 확인하기":"내 이용권과 맞춰 보기").click();
  const resp=await result;
  assert.equal(resp.status(),202);
  const {case_id}=await resp.json();
  await p.waitForURL("**/cases/"+case_id);
  await p.getByText(/떼돈이 준비한 것|왜 알리지 않았나요\?|왜 보류했나요\?/).first().waitFor();
  const c=await read(p,"cases/"+case_id);
  const ds=await read(p,"cases/"+case_id+"/drafts");
  console.log(who,case_id,c.decision,c.reasons,ds.map(d=>[d.route,d.citations.length,d.missing_info]));
  assert.equal(c.decision,decision);
  assert.equal(c.pass_id,"pass-"+who.toLowerCase());
  if(decision!=="ACTION") assert.equal(ds.length,0);
  await capture(p,(correction?"correction":who)+"-"+decision);
  return {c,ds};
}
async function run(browser){
  const p=await start(browser,true);
  const {c,ds}=await submit(p,"A","ACTION");
  assert.deepEqual(ds.map(d=>d.route).sort(),["business","card_company"]);
  assert.ok(ds.every(d=>d.citations.length>0));
  console.log("unique citations",new Set(ds.flatMap(d=>d.citations.map(t=>t.citation_id))).size);
  assert.match(await p.locator("body").innerText(),/1,920,000원/);
  assert.match(await p.locator("body").innerText(),/1,600,000원/);
  await box(p,0);
  await drafts(p);
  const wrongPass=await p.request.post(API+"/api/notices",{
    data:{pass_id:"pass-b",body:"정정합니다.",corrects_notice_id:c.notice_id}
  });
  assert.equal(wrongPass.status(),404);
  const beforeEdit=await p.context().newPage();
  await beforeEdit.goto(p.url());
  await drafts(beforeEdit);
  await review(beforeEdit);
  await button(p,"본문 수정").click();
  const field=p.getByRole("textbox",{name:/요청서 본문 수정/});
  await field.fill(await field.inputValue()+"\n확인 부탁드립니다.");
  await button(p,"새 버전 저장").click();
  await p.getByText(/새 버전으로 저장했어요/).first().waitFor();
  const superseded=beforeEdit.waitForResponse(r=>r.url().endsWith("/approve")&&r.request().method()==="POST");
  await approve(beforeEdit);
  const obsolete=await superseded;
  assert.equal(obsolete.status(),409);
  assert.ok((await obsolete.json()).new_draft_id);
  await beforeEdit.locator(".product-draft-body").filter({hasText:"확인 부탁드립니다."}).first().waitFor();
  await beforeEdit.close();
  await box(p,0);
  console.log("cross-pass correction 404, pre-edit approval 409, updated body visible, outbox 0");
  const other=await p.context().newPage();
  await other.goto(p.url());
  await drafts(other);
  await Promise.all([review(p),review(other)]);
  await box(p,0);
  await Promise.all([p,other].map(async t=>{
    const response=t.waitForResponse(r=>r.url().endsWith("/approve")&&r.request().method()==="POST");
    await approve(t);
    assert.equal((await response).status(),200);
  }));
  await box(p,1);
  await p.getByRole("link",{name:"처리 기록 보기"}).first().click();
  await p.getByRole("tab",{name:/모의 보낸 편지함/}).click();
  await p.getByText("모의 보낸 편지함에 저장됨",{exact:true}).first().waitFor();
  await capture(p,"outbox");
  console.log("S06 edited and approved from two tabs, outbox 1");
  await p.goto(UI+"/notices/new");
  const dup=await submit(p,"A","SILENT");
  assert.ok(dup.c.reasons.includes("duplicate_notice"));
  await box(p,1);
  const b=await start(browser);
  const second=await submit(b,"B","ACTION");
  assert.deepEqual(second.ds.map(d=>d.route),["business"]);
  assert.equal((await b.request.get(API+"/api/cases/"+c.case_id)).status(),404);
  await drafts(b);
  await button(b,"이 요청서 거절하기").click();
  await b.getByText(/요청서를 거절했어요/).first().waitFor();
  await box(b,0);
  await b.goto(UI+"/notices/new");
  await submit(b,"B","SILENT");
  await box(b,0);
  console.log("S07 rejected, replay silent, outbox 0 and cross-session 404");
  const cp=await start(browser,true);
  const third=await submit(cp,"C","ACTION");
  assert.ok(!third.ds.some(d=>d.route==="card_company"));
  const dp=await start(browser);
  await submit(dp,"D","SILENT");
  const xp=await start(browser,true);
  await submit(xp,"X","HOLD");
  await box(xp,0);
  for(const [txt,decision] of [["정정: B스튜디오가 회원권을 승계합니다. 남은 횟수는 그대로 이용 가능합니다.","ACTION"],["연남점은 폐업하지 않습니다. 정상 운영합니다.","HOLD"]]){
    const old=await start(browser);
    const first=await submit(old,"A","ACTION");
    const fresh=await old.context().newPage();
    await fresh.goto(old.url());
    await drafts(old);
    await review(old);
    const next=await submit(fresh,"A",decision,txt);
    assert.equal(next.c.supersedes_case_id,first.c.case_id);
    const stale=old.waitForResponse(r=>r.url().endsWith("/approve")&&r.request().method()==="POST");
    await approve(old);
    assert.equal((await stale).status(),409);
    await box(old,0);
    await button(old,"최신 사건 확인하기").waitFor();
    await capture(old,"stale");
    console.log("S03 stale 409, outbox 0",decision);
    assert.equal(await old.getByRole("button",{name:"내용 확인했어요",disabled:false}).count(),0);
    await button(old,"최신 사건 확인하기").click();
    await old.waitForURL("**/cases/"+next.c.case_id);
  }
  await drafts(cp);
  await review(cp);
  assert.ok((await cp.request.delete(API+"/api/session")).ok());
  await approve(cp);
  await cp.getByRole("heading",{name:"세션이 끝났어요"}).waitFor();
  assert.equal(await cp.getByRole("button",{name:/승인하고/}).count(),0);
  assert.ok(events.size>0);
  console.log("PASS: session expiry and SSE",events.size);
}
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM||undefined});
  try{await run(browser)}catch(e){
    for(const ctx of browser.contexts().slice(-1))for(const page of ctx.pages()){
      console.error(page.url(),(await page.locator("body").innerText()).slice(0,650));
    }
    throw e;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

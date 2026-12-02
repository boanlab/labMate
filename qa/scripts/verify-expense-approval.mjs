// 연구비 집행 — 기본(결재 끔)과 결재 켬 두 방식 모두 검증하고, 검증 후 기본값으로 되돌린다
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE, PW, login, j } from "./personas.mjs";
import { clickBtn } from "./helpers.mjs";
import fs from "node:fs";
const b = await newBrowser();
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const ADMIN = { email: process.env.LM_ADMIN_EMAIL, pw: process.env.LM_ADMIN_PW };

// 검증용 과제·예산을 직접 만든다 — 기존 데이터(특정 날짜의 과제·재료비 예산)에 기대면 환경마다 결과가 달랐다
const kd = (d) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
const TODAY = kd(0);
const HD = { Authorization: `Bearer ${(await login(P.deleg.email, PW)).access}` };
const STAMP = Date.now().toString(36);
const proj = (await j(`${BASE}/api/projects/projects`, { method: "POST", headers: HD, body: JSON.stringify({
  kind: "grant", code: `EA-${STAMP}`, name: "집행 결재 검증", start: kd(-30), end: kd(300), meta: { year_start: kd(-30), year_end: kd(300) } }) })).body;
let budgetOk = false;
for (let k = 0; k < 15 && !budgetOk; k++) {          // 연차 구간은 이벤트로 funds 에 생긴다 — 잠시 기다린다
  await new Promise((r) => setTimeout(r, 1000));
  budgetOk = (await j(`${BASE}/api/funds/budgets/set`, { method: "POST", headers: HD, body: JSON.stringify({ project_id: proj.id, category: "재료비", allocated: 5000000, reason: "검증" }) })).ok;
}
chk(!!proj?.id && budgetOk, "검증용 과제·재료비 예산 준비", JSON.stringify({ id: proj?.id, budgetOk }));

const setApproval = async (on) => {
  const s = await newPage(b, { w: 1280, h: 800 });
  await uiLogin(s.page, ADMIN.email, ADMIN.pw);
  const st = await s.page.evaluate(async (v) => {
    const r = await fetch("/api/funds/config/expense_approval", {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-LM-Client": "web" },
      body: JSON.stringify({ value: v }),
    });
    return r.status;
  }, on);
  await s.ctx.close();
  return st;
};
// 서버 상태를 기다린다 — 상신·승인은 화면 갱신과 서비스 간 이벤트(결재 → 집행)를 거쳐 늦게 반영될 수 있다
const statusOf = async (tag) => ((await j(`${BASE}/api/funds/expenses`, { headers: HD })).body || []).find((e) => (e.title || "").includes(tag))?.status || "(없음)";
const waitStatus = async (tag, want, ms = 12000) => {
  let st = await statusOf(tag);
  for (let t = 0; t < ms && st !== want; t += 500) { await new Promise((r) => setTimeout(r, 500)); st = await statusOf(tag); }
  return st;
};
const budgetSpent = (page) => page.evaluate(async (pid) => {
  const r = await fetch(`/api/funds/budgets?project_id=${pid}`, { headers: { "X-LM-Client": "web" } });
  return (await r.json()).filter((b) => b.category === "재료비" && b.project_id === pid).reduce((a, b) => a + b.spent, 0);
}, proj.id);
const addExpense = async (page, title, amount) => {
  await page.locator('[data-testid="exp-add-open"]').click(); await settle(page, 800);
  await page.locator('[data-testid="e-date"]').fill(TODAY);
  await page.locator('[data-testid="e-project"]').selectOption(proj.id);
  const cat = page.locator('[data-testid="e-category"]');
  await cat.selectOption({ label: (await cat.locator("option").allTextContents()).find((o) => /재료비/.test(o)) });
  await page.locator('[data-testid="e-title"]').fill(title);
  await page.locator('[data-testid="e-amount"]').fill(String(amount));
  await clickBtn(page, "등록"); await settle(page, 1600);
};

// 앞선 실행이 중간에 멈춰 결재가 켜진 채 남았을 수 있다 — 기본값(끔)에서 시작하고, 끝나면(실패해도) 끈다
await setApproval(false);
try {
// ── A) 기본값(결재 끔) — 등록 즉시 확정 + 예산 즉시 차감
{
  const TAG = "EX" + Date.now().toString().slice(-5);
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.deleg.email);
  await page.goto(BASE + "/expenses"); await settle(page, 1500);
  chk(await page.locator("table thead th", { hasText: "상태" }).count() === 0, "기본(결재 끔): 상태 컬럼 없음");
  const before = await budgetSpent(page);
  await addExpense(page, `${TAG} 기본 집행`, 300000);
  const after = await budgetSpent(page);
  chk(after === before + 300000, "기본(결재 끔): 등록 즉시 예산 차감", `${before} → ${after}`);
  const noSubmit = await page.locator('[data-testid^="e-submit-"]').count();
  chk(noSubmit === 0, "기본(결재 끔): 상신 버튼 없음");
  await shot(page, "ea-default-off");
  await ctx.close();
}

// ── B) 결재 켬 — 작성중 → 상신 → 승인 시 차감
chk(await setApproval(true) === 200, "관리자가 집행 결재를 켤 수 있음");
{
  const TAG = "EA" + Date.now().toString().slice(-5);
  const { ctx, page, errors } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.deleg.email);
  await page.goto(BASE + "/expenses"); await settle(page, 1600);
  const spent0 = await budgetSpent(page);
  await addExpense(page, `${TAG} 결재 집행`, 500000);
  const row = () => page.locator("table tbody tr", { hasText: TAG }).first();
  const status = async () => (await row().locator('[data-testid^="e-status-"]').innerText().catch(() => "(없음)")).trim();
  chk(await status() === "작성중", "결재 켬: 등록 직후 작성중", await status());
  chk(await budgetSpent(page) === spent0, "결재 켬: 작성중은 예산 미차감");

  await row().locator('[data-testid^="e-submit-"]').click(); await settle(page, 1100);
  chk(/증빙/.test(await page.evaluate(() => document.querySelector(".form-err")?.innerText || "")), "결재 켬: 증빙 없이 상신 차단");

  fs.writeFileSync("/tmp/ea-receipt.txt", "영수증 검증 파일\n");
  await row().locator('[data-testid^="e-edit-"]').click(); await settle(page, 900);
  await page.locator('[data-testid="e-files"]').setInputFiles("/tmp/ea-receipt.txt"); await settle(page, 1500);
  await clickBtn(page, "저장").catch(async () => { await clickBtn(page, "등록"); });
  await settle(page, 1600);
  await row().locator('[data-testid^="e-submit-"]').click(); await settle(page, 1800);
  const st1 = await waitStatus(TAG, "상신");
  chk(st1 === "상신", "결재 켬: 증빙 첨부 후 상신", st1);
  chk(await budgetSpent(page) === spent0, "결재 켬: 상신 단계도 미차감");
  await ctx.close();

  const s2 = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(s2.page, P.prof.email);
  await s2.page.goto(BASE + "/approvals"); await settle(s2.page, 1500);
  const appr = s2.page.locator("table tbody tr", { hasText: TAG }).first();
  chk(await appr.count() > 0, "결재 켬: 결재 문서 생성됨");
  if (await appr.count()) {
    await appr.locator('[data-testid^="a-open-"]').click(); await settle(s2.page, 600);
    await s2.page.click('[data-testid="v-approve"]'); await settle(s2.page, 900);
    await s2.page.getByRole("button", { name: /^확인$/ }).last().click(); await settle(s2.page, 2200);
  }
  const st2 = await waitStatus(TAG, "승인");                 // 결재 승인 → 이벤트 → 집행 승인(비동기)
  chk(st2 === "승인", "결재 켬: 승인 시 집행도 승인", st2);
  await s2.page.goto(BASE + "/expenses"); await settle(s2.page, 1700);
  const shown = (await s2.page.locator("table tbody tr", { hasText: TAG }).first().locator('[data-testid^="e-status-"]').innerText().catch(() => "(없음)")).trim();
  chk(shown === "승인", "결재 켬: 화면에도 승인", shown);
  chk(await budgetSpent(s2.page) === spent0 + 500000, "결재 켬: 승인 시점에 예산 반영");
  chk(errors.filter((e) => e.kind === "pageerror").length === 0, "JS 예외 없음");
  await shot(s2.page, "ea-approved");
  await s2.ctx.close();
}
} finally {
  // ── 기본값으로 원복 + 검증용 데이터 정리
  chk(await setApproval(false) === 200, "검증 후 기본값(결재 끔)으로 원복");
  const HP = { Authorization: `Bearer ${(await login(P.prof.email, PW)).access}` };
  for (const x of ((await j(`${BASE}/api/funds/expenses`, { headers: HD })).body || []).filter((e) => e.project_id === proj.id)) {
    await j(`${BASE}/api/funds/expenses/${x.id}`, { method: "DELETE", headers: HD });
  }
  await j(`${BASE}/api/projects/projects/${proj.id}`, { method: "DELETE", headers: HP });
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
await b.close();

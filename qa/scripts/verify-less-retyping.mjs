// 반복 입력 줄이기 검증
//  · 업무일지 보고 초안 → '결재로 올리기' → 유형·제목·본문이 채워진 새 기안
//  · 연구노트 하위 페이지: 상위의 과제·태그·공유를 물려받고 제목은 오늘 날짜
//  · 연구비 집행 '복제': 같은 과제·비목·내용·금액, 날짜는 오늘, 증빙은 비움
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, STAFF, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const m = PERSONAS.find((p) => p.key === "master");
const H = { Authorization: `Bearer ${(await login(m.email, PW)).access}` };
const HS = { Authorization: `Bearer ${(await login(STAFF.email, PW)).access}` };
const me = (await j(`${BASE}/api/members/me`, { headers: H })).body;
const today = new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);
const stamp = Date.now().toString(36);
const cleanup = [];

async function uiLogin(page, p) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', p.email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await uiLogin(page, m);

  // 1) 업무일지 → 결재
  const lg = (await j(`${BASE}/api/projects/dailylogs`, { method: "POST", headers: H, body: JSON.stringify({ date: today, title: `보고 연결 검증 ${stamp}` }) })).body;
  if (lg?.id) cleanup.push([`/api/projects/dailylogs/${lg.id}`, H]);
  await page.goto(`${BASE}/daily`); await page.waitForLoadState("networkidle");
  await page.click('[data-testid="daily-span-week"]'); await page.click('[data-testid="daily-report"]'); await page.waitForTimeout(300);
  await page.click('[data-testid="daily-to-approval"]');
  await page.waitForURL((u) => u.pathname === "/approvals"); await page.waitForTimeout(1500);
  check("결재 기안이 열림, 유형 주간보고", await page.inputValue('[data-testid="a-type"]').catch(() => "") === "주간보고");
  const title = await page.locator('[data-testid="a-title"], input[id$="-2"]').first().inputValue().catch(() => "");
  check("제목: 주간 업무 보고 (기간)", /주간 업무 보고 \(\d{4}-\d\d-\d\d ~ \d{4}-\d\d-\d\d\)/.test(title), title);
  const body = await page.evaluate(() => document.querySelector(".ck-content, [contenteditable=true]")?.innerText || "");
  check("본문에 업무일지 내용", body.includes(`보고 연결 검증 ${stamp}`), body.slice(0, 120));
  const line = await page.evaluate(() => document.querySelector('[data-testid="a-steps"], [data-testid="a-line"]')?.innerText || document.body.innerText.match(/결재선[^\n]*\n[^\n]*/)?.[0] || "");
  check("결재선이 채워짐", line.length > 0, line.slice(0, 80));
  await page.reload(); await page.waitForTimeout(800);
  check("새로고침하면 초안이 다시 열리지 않음", await page.locator('[data-testid="a-type"]').count() === 0);

  // 2) 연구노트 하위 페이지
  const top = (await j(`${BASE}/api/projects/notes`, { method: "POST", headers: H, body: JSON.stringify({ title: `상위 노트 ${stamp}`, tags: ["실험"], share_uids: [] }) })).body;
  if (top?.id) cleanup.push([`/api/projects/notes/${top.id}`, H]);
  await page.goto(`${BASE}/notes`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
  await page.locator(`[data-testid="note-node-${top.id}"]`).hover();
  await page.click(`[data-testid="note-add-${top.id}"]`); await page.waitForTimeout(800);
  const child = ((await j(`${BASE}/api/projects/notes`, { headers: H })).body || []).find((x) => x.parent_id === top.id);
  if (child?.id) cleanup.unshift([`/api/projects/notes/${child.id}`, H]);
  check("하위 페이지 제목은 오늘 날짜", child?.title === today, child?.title);
  check("상위의 태그를 물려받음", JSON.stringify(child?.tags) === JSON.stringify(["실험"]), JSON.stringify(child?.tags));
  await ctx.close();

  // 3) 연구비 집행 복제(행정) — 검증용 과제·예산·집행 한 건을 만든다
  const kd = (d) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
  const gp = (await j(`${BASE}/api/projects/projects`, { method: "POST", headers: HS, body: JSON.stringify({ kind: "grant", code: `CP-${stamp}`, name: "복제 검증 과제", start: kd(-30), end: kd(300), meta: { year_start: kd(-30), year_end: kd(300) } }) })).body;
  if (gp?.id) cleanup.push([`/api/projects/projects/${gp.id}`, HS]);
  let ex = null;
  for (let k = 0; k < 15 && !ex; k++) {                       // 연차 구간은 이벤트로 funds 에 생긴다 — 잠시 기다린다
    await new Promise((r) => setTimeout(r, 1000));
    const bs = await j(`${BASE}/api/funds/budgets/set`, { method: "POST", headers: HS, body: JSON.stringify({ project_id: gp.id, category: "재료비", allocated: 1000000, reason: "복제 검증" }) });
    if (bs.ok) ex = (await j(`${BASE}/api/funds/expenses`, { method: "POST", headers: HS, body: JSON.stringify({ project_id: gp.id, category: "재료비", subcategory: "", title: `클라우드 사용료 ${stamp}`, claim_date: kd(0), amount: 33000, files: [] }) })).body;
  }
  if (ex?.id) cleanup.unshift([`/api/funds/expenses/${ex.id}`, HS]);
  const c2 = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const p2 = await c2.newPage();
  await uiLogin(p2, STAFF);
  await p2.goto(`${BASE}/expenses`); await p2.waitForLoadState("networkidle"); await p2.waitForTimeout(600);
  const btn = ex?.id ? p2.locator(`[data-testid="e-copy-${ex.id}"]`) : p2.locator('[data-testid^="e-copy-"]').first();
  if (await btn.count()) {
    const id = (await btn.getAttribute("data-testid")).replace("e-copy-", "");
    const src = ((await j(`${BASE}/api/funds/expenses`, { headers: HS })).body || []).find((x) => x.id === id);
    await btn.click(); await p2.waitForTimeout(400);
    check("복제: 내용·금액·비목 그대로", await p2.inputValue('[data-testid="e-title"]') === src.title && await p2.inputValue('[data-testid="e-category"]') === src.category
      && (await p2.inputValue('[data-testid="e-amount"]')).replace(/,/g, "") === String(src.amount));
    check("복제: 날짜는 오늘", await p2.inputValue('[data-testid="e-date"]') === today);
    check("복제: 수정이 아니라 새 등록", (await p2.locator('[data-testid="exp-save"]').innerText()).trim() === "등록");
  } else check("복제 버튼(집행 내역이 있어야 함)", false, "집행 내역 없음");
  await c2.close();
} finally {
  await browser.close();
  for (const [u, hd] of cleanup) await j(BASE + u, { method: "DELETE", headers: hd });
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

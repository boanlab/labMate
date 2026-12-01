// 결재는 문서를 열어서만 + 바뀐 것을 당사자가 알게(예약·일정·업무 마감)
//  · 결재 수신함 목록에는 바로 승인 버튼이 없고 '열어서 결재'만 — 휴대폰에서는 유형·기안자를 제목 아래에
//  · 행정이 학생 예약을 옮기면 학생의 종에 '예약 변경'
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, STAFF, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const P = (k) => PERSONAS.find((p) => p.key === k);
const tok = async (p) => ({ Authorization: `Bearer ${(await login(p.email, PW)).access}` });
const [HM, HU, HS] = [await tok(P("master")), await tok(P("prof")), await tok(STAFF)];
const prof = (await j(`${BASE}/api/members/me`, { headers: HU })).body;
const stamp = Date.now().toString(36);
const kst = (d) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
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
  // 1) 결재: 학생이 교수에게 올린 문서
  const ap = (await j(`${BASE}/api/boards/approvals`, { method: "POST", headers: HM, body: JSON.stringify({ type: "일반보고", title: `열어서 결재 검증 ${stamp}`, content: "<p>본문</p>", approver_ids: [prof.id], files: [] }) })).body;
  if (ap?.id) cleanup.push([`/api/boards/approvals/${ap.id}`, HM]);
  for (const [label, vp] of [["PC", { width: 1280, height: 860 }], ["휴대폰", { width: 390, height: 844, isMobile: true, hasTouch: true }]]) {
    const { isMobile, hasTouch, ...viewport } = vp;
    const ctx = await browser.newContext({ viewport, isMobile, hasTouch, locale: "ko-KR", timezoneId: "Asia/Seoul" });
    const page = await ctx.newPage();
    await uiLogin(page, P("prof"));
    await page.goto(`${BASE}/approvals`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
    check(`${label}: 목록에 바로 승인 버튼 없음`, await page.locator('[data-testid^="a-approve-"]').count() === 0);
    const open = page.locator(`[data-testid="a-open-${ap.id}"]`);
    check(`${label}: '열어서 결재' 버튼`, await open.count() === 1);
    if (label === "휴대폰") {
      const sub = await page.locator('[data-testid="appr-inbox"] tr', { hasText: stamp }).locator(".show-sm").innerText().catch(() => "");
      check("휴대폰: 제목 아래 유형·기안자", sub.includes("일반보고"), sub);
      const r = await open.boundingBox();
      check("휴대폰: 버튼이 화면 안", !!r && r.x + r.width <= 390, JSON.stringify(r));
    }
    await open.click(); await page.waitForTimeout(400);
    check(`${label}: 문서가 열리고 그 안에 승인 버튼`, await page.locator('[data-testid="v-approve"]').count() === 1);
    if (label === "휴대폰") {
      await page.click('[data-testid="v-approve"]'); await page.click('[data-testid="dialog-ok"]'); await page.waitForTimeout(800);
      const st = (await j(`${BASE}/api/boards/approvals/inbox`, { headers: HU })).body?.find((a) => a.id === ap.id)?.status;
      check("열어서 승인 → 처리됨", st && st !== "진행", String(st));
    }
    await ctx.close();
  }

  // 2) 예약 변경 알림
  const bk = (await j(`${BASE}/api/resource/bookings`, { method: "POST", headers: HM, body: JSON.stringify({ resource: "세미나실", date: kst(25), end_date: null, start: "06:00", end: "06:30", purpose: `알림 검증 ${stamp}` }) })).body;
  if (bk?.id) cleanup.push([`/api/resource/bookings/${bk.id}`, HS]);
  const r = await j(`${BASE}/api/resource/bookings/${bk.id}`, { method: "PATCH", headers: HS, body: JSON.stringify({ resource: "세미나실", date: kst(25), end_date: null, start: "06:30", end: "07:00", purpose: `알림 검증 ${stamp}` }) });
  check("행정이 학생 예약 옮김", r.status === 200, String(r.status));
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: "ko-KR" });
  const page = await ctx.newPage();
  await uiLogin(page, P("master"));
  await page.waitForTimeout(2500);
  await page.click('[data-testid="notif-bell"]'); await page.waitForTimeout(400);
  const txt = await page.locator('[data-testid="notif-pop"]').innerText();
  check("학생 종에 '예약 변경'(전·후 시간)", txt.includes("예약 변경") && txt.includes("06:00~06:30") && txt.includes("06:30~07:00"), txt.slice(0, 300));
  await ctx.close();
} finally {
  await browser.close();
  for (const [u, hd] of cleanup) await j(BASE + u, { method: "DELETE", headers: hd });
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

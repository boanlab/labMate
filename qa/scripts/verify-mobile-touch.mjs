// 휴대폰(터치) 화면 다듬기 검증
//  · 입력칸 글자 16px(아이폰이 누를 때 확대하지 않게) — PC 는 그대로 14px
//  · 작은 글자 링크·밑줄 버튼(예약 '삭제' 등)의 누르는 높이 40px 이상
//  · 휴가 신청 내역: 기간(종료일까지)이 잘리지 않고, 취소 버튼이 화면 안
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const u = PERSONAS.find((p) => p.key === "under");
const H = { Authorization: `Bearer ${(await login(u.email, PW)).access}` };
const kst = (d) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
const stamp = Date.now().toString(36);
const cleanup = [];

async function uiLogin(page) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', u.email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((x) => !x.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}
const inputPx = (page) => page.evaluate(() => parseFloat(getComputedStyle(document.querySelector('[data-testid="l-reason"]')).fontSize));

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  // PC 기준
  const pc = await (await browser.newContext({ viewport: { width: 1280, height: 860 } })).newPage();
  await uiLogin(pc);
  await pc.goto(`${BASE}/leave`); await pc.click('[data-testid="leave-add-open"]');
  check("PC: 입력칸 글자 크기 그대로(14px)", await inputPx(pc) === 14, String(await inputPx(pc)));

  // 휴대폰
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await uiLogin(page);
  check("터치 화면으로 인식(pointer: coarse)", await page.evaluate(() => matchMedia("(pointer: coarse)").matches));

  // 휴가 내역 — 긴 기간 하나
  const lv = (await j(`${BASE}/api/attendance/leaves`, { method: "POST", headers: H, body: JSON.stringify({ type: "학회", start_date: kst(60), end_date: kst(64), days: 0, reason: `터치 검증 ${stamp}` }) })).body;
  if (lv?.id) cleanup.push(() => j(`${BASE}/api/attendance/leaves/${lv.id}/cancel`, { method: "POST", headers: H, body: "{}" }));
  await page.goto(`${BASE}/leave`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
  const row = await page.evaluate((end) => {
    const tr = [...document.querySelectorAll('[data-testid="leave-table"] tbody tr')].find((r) => r.innerText.includes(end));
    if (!tr) return null;
    const cell = tr.querySelector("td.leave-period");
    const btn = tr.querySelector('[data-testid^="leave-cancel-"]')?.getBoundingClientRect();
    return { endShown: !!cell && cell.scrollWidth <= cell.clientWidth + 1 && cell.innerText.includes(end), btnRight: btn ? btn.right : null, w: innerWidth };
  }, kst(64));
  check("휴가 내역: 종료일까지 보임", !!row?.endShown, JSON.stringify(row));
  check("휴가 내역: 취소 버튼이 화면 안", !!row?.btnRight && row.btnRight <= row.w, JSON.stringify(row));
  await page.click('[data-testid="leave-add-open"]');
  check("휴대폰: 입력칸 글자 16px", await inputPx(page) === 16, String(await inputPx(page)));

  // 예약 수정 폼의 '삭제'(밑줄 버튼)
  const bk = (await j(`${BASE}/api/resource/bookings`, { method: "POST", headers: H, body: JSON.stringify({ resource: "세미나실", date: kst(33), end_date: null, start: "05:00", end: "05:30", purpose: `터치 ${stamp}` }) })).body;
  if (bk?.id) cleanup.push(() => j(`${BASE}/api/resource/bookings/${bk.id}`, { method: "DELETE", headers: H }));
  await page.goto(`${BASE}/booking`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(400);
  await page.click(`[data-testid="bk-row-${bk.id}"]`); await page.waitForTimeout(300);
  const del = await page.locator('[data-testid="bk-del"]').boundingBox();
  check("예약 '삭제' 누르는 높이 40px 이상", !!del && del.height >= 40, JSON.stringify(del));

  // 표 제목 링크(결재 수신함 등과 같은 a.lnk)
  await page.goto(`${BASE}/notices`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(400);
  const lnk = await page.evaluate(() => { const a = document.querySelector("table a.lnk"); return a ? a.getBoundingClientRect().height : null; });
  check("표 제목 링크 높이 36px 이상", lnk === null || lnk >= 36, String(lnk));
  await ctx.close();
} finally {
  await browser.close();
  for (const f of cleanup) await f().catch(() => {});
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

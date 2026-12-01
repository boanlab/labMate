// 휴대폰 화면·반복 입력 개선 검증
//  · 휴대폰: 알림 패널이 화면 안, 자원예약 표가 넘치지 않고 행을 눌러 수정
//  · 자원예약 반복(매주): 날짜마다 잡고, 겹치는 날만 건너뛰고 알려 준다
//  · 회의록 '지난 회의에서 이어 쓰기': 제목·프로젝트·참석자를 가져오고 못 끝낸 일을 보여 준다
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const m = PERSONAS.find((p) => p.key === "master"), phd = PERSONAS.find((p) => p.key === "phd");
const H = { Authorization: `Bearer ${(await login(m.email, PW)).access}` };
const HP = { Authorization: `Bearer ${(await login(phd.email, PW)).access}` };
const me = (await j(`${BASE}/api/members/me`, { headers: H })).body;
const other = (await j(`${BASE}/api/members/me`, { headers: HP })).body;
const kst = (d) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
const RES = "세미나실";
const stamp = Date.now().toString(36);
const cleanup = [];

async function uiLogin(page) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', m.email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  // ── 휴대폰 ──
  const mctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const mp = await mctx.newPage();
  await uiLogin(mp);
  // 상단 막대의 버튼이 모두 화면 안(사용자 메뉴가 밀려나던 문제)
  for (const w of [430, 390, 360]) {
    await mp.setViewportSize({ width: w, height: 844 }); await mp.waitForTimeout(150);
    const over = await mp.evaluate(() => [...document.querySelectorAll(".appbar button")].filter((b) => b.offsetParent && b.getBoundingClientRect().right > innerWidth + 0.5).map((b) => b.getAttribute("data-testid") || b.className));
    check(`휴대폰 ${w}px: 상단 막대 버튼이 모두 화면 안`, over.length === 0, over.join(","));
  }
  await mp.setViewportSize({ width: 390, height: 844 });
  await mp.click('[data-testid="notif-bell"]'); await mp.waitForTimeout(400);
  const pop = await mp.evaluate(() => { const r = document.querySelector('[data-testid="notif-pop"]')?.getBoundingClientRect(); return r ? { l: r.left, r: r.right, w: innerWidth } : null; });
  check("휴대폰: 알림 패널이 화면 안", !!pop && pop.l >= 0 && pop.r <= pop.w, JSON.stringify(pop));
  await mp.click('[data-testid="notif-bell"]');

  const day = kst(20);
  const bk = (await j(`${BASE}/api/resource/bookings`, { method: "POST", headers: H, body: JSON.stringify({ resource: RES, date: day, end_date: null, start: "07:00", end: "07:30", purpose: `모바일 수정 ${stamp}` }) })).body;
  if (bk?.id) cleanup.push(`/api/resource/bookings/${bk.id}`);
  await mp.goto(`${BASE}/booking`); await mp.waitForLoadState("networkidle"); await mp.waitForTimeout(500);
  const fit = await mp.evaluate(() => { const t = document.querySelector('[data-testid="booking-table"]'); return t ? t.scrollWidth <= t.parentElement.clientWidth + 1 : false; });
  check("휴대폰: 자원예약 표가 화면 폭 안", fit);
  await mp.click(`[data-testid="bk-row-${bk.id}"]`); await mp.waitForTimeout(400);
  check("휴대폰: 행을 누르면 수정 폼", await mp.locator('[data-testid="booking-form"]').count() === 1 && (await mp.inputValue('[data-testid="bk-purpose"]')).includes(stamp));
  await mctx.close();

  // ── 반복 예약(PC) ──
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await uiLogin(page);
  const start = kst(30), clash = kst(44), until = kst(51);       // 4회(30·37·44·51일 뒤), 44일 뒤는 남이 먼저 잡음
  const ob = (await j(`${BASE}/api/resource/bookings`, { method: "POST", headers: HP, body: JSON.stringify({ resource: RES, date: clash, end_date: null, start: "06:30", end: "07:30", purpose: "선약" }) })).body;
  if (ob?.id) cleanup.push(`/api/resource/bookings/${ob.id}`);
  await page.goto(`${BASE}/booking`); await page.waitForLoadState("networkidle");
  await page.click('[data-testid="booking-add-open"]');
  await page.selectOption('[data-testid="bk-resource"]', RES);
  await page.fill('[data-testid="bk-date"]', start);
  await page.fill('[data-testid="bk-start"]', "07:00"); await page.fill('[data-testid="bk-end"]', "08:00");
  await page.fill('[data-testid="bk-purpose"]', `반복 세미나 ${stamp}`);
  await page.selectOption('[data-testid="bk-repeat"]', "매주");
  await page.fill('[data-testid="bk-until"]', until);
  check("반복 회수 미리 보기(4회)", (await page.locator('[data-testid="bk-repeat-hint"]').innerText()).includes("4회"));
  await page.click('[data-testid="booking-add-submit"]'); await page.waitForTimeout(1500);
  const note = await page.locator('[data-testid="booking-notice"]').innerText().catch(() => "");
  check("3건 잡고 겹친 1건 알림", note.includes("3건") && note.includes(clash), note);
  const mine = ((await j(`${BASE}/api/resource/bookings`, { headers: H })).body || []).filter((b) => (b.purpose || "").includes(`반복 세미나 ${stamp}`));
  mine.forEach((b) => cleanup.push(`/api/resource/bookings/${b.id}`));
  check("서버에 3건", mine.length === 3 && !mine.some((b) => b.date === clash), mine.map((b) => b.date).join(","));

  // ── 회의록 이어 쓰기 ──
  const prev = (await j(`${BASE}/api/boards/meetings`, { method: "POST", headers: H, body: JSON.stringify({
    date: kst(-7), title: `주간 랩미팅 ${stamp}`, attendees: [me.id, other.id], decisions: "",
    actions: [{ id: `a-${stamp}`, title: "실험 데이터 정리", assignee_id: me.id, due: kst(-1), done: false }, { id: `b-${stamp}`, title: "끝난 일", assignee_id: me.id, due: "", done: true }] }) })).body;
  if (prev?.id) cleanup.push(`/api/boards/meetings/${prev.id}`);
  await page.goto(`${BASE}/meetings`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(400);
  await page.click('[data-testid="meeting-add-open"]'); await page.waitForTimeout(300);
  check("새 회의록에 이어 쓰기 제안", (await page.locator('[data-testid="mt-continue-box"]').innerText().catch(() => "")).includes(stamp));
  await page.click('[data-testid="mt-continue"]'); await page.waitForTimeout(300);
  check("제목을 가져옴", (await page.inputValue('[data-testid="mt-title"]')) === `주간 랩미팅 ${stamp}`);
  check("날짜는 오늘", (await page.inputValue('[data-testid="mt-date"]')) === kst(0));
  const carried = await page.locator('[data-testid="mt-carried"]').innerText().catch(() => "");
  check("못 끝낸 일 1건만 보여 줌", carried.includes("1건") && carried.includes("실험 데이터 정리") && !carried.includes("끝난 일"), carried);
  const picked = await page.evaluate(() => [...document.querySelectorAll('[data-testid="mt-attendees"] .on, [data-testid="mt-attendees"] [aria-pressed="true"]')].length);
  check("참석자 2명을 가져옴", picked === 2, String(picked));
  await ctx.close();
} finally {
  await browser.close();
  for (const u of cleanup) await j(BASE + u, { method: "DELETE", headers: u.includes(`/bookings/`) ? H : H }).then((r) => r.status === 403 && j(BASE + u, { method: "DELETE", headers: HP }));
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

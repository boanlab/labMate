// 알림 종 목록 — 처리할 일이 위, 받은 알림은 최근 순, 새 알림은 굵게·점, 보낸 사람·시각 표시.
// 휴가 신청(결재 자동 상신)은 결재 차례인 사람만 '결재 요청'으로 받고, 결재자가 아닌 행정에게는 '휴가 승인 요청'이 뜨지 않는다.
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, STAFF, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const P = (k) => PERSONAS.find((p) => p.key === k);
const tok = async (p) => ({ Authorization: `Bearer ${(await login(p.email, PW)).access}` });
const [HU, HS, HP] = [await tok(P("under")), await tok(STAFF), await tok(P("prof"))];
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
  // 1) 학생(학부)이 화면에서 휴가 신청 → 결재 자동 상신
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await uiLogin(page, P("under"));
  await page.goto(`${BASE}/leave`); await page.waitForLoadState("networkidle");
  await page.click('[data-testid="leave-add-open"]');
  await page.selectOption('[data-testid="l-type"]', "학회");
  const d = new Date(Date.now() + 9 * 3600e3 + 40 * 864e5); while ([0, 6].includes(d.getUTCDay())) d.setUTCDate(d.getUTCDate() + 1);
  const day = d.toISOString().slice(0, 10);
  await page.fill('[data-testid="l-start_date"]', day); await page.fill('[data-testid="l-end_date"]', day);
  await page.fill('[data-testid="l-reason"]', `알림 검증 ${stamp}`);
  await page.click('[data-testid="leave-add-submit"]'); await page.waitForTimeout(2500);
  const mine = ((await j(`${BASE}/api/attendance/leaves/me`, { headers: HU })).body || []).find((l) => (l.reason || "").includes(stamp));
  check("휴가 신청됨(결재 연결)", !!mine && !!mine.approval_id, JSON.stringify(mine && { status: mine.status, approval_id: mine.approval_id }));
  await ctx.close();
  if (mine?.id) cleanup.push(async () => {
    await j(`${BASE}/api/attendance/leaves/${mine.id}/cancel`, { method: "POST", headers: HU, body: "{}" });
    if (mine.approval_id) { await j(`${BASE}/api/boards/approvals/${mine.approval_id}/recall`, { method: "POST", headers: HU, body: "{}" }); await j(`${BASE}/api/boards/approvals/${mine.approval_id}`, { method: "DELETE", headers: HU }); }
  });

  const staffN = (await j(`${BASE}/api/attendance/notifications`, { headers: HS })).body || [];
  check("결재자가 아닌 행정에게 '휴가 승인 요청' 없음", !staffN.some((x) => x.derived && x.ref_id === mine?.id), JSON.stringify(staffN.filter((x) => x.derived).map((x) => x.title)));
  const profN = (await j(`${BASE}/api/boards/notifications`, { headers: HP })).body || [];
  check("결재자(지도교수)는 '결재 요청'을 받음", profN.some((x) => x.title?.includes("결재") && (x.body || "").includes("학회")), JSON.stringify(profN.slice(0, 3).map((x) => [x.title, x.body])));

  // 2) 교수 종 목록 — 처리할 일 위, 받은 알림 최근 순, 새 알림 표시
  const c2 = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const p2 = await c2.newPage();
  await uiLogin(p2, P("prof"));
  await p2.waitForTimeout(2500);
  await p2.click('[data-testid="notif-bell"]'); await p2.waitForTimeout(400);
  const info = await p2.evaluate(() => {
    const pop = document.querySelector('[data-testid="notif-pop"]');
    const kids = [...pop.children].map((e) => e.getAttribute("data-testid") || "");
    const todoIdx = kids.indexOf("notif-sec-todo"), gotIdx = kids.indexOf("notif-sec-got");
    const rows = [...pop.querySelectorAll('[data-testid="notif-item"]')];
    return { todoIdx, gotIdx, rows: rows.length, news: rows.filter((r) => r.dataset.new === "1").length,
      firstGot: gotIdx >= 0 ? pop.children[gotIdx + 1]?.innerText : "", summary: pop.querySelector('[data-testid="notif-summary"]')?.innerText };
  });
  check("처리할 일이 받은 알림보다 위", info.todoIdx === -1 || info.gotIdx === -1 || info.todoIdx < info.gotIdx, JSON.stringify(info));
  check("가장 최근 받은 알림(방금 결재 요청)이 받은 알림 맨 위", (info.firstGot || "").includes("결재") && /방금|분 전/.test(info.firstGot || ""), info.firstGot);
  check("새 알림 표시(굵게·점)", info.news >= 1, JSON.stringify(info));
  check("머리말: 새 알림·처리할 일 건수", /새 알림 \d+건 · 처리할 일 \d+건/.test(info.summary || ""), info.summary);
  await p2.click('[data-testid="notif-bell"]'); await p2.waitForTimeout(200);
  await p2.click('[data-testid="notif-bell"]'); await p2.waitForTimeout(300);
  const news1 = await p2.locator('[data-testid="notif-item"][data-new="1"]').count();
  check("열어 보기만 해서는 읽음이 되지 않음", news1 === info.news, `${info.news}→${news1}`);
  await p2.click('[data-testid="notif-read-all"]'); await p2.waitForTimeout(400);
  const news2 = await p2.locator('[data-testid="notif-item"][data-new="1"]').count();
  check("'모두 읽음' 뒤 새 알림 표시 없음", news2 === 0, String(news2));
  await c2.close();
} finally {
  await browser.close();
  for (const f of cleanup) await f().catch(() => {});
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

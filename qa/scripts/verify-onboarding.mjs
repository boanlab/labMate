// 온보딩 검증 — 새 구성원이 첫 로그인(임시 비밀번호 변경)하면 투어가 뜨고, 대시보드에 '시작하기'가 생기며,
// 해 본 일은 저절로 체크되고, 처음 들른 화면에는 안내가 한 번 펼쳐진다. 기존 구성원에게는 저절로 뜨지 않는다.
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const prof = PERSONAS.find((p) => p.key === "prof");
const HP = { Authorization: `Bearer ${(await login(prof.email, PW)).access}` };
const stamp = Date.now().toString(36);
const email = `onb-${stamp}@qa.kloud.zone`, TEMP = "TempPass!2026", NEWPW = "NewPass!2026x";
const created = await j(`${BASE}/api/members/users`, { method: "POST", headers: HP, body: JSON.stringify({ email, name: "신입석사", role: "master", temp_password: TEMP }) });
if (created.status !== 201) { console.log("계정 생성 실패", created.status, JSON.stringify(created.body)); process.exit(1); }
const uid = created.body.id;

async function run(viewport, label) {
  const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
  const errs = [];
  try {
    const ctx = await browser.newContext({ viewport, locale: "ko-KR", timezoneId: "Asia/Seoul", ...(viewport.width < 500 ? { isMobile: true, hasTouch: true } : {}) });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => errs.push(String(e)));
    page.on("console", (m) => { if (m.type() === "error" && !/40[13]/.test(m.text())) errs.push(m.text()); });
    return { browser, ctx, page, errs };
  } catch (e) { await browser.close(); throw e; }
}

// ── 1) PC: 첫 로그인 → 비밀번호 변경 → 투어 ──
{
  const { browser, page, errs } = await run({ width: 1280, height: 800 }, "pc");
  try {
    await page.goto(`${BASE}/login`);
    await page.fill('[data-testid="login-email"]', email);
    await page.fill('[data-testid="login-password"]', TEMP);
    await page.click('[data-testid="login-submit"]');
    await page.waitForSelector('[data-testid="cp-new"]', { timeout: 8000 });
    await page.fill('[data-testid="cp-current"]', TEMP).catch(() => {});
    await page.fill('[data-testid="cp-new"]', NEWPW);
    await page.fill('[data-testid="cp-new2"]', NEWPW);
    await page.click('[data-testid="cp-submit"]');
    await page.waitForSelector('[data-testid="tour"]', { timeout: 8000 }).catch(() => {});
    check("첫 로그인 후 투어가 뜸", await page.locator('[data-testid="tour"]').count() === 1);
    const t1 = await page.locator(".tour-title").innerText().catch(() => "");
    check("투어 첫 장은 환영 카드", t1.includes("환영"), t1);
    await page.click('[data-testid="tour-next"]'); await page.waitForTimeout(300);
    const spot = await page.evaluate(() => {
      const s = document.querySelector(".tour-spot")?.getBoundingClientRect();
      const a = document.querySelector('aside a[href="/attendance"]')?.getBoundingClientRect();
      return s && a ? Math.abs(s.left - (a.left - 8)) < 3 && Math.abs(s.top - (a.top - 8)) < 3 : false;
    });
    check("둘째 장: 출퇴근 메뉴를 비춤", spot);
    const card = await page.evaluate(() => { const r = document.querySelector(".tour-card").getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; });
    check("말풍선이 화면 안", card);
    await page.keyboard.press("ArrowRight"); await page.waitForTimeout(200);
    check("키보드로 넘김", (await page.locator(".tour-count").innerText()).startsWith("3 /"));
    // 끝까지
    for (let k = 0; k < 12 && await page.locator('[data-testid="tour"]').count(); k++) { await page.click('[data-testid="tour-next"]'); await page.waitForTimeout(150); }
    check("마치면 투어 닫힘", await page.locator('[data-testid="tour"]').count() === 0);
    await page.waitForTimeout(600);
    check("대시보드에 시작하기 목록", await page.locator('[data-testid="onb-checklist"]').count() === 1);
    check("처음엔 출근 체크 미완료", await page.locator('[data-testid="onb-item-checkin"]').getAttribute("data-done") === "0");

    // 처음 들른 화면 → 안내가 한 번 펼쳐짐, ? 로 접고 다시 열기
    await page.click('[data-testid="onb-go-leave"]'); await page.waitForLoadState("networkidle"); await page.waitForTimeout(400);
    check("처음 들른 화면에 안내가 펼쳐짐", await page.locator('[data-testid="guide-panel"]').count() === 1);
    await page.click('[data-testid="guide-close"]');
    check("안내 닫기", await page.locator('[data-testid="guide-panel"]').count() === 0);
    await page.click('[data-testid="guide-toggle"]');
    check("? 로 다시 열기", await page.locator('[data-testid="guide-panel"]').count() === 1);
    await page.goto(`${BASE}/notes`); await page.waitForLoadState("networkidle");
    await page.goto(`${BASE}/leave`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(400);
    check("두 번째 방문엔 저절로 펼치지 않음", await page.locator('[data-testid="guide-panel"]').count() === 0);

    // 해 본 일은 저절로 체크 — 업무일지 한 줄
    await page.evaluate(async (d) => fetch("/api/projects/dailylogs", { method: "POST", headers: { "Content-Type": "application/json", "X-LM-Client": "web" }, body: JSON.stringify({ title: "온보딩 검증", date: d }) }),
      new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10));
    await page.goto(`${BASE}/`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(1200);
    check("업무일지 쓰면 체크됨", await page.locator('[data-testid="onb-item-daily"]').getAttribute("data-done") === "1");
    check("들른 화면 항목(연차 확인) 체크됨", await page.locator('[data-testid="onb-item-leave"]').getAttribute("data-done") === "1");

    // 새로고침·다른 기기에서도 이어짐(계정 설정) — 투어는 다시 안 뜸
    await page.reload(); await page.waitForLoadState("networkidle"); await page.waitForTimeout(800);
    check("새로고침해도 투어는 다시 안 뜸", await page.locator('[data-testid="tour"]').count() === 0);
    check("시작하기는 유지", await page.locator('[data-testid="onb-checklist"]').count() === 1);
    await page.click('[data-testid="onb-hide"]'); await page.waitForTimeout(500);
    check("숨기기", await page.locator('[data-testid="onb-checklist"]').count() === 0);
    // 사용자 메뉴에서 다시
    await page.click('[data-testid="user-menu-btn"]'); await page.click('[data-testid="um-tour"]');
    await page.waitForSelector('[data-testid="tour"]', { timeout: 4000 }).catch(() => {});
    check("사용자 메뉴 '처음 사용 안내'로 투어 다시", await page.locator('[data-testid="tour"]').count() === 1);
    await page.click('[data-testid="tour-skip"]');
    check("화면 오류 없음(PC)", errs.length === 0, errs.slice(0, 3).join(" | "));
  } finally { await browser.close(); }
}

// ── 2) 휴대폰: 투어가 메뉴 서랍을 열어 비추고 화면 밖으로 나가지 않음 ──
{
  const H = { Authorization: `Bearer ${(await login(email, NEWPW)).access}` };
  await j(`${BASE}/api/members/prefs/onboarding`, { method: "PUT", headers: H, body: JSON.stringify({ value: { tour: "pending", checklist: "on", visited: [], guides: [] } }) });
  const { browser, page, errs } = await run({ width: 390, height: 844 }, "mobile");
  try {
    await page.goto(`${BASE}/login`);
    await page.fill('[data-testid="login-email"]', email);
    await page.fill('[data-testid="login-password"]', NEWPW);
    await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
    await page.waitForSelector('[data-testid="tour"]', { timeout: 8000 }).catch(() => {});
    await page.click('[data-testid="tour-next"]'); await page.waitForTimeout(500);
    const m = await page.evaluate(() => {
      const c = document.querySelector(".tour-card").getBoundingClientRect();
      const a = document.querySelector('aside a[href="/attendance"]')?.getBoundingClientRect();
      return { inView: c.left >= 0 && c.right <= innerWidth && c.top >= 0 && c.bottom <= innerHeight, menuVisible: !!a && a.right > 0 && a.left < innerWidth, spot: !!document.querySelector(".tour-spot") };
    });
    check("휴대폰: 메뉴 서랍을 열어 대상을 비춤", m.menuVisible && m.spot, JSON.stringify(m));
    check("휴대폰: 말풍선이 화면 안", m.inView);
    await page.screenshot({ path: "/tmp/onb-mobile.png" }).catch(() => {});
    await page.click('[data-testid="tour-skip"]'); await page.waitForTimeout(400);
    check("휴대폰: 건너뛰면 서랍도 닫힘", !(await page.evaluate(() => document.querySelector(".appshell")?.classList.contains("drawer-open"))));
    check("화면 오류 없음(휴대폰)", errs.length === 0, errs.slice(0, 3).join(" | "));
  } finally { await browser.close(); }
}

// ── 3) 기존 구성원에게는 저절로 뜨지 않음 ──
{
  const { browser, page } = await run({ width: 1280, height: 800 }, "old");
  try {
    const old = PERSONAS.find((p) => p.key === "phd");
    await page.goto(`${BASE}/login`);
    await page.fill('[data-testid="login-email"]', old.email);
    await page.fill('[data-testid="login-password"]', PW);
    await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
    await page.waitForLoadState("networkidle"); await page.waitForTimeout(800);
    check("기존 구성원: 투어 없음", await page.locator('[data-testid="tour"]').count() === 0);
    check("기존 구성원: 시작하기 없음", await page.locator('[data-testid="onb-checklist"]').count() === 0);
    await page.goto(`${BASE}/leave`); await page.waitForLoadState("networkidle");
    check("기존 구성원: 안내는 저절로 안 펼침, ? 는 있음", await page.locator('[data-testid="guide-panel"]').count() === 0 && await page.locator('[data-testid="guide-toggle"]').count() === 1);
  } finally { await browser.close(); }
}

await j(`${BASE}/api/members/users/${uid}`, { method: "DELETE", headers: HP });
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

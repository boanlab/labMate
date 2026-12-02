// 알림 종류별 끄기
//  · 내 정보 › 알림 종류: 종류별 체크(기본 모두 켬), 끄면 계정 설정(notif_mute)에 저장
//  · 끈 종류는 알림 종에 안 뜨고(다른 종류는 그대로), 다시 켜면 받은 알림이 다시 보인다
//  · 종 아래 '알림 종류 설정' → 내 정보의 알림 종류 카드로 이동
//  · 휴대폰 폭에서도 카드가 화면을 넘지 않는다
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS } from "./personas.mjs";
import { kst, stamp, auth, api, Cleanup } from "./seed.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const P = (k) => PERSONAS.find((p) => p.key === k);
const [HP, HD] = [await auth(P("prof").email), await auth(P("phd").email)];
const clean = new Cleanup();
const setMute = (v) => fetch(`${BASE}/api/members/prefs/notif_mute`, { method: "PUT", headers: { ...HP, "Content-Type": "application/json" }, body: JSON.stringify({ value: v }) });
await setMute(null);
clean.add(() => setMute(null));

// 준비: 교수에게 두 종류의 알림 — 회의록 참석자 지정(회의록), 내일 마감 업무(업무·과제)
const profId = (await api(HP).get("/api/members/me")).id;
const mtTitle = `알림 끄기 검증 회의 ${stamp}`;
const mt = (await api(HD).post("/api/boards/meetings", { date: kst(0), title: mtTitle, attendees: [profId] })).body;
if (mt?.id) clean.add(() => api(HD).del(`/api/boards/meetings/${mt.id}`));
const pr = (await api(HP).post("/api/projects/projects", { kind: "activity", code: `NM-${stamp}`, name: `알림 끄기 검증 ${stamp}` })).body;
const tkTitle = `알림 끄기 검증 업무 ${stamp}`;
if (pr?.id) {
  clean.add(() => api(HP).del(`/api/projects/projects/${pr.id}`));
  await api(HP).post(`/api/projects/projects/${pr.id}/tasks`, { title: tkTitle, assignee_id: profId, status: "진행 중", due: kst(1), body: "", link: "", files: [] });
}

async function uiLogin(page, p) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', p.email);
  await page.fill('[data-testid="login-password"]', "LabmateQA!2026");
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}
async function bell(page) {
  await page.reload(); await page.waitForLoadState("networkidle"); await page.waitForTimeout(1500);
  await page.click('[data-testid="notif-bell"]'); await page.waitForTimeout(400);
  const r = await page.evaluate(() => ({
    rows: [...document.querySelectorAll('[data-testid="notif-item"]')].map((e) => e.innerText),
    foot: document.querySelector('[data-testid="notif-settings"]')?.innerText || "",
  }));
  await page.click('[data-testid="notif-bell"]');
  return { ...r, has: (t) => r.rows.some((x) => x.includes(t)) };
}

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await uiLogin(page, P("prof"));

  const b0 = await bell(page);
  check("처음: 회의록·업무 알림 모두 보임", b0.has(mtTitle) && b0.has(tkTitle), JSON.stringify(b0.rows.slice(0, 5)));
  check("종 아래 '알림 종류 설정'", /알림 종류 설정/.test(b0.foot) && !/꺼 둔/.test(b0.foot), b0.foot);

  await page.goto(`${BASE}/mypage`); await page.waitForLoadState("networkidle");
  const boxes = await page.locator('[data-testid^="mp-notif-"] input[type=checkbox]').count();
  const allOn = await page.evaluate(() => [...document.querySelectorAll('[data-testid^="mp-notif-"] input[type=checkbox]')].every((e) => e.checked));
  check("내 정보: 알림 종류 10개, 기본 모두 켬", boxes === 10 && allOn, `${boxes} ${allOn}`);
  await page.click('[data-testid="mp-notif-meeting"] input'); await page.waitForTimeout(800);
  const saved = (await api(HP).get("/api/members/prefs")).notif_mute;
  check("끄면 계정에 저장", JSON.stringify(saved) === '["meeting"]', JSON.stringify(saved));

  const b1 = await bell(page);
  check("회의록 끔: 회의록 알림 안 보임", !b1.has(mtTitle), JSON.stringify(b1.rows.slice(0, 5)));
  check("다른 종류(업무)는 그대로", b1.has(tkTitle));
  check("종 아래 '꺼 둔 알림 종류 1개'", /꺼 둔 알림 종류 1개/.test(b1.foot), b1.foot);

  await page.click('[data-testid="notif-bell"]'); await page.waitForTimeout(300);
  await page.click('[data-testid="notif-settings"]'); await page.waitForURL((u) => u.pathname === "/mypage"); await page.waitForTimeout(800);
  const inView = await page.evaluate(() => { const r = document.querySelector('[data-testid="mp-notif"]')?.getBoundingClientRect(); return !!r && r.top < innerHeight && r.bottom > 0; });
  check("'알림 종류 설정' → 내 정보 알림 종류 카드가 화면에", inView);

  await page.click('[data-testid="mp-notif-approval"] input'); await page.waitForTimeout(500);
  check("결재를 끄면 놓칠 수 있다는 안내", await page.locator('[data-testid="mp-notif-warn"]').count() === 1);
  await page.click('[data-testid="mp-notif-approval"] input');
  await page.click('[data-testid="mp-notif-meeting"] input'); await page.waitForTimeout(800);
  const b2 = await bell(page);
  check("다시 켜면 회의록 알림이 다시 보임", b2.has(mtTitle), JSON.stringify(b2.rows.slice(0, 5)));
  await ctx.close();

  // 휴대폰 폭
  const m = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, locale: "ko-KR" });
  const mp = await m.newPage();
  await uiLogin(mp, P("prof"));
  await mp.goto(`${BASE}/mypage#notif-types`); await mp.waitForLoadState("networkidle"); await mp.waitForTimeout(600);
  const ov = await mp.evaluate(() => {
    const c = document.querySelector('[data-testid="mp-notif"]').getBoundingClientRect();
    return { right: Math.round(c.right), w: innerWidth, page: document.documentElement.scrollWidth - innerWidth };
  });
  check("휴대폰: 카드가 화면 안, 가로 넘침 없음", ov.right <= ov.w && ov.page <= 1, JSON.stringify(ov));
  await m.close();
} finally {
  await browser.close();
  await clean.run();
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

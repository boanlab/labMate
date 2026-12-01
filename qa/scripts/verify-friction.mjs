// 업무 제한 완화 + 막힌 요청 집계 검증
//  · 학생도 공지를 쓰고, 작성자는 확인 현황을 본다. 남의 공지는 여전히 못 지운다.
//  · 회의록 작성자는 담당 미정 액션아이템을 완료 처리할 수 있다(서버와 같은 규칙).
//  · 학생이 막힌 요청(403)이 감사로그 > 막힌 요청에 사람 수와 함께 잡힌다(이름은 안 보임).
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const P = (k) => PERSONAS.find((p) => p.key === k);
const tok = async (k) => ({ Authorization: `Bearer ${(await login(P(k).email, PW)).access}` });
const [HM, HP, HU] = [await tok("master"), await tok("phd"), await tok("prof")];
const meM = (await j(`${BASE}/api/members/me`, { headers: HM })).body;
const stamp = Date.now().toString(36);

async function uiLogin(page, k) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', P(k).email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}

const cleanup = [];
const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  // 1) 학생 공지
  const ctx = await browser.newContext({ locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  const errs = []; page.on("pageerror", (e) => errs.push(String(e)));
  await uiLogin(page, "master");
  await page.goto(`${BASE}/notices`); await page.waitForLoadState("networkidle");
  check("학생에게 공지 작성 버튼", await page.locator('[data-testid="notice-add-open"]').count() === 1);
  const nt = await j(`${BASE}/api/boards/notices`, { method: "POST", headers: HM, body: JSON.stringify({ title: `세미나 장소 변경 ${stamp}`, body: "6층", required: true }) });
  check("학생 공지 등록(서버)", nt.status === 201, String(nt.status));
  if (nt.body?.id) cleanup.push(`/api/boards/notices/${nt.body.id}`);
  const seen = (await j(`${BASE}/api/boards/notices`, { headers: HP })).body || [];
  check("다른 학생에게 보임", seen.some((x) => x.id === nt.body?.id));
  check("다른 학생은 지우지 못함(403)", (await j(`${BASE}/api/boards/notices/${nt.body?.id}`, { method: "DELETE", headers: HP })).status === 403);
  await page.goto(`${BASE}/notices?open=${nt.body?.id}`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
  check("작성 학생은 확인 현황을 봄", (await page.locator("text=확인 현황").count()) > 0);

  // 2) 회의록 작성자가 담당 미정 액션아이템 완료 처리
  const today = new Date().toISOString().slice(0, 10);
  const mt = await j(`${BASE}/api/boards/meetings`, { method: "POST", headers: HM, body: JSON.stringify({
    date: today, title: `주간 미팅 ${stamp}`, attendees: [meM.id], actions: [{ id: "a1", title: "회의실 예약", assignee_id: "" }] }) });
  if (mt.body?.id) cleanup.push(`/api/boards/meetings/${mt.body.id}`);
  await page.goto(`${BASE}/meetings?open=${mt.body?.id}`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
  const box = page.locator('[data-testid="mt-action-toggle-a1"]');
  check("담당 미정 항목 체크 칸이 열림", (await box.count()) === 1 && await box.isEnabled());
  if (await box.count()) { await box.click(); await page.waitForTimeout(600); }
  const after = (await j(`${BASE}/api/boards/meetings`, { headers: HM })).body?.find((m) => m.id === mt.body?.id);
  check("완료 처리 반영", !!after?.actions?.[0]?.done);

  // 3) 막힌 요청 집계 — 학생이 남의 공지 삭제(403)를 두 번
  const pn = await j(`${BASE}/api/boards/notices`, { method: "POST", headers: HU, body: JSON.stringify({ title: `교수 공지 ${stamp}` }) });
  if (pn.body?.id) cleanup.push(`/api/boards/notices/${pn.body.id}`);
  for (let i = 0; i < 2; i++) await j(`${BASE}/api/boards/notices/${pn.body?.id}`, { method: "DELETE", headers: HM });
  check("학생은 집계 조회 불가(403)", (await j(`${BASE}/api/members/admin/friction`, { headers: HM })).status === 403);
  const fr = (await j(`${BASE}/api/members/admin/friction?days=7`, { headers: HU })).body;
  const row = fr?.items?.find((x) => x.route === "/notices/{nid}" && x.status === 403 && x.method === "DELETE");
  check("남의 공지 삭제 403 이 집계됨(경로 틀·사람 수·역할)", !!row && row.count >= 2 && row.people >= 1 && (row.roles.master || 0) >= 2, JSON.stringify(row));
  check("집계에 사용자 id·이름 없음", !JSON.stringify(fr).includes(meM.id) && !JSON.stringify(fr).includes(meM.name));
  await ctx.close();

  // 4) 교수 화면: 감사로그 > 막힌 요청
  const c2 = await browser.newContext({ locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const p2 = await c2.newPage(); p2.on("pageerror", (e) => errs.push(String(e)));
  await uiLogin(p2, "prof");
  await p2.goto(`${BASE}/audit`); await p2.waitForLoadState("networkidle"); await p2.waitForTimeout(800);
  check("교수도 감사로그 내용을 봄", (await p2.locator('[data-testid="audit-table"]').count()) === 1);
  const txt = await p2.locator('[data-testid="friction-table"]').innerText().catch(() => "");
  check("막힌 요청 표에 사유가 보임", txt.includes("삭제 권한이 없습니다"), txt.slice(0, 300));
  check("화면 오류 없음", errs.length === 0, errs.join(" | "));
  await c2.close();
} finally {
  await browser.close();
  for (const u of cleanup) await j(BASE + u, { method: "DELETE", headers: HU });
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

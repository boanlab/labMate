// 알림 리마인더 단계·반복 일정 수정 검증
//  · 읽음 처리한 업무 마감 리마인더가, 마감이 임박으로 바뀌면 다시 안 읽음으로 뜬다
//  · 반복 일정의 한 회차를 눌러 고쳐도 반복·첫 회차·종료일이 유지된다
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";
let n=0,f=0; const check=(k,ok,x="")=>{n++; if(!ok)f++; console.log(`${ok?"PASS":"FAIL"} ${k} ${ok?"":x}`);};
const m = PERSONAS.find(p=>p.key==="master");
const H = { Authorization: `Bearer ${(await login(m.email, PW)).access}` };
const me = (await j(`${BASE}/api/members/me`, { headers: H })).body;
const kst = (d) => new Date(Date.now() + 9*3600e3 + d*864e5).toISOString().slice(0,10);
// 준비: 활동 프로젝트 + 내 업무(D-5)
const pj = (await j(`${BASE}/api/projects/projects`, { method:"POST", headers:H, body: JSON.stringify({ kind:"activity", name:"알림 검증", code:"NT-"+Date.now().toString(36) }) })).body;
const tk = (await j(`${BASE}/api/projects/projects/${pj.id}/tasks`, { method:"POST", headers:H, body: JSON.stringify({ title:"마감 단계 검증", assignee_id: me.id, due: kst(5) }) })).body;
const ev = (await j(`${BASE}/api/boards/events`, { method:"POST", headers:H, body: JSON.stringify({ title:"주간 세미나", date:"2026-11-30", time:"10:00", type:"회의", scope:"개인", repeat:"매주", until:"2027-01-25" }) })).body;
const b = await chromium.launch(); const page = await (await b.newContext({ viewport:{width:1280,height:800}, locale:"ko-KR", timezoneId:"Asia/Seoul" })).newPage();
try {
  await page.goto(`${BASE}/login`); await page.fill('[data-testid="login-email"]', m.email); await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL(u=>!u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForTimeout(2500);
  const hasItem = async () => page.evaluate(() => [...document.querySelectorAll('[data-testid="notif-pop"] *')].some(e => e.children.length===0 && /마감 단계 검증/.test(e.textContent||"")));
  const badge = async () => page.evaluate(() => { const b = document.querySelector('[data-testid="notif-bell"]'); return (b?.textContent||"").replace(/\D/g,""); });
  const b0 = await badge();
  await page.click('[data-testid="notif-bell"]'); await page.waitForTimeout(400);
  check("종에 D-5 업무 리마인더", await hasItem());
  await page.click('[data-testid="notif-read-all"]'); await page.waitForTimeout(400);
  await page.click('[data-testid="notif-bell"]'); await page.waitForTimeout(300);
  const b1 = await badge();
  check("'모두 읽음'을 누르면 배지 사라짐", b1 === "" || Number(b1) < Number(b0||"0"), `${b0}→${b1}`);
  // 마감이 내일로 → 단계 '임박' → 다시 안 읽음
  // 업무 수정은 전체 값을 받는다 — 마감만 보내면 422 로 거부되어 단계가 바뀌지 않는다
  const up = await j(`${BASE}/api/projects/tasks/${tk.id}`, { method:"PATCH", headers:H, body: JSON.stringify({ title:"마감 단계 검증", assignee_id: me.id, due: kst(1) }) });
  check("마감을 내일로 바꿈", up.status === 200, `HTTP ${up.status}`);
  await page.reload(); await page.waitForTimeout(2500);
  const b2 = await badge();
  check("마감이 임박으로 바뀌면 배지가 다시 뜸", Number(b2||"0") >= 1, `badge=${b2}`);
  // 반복 일정 회차 수정
  await page.goto(`${BASE}/calendar`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(600);
  await page.evaluate(() => { const c=[...document.querySelectorAll(".day:not(.off)")].find(d => (d.firstElementChild?.textContent||d.textContent||"").trim().startsWith("14")); c?.click(); });
  await page.waitForTimeout(400);
  await page.click(`[data-testid="ev-edit-${ev.id}"]`); await page.waitForTimeout(300);
  check("수정 폼: 반복·시작일 유지", await page.inputValue('[data-testid="ev-repeat"]') === "매주" && await page.inputValue('[data-testid="ev-date"]') === "2026-11-30" && await page.inputValue('[data-testid="ev-until"]') === "2027-01-25");
  check("수정 폼: 시리즈 안내", await page.locator('[data-testid="ev-series-note"]').count() === 1);
  await page.fill('[data-testid="ev-title"]', "주간 세미나(6층)");
  await page.click('[data-testid="event-add-submit"]'); await page.waitForTimeout(800);
  const occ = (await j(`${BASE}/api/boards/events`, { headers:H })).body.filter(e => e.id === ev.id);
  check("저장 후에도 반복 유지·첫 회차 그대로", occ.length > 5 && occ[0].date === "2026-11-30" && occ.every(e => e.title === "주간 세미나(6층)"), `${occ.length} ${occ[0]?.date}`);
} finally {
  await b.close();
  await j(`${BASE}/api/boards/events/${ev.id}`, { method:"DELETE", headers:H });
  await j(`${BASE}/api/projects/tasks/${tk.id}`, { method:"DELETE", headers:H });
  await j(`${BASE}/api/projects/projects/${pj.id}`, { method:"DELETE", headers:H });
}
console.log(`\n${n-f}/${n} checks passed`);
process.exit(f ? 1 : 0);

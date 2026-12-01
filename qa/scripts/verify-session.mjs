// 화면 세션·CSP 검증 — 로그인 토큰은 httpOnly 쿠키로만 있고(스크립트가 못 읽음), 쿠키 쓰기 요청은 화면 헤더가
// 있어야 하며(CSRF), 화면에는 CSP 가 걸려 인라인 스크립트가 돌지 않는다.
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const m = PERSONAS.find((p) => p.key === "master");
const JWT = /eyJ[\w-]+\.[\w-]+\.[\w-]+/;

async function uiLogin(page) {
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', m.email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);
  await page.waitForLoadState("networkidle");
}
const status = (page, url, init = {}) => page.evaluate(async ([u, i]) => (await fetch(u, i)).status, [url, init]);

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  // 1) 로그인 — 토큰은 스크립트가 닿는 곳 어디에도 없다
  const ctx = await browser.newContext({ locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  const violations = [];
  page.on("console", (msg) => { if (/Content Security Policy/i.test(msg.text())) violations.push(msg.text()); });
  await uiLogin(page);
  const store = await page.evaluate(() => ({ ls: JSON.stringify({ ...localStorage }), ss: JSON.stringify({ ...sessionStorage }), cookie: document.cookie }));
  check("localStorage·sessionStorage 에 토큰 없음", !JWT.test(store.ls) && !JWT.test(store.ss), store.ls.slice(0, 200));
  check("document.cookie 로 세션 쿠키를 못 읽음", !/lm_at|lm_rt|lm_dl/.test(store.cookie), store.cookie);
  const cookies = await ctx.cookies(BASE + "/api/members/");
  const at = cookies.find((c) => c.name === "lm_at"), rt = cookies.find((c) => c.name === "lm_rt");
  check("접근·갱신 쿠키: httpOnly·Strict", at?.httpOnly && rt?.httpOnly && at?.sameSite === "Strict" && rt?.sameSite === "Strict", JSON.stringify(cookies.map((c) => [c.name, c.httpOnly, c.sameSite, c.path])));
  check("갱신 쿠키는 /api/members 에만", rt?.path === "/api/members");

  // 2) 화면이 그대로 돈다(새로고침 후에도)
  await page.goto(`${BASE}/board`); await page.waitForLoadState("networkidle");
  check("게시판 열림", await page.locator('[data-testid="page-board"], .content').count() > 0 && !page.url().includes("/login"));
  await page.reload(); await page.waitForLoadState("networkidle");
  check("새로고침해도 로그인 유지", !page.url().includes("/login"));

  // 3) 접근 쿠키가 만료돼도 갱신 쿠키로 이어진다
  await ctx.clearCookies({ name: "lm_at" });
  await page.goto(`${BASE}/tasks`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(500);
  const after = await ctx.cookies(BASE + "/api/");
  check("접근 쿠키 만료 → 자동 갱신으로 화면 유지", !page.url().includes("/login") && after.some((c) => c.name === "lm_at"), page.url());

  // 4) CSRF — 화면 헤더 없는 쿠키 쓰기는 거절, 있으면 통과
  const body = JSON.stringify({ cat: "자유", title: "세션 검증", body: "", link: "", files: [] });
  check("화면 헤더 없는 쿠키 쓰기 → 403", await status(page, "/api/boards/posts", { method: "POST", headers: { "Content-Type": "application/json" }, body }) === 403);
  const created = await page.evaluate(async (b) => { const r = await fetch("/api/boards/posts", { method: "POST", headers: { "Content-Type": "application/json", "X-LM-Client": "web" }, body: b }); return { s: r.status, j: await r.json() }; }, body);
  check("화면 헤더 있는 쿠키 쓰기 → 성공", created.s === 200 || created.s === 201, String(created.s));
  if (created.j?.id) await page.evaluate((id) => fetch(`/api/boards/posts/${id}`, { method: "DELETE", headers: { "X-LM-Client": "web" } }), created.j.id);
  const rf = await page.evaluate(async () => { const r = await fetch("/api/members/refresh", { method: "POST", headers: { "X-LM-Client": "web" } }); return { s: r.status, t: await r.text() }; });
  check("화면 갱신 응답 본문에 토큰 없음", rf.s === 200 && !JWT.test(rf.t), rf.t);

  // 5) CSP — 헤더가 있고, 끼워 넣은 인라인 스크립트는 돌지 않는다
  const resp = await page.goto(`${BASE}/`); await page.waitForLoadState("networkidle");
  const csp = resp.headers()["content-security-policy"] || "";
  check("CSP 헤더(script-src 'self', frame-ancestors 'none')", /script-src 'self'(;|$)/.test(csp) && csp.includes("frame-ancestors 'none'"), csp);
  check("화면에서 CSP 위반 없음(로그인·이동·갱신 중)", violations.length === 0, violations.slice(0, 3).join(" | "));
  const ran = await page.evaluate(async () => {
    const s = document.createElement("script"); s.textContent = "window.__inl = 1"; document.body.append(s);
    const d = document.createElement("div"); d.innerHTML = '<img src="data:," onerror="window.__attr=1">'; document.body.append(d);
    await new Promise((r) => setTimeout(r, 300));
    return { inl: !!window.__inl, attr: !!window.__attr };
  });
  check("인라인 <script> 실행 안 됨", !ran.inl);
  check("on* 속성 실행 안 됨", !ran.attr);
  check("외부로 데이터 전송 차단(connect-src)", await page.evaluate(async () => { try { await fetch("https://example.com/x", { mode: "no-cors" }); return false; } catch { return true; } }));

  violations.length = 0;      // 위는 일부러 넣은 위반

  // 6) 로그아웃 — 쿠키가 사라지고 API 는 401
  await page.goto(`${BASE}/`); await page.waitForLoadState("networkidle");
  await page.click('[data-testid="user-menu-btn"]');
  await page.click('[data-testid="logout"]');
  await page.waitForURL((u) => u.pathname.endsWith("/login"), { timeout: 5000 }).catch(() => {});
  await page.waitForTimeout(500);
  const left = (await ctx.cookies(BASE + "/api/members/")).map((c) => c.name);
  check("로그아웃 → 세션 쿠키 삭제", !left.includes("lm_at") && !left.includes("lm_rt") && !left.includes("lm_dl"), left.join(","));
  check("로그아웃 뒤 API 401", await status(page, "/api/members/me") === 401);
  check("로그아웃 중 CSP 위반 없음", violations.length === 0, violations.slice(0, 3).join(" | "));
  await ctx.close();

  // 7) 예전 화면(localStorage 토큰)에서 업데이트된 사용자 → 자동으로 쿠키로 옮기고 로그인 유지
  const legacy = await login(m.email, PW);
  const c2 = await browser.newContext();
  await c2.addInitScript(([a, r]) => { if (!sessionStorage.getItem("seeded")) { localStorage.setItem("lm_access", a); localStorage.setItem("lm_refresh", r); sessionStorage.setItem("seeded", "1"); } }, [legacy.access, legacy.refresh]);
  const p2 = await c2.newPage();
  await p2.goto(`${BASE}/`); await p2.waitForLoadState("networkidle"); await p2.waitForTimeout(500);
  const ls2 = await p2.evaluate(() => JSON.stringify({ ...localStorage }));
  check("예전 토큰 → 로그인 유지", !p2.url().includes("/login"), p2.url());
  check("예전 토큰은 지워짐", !JWT.test(ls2), ls2.slice(0, 200));
  check("예전 토큰 → 쿠키 받음", (await c2.cookies(BASE + "/api/members/")).some((c) => c.name === "lm_rt"));
  await c2.close();
} finally {
  await browser.close();
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

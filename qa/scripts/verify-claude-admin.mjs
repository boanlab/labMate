// 환경설정 › Claude 연결(관리) 화면 검증 — 행정이 학생 연결을 보고 끊는다, 학생 화면에는 탭이 없다.
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import crypto from "node:crypto";
import { chromium } from "playwright";
import { BASE, PERSONAS, STAFF, PW } from "./personas.mjs";

const CB = "https://claude.ai/api/mcp/auth_callback";
let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const b64u = (b) => b.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const post = async (path, body, token, form) => {
  const r = await fetch(`${BASE}/api/members${path}`, { method: "POST",
    headers: form ? {} : { "content-type": "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: form ? new URLSearchParams(body) : JSON.stringify(body) });
  return { status: r.status, body: await r.json().catch(() => ({})) };
};

// 학생 한 명이 Claude 연결을 만든다(API 로 — 허용 화면은 verify-claude-connect 가 본다)
async function connect(email) {
  const cid = (await post("/oauth/register", { client_name: "Claude", redirect_uris: [CB] })).body.client_id;
  const acc = (await post("/login", { email, password: PW })).body.access;
  const ver = b64u(crypto.randomBytes(32));
  const ch = b64u(crypto.createHash("sha256").update(ver).digest());
  const red = (await post("/oauth/approve", { client_id: cid, redirect_uri: CB, code_challenge: ch }, acc)).body.redirect;
  const code = new URL(red).searchParams.get("code");
  return (await post("/oauth/token", { grant_type: "authorization_code", code, client_id: cid, redirect_uri: CB, code_verifier: ver }, null, true)).body;
}

const student = PERSONAS.find((p) => p.key === "under");
const tok = await connect(student.email);
check("student connected", !!tok.refresh_token, JSON.stringify(tok));

const browser = await chromium.launch();
async function loginAs(u) {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', u.email);
  await page.fill('[data-testid="login-password"]', PW);
  await page.click('[data-testid="login-submit"]');
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
  return page;
}

// 행정 — 탭이 있고, 학생 연결이 보이고, 끊을 수 있다
const page = await loginAs(STAFF);
await page.goto(`${BASE}/admin`);
await page.click('[data-testid="admin-tab-claude"]');
await page.waitForSelector('[data-testid="admin-claude-list"]', { timeout: 10000 });
const row = page.locator('[data-testid="admin-claude-row"]', { hasText: student.name });
check("student's grant listed", await row.count() >= 1, await row.count());
check("no prof rows for staff", await page.locator('[data-testid="admin-claude-row"]', { hasText: "지도교수" }).count() === 0);
await page.fill('[data-testid="admin-claude-q"]', "없는이름zz");
check("search filters", await page.locator('[data-testid="admin-claude-empty"]').count() === 1);
await page.fill('[data-testid="admin-claude-q"]', student.name);
const before = await row.count();
await row.first().locator('[data-testid="admin-claude-drop"]').click();
await page.click('[data-testid="dialog-ok"]');
await page.waitForTimeout(800);
const after = await page.locator('[data-testid="admin-claude-row"]', { hasText: student.name }).count();
check("grant dropped from list", after === before - 1, `${before}→${after}`);
const rf = await post("/oauth/token", { grant_type: "refresh_token", refresh_token: tok.refresh_token }, null, true);
check("dropped connection can't refresh", rf.status === 400, rf.status);   // 목록은 최근 순 — 첫 줄이 방금 만든 연결

// 학생 — 환경설정 자체에 못 들어온다
const sp = await loginAs(student);
await sp.goto(`${BASE}/admin`);
await sp.waitForTimeout(800);
check("student has no Claude admin tab", await sp.locator('[data-testid="admin-tab-claude"]').count() === 0);

await browser.close();
console.log(`\n${n - fails}/${n} passed`);
process.exit(fails ? 1 : 0);

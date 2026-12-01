// Claude 연결(MCP OAuth) 화면 검증 — 로그인 전 진입 → 로그인 → 허용 화면 → 허용 → Claude 로 코드 반환
// → 토큰 교환 → MCP 도구 호출 → 마이페이지에서 연결 확인·끊기. 거부도 확인한다.
//   LM_BASE  : 화면 주소(기본 http://localhost:8080)
//   LM_MCP   : MCP 주소(기본 ${LM_BASE}/mcp)
import crypto from "node:crypto";
import { chromium } from "playwright";
import { BASE, PERSONAS, PW } from "./personas.mjs";

const MCP = process.env.LM_MCP || `${BASE}/mcp`;
const CB = "https://claude.ai/api/mcp/auth_callback";
let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const b64u = (b) => b.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

async function register() {
  const r = await fetch(`${BASE}/api/members/oauth/register`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ client_name: "Claude", redirect_uris: [CB] }) });
  return (await r.json()).client_id;
}
function authUrl(cid, challenge, state) {
  const q = new URLSearchParams({ response_type: "code", client_id: cid, redirect_uri: CB, code_challenge: challenge,
    code_challenge_method: "S256", state, scope: "labmate", resource: MCP });
  return `${BASE}/oauth/authorize?${q}`;
}

const user = PERSONAS.find((p) => p.key === "phd");
const browser = await chromium.launch();
const ctx = await browser.newContext();
const page = await ctx.newPage();
// Claude 의 콜백 주소는 가로채서 돌아온 URL 만 본다
let landed = null;
await page.route("https://claude.ai/**", (route) => { landed = route.request().url(); route.fulfill({ status: 200, body: "ok" }); });

// 1) 로그인 전 진입 → 로그인 화면 → 로그인 뒤 허용 화면으로 돌아온다
const cid = await register();
const verifier = b64u(crypto.randomBytes(32));
const challenge = b64u(crypto.createHash("sha256").update(verifier).digest());
await page.goto(authUrl(cid, challenge, "st-1"));
await page.waitForURL(/\/login/);
check("not logged in → login", page.url().includes("/login"));
await page.fill('[data-testid="login-email"]', user.email);
await page.fill('[data-testid="login-password"]', PW);
await page.click('[data-testid="login-submit"]');
await page.waitForSelector('[data-testid="oauth-allow"]', { timeout: 15000 });
check("back to consent after login", page.url().includes("/oauth/authorize"));
check("consent names client", (await page.textContent('[data-testid="oauth-client"]')) === "Claude");
check("consent names user", (await page.textContent('[data-testid="page-oauth"]')).includes(user.name));

// 2) 허용 → 코드와 state 를 들고 Claude 로
await page.click('[data-testid="oauth-allow"]');
for (let i = 0; i < 50 && !landed; i++) await page.waitForTimeout(100);
const back = landed ? new URL(landed) : null;
check("redirected to Claude with code", !!back?.searchParams.get("code"), landed);
check("state preserved", back?.searchParams.get("state") === "st-1", landed);

// 3) 토큰 교환 → MCP 호출
const tok = await (await fetch(`${BASE}/api/members/oauth/token`, { method: "POST",
  body: new URLSearchParams({ grant_type: "authorization_code", code: back.searchParams.get("code"), client_id: cid, redirect_uri: CB, code_verifier: verifier }) })).json();
check("token issued", !!tok.access_token, JSON.stringify(tok));
const who = await (await fetch(MCP, { method: "POST", headers: { authorization: `Bearer ${tok.access_token}`, "content-type": "application/json" },
  body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "whoami", arguments: {} } }) })).json();
check("MCP whoami is the consenting user", who.result && JSON.parse(who.result.content[0].text).name === user.name, JSON.stringify(who));

// 4) 마이페이지 — 연결이 보이고 끊을 수 있다
await page.goto(`${BASE}/mypage`);
await page.waitForSelector('[data-testid="mp-claude"]');
check("MCP url shown", (await page.textContent('[data-testid="mp-mcp-url"]')).endsWith("/mcp"));
await page.waitForSelector('[data-testid="mp-claude-list"]', { timeout: 10000 });
const before = await page.locator('[data-testid="mp-claude-drop"]').count();
check("grant listed on mypage", before >= 1, before);
await page.locator('[data-testid="mp-claude-drop"]').first().click();
await page.waitForTimeout(800);
const after = await page.locator('[data-testid="mp-claude-drop"]').count();
check("grant dropped", after === before - 1, `${before}→${after}`);
const rf = await fetch(`${BASE}/api/members/oauth/token`, { method: "POST", body: new URLSearchParams({ grant_type: "refresh_token", refresh_token: tok.refresh_token }) });
check("dropped connection can't refresh", rf.status === 400, rf.status);

// 5) 거부 → access_denied
landed = null;
const cid2 = await register();
await page.goto(authUrl(cid2, challenge, "st-2"));
await page.waitForSelector('[data-testid="oauth-deny"]');
await page.click('[data-testid="oauth-deny"]');
for (let i = 0; i < 50 && !landed; i++) await page.waitForTimeout(100);
const denied = landed ? new URL(landed) : null;
check("deny → access_denied", denied?.searchParams.get("error") === "access_denied" && !denied.searchParams.get("code"), landed);

// 6) 등록 안 된 돌아갈 주소 → 허용 버튼 없이 경고
await page.goto(authUrl(cid2, challenge, "st-3").replace(encodeURIComponent(CB), encodeURIComponent("https://evil.example/cb")));
await page.waitForSelector('[data-testid="oauth-error"]');
check("foreign redirect blocked", await page.locator('[data-testid="oauth-allow"]').count() === 0);

await browser.close();
console.log(`\n${n - fails}/${n} passed`);
process.exit(fails ? 1 : 0);

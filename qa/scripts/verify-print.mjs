// 출력물(인쇄) 검증 — 목록은 인쇄할 때 모든 행을 펼치고, 화면 장치는 숨기고, 서식 문서(연구노트)는 서명칸과 함께,
// 본문의 위험한 HTML 은 인쇄 창에서도 걸러진다.
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { chromium } from "playwright";
import { BASE, PERSONAS, PW, login, j } from "./personas.mjs";

let n = 0, fails = 0;
const check = (name, ok, extra = "") => { n++; if (!ok) fails++; console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + extra}`); };
const m = PERSONAS.find((p) => p.key === "master");
const H = { Authorization: `Bearer ${(await login(m.email, PW)).access}` };

// 준비: 한 화면에 다 안 들어가는 게시글 15개, 위험한 HTML 을 품은 연구노트 하나
const posts = [];
for (let i = 0; i < 15; i++) {
  posts.push((await j(`${BASE}/api/boards/posts`, { method: "POST", headers: H,
    body: JSON.stringify({ cat: "자유", title: `인쇄 검증 ${i}`, body: "", link: "", files: [] }) })).body?.id);
}
const note = (await j(`${BASE}/api/projects/notes`, { method: "POST", headers: H, body: JSON.stringify({
  title: "인쇄 검증 노트 <b>x</b>", content: "<p>본문 &amp; 표</p><table><tr><td>값</td></tr></table><img src=x onerror=\"window.__pwned=1\">" }) })).body;

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
try {
  const ctx = await browser.newContext({ viewport: { width: 1100, height: 420 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/login`);
  await page.fill('[data-testid="login-email"]', m.email);
  await page.fill('[data-testid="login-password"]', PW);
  await Promise.all([page.waitForURL((u) => !u.pathname.endsWith("/login")), page.click('[data-testid="login-submit"]')]);

  // 1) 목록: 인쇄 중에는 전부, 끝나면 원래대로
  await page.goto(`${BASE}/board`); await page.waitForLoadState("networkidle"); await page.waitForTimeout(800);
  const rows = () => page.evaluate(() => document.querySelectorAll(".content tbody tr").length);
  const r0 = await rows();
  await page.evaluate(() => window.dispatchEvent(new Event("beforeprint")));
  const r1 = await rows();
  await page.emulateMedia({ media: "print" });
  const vis = await page.evaluate(() => ({
    side: getComputedStyle(document.querySelector(".side")).display,
    appbar: getComputedStyle(document.querySelector(".appbar")).display,
    head: !!document.querySelector("[data-testid=print-head]"),
    pager: [...document.querySelectorAll(".pager")].some((e) => getComputedStyle(e).display !== "none"),
  }));
  await page.emulateMedia({ media: "screen" });
  await page.evaluate(() => window.dispatchEvent(new Event("afterprint")));
  const r2 = await rows();
  check("게시판: 화면은 한 쪽만", r0 < 15, `screen=${r0}`);
  check("게시판: 인쇄 중에는 모든 행", r1 >= 15 && r1 > r0, `print=${r1}`);
  check("인쇄가 끝나면 다시 한 쪽", r2 === r0, `after=${r2}`);
  check("인쇄: 메뉴·상단바·페이지 넘김 숨김", vis.side === "none" && vis.appbar === "none" && !vis.pager, JSON.stringify(vis));
  check("인쇄: 출력 머리말(연구실·출력자·일시)", vis.head);
  // 인쇄는 상단 아이콘이 아니라 내 메뉴 안에 있다
  await page.click("[data-testid=user-menu-btn]"); await page.waitForTimeout(200);
  check("내 메뉴의 인쇄 항목", await page.locator("[data-testid=print-page]").count() === 1);
  await page.click("[data-testid=user-menu-btn]"); await page.waitForTimeout(200);

  // 2) 상세 화면 인쇄 버튼
  await page.locator("[data-testid^=post-open-]").first().click(); await page.waitForTimeout(500);
  check("게시글 보기에 인쇄 버튼", await page.locator("[data-testid=post-print]").count() === 1);

  // 3) 연구노트 서식 인쇄: 서명칸, 제목 이스케이프, 위험한 속성 제거
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`${BASE}/notes`); await page.waitForLoadState("networkidle");
  await page.getByText("인쇄 검증 노트", { exact: false }).first().click(); await page.waitForTimeout(500);
  const [pop] = await Promise.all([page.waitForEvent("popup"), page.click("[data-testid=note-print]")]);
  await pop.waitForLoadState(); await pop.waitForTimeout(500);
  const html = await pop.content();
  check("연구노트 출력: 작성자·확인자 서명칸", html.includes("작성자") && html.includes("확인자"));
  check("연구노트 출력: 제목은 글자로(HTML 해석 안 함)", html.includes("&lt;b&gt;x&lt;/b&gt;"));
  check("연구노트 출력: 본문 표 유지", html.includes("<td>값</td>"));
  check("연구노트 출력: onerror 제거·실행 안 됨", !html.includes("onerror") && !(await pop.evaluate(() => window.opener?.__pwned || window.__pwned)));
  await pop.close();
} finally {
  await browser.close();
  for (const id of posts) await j(`${BASE}/api/boards/posts/${id}`, { method: "DELETE", headers: H });
  if (note?.id) await j(`${BASE}/api/projects/notes/${note.id}`, { method: "DELETE", headers: H });
}
console.log(`\n${n - fails}/${n} checks passed`);
process.exit(fails ? 1 : 0);

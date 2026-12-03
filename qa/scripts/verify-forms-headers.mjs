// 입력 폼·목록 머리 정리
//  · 라벨 옆 괄호 설명은 '?' 도움말로 — 올리면 보이고, 눌러도 입력칸으로 포커스가 넘어가지 않음
//  · 구성원 추가 폼은 꼭 필요한 칸만, 나머지는 '추가 정보'를 펴서(수정 시 값이 있으면 펴진 채)
//  · 결재 참조자는 사람이 많으면 이름으로 찾기
//  · 목록 화면은 머리 아래 한 줄: 검색(왼쪽) → 필터 → 건수(오른쪽)
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { auth, api } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const HP = await auth(P.prof.email);
const users = await api(HP).get("/api/members/users");

const b = await newBrowser();
try {
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email);

  // 1) 구성원 추가 폼
  await page.goto(`${BASE}/members`); await settle(page, 1200);
  await page.click('[data-testid="member-add-open"]'); await settle(page, 500);
  const vis = (id) => page.locator(`[data-testid="${id}"]`).isVisible().catch(() => false);
  chk(await vis("m-name") && await vis("m-email") && await vis("m-role"), "구성원 추가: 이름·이메일·직급 칸은 바로 보임");
  chk(!(await vis("m-nameEn")) && !(await vis("m-bank")), "구성원 추가: 영문이름·계좌 등은 처음엔 접힘");
  const fields0 = await page.locator('[data-testid="member-form"] input, [data-testid="member-form"] select').count();
  chk(fields0 <= 8, "구성원 추가: 처음 보이는 칸 8개 이하", String(fields0));
  await page.click('[data-testid="member-more"]'); await settle(page, 300);
  chk(await vis("m-nameEn") && await vis("m-bank"), "'추가 정보'를 펴면 나머지 칸이 보임");

  // 도움말 — 직급 옆 '?'
  const hint = page.locator('[data-testid="member-form"] [data-testid="hint"]').first();
  await hint.hover(); await settle(page, 200);
  const tip = await hint.evaluate((e) => getComputedStyle(e, "::after").content);
  chk(tip && tip !== "none" && tip.length > 4, "'?'에 올리면 설명이 보임", tip);
  await hint.click(); await settle(page, 200);
  const focus = await page.evaluate(() => document.activeElement?.getAttribute("data-testid") || document.activeElement?.tagName);
  chk(focus === "hint", "'?'을 눌러도 입력칸으로 포커스가 넘어가지 않음", focus);
  const parens = await page.evaluate(() => [...document.querySelectorAll('[data-testid="member-form"] label .muted')].map((e) => e.innerText).filter((t) => /^\s*\(/.test(t)));
  chk(!parens.length, "라벨에 괄호 설명이 남아 있지 않음", JSON.stringify(parens));
  await page.keyboard.press("Escape");

  // 수정 — 추가 정보에 값이 있는 사람은 펴진 채로(검증용으로 영문이름을 잠시 넣었다가 되돌림)
  const tgt = users.find((u) => u.email === P.master.email);
  const prevEn = tgt?.name_en || "";
  if (tgt) await api(HP).patch(`/api/members/users/${tgt.id}`, { name_en: prevEn || "QA Forms" });
  try {
    await page.goto(`${BASE}/members`); await settle(page, 1200);
    await page.fill('[data-testid="member-search"]', P.master.email); await settle(page, 400);
    await page.click(`[data-testid="m-edit-${P.master.email}"]`); await settle(page, 500);
    chk(await vis("m-nameEn"), "수정: 추가 정보에 값이 있으면 펴진 채로 열림");
  } finally { if (tgt && !prevEn) await api(HP).patch(`/api/members/users/${tgt.id}`, { name_en: "" }); }

  // 2) 결재 참조자 찾기
  await page.goto(`${BASE}/approvals?new=1`); await settle(page, 1200);
  if (!(await page.locator('[data-testid="appr-form"]').count())) { await page.getByRole("button", { name: "+ 기안 작성" }).click(); await settle(page, 600); }
  const ccN = await page.locator('[data-testid="a-cc"] .chip').count();
  const search = page.locator('[data-testid="a-cc-search"]');
  if (ccN > 8) {
    chk(await search.count() === 1, "참조: 사람이 많으면 이름 찾기 칸이 보임");
    const target = await page.locator('[data-testid="a-cc"] .chip').nth(3).innerText();
    await search.fill(target); await settle(page, 200);
    const after = await page.locator('[data-testid="a-cc"] .chip').allInnerTexts();
    chk(after.length >= 1 && after.length < ccN && after.every((t) => t.includes(target)), "참조: 이름으로 좁혀짐", JSON.stringify(after));
    await page.locator('[data-testid="a-cc"] .chip').first().click(); await settle(page, 200);
    await search.fill(""); await search.fill("없는이름zz"); await settle(page, 200);
    const kept = await page.locator('[data-testid="a-cc"] .chip.on').count();
    chk(kept === 1, "참조: 고른 사람은 검색과 상관없이 남음", String(kept));
  } else chk(await search.count() === 0, `참조: 사람이 적으면(${ccN}명) 찾기 칸 없음`);

  // 3) 목록 머리 — 검색은 머리 아래 왼쪽, 같은 너비
  const rows = [];
  for (const p of ["/grants", "/projects", "/tasks", "/notices", "/board", "/meetings", "/members", "/assets"]) {
    await page.goto(BASE + p); await settle(page, 1000);
    rows.push(await page.evaluate((p) => {
      const head = document.querySelector(".page-head"); const s = document.querySelector(".tbar .tsearch");
      if (!head || !s) return { p, miss: true };
      const hb = head.getBoundingClientRect(), sb = s.getBoundingClientRect();
      return { p, dx: Math.round(sb.left - hb.left), dy: Math.round(sb.top - hb.bottom), w: Math.round(sb.width), first: s.parentElement.firstElementChild === s };
    }, p));
  }
  const bad = rows.filter((r) => r.miss || Math.abs(r.dx) > 1 || r.dy < 0 || r.dy > 20 || !r.first || r.w > 361);
  chk(!bad.length, "목록 화면 8곳: 검색창이 머리 바로 아래 왼쪽 첫 자리", JSON.stringify(bad));
  const ws = new Set(rows.filter((r) => !r.miss).map((r) => r.w));
  chk(ws.size === 1, "목록 화면 검색창 너비가 같음", JSON.stringify(rows.map((r) => [r.p, r.w])));
  await ctx.close();

  // 4) 휴대폰 — 머리 줄이 넘치지 않음
  {
    const { ctx, page } = await newPage(b, { w: 390, h: 844 });
    await uiLogin(page, P.prof.email);
    const over = [];
    for (const p of ["/projects", "/board", "/members"]) {
      await page.goto(BASE + p); await settle(page, 1000);
      const o = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      if (o > 1) over.push([p, o]);
    }
    chk(!over.length, "휴대폰: 검색·필터 줄이 가로로 넘치지 않음", JSON.stringify(over));
    await ctx.close();
  }
} finally {
  await b.close();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

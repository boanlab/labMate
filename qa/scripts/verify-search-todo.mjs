// 전역 검색 · 내 할 일 통합
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE, PW, login, j } from "./personas.mjs";
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));

// 검증용 데이터를 직접 만든다(로컬 데이터에 기대지 않게) — 끝나면 지운다
//  · 'eBPF' 가 여러 모듈(프로젝트·세부업무·게시글)에 걸리게
//  · 박사과정에게 세부업무·필독 공지가 있게
const HP = { Authorization: `Bearer ${(await login(P.prof.email, PW)).access}` };
const stamp = Date.now().toString(36);
const users = (await j(`${BASE}/api/members/users`, { headers: HP })).body || [];
const phdId = users.find((u) => u.email === P.phd.email)?.id;
const cleanup = [];
const pr = (await j(`${BASE}/api/projects/projects`, { method: "POST", headers: HP, body: JSON.stringify({ kind: "activity", code: `GS-${stamp}`, name: `eBPF 관측 검증 ${stamp}` }) })).body;
if (pr?.id) {
  cleanup.push(`/api/projects/projects/${pr.id}`);
  await j(`${BASE}/api/projects/projects/${pr.id}/tasks`, { method: "POST", headers: HP, body: JSON.stringify({ title: `eBPF 프로브 작성 ${stamp}`, assignee_id: phdId, status: "진행 중", due: null, body: "", link: "", files: [] }) });
}
const po = (await j(`${BASE}/api/boards/posts`, { method: "POST", headers: HP, body: JSON.stringify({ title: `eBPF 정리 ${stamp}`, body: "검색 검증", cat: "정보공유" }) })).body;
if (po?.id) cleanup.push(`/api/boards/posts/${po.id}`);
const nt = (await j(`${BASE}/api/boards/notices`, { method: "POST", headers: HP, body: JSON.stringify({ title: `필독 검증 ${stamp}`, body: "", required: true, target_user_ids: phdId ? [phdId] : [] }) })).body;
if (nt?.id) cleanup.push(`/api/boards/notices/${nt.id}`);

const b = await newBrowser();
try {

// 전역 검색
{
  const { ctx, page, errors } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email); await settle(page, 1500);
  chk(await page.locator('[data-testid="global-search-open"]').count() > 0, "상단바에 전체 검색 버튼");
  // 단축키로 열기
  await page.keyboard.press("Control+k"); await settle(page, 900);
  chk(await page.locator('[data-testid="global-search"]').count() > 0, "Ctrl+K 로 열림");
  await page.waitForFunction(() => !/불러오는 중/.test(document.querySelector('[data-testid="global-search-results"]')?.textContent || ""), { timeout: 20000 }).catch(() => {});
  // 여러 모듈이 걸리는 검색어
  await page.locator('[data-testid="global-search-input"]').fill("eBPF"); await settle(page, 700);
  const groups = await page.evaluate(() => [...document.querySelectorAll('[data-testid^="gs-hit-"] .badge')].map((e) => e.textContent.trim()));
  chk(groups.length > 0, "검색 결과 표시", `그룹: ${JSON.stringify([...new Set(groups)])} · ${groups.length}건`);
  chk(new Set(groups).size >= 2, "여러 모듈을 가로질러 검색", JSON.stringify([...new Set(groups)]));
  await shot(page, "gs-results");
  // 키보드 이동·Enter 이동
  await page.keyboard.press("ArrowDown"); await settle(page, 250);
  const before = new URL(page.url()).pathname;
  await page.keyboard.press("Enter"); await settle(page, 1500);
  const after = new URL(page.url()).pathname + new URL(page.url()).search;
  chk(after !== before || !!new URL(page.url()).search, "Enter 로 해당 항목으로 이동", `${before} → ${after}`);
  chk(await page.locator('[data-testid="global-search"]').count() === 0, "이동 후 검색창 닫힘");
  // 결과 없음
  await page.keyboard.press("Control+k"); await settle(page, 700);
  await page.locator('[data-testid="global-search-input"]').fill("존재하지않는항목ZZZ"); await settle(page, 700);
  chk(/해당하는 항목이 없습니다/.test(await page.locator('[data-testid="global-search-results"]').innerText()), "결과 없음 안내");
  await page.keyboard.press("Escape"); await settle(page, 500);
  chk(await page.locator('[data-testid="global-search"]').count() === 0, "Esc 로 닫힘");
  chk(errors.filter((e) => e.kind === "pageerror").length === 0, "JS 예외 없음");
  await ctx.close();
}
// 내 할 일 통합
{
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.phd.email); await settle(page, 1800);
  const card = await page.evaluate(() => document.querySelector('[data-testid="dash-todo-card"]')?.innerText.replace(/\n/g, " | ") || "(없음)");
  console.log("     내 할 일:", card.slice(0, 200));
  chk(/업무/.test(card), "세부업무가 '내 할 일'에 포함");
  chk(/액션|결재|필독|업무/.test(card), "여러 출처가 한곳에 모임");
  const kpi = await page.evaluate(() => document.querySelector('[data-testid="kpi-todo"]')?.innerText.replace(/\n/g, " ") || "");
  console.log("     할 일 KPI:", kpi);
  await shot(page, "todo-merged");
  await ctx.close();
}
} finally {
  await b.close();
  for (const u of cleanup) await j(BASE + u, { method: "DELETE", headers: HP });
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);

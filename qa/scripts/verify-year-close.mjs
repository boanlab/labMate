// 연차 마감·정산·과제 종료 — 예산 화면에서 마감 → 잠금 확인 → 정산 보기 → 해제, 과제 종료 → 읽기 전용 → 다시 열기
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE } from "./personas.mjs";
const b = await newBrowser();
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const TAG = "YC" + Date.now().toString().slice(-5);
const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
const y = Number(today.slice(0, 4));
const ys = `${y}-${today.slice(5, 7)}-01`;                 // 이번 달 1일 = 2차 시작 → 1년 전부터 1차
const start = `${y - 1}-${today.slice(5, 7)}-01`;
const lastYearDay = `${y - 1}-${today.slice(5, 7)}-15`;

const { ctx, page, errors } = await newPage(b, { w: 1440, h: 900 });
await uiLogin(page, P.prof.email);
const api = (path, method = "GET", body) => page.evaluate(async ([p, m, bd]) => {
  const r = await fetch("/api" + p, { method: m, headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("lm_access") }, body: bd ? JSON.stringify(bd) : undefined });
  let j = null; try { j = await r.json(); } catch { /* 204 */ }
  return { s: r.status, j };
}, [path, method, body]);
// 대화상자 자동 응답(확인·입력)
async function answer(text) {
  const m = page.locator(".modal").last();
  if (text !== undefined && await m.locator("input, textarea").count()) await m.locator("input, textarea").first().fill(text);
  await m.getByRole("button", { name: /^확인$/ }).click(); await settle(page, 500);
}
const me = (await api("/members/me")).j;
const g = (await api("/projects/projects", "POST", { code: TAG, name: `${TAG} 마감 검증`, kind: "grant", category: "과제", agency: "NRF",
  start, end: `${y + 1}-12-31`, lead_id: me.id, pm_id: me.id, members: [], meta: { year_start: ys, year_end: "" } })).j;
chk(!!g?.id, "검증용 과제 생성");
let periods = [];
for (let i = 0; i < 20 && periods.length < 2; i++) { await page.waitForTimeout(500); periods = (await api(`/funds/budgets/periods?project_id=${g.id}`)).j || []; }
await api("/funds/budgets/set", "POST", { project_id: g.id, category: "재료비", allocated: 1000000, year_no: 1, reason: "검증" });
const ex = await api("/funds/expenses", "POST", { project_id: g.id, category: "재료비", title: `${TAG} 1차 집행`, amount: 250000, claim_date: lastYearDay });
// 결재 사용 설정이면 작성중 — 마감 전 삭제 대신 확인용으로 남겨 두고 마감 차단부터 본다
if (ex.j?.status === "작성중") {
  const c = await api("/funds/budgets/close", "POST", { project_id: g.id, year_no: 1 });
  chk(c.s === 409 && /결재 중/.test(c.j?.detail || ""), "결재 중 집행이 있으면 마감 차단", c.j?.detail);
  await api(`/funds/expenses/${ex.j.id}`, "DELETE");
}

await page.goto(`${BASE}/budget`); await settle(page, 1200);
await page.locator('[data-testid="bg-filter"]').getByText("전체").click(); await settle(page, 400);
await page.locator(`[data-testid="bg-row-${TAG}"]`).click(); await settle(page, 1500);
await page.locator('[data-testid="bg-years"]').getByText(/^1차/).click(); await settle(page, 1000);
await page.locator('[data-testid="bg-close-year"]').click(); await settle(page, 400);
await answer(); await answer("1차 정산 완료");
await settle(page, 1000);
chk(await page.locator('[data-testid="bg-year-closed"]').count() === 1, "1차 마감 → 마감 표시", await page.locator('[data-testid="bg-year-range"]').innerText().catch(() => ""));
chk(/1차.*🔒/.test(await page.locator('[data-testid="bg-years"]').innerText()), "연차 칩에 🔒");
chk(await page.locator('[data-testid="bg-edit"]').count() === 0, "마감 연차는 '예산 편성' 버튼 숨김");
const blocked = await api("/funds/expenses", "POST", { project_id: g.id, category: "재료비", title: `${TAG} 늦은 집행`, amount: 1000, claim_date: lastYearDay });
chk(blocked.s === 409 && /마감/.test(blocked.j?.detail || ""), "마감 연차 날짜 집행 차단", blocked.j?.detail);
await page.locator('[data-testid="bg-settle"]').click(); await settle(page, 1000);
const st = await page.locator('[data-testid="bg-settle-modal"]').innerText();
chk(/1차 정산/.test(st) && /재료비/.test(st) && /마감/.test(st), "정산 보기(비목·마감 표시)", st.replace(/\n/g, " ").slice(0, 120));
const [dl] = await Promise.all([page.waitForEvent("download", { timeout: 8000 }).catch(() => null), page.locator('[data-testid="bg-settle-export"]').click()]);
chk(!!dl && /정산-.*1차\.xlsx$/.test(dl.suggestedFilename()), "정산 엑셀 내보내기", dl?.suggestedFilename());
await shot(page, "year-close-settle");
await page.locator('[data-testid="bg-settle-modal"]').getByRole("button", { name: "닫기" }).click(); await settle(page, 300);
await page.locator('[data-testid="bg-reopen-year"]').click(); await settle(page, 400);
await answer("검증 후 해제"); await settle(page, 1000);
chk(await page.locator('[data-testid="bg-year-closed"]').count() === 0, "교수 마감 해제");

// 과제 종료 → 읽기 전용 → 다시 열기
await page.goto(`${BASE}/grants?open=${g.id}`); await settle(page, 1500);
await page.locator('[data-testid="proj-close"]').click(); await settle(page, 400);
await answer(); await settle(page, 1200);
chk(await page.locator('[data-testid="proj-closed-banner"]').count() === 1 && await page.locator('[data-testid="proj-edit"]').count() === 0, "과제 종료 → 읽기 전용 안내, 수정 버튼 숨김");
chk(await page.locator('[data-testid="ms-form"]').count() === 0, "종료 과제는 마일스톤 추가 폼 없음");
let allClosed = false;
for (let i = 0; i < 20 && !allClosed; i++) { await page.waitForTimeout(500); const ps = (await api(`/funds/budgets/periods?project_id=${g.id}`)).j || []; allClosed = ps.length > 0 && ps.every((p) => p.closed); }
chk(allClosed, "과제 종료 → 모든 연차 마감(이벤트)");
await shot(page, "grant-closed");
await page.locator('[data-testid="proj-reopen"]').click(); await settle(page, 400);
await answer(); await settle(page, 1000);
chk(await page.locator('[data-testid="proj-edit"]').count() === 1, "교수 다시 열기 → 수정 가능");
chk(errors.filter((e) => e.kind === "pageerror").length === 0, "화면 오류 없음", JSON.stringify(errors.filter((e) => e.kind === "pageerror")));
await api(`/projects/projects/${g.id}`, "DELETE");
await ctx.close();
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
await b.close();

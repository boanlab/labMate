// 연차별 예산 — 과제 기간 이벤트로 연차 구간이 생기고, 연차별 편성·집행·이월이 맞게 돌아가는지
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE } from "./personas.mjs";
const b = await newBrowser();
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const TAG = "BY" + Date.now().toString().slice(-5);
// KST 오늘 기준으로 '작년 시작 ~ 내후년 끝' 과제를 만든다 → 지금은 2차년도
const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
const y = Number(today.slice(0, 4));
const md = today.slice(5);                     // 해당 연도 시작 = 오늘에서 한 달쯤 전(지금 연차 안에 오늘이 들도록)
const ys = new Date(Date.UTC(y, Number(md.slice(0, 2)) - 2, 1)).toISOString().slice(0, 10);

const { ctx, page, errors } = await newPage(b, { w: 1440, h: 900 });
await uiLogin(page, P.prof.email);
const api = (path, method = "GET", body) => page.evaluate(async ([p, m, bd]) => {
  const r = await fetch("/api" + p, { method: m, headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("lm_access") }, body: bd ? JSON.stringify(bd) : undefined });
  let j = null; try { j = await r.json(); } catch { /* 204 */ }
  return { s: r.status, j };
}, [path, method, body]);

const start = `${Number(ys.slice(0, 4)) - 1}${ys.slice(4)}`;     // 1년 전 같은 날 → 1차년도
const end = `${y + 2}-12-31`;
const me = (await api("/members/me")).j;
const g = (await api("/projects/projects", "POST", { code: TAG, name: `${TAG} 연차 예산 검증`, kind: "grant", category: "과제", agency: "NRF",
  start, end, lead_id: me.id, pm_id: me.id, members: [], meta: { year_start: ys, year_end: "" } })).j;
chk(!!g?.id, "검증용 과제 생성", `${start} ~ ${end}, 해당 연도 시작 ${ys}`);

// projects → (이벤트) → funds 연차 구간
let periods = [];
for (let i = 0; i < 20 && !periods.length; i++) { await page.waitForTimeout(500); periods = (await api(`/funds/budgets/periods?project_id=${g.id}`)).j || []; }
const cur = periods.find((p) => p.current);
chk(periods.length >= 3 && cur?.year_no === 2, "과제 기간 이벤트 → 연차 구간 생성, 지금 2차", JSON.stringify(periods.map((p) => `${p.year_no}:${p.start}~${p.end}${p.current ? "*" : ""}`)));

// 화면: 연차 칩 · 2차 편성 → 이월 → 3차에 반영
await page.goto(`${BASE}/budget`); await settle(page, 1200);
await page.locator('[data-testid="bg-filter"]').getByText("전체").click(); await settle(page, 500);
await page.locator(`[data-testid="bg-row-${TAG}"]`).click(); await settle(page, 1500);
const chips = await page.locator('[data-testid="bg-years"]').innerText().catch(() => "");
chk(/2차 · 지금/.test(chips), "예산 화면에 연차 선택(지금 연차 표시)", chips.replace(/\n/g, " "));
const set = await api("/funds/budgets/set", "POST", { project_id: g.id, category: "재료비", allocated: 1000000, year_no: 2, reason: "검증" });
chk(set.s === 200 && set.j.year_no === 2, "2차 재료비 100만 원 편성");
const ex = await api("/funds/expenses", "POST", { project_id: g.id, category: "재료비", title: `${TAG} 집행`, amount: 300000, claim_date: today });
chk(ex.s === 201 && ex.j.year_no === 2, "오늘 날짜 집행 → 2차에서 차감", `year_no=${ex.j?.year_no}`);
await page.reload(); await settle(page, 1200);
await page.locator('[data-testid="bg-filter"]').getByText("전체").click(); await settle(page, 400);
await page.locator(`[data-testid="bg-row-${TAG}"]`).click(); await settle(page, 1500);
// 이월 버튼 → 금액·사유 입력
await page.locator('[data-testid="bg-carry-btn-재료비"]').click(); await settle(page, 400);
const dlg = page.locator(".modal").last();
await dlg.locator("input").fill("200000"); await dlg.getByRole("button", { name: /^확인$/ }).click(); await settle(page, 400);
await page.locator(".modal").last().locator("input").fill("연말 잔액 이월"); await page.locator(".modal").last().getByRole("button", { name: /^확인$/ }).click();
await settle(page, 1500);
const carry2 = await page.locator('[data-testid="bg-carry-재료비"]').innerText();
chk(/200,000/.test(carry2) && /−/.test(carry2), "2차 이월 열에 −200,000", carry2.replace(/\n/g, " "));
await page.locator('[data-testid="bg-years"]').getByText(/^3차/).click(); await settle(page, 1200);
const carry3 = await page.locator('[data-testid="bg-carry-재료비"]').innerText();
chk(/\+.*200,000/.test(carry3), "3차 이월 열에 +200,000", carry3.replace(/\n/g, " "));
await shot(page, "budget-years");
// 2차 잔액은 50만 → 60만 집행은 막힌다
const over = await api("/funds/expenses", "POST", { project_id: g.id, category: "재료비", title: `${TAG} 초과`, amount: 600000, claim_date: today });
chk(over.s === 409 && /2차/.test(over.j?.detail || ""), "2차 잔액(50만) 초과 집행 차단", over.j?.detail);
// 대시보드·집행 화면은 지금 연차 행만
const curRows = (await api("/funds/budgets?current=true")).j.filter((r) => r.project_id === g.id);
chk(curRows.length > 0 && curRows.every((r) => r.year_no === 2), "current=true → 지금 연차(2차) 행만");
chk(errors.filter((e) => e.kind === "pageerror").length === 0, "화면 오류 없음", JSON.stringify(errors.filter((e) => e.kind === "pageerror")));

// 정리 — 과제 삭제 → 연차 구간도 지워진다
await api(`/funds/expenses/${ex.j.id}`, "DELETE");
await api(`/projects/projects/${g.id}`, "DELETE");
let gone = false;
for (let i = 0; i < 20 && !gone; i++) { await page.waitForTimeout(500); gone = !((await api(`/funds/budgets/periods?project_id=${g.id}`)).j || []).length; }
chk(gone, "과제 삭제 → 연차 구간 정리");
await ctx.close();
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
await b.close();

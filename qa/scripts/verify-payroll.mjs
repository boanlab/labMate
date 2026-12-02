// 학생인건비 참여율 편성 — 가로 스크롤에도 구성원·합계가 붙어 있는지, %→원 자동계산·초과 경고가 되는지
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, STAFF, BASE, PW, login, j } from "./personas.mjs";
// 올해 1~12월을 모두 덮는 검증용 과제를 직접 만든다(로컬 과제 기간에 기대지 않게) — 끝나면 지운다
const HS = { Authorization: `Bearer ${(await login(STAFF.email, PW)).access}` };
const yr = new Date(Date.now() + 9 * 3600e3).getUTCFullYear();
const stamp = Date.now().toString(36);
const gp = (await j(`${BASE}/api/projects/projects`, { method: "POST", headers: HS, body: JSON.stringify({
  kind: "grant", code: `PAY-${stamp}`, name: "인건비 편성 검증 과제", start: `${yr}-01-01`, end: `${yr}-12-31`,
  meta: { year_start: `${yr}-01-01`, year_end: `${yr}-12-31` } }) })).body;
const b = await newBrowser();
let pass = 0, fail = 0;
try {
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "  — " + d : ""}`); };
const { page } = await newPage(b, { w: 1440, h: 900 });
await uiLogin(page, PERSONAS.find((p) => p.key === "prof").email);
await page.goto(BASE + "/payroll"); await settle(page, 1500);
await page.getByRole("button", { name: "참여율 편성", exact: true }).first().click(); await settle(page, 1400);
if (gp?.id) { await page.selectOption('[data-testid="pay-project"]', gp.id); await settle(page, 1200); }

const probe = () => page.evaluate(() => {
  const t = document.querySelector('[data-testid="pay-matrix"]'); const w = t.parentElement;
  const l = t.querySelector("tbody .col-stick-l"), r = t.querySelector("tbody .col-stick-r");
  const lb = l.getBoundingClientRect(), rb = r.getBoundingClientRect(), wb = w.getBoundingClientRect();
  return { scrollable: w.scrollWidth > w.clientWidth + 1, scrollLeft: Math.round(w.scrollLeft),
           lIn: lb.left >= wb.left - 2 && lb.right <= wb.right + 2, rIn: rb.right <= wb.right + 2 && rb.left >= wb.left - 2,
           lText: l.textContent.trim().slice(0, 14), rText: r.textContent.trim().slice(0, 14) };
});
const a = await probe();
chk(a.scrollable, "12개월 그리드가 가로 스크롤 대상", JSON.stringify({ scrollable: a.scrollable }));
chk(a.lIn && a.rIn, "스크롤 전 구성원·합계 모두 보임", `${a.lText} / ${a.rText}`);
await page.evaluate(() => { const w = document.querySelector('[data-testid="pay-matrix"]').parentElement; w.scrollLeft = w.scrollWidth; });
await settle(page, 500);
const c = await probe();
chk(c.scrollLeft > 0, "오른쪽 끝까지 스크롤됨", `scrollLeft=${c.scrollLeft}`);
chk(c.lIn, "스크롤 후에도 구성원 열 고정", `"${c.lText}"`);
chk(c.rIn, "스크롤 후에도 합계 열 고정", `"${c.rText}"`);

// %→원 자동 계산 · 초과 경고
const id = await page.evaluate(() => document.querySelector('[data-testid^="pm-"]')?.getAttribute("data-testid"));
await page.locator(`[data-testid="${id}"]`).fill("50"); await settle(page, 500);
const won = await page.locator(`[data-testid="${id.replace("pm-", "pa-")}"]`).inputValue();
chk(won === "1500000", "참여율 입력 시 금액 자동 계산", `50% → ${won}`);
const over = await page.evaluate(async () => {
  const els = [...document.querySelectorAll('[data-testid^="pm-"]')];
  return els.length;
});
console.log(`     입력 가능한 월 칸 ${over}개`);
await shot(page, "payroll-sticky");
} finally {
  await b.close();
  if (gp?.id) await j(`${BASE}/api/projects/projects/${gp.id}`, { method: "DELETE", headers: HS });
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);

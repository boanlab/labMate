// 업무일지 — 한 번 적은 일은 끝낼 때까지 따라온다
//  · 그저께 적고 못 끝낸 일이 오늘 목록에 'MM-DD부터'로 보임('남은 일 가져오기' 버튼 없음)
//  · 오늘 제목을 고치면 그저께 기록도 같은 줄이라 함께 바뀜
//  · 오늘 완료하면 내일부터 안 보이고, 어제 화면에서는 '진행 중'으로 남음 · 완료를 풀면 다시 따라옴
//  · 주간 보고: 기간에 걸친 구간과 완료·진행 중이 항목마다
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { kst, stamp, auth, api, Cleanup } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const H = await auth(P.under.email);
const clean = new Cleanup();
const day = (n) => kst(n);
const list = async (d) => (await api(H).get(`/api/projects/dailylogs?start=${d}&end=${d}`)) || [];

const T0 = `이어지는 일 ${stamp}`;
const lg = (await api(H).post("/api/projects/dailylogs", { date: day(-2), title: T0, project_id: "", order: 0 })).body;
if (lg?.id) clean.add(() => api(H).del(`/api/projects/dailylogs/${lg.id}`));
chk(!!lg?.id && (await list(day(0))).some((l) => l.id === lg.id), "그저께 적고 못 끝낸 일이 오늘 조회에 나옴");

const b = await newBrowser();
try {
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.under.email);
  await page.goto(`${BASE}/daily`); await settle(page, 1300);
  chk(!(await page.locator('[data-testid="daily-carry"]').count()), "'남은 일 가져오기' 버튼 없음");
  const since = await page.locator(`[data-testid="daily-since-${lg?.id}"]`).innerText().catch(() => "");
  chk(since === `${day(-2).slice(5)}부터`, "오늘 화면에 'MM-DD부터'로 이어져 보임", since);

  // 제목 고치기 — 같은 줄
  const row = page.locator(`[data-testid="daily-row-${lg?.id}"]`);
  const T1 = `${T0} (고침)`;
  await row.locator('input[aria-label="할 일"]').fill(T1); await row.locator('input[aria-label="할 일"]').press("Tab"); await settle(page, 800);
  chk((await list(day(-2))).find((l) => l.id === lg?.id)?.title === T1, "오늘 고친 제목이 그저께 기록에도(같은 줄)");

  // 오늘 완료
  await page.locator(`[data-testid="daily-done-${lg?.id}"]`).check(); await settle(page, 800);
  chk(!(await list(day(1))).some((l) => l.id === lg?.id), "오늘 완료하면 내일부터 따라오지 않음");
  const y = (await list(day(-1))).find((l) => l.id === lg?.id);
  chk(!!y && y.done_date === day(0), "어제 조회에는 남고 끝낸 날은 오늘", JSON.stringify(y && { done: y.done, dd: y.done_date }));
  await page.click('[data-testid="daily-prev"]'); await settle(page, 600);
  chk(!(await page.locator(`[data-testid="daily-done-${lg?.id}"]`).isChecked()), "어제 화면에서는 아직 '진행 중'(체크 안 됨)");
  await page.click('[data-testid="daily-next"]'); await settle(page, 600);

  // 주간 보고 — 구간과 상태(완료). 월요일 전에 적은 일이면 월요일부터로 잘린다
  await page.click('[data-testid="daily-report"]'); await settle(page, 800);
  const rep = await page.locator('[data-testid="daily-report-out"]').inputValue().catch(() => "");
  const line = rep.split("\n").find((x) => x.includes(T1)) || "";
  chk(/^- \d{2}-\d{2}(~\d{2}-\d{2})? /.test(line) && line.endsWith("(완료)") && line.includes(day(0).slice(5)), "보고: 걸친 구간과 '완료'", line);

  // 완료 풀기 — 다시 따라온다
  await page.locator(`[data-testid="daily-done-${lg?.id}"]`).uncheck(); await settle(page, 800);
  chk((await list(day(1))).some((l) => l.id === lg?.id), "완료를 풀면 내일도 다시 따라옴");
  await ctx.close();
} finally {
  await b.close();
  await clean.run();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

// 사람을 고르는 자리에서 퇴사자 빼기
//  · 일정 참석자·회의 참석자 칩에 비활성(퇴사) 구성원이 나오지 않음
//  · 이미 담당자로 골라 둔 업무(완료한 것 — 진행 중 업무는 퇴사 때 서버가 담당을 비운다)를 열면 그 사람이 그대로 남아 있음
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { kst, stamp, auth, api, Cleanup } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const HP = await auth(P.prof.email);
const clean = new Cleanup();

// 준비: 구성원 하나 만들어 업무 담당자로 지정한 뒤 비활성화
const name = `퇴사검증${String(stamp).slice(-4)}`;
const u = (await api(HP).post("/api/members/users", { email: `left-${stamp}@qa.kloud.zone`, name, role: "master", temp_password: `Tmp-${stamp}-pw` })).body;
const pr = (await api(HP).post("/api/projects/projects", { kind: "activity", code: `PK-${stamp}`, name: `퇴사자 선택 검증 ${stamp}` })).body;
if (pr?.id) clean.add(() => api(HP).del(`/api/projects/projects/${pr.id}`));
if (u?.id) clean.add(() => api(HP).del(`/api/members/users/${u.id}`));
const tk = pr?.id && u?.id ? (await api(HP).post(`/api/projects/projects/${pr.id}/tasks`, { title: `퇴사자 담당 업무 ${stamp}`, assignee_id: u.id, status: "완료", due: kst(-1), body: "", link: "", files: [] })).body : null;
if (u?.id) await api(HP).patch(`/api/members/users/${u.id}`, { active: false });
chk(!!u?.id && !!tk?.id, "준비: 담당 업무가 있는 구성원을 비활성화", JSON.stringify({ u: u?.id, tk: tk?.id }));

const b = await newBrowser();
try {
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email);
  const chips = (sel) => page.evaluate((sel) => [...document.querySelectorAll(`${sel} .chip`)].map((e) => e.innerText.trim()), sel);

  await page.goto(`${BASE}/calendar`); await settle(page, 1200);
  await page.click('[data-testid="event-add-open"]'); await settle(page, 500);
  await page.selectOption('[data-testid="ev-scope"]', "구성원 선택"); await settle(page, 300);
  const ev = await chips('[data-testid="ev-attendees"]');
  chk(ev.length > 0 && !ev.includes(name), "일정 참석자: 퇴사자 없음", JSON.stringify(ev.filter((n) => n.startsWith("퇴사"))));

  await page.goto(`${BASE}/meetings`); await settle(page, 1200);
  await page.click('[data-testid="meeting-add-open"]'); await settle(page, 600);
  const mt = await chips('[data-testid="mt-attendees"]');
  chk(mt.length > 0 && !mt.includes(name), "회의 참석자: 퇴사자 없음", JSON.stringify(mt.filter((n) => n.startsWith("퇴사"))));

  // 이미 골라 둔 업무 — 수정 폼의 담당자에 그대로
  await page.goto(`${BASE}/projects?open=${pr?.id}`); await settle(page, 1300);
  await page.getByText(`퇴사자 담당 업무 ${stamp}`).first().click(); await settle(page, 600);
  await page.click('[data-testid="task-edit"]'); await settle(page, 600);
  const sel = await page.evaluate(() => {
    const s = [...document.querySelectorAll('[data-testid="task-form"] select')].find((e) => e.previousElementSibling?.textContent?.includes("담당자"));
    return s ? { val: s.value, text: s.selectedOptions[0]?.textContent || "" } : null;
  });
  chk(!!sel && sel.val === u?.id && sel.text === name, "이미 담당자인 업무: 퇴사자가 그대로 선택돼 있음", JSON.stringify(sel));
  await ctx.close();
} finally {
  await b.close();
  await clean.run();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

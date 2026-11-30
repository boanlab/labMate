// 마일스톤 — 과제 상세에서 등록·완료·삭제, 참여자 알림, 캘린더 표시, 비참여자 차단
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE } from "./personas.mjs";
const b = await newBrowser();
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const TAG = "MS" + Date.now().toString().slice(-5);
// 서버는 KST 기준으로 남은 일수를 센다 — 오늘(KST)로 잡아 캘린더도 이번 달에 뜨게 한다
const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
const year = today.slice(0, 4);

// 지도교수: 과제를 만들고(박사과정 참여) 상세 화면에서 마일스톤을 단다
let gid = "";
{
  const { ctx, page, errors } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email);
  gid = await page.evaluate(async ([tag, y]) => {
    const H = { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("lm_access") };
    const us = await (await fetch("/api/members/users", { headers: H })).json();
    const me = await (await fetch("/api/members/me", { headers: H })).json();
    const phd = us.find((u) => u.name === "이박사");
    const r = await fetch("/api/projects/projects", { method: "POST", headers: H, body: JSON.stringify({
      code: tag, name: `${tag} 마일스톤 검증 과제`, kind: "grant", category: "과제", agency: "NRF",
      start: `${y}-01-01`, end: `${Number(y) + 1}-12-31`, lead_id: me.id, pm_id: me.id, members: [phd.id] }) });
    return r.ok ? (await r.json()).id : "";
  }, [TAG, year]);
  chk(!!gid, "검증용 과제 생성");
  await page.goto(`${BASE}/grants?open=${gid}`); await settle(page, 1500);
  chk(await page.locator('[data-testid="milestones"]').count() === 1, "과제 상세에 마일스톤 카드");
  await page.locator('[data-testid="ms-name"]').fill(`${TAG} 중간보고`);
  await page.locator('[data-testid="ms-new-due"]').fill(today);
  await page.locator('[data-testid="ms-add"]').click(); await settle(page, 900);
  const card = page.locator('[data-testid="milestones"]');
  const txt = await card.innerText();
  chk(txt.includes(`${TAG} 중간보고`) && /오늘/.test(txt), "등록 → 목록에 뜨고 '오늘' 표시", txt.replace(/\n/g, " ").slice(0, 120));
  chk(/0\/1 완료/.test(await page.locator('[data-testid="ms-count"]').innerText()), "완료 집계 0/1");
  const done = card.locator('input[type="checkbox"]').first();
  await done.check(); await settle(page, 800);
  chk(/1\/1 완료/.test(await page.locator('[data-testid="ms-count"]').innerText()), "완료 체크 → 1/1");
  await card.locator('input[type="checkbox"]').first().uncheck(); await settle(page, 800);
  chk(/0\/1 완료/.test(await page.locator('[data-testid="ms-count"]').innerText()), "완료 해제 → 0/1(알림 검증을 위해 되돌림)");
  // 과제 기간 밖 마감은 서버가 막고 화면에 이유가 뜬다
  await page.locator('[data-testid="ms-name"]').fill(`${TAG} 기간 밖`);
  await page.evaluate(() => { const i = document.querySelector('[data-testid="ms-new-due"]'); i.removeAttribute("min"); i.removeAttribute("max"); });
  await page.locator('[data-testid="ms-new-due"]').fill("2099-01-01");
  await page.locator('[data-testid="ms-add"]').click(); await settle(page, 800);
  const errTxt = await page.locator('[data-testid="ms-error"]').innerText().catch(() => "");
  chk(/기간/.test(errTxt), "과제 기간 밖 마감 → 안내", errTxt);
  await shot(page, "ms-detail");
  chk(errors.filter((e) => e.kind === "pageerror").length === 0, "화면 오류 없음", JSON.stringify(errors.filter((e) => e.kind === "pageerror")));
  await ctx.close();
}

// 박사과정(참여자): 알림과 캘린더에 뜬다
{
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.phd.email); await settle(page, 1600);
  await page.locator('[data-testid="notif-bell"]').click(); await settle(page, 1400);
  const txt = await page.locator('[data-testid="notif-pop"]').innerText();
  chk(/마일스톤 D-0/.test(txt) && txt.includes(`${TAG} 중간보고`), "참여자 알림에 마일스톤 D-0", (txt.match(/마일스톤[\s\S]{0,60}/) || [""])[0].replace(/\n/g, " "));
  await page.goto(BASE + "/calendar"); await settle(page, 1800);
  const has = await page.evaluate(async (title) => {
    if (document.body.innerText.includes(title)) return true;
    for (const c of [...document.querySelectorAll(".cal .day, .cal td")]) {
      if (!/\+\d+건/.test(c.textContent || "")) continue;
      c.click(); await new Promise((r) => setTimeout(r, 400));
      const m = [...document.querySelectorAll(".modal")].find((e) => e.getClientRects().length);
      const hit = !!m && m.textContent.includes(title);
      document.querySelector(".modal-ovl")?.click(); await new Promise((r) => setTimeout(r, 200));
      if (hit) return true;
    }
    return false;
  }, `${TAG} 중간보고`);
  chk(has, "참여자 캘린더에 마일스톤 표시");
  // 참여자는 상세에서 편집 가능
  await page.goto(`${BASE}/grants?open=${gid}`); await settle(page, 1500);
  chk(await page.locator('[data-testid="ms-form"]').count() === 1, "참여자에게 추가 폼 표시");
  await ctx.close();
}

// 학부연구생(비참여): 과제 마일스톤을 API 로도 못 본다
{
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.under.email);
  const st = await page.evaluate(async (id) => {
    const H = { Authorization: "Bearer " + localStorage.getItem("lm_access") };
    const a = (await fetch(`/api/projects/projects/${id}/milestones`, { headers: H })).status;
    const all = await (await fetch("/api/projects/milestones", { headers: H })).json();
    return { a, leaked: all.some((m) => m.project_id === id) };
  }, gid);
  chk(st.a === 404 && !st.leaked, "비참여자는 마일스톤 조회 불가", JSON.stringify(st));
  await ctx.close();
}

// 정리 — 검증용 과제 삭제(마일스톤도 함께 정리된다)
{
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email);
  const gone = await page.evaluate(async (id) => {
    const H = { Authorization: "Bearer " + localStorage.getItem("lm_access") };
    await fetch(`/api/projects/projects/${id}`, { method: "DELETE", headers: H });
    const all = await (await fetch("/api/projects/milestones", { headers: H })).json();
    return !all.some((m) => m.project_id === id);
  }, gid);
  chk(gone, "과제 삭제 → 마일스톤도 정리");
  await ctx.close();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
await b.close();

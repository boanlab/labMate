// 삭제 위치·모양 통일
//  · 어디서나 빨간 밑줄 글자(.del-link) — 회색 버튼이나 머리글 버튼으로 섞여 있지 않음
//  · 폼: [저장][취소] 다음, 버튼 줄 오른쪽 끝
//  · 상세 화면: 내용 아래 오른쪽 'OO 삭제'(업무 상세도 머리글이 아니라 본문 아래)
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { kst, stamp, auth, api, Cleanup } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const HP = await auth(P.prof.email);
const clean = new Cleanup();
const meId = (await api(HP).get("/api/members/me")).id;
const post = (await api(HP).post("/api/boards/posts", { title: `삭제 위치 검증 ${stamp}`, body: "", cat: "정보공유" })).body;
if (post?.id) clean.add(() => api(HP).del(`/api/boards/posts/${post.id}`));
const pr = (await api(HP).post("/api/projects/projects", { kind: "activity", code: `DL-${stamp}`, name: `삭제 위치 검증 ${stamp}` })).body;
let task;
if (pr?.id) {
  clean.add(() => api(HP).del(`/api/projects/projects/${pr.id}`));
  task = (await api(HP).post(`/api/projects/projects/${pr.id}/tasks`, { title: `삭제 위치 업무 ${stamp}`, assignee_id: meId, status: "진행 중", due: kst(2), body: "", link: "", files: [] })).body;
}
const asset = (await api(HP).post("/api/resource/assets", { asset_class: "연구실", asset_no: `DL-${stamp}`, name: `삭제 위치 자산 ${stamp}`, spec: "", model: "" })).body;
if (asset?.id) clean.add(() => api(HP).del(`/api/resource/assets/${asset.id}`));

// 화면에 보이는 '삭제' 버튼들의 모양·자리
const probe = (page, scope) => page.evaluate((scope) => {
  const root = document.querySelector(scope) || document;
  return [...root.querySelectorAll("button")].filter((b) => b.getClientRects().length && /삭제$/.test(b.innerText.trim()) && !b.closest('[data-testid="app-dialog"]'))
    .map((b) => {
      const par = b.parentElement, pb = par.getBoundingClientRect(), bb = b.getBoundingClientRect();
      const sibs = [...par.children].filter((e) => e.getClientRects().length);
      return { t: b.innerText.trim(), link: b.classList.contains("del-link"), last: sibs[sibs.length - 1] === b, right: Math.round(pb.right - bb.right), inHead: !!b.closest(".modal-h,.card-h") };
    });
}, scope);
const ok = (xs) => xs.length > 0 && xs.every((x) => x.link && x.last && x.right <= 24 && !x.inHead);

const b = await newBrowser();
try {
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.prof.email);

  await page.goto(`${BASE}/board?open=${post?.id}`); await settle(page, 1200);
  let r = await probe(page, '[data-testid="page-board"]');
  chk(ok(r), "게시글 상세: 내용 아래 오른쪽 '게시물 삭제' 글자 링크", JSON.stringify(r));

  await page.goto(`${BASE}/projects?open=${pr?.id}`); await settle(page, 1300);
  r = await probe(page, "main");
  chk(ok(r), "프로젝트 상세: 오른쪽 아래 '프로젝트 삭제'", JSON.stringify(r));

  await page.getByText(`삭제 위치 업무 ${stamp}`).first().click(); await settle(page, 700);
  const head = await page.evaluate(() => [...document.querySelectorAll('[data-testid="task-modal"] .modal-h button')].map((e) => e.innerText.trim()));
  chk(!head.includes("삭제") && head.includes("수정"), "업무 상세: 머리글엔 수정·닫기만", JSON.stringify(head));
  r = await probe(page, '[data-testid="task-modal"]');
  chk(ok(r) && r[0].t === "업무 삭제", "업무 상세: 본문 아래 오른쪽 '업무 삭제'", JSON.stringify(r));
  await page.keyboard.press("Escape"); await settle(page, 400);

  await page.goto(`${BASE}/assets`); await settle(page, 1200);
  const s = page.locator('input[placeholder*="검색"]').first(); await s.fill(`DL-${stamp}`); await settle(page, 400);
  await page.click(`[data-testid="as-edit-${asset?.id}"]`); await settle(page, 600);
  r = await probe(page, "form");
  chk(ok(r), "자산 수정 폼: 버튼 줄 오른쪽 끝 '삭제'", JSON.stringify(r));

  // 남은 회색 '삭제' 버튼이 없는지 — 소스가 아니라 화면 기준으로 몇 곳 더
  const stray = [];
  for (const p of ["/calendar", "/notices", "/meetings", "/philosophy"]) {
    await page.goto(BASE + p); await settle(page, 900);
    const xs = await page.evaluate(() => [...document.querySelectorAll("button.btn")].filter((b) => b.getClientRects().length && /^삭제$/.test(b.innerText.trim())).map((b) => b.outerHTML.slice(0, 80)));
    if (xs.length) stray.push([p, xs]);
  }
  chk(!stray.length, "회색 버튼 모양의 '삭제'가 남아 있지 않음", JSON.stringify(stray));
  await ctx.close();

  // 휴대폰 — 상세 삭제가 화면 안에
  {
    const { ctx, page } = await newPage(b, { w: 390, h: 844 });
    await uiLogin(page, P.prof.email);
    await page.goto(`${BASE}/board?open=${post?.id}`); await settle(page, 1200);
    const x = await page.evaluate(() => { const e = document.querySelector('[data-testid="post-del"]'); const r = e?.getBoundingClientRect(); return r && { r: Math.round(r.right), w: innerWidth }; });
    chk(!!x && x.r <= x.w, "휴대폰: '게시물 삭제'가 화면 안", JSON.stringify(x));
    await ctx.close();
  }
} finally {
  await b.close();
  await clean.run();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

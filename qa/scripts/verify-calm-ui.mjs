// 화면 간소화 — 확인창·표·대시보드·안내 문장
//  · 확인창: 한 줄 질문 + 흐린 보충 설명, 버튼은 '확인'이 아니라 하는 일('삭제')
//  · 표: 결재함 문서번호·유형이 잘리지 않음, 아무도 안 채운 컬럼은 숨김, 휴대폰에선 날짜를 짧게
//  · 빈 목록 안내(여러 칸 합친 줄)는 잘리지 않고 접힘
//  · 대시보드: 지도교수에게 '근태 해당 없음' 카드 없음, 연구원 현황은 한 줄 칩, 휴대폰은 출퇴근 다음 바로 내 할 일
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { kst, stamp, auth, api, Cleanup } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const [HP, HD] = [await auth(P.prof.email), await auth(P.phd.email)];
const clean = new Cleanup();

// 준비: 게시글 하나(삭제 확인창용), phd 에게 업무 하나(대시보드 내 할 일)
const post = (await api(HD).post("/api/boards/posts", { title: `간소화 검증 글 ${stamp}`, body: "", cat: "정보공유" })).body;
if (post?.id) clean.add(() => api(HD).del(`/api/boards/posts/${post.id}`));
const phdId = (await api(HD).get("/api/members/me")).id;
const pr = (await api(HP).post("/api/projects/projects", { kind: "activity", code: `CU-${stamp}`, name: `간소화 검증 ${stamp}` })).body;
if (pr?.id) {
  clean.add(() => api(HP).del(`/api/projects/projects/${pr.id}`));
  await api(HP).post(`/api/projects/projects/${pr.id}/tasks`, { title: `간소화 검증 업무 ${stamp}`, assignee_id: phdId, status: "진행 중", due: kst(2), body: "", link: "", files: [] });
}

const b = await newBrowser();
try {
  // 1) 확인창 — 삭제
  {
    const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
    await uiLogin(page, P.phd.email);
    await page.goto(`${BASE}/board?open=${post?.id}`); await settle(page, 1200);
    await page.click('[data-testid="post-del"]'); await settle(page, 400);
    const d = await page.evaluate(() => {
      const el = document.querySelector('[data-testid="app-dialog"]');
      return el && { msg: el.querySelector(".dlg-msg")?.innerText || "", head: !!el.querySelector(".modal-h"), ok: el.querySelector('[data-testid="dialog-ok"]')?.innerText, cancel: el.querySelector('[data-testid="dialog-cancel"]')?.innerText };
    });
    chk(!!d && d.ok === "삭제" && d.cancel === "취소", "삭제 확인창: 버튼이 '삭제'", JSON.stringify(d));
    chk(!!d && !d.head && d.msg.length <= 30, "확인창: 머리글 없이 짧은 질문 한 줄", JSON.stringify(d));
    await page.click('[data-testid="dialog-cancel"]'); await settle(page, 400);
    chk((await api(HD).get(`/api/boards/posts/${post?.id}`))?.id === post?.id, "취소하면 지워지지 않음");

    // 작성 중 닫기 — '계속 작성' / '버리고 닫기'
    await page.goto(`${BASE}/projects?open=${pr?.id}`); await settle(page, 1200);
    const add = page.getByRole("button", { name: "+ 업무 추가", exact: true });
    if (await add.count()) {
      await add.click(); await settle(page, 500);
      await page.locator('[data-testid="tf-title"]').fill("작성 중");
      await page.keyboard.press("Escape"); await settle(page, 500);
      const btns = await page.evaluate(() => [...document.querySelectorAll('[data-testid="app-dialog"] .modal-f button')].map((e) => e.innerText));
      chk(JSON.stringify(btns) === '["계속 작성","버리고 닫기"]', "이탈 확인창: '계속 작성' / '버리고 닫기'", JSON.stringify(btns));
    } else chk(false, "업무 추가 버튼 없음");
    await ctx.close();
  }

  // 2) 표 — PC
  {
    const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
    await uiLogin(page, P.prof.email);
    await page.goto(`${BASE}/approvals`); await settle(page, 1300);
    const cut = await page.evaluate(() => {
      const t = document.querySelector('[data-testid="appr-inbox"]'); if (!t) return null;
      return [...t.querySelectorAll("tbody tr")].flatMap((tr) => [...tr.children].slice(0, 2)).filter((td) => !td.colSpan || td.colSpan === 1)
        .filter((td) => td.scrollWidth > td.clientWidth + 1).map((td) => td.innerText);
    });
    chk(Array.isArray(cut) && cut.length === 0, "결재함: 문서번호·유형이 잘리지 않음", JSON.stringify(cut));

    const users = await api(HP).get("/api/members/users");
    await page.goto(`${BASE}/members`); await settle(page, 1200);
    const heads = await page.evaluate(() => [...document.querySelectorAll('[data-testid="member-table"] thead th')].map((e) => e.innerText.replace(/[▲▼]/g, "").trim()));
    const want = { 과학기술인번호: users.some((u) => u.researcher_no), 최종학위: users.some((u) => u.degree), 전공: users.some((u) => u.major) };
    chk(Object.entries(want).every(([h, has]) => heads.includes(h) === has), "구성원: 아무도 안 채운 컬럼은 숨김", JSON.stringify({ heads, want }));

    const notices = await api(HP).get("/api/boards/notices");
    await page.goto(`${BASE}/notices`); await settle(page, 1200);
    const nh = await page.evaluate(() => [...document.querySelectorAll('[data-testid="notice-table"] thead th')].map((e) => e.innerText.replace(/[▲▼]/g, "").trim()));
    chk(nh.includes("마감") === (Array.isArray(notices) && notices.some((n) => n.due)), "공지: 마감 정한 공지가 없으면 마감 컬럼 숨김", JSON.stringify(nh));

    // 3) 대시보드 — 지도교수
    await page.goto(`${BASE}/`); await settle(page, 1500);
    const dp = await page.evaluate(() => ({
      att: !!document.querySelector('[data-testid="dash-attendance"]'),
      chips: document.querySelectorAll('[data-testid="dash-member-cards"] .mem-chip').length,
      h: Math.round(document.querySelector('[data-testid="dash-members"]')?.getBoundingClientRect().height || 0),
      h1: document.querySelector("h1")?.innerText || "",
    }));
    chk(!dp.att, "교수 대시보드: '내 근태 해당 없음' 카드 없음");
    chk(dp.chips > 0 && dp.h < 260, "연구원 현황: 한 줄 칩으로 낮게", JSON.stringify(dp));
    chk(!/한눈에/.test(dp.h1), "제목 꼬리말 없음", dp.h1);
    await ctx.close();
  }

  // 4) 휴대폰
  {
    const { ctx, page } = await newPage(b, { w: 390, h: 844 });
    await uiLogin(page, P.phd.email);
    await page.goto(`${BASE}/`); await settle(page, 1500);
    const order = await page.evaluate(() => {
      const y = (s) => Math.round(document.querySelector(s)?.getBoundingClientRect().top ?? -1);
      return { att: y('[data-testid="dash-attendance"]'), todo: y('[data-testid="dash-todo-card"]'), notices: y('[data-testid="kpi-notices"]') };
    });
    chk(order.att >= 0 && order.att < order.todo && order.todo < order.notices, "휴대폰 대시보드: 출퇴근 → 내 할 일 → 나머지", JSON.stringify(order));

    await page.goto(`${BASE}/board`); await settle(page, 1200);
    const bd = await page.evaluate(() => {
      const t = document.querySelector('[data-testid="board-table"]');
      const heads = [...t.querySelectorAll("thead th")].filter((e) => e.getClientRects().length).map((e) => e.innerText.replace(/[▲▼]/g, "").trim());
      const date = [...t.querySelectorAll("tbody tr")][0]?.querySelector("td:last-of-type")?.innerText;
      const cells = [...t.querySelectorAll("tbody td")].filter((e) => e.getClientRects().length).map((e) => e.innerText.trim());
      return { heads, cells: cells.slice(0, 6), over: document.documentElement.scrollWidth - innerWidth };
    });
    chk(!bd.heads.includes("분류"), "휴대폰 게시판: 분류 컬럼 숨김", JSON.stringify(bd.heads));
    chk(bd.cells.some((c) => /^\d{2}-\d{2}$/.test(c)) && !bd.cells.some((c) => /^\d{4}-\d{2}-\d{2}$/.test(c)), "휴대폰 게시판: 날짜를 월-일로", JSON.stringify(bd.cells));
    chk(bd.over <= 1, "휴대폰 게시판: 가로 넘침 없음", String(bd.over));

    // 빈 목록 안내는 잘리지 않음 — 아무것도 걸리지 않을 검색어
    await page.goto(`${BASE}/meetings`); await settle(page, 1000);
    const s = page.locator('input[placeholder*="검색"]').first();
    if (await s.count()) { await s.fill(`없는검색어${stamp}`); await settle(page, 500); }
    const empty = await page.evaluate(() => { const td = document.querySelector("table tbody td[colspan]"); return td && { cut: td.scrollWidth > td.clientWidth + 1, t: td.innerText }; });
    chk(!!empty && !empty.cut, "빈 목록 안내 줄이 잘리지 않음", JSON.stringify(empty));
    await ctx.close();
  }
} finally {
  await b.close();
  await clean.run();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

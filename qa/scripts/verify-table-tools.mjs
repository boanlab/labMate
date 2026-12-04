// 표 도구 — 머리글 클릭 정렬과 컬럼 폭 조절
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, BASE, PW, login, j } from "./personas.mjs";
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));

const TABLES = [
  { who: "prof", route: "/notices", key: "notices", table: "notice-table", col: "title", cell: 1 },
  { who: "phd", route: "/board", key: "board", table: "board-table", col: "title", cell: 2 },
  { who: "prof", route: "/meetings", key: "meetings", table: "meeting-table", col: "title", cell: 3 },
  { who: "master", route: "/leave", key: "leave", table: "leave-table", col: "period", cell: 2 },
  { who: "master", route: "/booking", key: "booking", table: "booking-table", col: "resource", cell: 1 },
  { who: "deleg", route: "/expenses", key: "expenses", table: "exp-table", col: "title", cell: 4 },
  { who: "prof", route: "/members", key: "members", table: "member-table", col: "name", cell: 1 },
  { who: "phd", route: "/tasks", key: "mytasks", table: "mytasks-table", col: "title", cell: 2 },
];
// 정렬하면 첫 행이 반드시 바뀌도록 제목이 양 끝인 행을 직접 만든다
// (로컬에 같은 제목만 여럿 있으면 오름·내림 첫 행이 같아 실패했다) — 끝나면 지운다
const HP = { Authorization: `Bearer ${(await login(P.prof.email, PW)).access}` };
const stamp = Date.now().toString(36);
const today = new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);
const cleanup = [];
for (const title of [`0000 정렬 검증 ${stamp}`, `힣힣 정렬 검증 ${stamp}`]) {
  const mk = async (path, body) => { const r = (await j(`${BASE}/api/boards/${path}`, { method: "POST", headers: HP, body: JSON.stringify(body) })).body; if (r?.id) cleanup.push(`/api/boards/${path}/${r.id}`); };
  await mk("meetings", { date: today, title });
  await mk("notices", { title, body: "" });
  await mk("posts", { title, body: "", cat: "정보공유" });
}
const b = await newBrowser();
const sessions = new Map();
try {
for (const t of TABLES) {
  if (!sessions.has(t.who)) {
    const s = await newPage(b, { w: 1440, h: 900 });
    await uiLogin(s.page, P[t.who].email);
    // 폭·정렬 모두 계정에 저장되므로 서버 쪽을 비우고 시작한다
    await s.page.evaluate(async () => {
      const H = { "Content-Type": "application/json", "X-LM-Client": "web" };
      const cur = await (await fetch("/api/members/prefs", { headers: H })).json();
      for (const k of Object.keys(cur).filter((x) => x.startsWith("colw.") || x.startsWith("sort."))) {
        await fetch(`/api/members/prefs/${encodeURIComponent(k)}`, { method: "PUT", headers: H, body: JSON.stringify({ value: null }) });
      }
    });
    sessions.set(t.who, s);
  }
  const { page } = sessions.get(t.who);
  await page.goto(BASE + t.route, { waitUntil: "domcontentloaded" }); await settle(page, 1300);
  const th = page.locator(`th[data-sort-key="${t.col}"]`);
  if (!await th.count()) { chk(false, `${t.route} 정렬 머리글(${t.col}) 없음`); continue; }
  // 칸 위치는 머리글로 찾는다 — 빈 컬럼은 숨겨지므로 고정 번호면 다른 칸을 읽는다
  const first = () => page.evaluate((c) => {
    const th = document.querySelector(`th[data-sort-key="${c}"]`); if (!th) return "";
    const n = [...th.parentElement.children].indexOf(th) + 1;
    return th.closest("table").querySelector(`tbody tr td:nth-child(${n})`)?.textContent.trim().slice(0, 24) || "";
  }, t.col);
  await th.click(); await settle(page, 500);
  const asc = await first();
  const markA = await page.evaluate((c) => document.querySelector(`th[data-sort-key="${c}"]`)?.textContent.trim().slice(-1), t.col);
  await th.click(); await settle(page, 500);
  const desc = await first();
  const markD = await page.evaluate((c) => document.querySelector(`th[data-sort-key="${c}"]`)?.textContent.trim().slice(-1), t.col);
  chk(markA === "▲" && markD === "▼", `${t.route} 정렬 방향 전환 표시`, `${markA}/${markD}`);
  chk(asc !== desc || asc === "", `${t.route} 정렬로 순서 바뀜`, `"${asc}" ↔ "${desc}"`);
  const aria = await page.getAttribute(`th[data-sort-key="${t.col}"]`, "aria-sort");
  chk(aria === "descending", `${t.route} aria-sort 반영`, String(aria));

  // 폭 조절
  const bx = await th.boundingBox();
  const delta = Math.min(90, Math.max(0, Math.round(bx.width) - 70));   // 최소 폭(56) 아래로 내려가지 않게
  await page.mouse.move(bx.x + bx.width - 3, bx.y + bx.height / 2);
  await page.mouse.down();
  await page.mouse.move(bx.x + bx.width - 3 - delta, bx.y + bx.height / 2, { steps: 8 });
  await page.mouse.up(); await settle(page, 500);
  const after = Math.round((await th.boundingBox()).width);
  chk(Math.abs(after - (Math.round(bx.width) - delta)) <= 4, `${t.route} 끈 만큼 폭 반영`, `${Math.round(bx.width)} → ${after} (−${delta})`);
  // 화면은 0.4초 모았다 저장한다 — 서버가 바쁘면 응답이 늦으니 몇 초까지 기다려 본다
  const saved = await page.evaluate(async (k) => {
    for (let i = 0; i < 15; i++) {
      const r = await fetch("/api/members/prefs", { headers: { "X-LM-Client": "web" } });
      const v = (await r.json())[`colw.${k}`];
      if (v) return v;
      await new Promise((res) => setTimeout(res, 200));
    }
    return null;
  }, t.key);
  chk(!!saved, `${t.route} 폭 저장(계정)`, JSON.stringify(saved || null).slice(0, 50));
  await page.reload({ waitUntil: "domcontentloaded" }); await settle(page, 1500);
  const kept = Math.round((await page.locator(`th[data-sort-key="${t.col}"]`).boundingBox()).width);
  chk(Math.abs(kept - after) <= 3, `${t.route} 새로고침 후 폭 유지`, `${after} → ${kept}`);
  const ov = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  chk(ov <= 1, `${t.route} 페이지 가로 오버플로 없음`, `${ov}px`);
}
// 이 검증이 계정에 남긴 폭·정렬을 되돌린다 — 다음 검증이 기본 화면에서 시작하도록
for (const s of sessions.values()) {
  await s.page.evaluate(async () => {
    const H = { "Content-Type": "application/json", "X-LM-Client": "web" };
    const cur = await (await fetch("/api/members/prefs", { headers: H })).json();
    for (const k of Object.keys(cur).filter((x) => x.startsWith("colw.") || x.startsWith("sort."))) {
      await fetch(`/api/members/prefs/${encodeURIComponent(k)}`, { method: "PUT", headers: H, body: JSON.stringify({ value: null }) });
    }
  }).catch(() => { /* 세션이 이미 닫혔으면 무시 */ });
  await s.ctx.close();
}
} finally {
  await b.close();
  for (const u of cleanup) await j(BASE + u, { method: "DELETE", headers: HP });
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);

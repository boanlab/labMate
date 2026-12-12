// 알림 — 열어 보기만 해서는 읽음이 되지 않고, 모두 읽음·모두 지우기로 치운다
//  · 종을 열어도 배지·굵은 표시 그대로(무엇이 새 알림인지 알 수 있게)
//  · 눌러 들어간 항목만 읽음 · '모두 읽음'은 배지만 지우고 목록은 남김
//  · 읽음 표시가 새로고침·폴링 뒤에도 남음(예전엔 첫 폴링이 옛 값으로 덮어써 되살아났다)
//  · '모두 지우기'는 받은 알림을 서버에서 지우고, 처리할 일은 종에서만 닫아 둠
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { stamp, auth, api, Cleanup } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const [HP, HD] = [await auth(P.prof.email), await auth(P.phd.email)];
const clean = new Cleanup();
const putPref = (H, k, value) => fetch(`${BASE}/api/members/prefs/${k}`, { method: "PUT", headers: { ...H, "Content-Type": "application/json" }, body: JSON.stringify({ value }) });

// 준비: phd 의 받은 알림을 비우고, 교수가 phd 글에 댓글 두 개 → phd 에게 '새 댓글' 두 건
await fetch(`${BASE}/api/boards/notifications`, { method: "DELETE", headers: HD });
for (const k of ["notif_read", "notif_hidden"]) await putPref(HD, k, null);
const post = (await api(HD).post("/api/boards/posts", { title: `알림 정리 검증 ${stamp}`, body: "", cat: "정보공유" })).body;
if (post?.id) clean.add(() => api(HD).del(`/api/boards/posts/${post.id}`));
for (const t of ["첫 댓글", "둘째 댓글"]) await api(HP).post(`/api/boards/posts/${post?.id}/comments`, { text: `${t} ${stamp}` });
clean.add(async () => { for (const k of ["notif_read", "notif_hidden"]) await putPref(HD, k, null); });

const b = await newBrowser();
try {
  const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(page, P.phd.email); await settle(page, 2500);
  const badge = () => page.evaluate(() => Number((document.querySelector('[data-testid="notif-count"]')?.textContent || "0").replace("9+", "10")));
  const rows = () => page.evaluate(() => [...document.querySelectorAll('[data-testid="notif-item"]')].map((e) => ({ t: e.innerText.split("\n").slice(0, 2).join(" "), n: e.dataset.new })));
  const openBell = async () => { if (!(await page.locator('[data-testid="notif-pop"]').count())) { await page.click('[data-testid="notif-bell"]'); await settle(page, 400); } };
  const closeBell = async () => { if (await page.locator('[data-testid="notif-pop"]').count()) { await page.click('[data-testid="notif-bell"]'); await settle(page, 300); } };

  const b0 = await badge();
  await openBell();
  const r0 = await rows();
  const mine = r0.filter((r) => r.t.includes(stamp) || r.t.includes("새 댓글"));
  chk(b0 >= 2 && mine.length >= 2 && mine.every((r) => r.n === "1"), "새 댓글 두 건이 굵게(안 읽음)", JSON.stringify({ b0, mine }));
  await closeBell(); await openBell(); await closeBell();
  chk((await badge()) === b0, "종을 열었다 닫아도 배지 그대로", `${b0}→${await badge()}`);

  // 하나 눌러 들어가면 그것만 읽음
  await openBell();
  await page.locator('[data-testid="notif-item"]', { hasText: "새 댓글" }).first().click(); await settle(page, 800);
  chk((await badge()) === b0 - 1, "눌러 들어간 항목만 읽음", `${b0}→${await badge()}`);

  // 모두 읽음 — 배지는 사라지고 목록은 남는다
  await openBell();
  const before = (await rows()).length;
  await page.click('[data-testid="notif-read-all"]'); await settle(page, 600);
  const after = await rows();
  chk((await badge()) === 0 && after.length === before && after.every((r) => r.n === "0"), "모두 읽음: 배지만 사라지고 목록은 남음", JSON.stringify({ badge: await badge(), before, after: after.length }));
  chk(await page.locator('[data-testid="notif-read-all"]').isDisabled(), "읽을 것이 없으면 '모두 읽음' 꺼짐");
  await closeBell();

  // 새로고침·폴링 뒤에도 읽음 유지
  await settle(page, 800);
  await page.reload(); await settle(page, 3000);
  await page.evaluate(() => window.dispatchEvent(new Event("focus"))); await settle(page, 1500);
  await page.reload(); await settle(page, 3000);
  chk((await badge()) === 0, "새로고침·폴링 뒤에도 읽음 표시 유지", `badge=${await badge()}`);

  // 모두 지우기 — 취소하면 그대로, 확인하면 받은 알림이 사라짐
  await openBell();
  await page.click('[data-testid="notif-clear-all"]'); await settle(page, 400);
  await page.click('[data-testid="dialog-cancel"]'); await settle(page, 400);
  chk(((await api(HD).get("/api/boards/notifications")) || []).some((n) => !n.derived), "취소하면 지우지 않음");
  await openBell();
  await page.click('[data-testid="notif-clear-all"]'); await settle(page, 400);
  await page.click('[data-testid="dialog-ok"]'); await settle(page, 1500);
  const stored = ((await api(HD).get("/api/boards/notifications")) || []).filter((n) => !n.derived);
  chk(stored.length === 0, "모두 지우기: 받은 알림이 서버에서 지워짐", String(stored.length));
  await page.reload(); await settle(page, 3000);
  await openBell();
  const left = await page.locator('[data-testid="notif-item"]').count();
  chk(left === 0, "모두 지우기: 새로고침해도 종이 비어 있음(처리할 일은 닫아 둠)", String(left));
  await closeBell();
  await ctx.close();
} finally {
  await b.close();
  await clean.run();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

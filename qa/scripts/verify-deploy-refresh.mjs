// 배포 중 흰 화면 방지
//  · 지난 배포의 조각(/assets)은 보관본에서 계속 내준다 — 열어 둔 옛 화면이 편집기를 열어도 404 가 아님
//  · 새 배포가 올라오면 열어 둔 화면에 '새 버전이 있습니다'
//  · 그래도 조각을 못 받으면 흰 화면 대신 안내(한 번만 다시 읽고, 되풀이하지 않음)
//  · 평범한 네트워크 실패로는 화면이 새로고침되지 않음
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { execSync } from "node:child_process";
import { newBrowser, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { stamp } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const status = async (p) => (await fetch(BASE + p)).status;

// 1) 보관본 — 지난 배포에만 있던 이름을 보관 폴더에 두고 받아 본다(끝나면 그 파일만 지운다)
const html = await (await fetch(BASE + "/index.html")).text();
const cur = html.match(/src="(\/assets\/index-[^"]+\.js)"/)?.[1];
chk(!!cur && (await status(cur)) === 200, "지금 배포의 번들", cur);
const old = `old-qa-${stamp}.js`;
let kept = 0;
try {
  execSync(`sudo -n docker compose exec -T frontend sh -c 'echo "/*qa*/" > /srv/keep/assets/${old}'`, { cwd: new URL("../..", import.meta.url).pathname, stdio: "ignore" });
  kept = await status(`/assets/${old}`);
} catch (e) { kept = String(e.message).slice(0, 60); }
finally { try { execSync(`sudo -n docker compose exec -T frontend rm -f /srv/keep/assets/${old}`, { cwd: new URL("../..", import.meta.url).pathname, stdio: "ignore" }); } catch { /* */ } }
chk(kept === 200, "지난 배포에만 있던 조각도 받을 수 있음(보관본)", String(kept));
chk((await status(`/assets/none-${stamp}.js`)) === 404, "어디에도 없는 이름은 404");

const b = await newBrowser();
// 서비스 워커는 /assets 를 캐시에서 먼저 내주고 index.html 도 대신 받아 와서, 화면 쪽 가로채기가 닿지 않는다 — 이 검사에서는 끈다
const freshPage = async () => {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul", serviceWorkers: "block" });
  return { ctx, page: await ctx.newPage() };
};
try {
  // 2) 새 배포 알림 — 서버의 index.html 이 다른 번들을 가리키게 한다
  {
    const { ctx, page } = await freshPage();
    await uiLogin(page, P.phd.email);
    chk(!(await page.locator('[data-testid="update-bar"]').count()), "배포가 그대로면 알림 없음");
    await page.route("**/index.html", async (r) => {
      const res = await r.fetch(); const body = (await res.text()).replace(/\/assets\/index-[^"]+\.js/, "/assets/index-NEWBUILD.js");
      await r.fulfill({ response: res, body });
    });
    await page.evaluate(() => window.dispatchEvent(new Event("focus"))); await settle(page, 1200);
    chk(await page.locator('[data-testid="update-bar"]').isVisible().catch(() => false), "새 배포가 올라오면 '새 버전이 있습니다'");
    await ctx.close();
  }

  // 3) 조각을 못 받으면 — 처음엔 조용히 한 번 다시 읽고, 곧바로 또 실패하면 흰 화면 대신 안내
  {
    const { ctx, page } = await freshPage();
    await uiLogin(page, P.phd.email);
    await page.goto(`${BASE}/board`); await settle(page, 1200);
    let loads = 0; page.on("load", () => loads++);
    await page.route(/\/assets\/HtmlEditor-[^/]+\.js$/, (r) => r.fulfill({ status: 404, body: "" }));
    await page.getByRole("button", { name: "+ 글쓰기" }).click();
    await page.waitForEvent("load", { timeout: 10000 }).catch(() => {}); await settle(page, 1500);
    const after1 = await page.evaluate(() => ({ path: location.pathname, filled: (document.getElementById("root")?.innerText || "").trim().length > 0 }));
    chk(loads === 1 && after1.filled && after1.path === "/board", "첫 실패: 조용히 한 번 다시 읽어 같은 화면으로", JSON.stringify({ loads, ...after1 }));
    await page.getByRole("button", { name: "+ 글쓰기" }).click();
    await page.waitForSelector('[data-testid="app-crash"]', { timeout: 10000 }).catch(() => {});
    const crash = await page.evaluate(() => document.querySelector('[data-testid="app-crash"]')?.innerText || "");
    chk(/새 버전/.test(crash) && /새로고침/.test(crash), "곧바로 또 실패: 흰 화면 대신 안내와 새로고침 버튼", crash.slice(0, 60) || "(안내 없음)");
    await settle(page, 2000);
    chk(loads === 1, "다시 읽기는 한 번만(되풀이 없음)", `다시 읽은 횟수 ${loads}`);
    await ctx.close();
  }

  // 4) 평범한 네트워크 실패로는 새로고침하지 않음
  {
    const { ctx, page } = await freshPage();
    await uiLogin(page, P.phd.email);
    await page.goto(`${BASE}/notices`); await settle(page, 1000);
    await page.evaluate(() => { window.__qa = 1; Promise.reject(new TypeError("Failed to fetch")); });
    await settle(page, 1500);
    chk(await page.evaluate(() => window.__qa === 1), "네트워크 실패만으로는 화면을 다시 읽지 않음");
    await ctx.close();
  }
} finally {
  await b.close();
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

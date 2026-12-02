// 메뉴·상단 바·빈 카드 정리
//  · 사이드바: '메인' 머리글 없음, 역할별로 덜 쓰는 묶음은 처음에 접혀 있음,
//    접힌 묶음 안의 화면에 있으면 그 메뉴 하나는 보임, 펴면 계정에 저장
//  · 상단 바: 인쇄·다크모드는 내 메뉴 안으로(상단 아이콘 줄임)
//  · 대시보드: 과제가 없으면 포트폴리오는 한 줄, 미체크 구성원은 회색 점
//   LM_BASE : 화면 주소(기본 http://localhost:8080)
import { newBrowser, newPage, uiLogin, settle } from "./lib.mjs";
import { BASE, PERSONAS } from "./personas.mjs";
import { auth, api } from "./seed.mjs";

let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${!ok && d ? "  — " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const KEY = "nav_groups_shut";
const setPref = (H, v) => fetch(`${BASE}/api/members/prefs/${KEY}`, { method: "PUT", headers: { ...H, "Content-Type": "application/json" }, body: JSON.stringify({ value: v }) });
// 처음 상태(설정 없음)에서 시작하고, 끝나면 원래 값으로 되돌린다
const H = { phd: await auth(P.phd.email), prof: await auth(P.prof.email) };
const before = { phd: (await api(H.phd).get("/api/members/prefs"))[KEY] ?? null, prof: (await api(H.prof).get("/api/members/prefs"))[KEY] ?? null };
await setPref(H.phd, null); await setPref(H.prof, null);

const side = (page) => page.evaluate(() => ({
  titles: [...document.querySelectorAll("aside .nav-title")].map((e) => ({ t: e.innerText.replace(/[▸▾]/g, "").trim(), open: e.getAttribute("aria-expanded") === "true" })),
  links: [...document.querySelectorAll("aside a.nav-link")].map((a) => a.getAttribute("href")),
  active: document.querySelector("aside a.nav-link.active")?.getAttribute("href") || "",
}));

const b = await newBrowser();
try {
  // 학생
  {
    const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
    await uiLogin(page, P.phd.email);
    await page.goto(`${BASE}/`); await settle(page, 1200);
    const s0 = await side(page);
    chk(!s0.titles.some((x) => x.t === "메인") && s0.links[0] === "/", "'메인' 머리글 없이 대시보드가 맨 위", JSON.stringify(s0.titles.map((x) => x.t)));
    const shut = s0.titles.filter((x) => !x.open).map((x) => x.t);
    chk(shut.includes("연구비") && shut.includes("지도") && !s0.links.includes("/payroll"), "학생: 연구비·지도 묶음은 처음에 접힘", JSON.stringify(shut));
    chk(s0.links.includes("/daily") && s0.links.includes("/leave") && s0.links.includes("/booking"), "학생: 매일 쓰는 메뉴는 펼쳐짐", JSON.stringify(s0.links));
    const fit0 = await page.evaluate(() => { const l = [...document.querySelectorAll("aside .side-nav > .nav-group")].pop(); return { bottom: Math.round(l.getBoundingClientRect().bottom), h: innerHeight }; });
    chk(fit0.bottom <= fit0.h, "학생: 1440×900 에서 사이드바가 스크롤 없이 들어감", JSON.stringify(fit0));

    await page.goto(`${BASE}/payroll`); await settle(page, 1000);
    const s1 = await side(page);
    chk(s1.active === "/payroll" && !s1.titles.find((x) => x.t === "연구비").open, "접힌 묶음의 화면에 있으면 그 메뉴만 보임", JSON.stringify(s1));

    await page.click('[data-testid="nav-group-연구비"]'); await settle(page, 600);
    const saved = (await api(H.phd).get("/api/members/prefs"))[KEY];
    chk(Array.isArray(saved) && !saved.includes("연구비") && saved.includes("지도"), "펴면 계정에 저장(나머지는 접힌 채)", JSON.stringify(saved));

    // 상단 바
    const top = await page.evaluate(() => ({
      print: !!document.querySelector('.appbar-r > [data-testid="print-page"]'),
      theme: !!document.querySelector('.appbar-r > [data-testid="theme-toggle"]'),
    }));
    chk(!top.print && !top.theme, "상단 바에 인쇄·다크모드 아이콘 없음", JSON.stringify(top));
    await page.click('[data-testid="user-menu-btn"]'); await settle(page, 200);
    const inMenu = await page.evaluate(() => ({
      print: !!document.querySelector('[data-testid="user-menu"] [data-testid="print-page"]'),
      theme: document.querySelector('[data-testid="user-menu"] [data-testid="theme-toggle"]')?.innerText || "",
    }));
    chk(inMenu.print && /화면/.test(inMenu.theme), "내 메뉴에 인쇄·밝은/어두운 화면", JSON.stringify(inMenu));
    const dark0 = await page.evaluate(() => document.body.classList.contains("dark"));
    await page.click('[data-testid="theme-toggle"]'); await settle(page, 400);
    const dark1 = await page.evaluate(() => document.body.classList.contains("dark"));
    const closed = await page.locator('[data-testid="user-menu"]').count() === 0;
    chk(dark0 !== dark1 && closed, "메뉴에서 화면 테마가 바뀌고 메뉴는 닫힘", `${dark0} → ${dark1} closed=${closed}`);
    await page.click('[data-testid="user-menu-btn"]'); await page.click('[data-testid="theme-toggle"]'); await settle(page, 300);
    await ctx.close();
  }
  // 지도교수
  {
    const { ctx, page } = await newPage(b, { w: 1440, h: 900 });
    await uiLogin(page, P.prof.email);
    await page.goto(`${BASE}/`); await settle(page, 1500);
    const s = await side(page);
    const shut = s.titles.filter((x) => !x.open).map((x) => x.t);
    chk(["연구비", "자원", "관리"].every((t) => shut.includes(t)) && s.links.includes("/approvals") && s.links.includes("/coaching"), "교수: 연구비·자원·관리는 접힘, 결재·지도는 펼쳐짐", JSON.stringify(shut));
    const fit = await page.evaluate(() => { const l = [...document.querySelectorAll("aside .side-nav > .nav-group")].pop(); return { bottom: Math.round(l.getBoundingClientRect().bottom), h: innerHeight }; });
    chk(fit.bottom <= fit.h, "교수: 1440×900 에서 사이드바가 스크롤 없이 들어감", JSON.stringify(fit));

    const dash = await page.evaluate(() => ({
      ps: !!document.querySelector('[data-testid="dash-portfolio"]'),
      empty: !!document.querySelector('[data-testid="dash-portfolio-empty"]'),
      toggle: !!document.querySelector('[data-testid="dash-pf-toggle"]'),
      grayNone: [...document.querySelectorAll('[data-testid="dash-member-cards"] .mem-chip')].filter((c) => /미체크/.test(c.title))
        .every((c) => { const probe = document.createElement("span"); probe.style.color = "var(--sub)"; document.body.appendChild(probe);
          const want = getComputedStyle(probe).color; probe.remove(); return getComputedStyle(c.querySelector("b")).color === want; }),
      nNone: [...document.querySelectorAll('[data-testid="dash-member-cards"] .mem-chip')].filter((c) => /미체크/.test(c.title)).length,
    }));
    chk(dash.ps !== dash.empty && (dash.ps || !dash.toggle), "과제가 없으면 포트폴리오는 한 줄(빈 표·접기 버튼 없음)", JSON.stringify(dash));
    chk(dash.grayNone && dash.nNone > 0, "연구원 현황: 미체크는 회색 점(경고색 아님)", JSON.stringify(dash));
    await ctx.close();
  }
} finally {
  await b.close();
  await setPref(H.phd, before.phd); await setPref(H.prof, before.prof);
}
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
process.exit(fail ? 1 : 0);

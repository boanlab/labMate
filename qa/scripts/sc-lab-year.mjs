// 연구실 1년 운영 시나리오 — 교수·랩장(위임)·박사·석사·학부·행정조교가 함께 쓰는 흐름을 끝까지 따라간다.
//  1) 행정이 연구과제 등록(참여연구원 박사·석사), 1차 예산 편성
//  2) 석사가 구매 품의(금액·비목·과제, 참조=행정) → 교수 승인 → 행정 집행 화면에 '품의 초안' → 행정이 맡아 처리
//  3) 박사가 논문 실적(투고→게재확정) 직접 등록 → 교수 '확인 대기' → 확인 → 과제 성과에 반영
//  4) 석사가 연구노트 제출 → 지도교수 자동 공유 + 알림 링크로 그 노트가 열림
//  5) 교수 부재(대결=랩장) → 학부생 보고 문서가 랩장에게 감
//  6) 행정: 세미나실 예약, 환경설정(마스터데이터), 교수: 감사로그
//  7) 졸업생 오프보딩 — 멈춘 결재 일괄 인계, 업무 담당 해제
import { newBrowser, newPage, uiLogin, settle, shot } from "./lib.mjs";
import { PERSONAS, STAFF, BASE } from "./personas.mjs";
const b = await newBrowser();
let pass = 0, fail = 0;
const chk = (ok, l, d) => { ok ? pass++ : fail++; console.log(`${ok ? "✅" : "❌"} ${l}${d ? "\n     " + d : ""}`); };
const P = Object.fromEntries(PERSONAS.map((p) => [p.key, p]));
const TAG = "LY" + Date.now().toString().slice(-5);
const today = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
const y = Number(today.slice(0, 4));

const sessions = {};
async function as(key) {
  if (sessions[key]) return sessions[key];
  const who = key === "staff" ? STAFF : P[key];
  const s = await newPage(b, { w: 1440, h: 900 });
  await uiLogin(s.page, who.email);
  s.api = (path, method = "GET", body) => s.page.evaluate(async ([p, m, bd]) => {
    const r = await fetch("/api" + p, { method: m, headers: { "Content-Type": "application/json", Authorization: "Bearer " + localStorage.getItem("lm_access") }, body: bd ? JSON.stringify(bd) : undefined });
    let j = null; try { j = await r.json(); } catch { /* 204 */ }
    return { s: r.status, j };
  }, [path, method, body]);
  sessions[key] = s;
  return s;
}
const answer = async (page, text) => {
  const m = page.locator(".modal").last();
  if (text !== undefined && await m.locator("input, textarea").count()) await m.locator("input, textarea").first().fill(text);
  await m.getByRole("button", { name: /^확인$/ }).click(); await settle(page, 500);
};
const bellHas = async (page, re) => {
  await page.goto(BASE + "/"); await settle(page, 1200);
  await page.locator('[data-testid="notif-bell"]').click(); await settle(page, 1200);
  const t = await page.locator('[data-testid="notif-pop"]').innerText().catch(() => "");
  await page.keyboard.press("Escape").catch(() => {});
  return re.test(t) ? t : "";
};

const staff = await as("staff"), prof = await as("prof"), phd = await as("phd"), master = await as("master"), under = await as("under"), deleg = await as("deleg");
const dir = (await prof.api("/members/users")).j;
const id = (name) => dir.find((u) => u.name === name)?.id;
const [PHD, MASTER, UNDER, DELEG, STAFFID, PROF] = ["이박사", "최석사", "정학부", "한위임", "윤행정", "김지도"].map(id);
chk(!!STAFFID, "행정조교 페르소나 준비");

// 1) 행정: 연구과제 등록 + 1차 예산
const g = (await staff.api("/projects/projects", "POST", { code: TAG, name: `${TAG} 국가R&D 과제`, kind: "grant", category: "과제", agency: "NRF",
  start: `${y}-01-01`, end: `${y + 2}-12-31`, lead_id: PROF, pm_id: PHD, members: [PHD, MASTER], meta: {} }));
chk(g.s === 201, "행정조교가 연구과제 등록(참여연구원 박사·석사)", `${g.s} ${JSON.stringify(g.j).slice(0, 80)}`);
const gid = g.j?.id;
let periods = [];
for (let i = 0; i < 20 && !periods.length; i++) { await staff.page.waitForTimeout(500); periods = (await staff.api(`/funds/budgets/periods?project_id=${gid}`)).j || []; }
const cur = periods.find((p) => p.current)?.year_no || 1;
const bs = await staff.api("/funds/budgets/set", "POST", { project_id: gid, category: "장비비", allocated: 10000000, year_no: cur, reason: "협약 편성" });
chk(bs.s === 200, "행정조교가 연차 예산 편성(장비비 1천만)");

// 2) 석사 구매 품의 → 교수 승인 → 행정 초안
const ap = await master.api("/boards/approvals", "POST", { type: "구매 품의", title: `${TAG} GPU 구매`, project_id: gid, amount: 3000000,
  deduct_account: "장비비", content: "<p>GPU 1대</p>", approver_ids: [PROF], cc_uids: [STAFFID] });
chk(ap.s === 201 && ap.j.cc_uids.includes(STAFFID), "석사: 구매 품의 상신(참조=행정)", `${ap.s}`);
const cc = (await staff.api("/boards/approvals/cc")).j || [];
chk(cc.some((a) => a.id === ap.j.id), "행정 참조 문서함에 품의");
const dec = await prof.api(`/boards/approvals/${ap.j.id}/decide`, "POST", { decision: "승인", version: ap.j.version });
chk(dec.s === 200 && dec.j.status === "승인", "교수 품의 승인");
let draft = null;
for (let i = 0; i < 20 && !draft; i++) { await staff.page.waitForTimeout(500); draft = ((await staff.api("/funds/expenses")).j || []).find((e) => e.source_ref === `request:${ap.j.id}`); }
chk(!!draft && draft.status === "작성중" && draft.amount === 3000000, "품의 승인 → 행정 집행 화면에 '작성중' 초안(이벤트)", JSON.stringify(draft || {}).slice(0, 100));
const bell = await bellHas(staff.page, /품의 집행 초안/);
chk(!!bell, "행정 알림: 품의 집행 초안");
await staff.page.goto(`${BASE}/expenses?filter=request`); await settle(staff.page, 1500);
chk(await staff.page.locator(`[data-testid="e-req-${draft?.id}"]`).count() === 1, "집행 화면 '품의 초안' 표시·필터");
await shot(staff.page, "ly-expense-draft");
const claim = await staff.api(`/funds/expenses/${draft.id}`, "PUT", { project_id: gid, category: "장비비", title: draft.title, amount: 3000000, claim_date: today });
chk(claim.s === 200 && claim.j.by_id === STAFFID, "행정이 초안을 고치면 맡음(청구자=행정)");

// 3) 박사 실적 직접 등록 → 교수 확인
const pub = await phd.api("/projects/publications", "POST", { kind: "국제논문지", title: `${TAG} Secure Kernel`, scope: "국외", status: "투고", funding_ids: [gid], funding: TAG, author_uids: [PHD] });
chk(pub.s === 201 && pub.j.confirmed === false, "박사: 논문 실적 직접 등록(투고, 확인 대기)");
const up = await phd.api(`/projects/publications/${pub.j.id}`, "PATCH", { ...pub.j, status: "게재확정" });
chk(up.s === 200 && up.j.status === "게재확정", "박사: 게재확정으로 상태 변경");
chk(!!(await bellHas(prof.page, /실적 확인 대기/)), "교수 알림: 실적 확인 대기");
await prof.page.goto(`${BASE}/publications?open=${pub.j.id}`); await settle(prof.page, 1500);
await prof.page.locator('[data-testid="pub-confirm"]').click(); await settle(prof.page, 1000);
const pubs = (await prof.api("/projects/publications")).j;
chk(pubs.find((x) => x.id === pub.j.id)?.confirmed === true, "교수: 알림 링크로 열어 실적 확인");

// 4) 석사 연구노트 제출 → 지도교수 자동 공유 + 링크
const note = await master.api("/projects/notes", "POST", { title: `${TAG} 주간 연구노트`, content: "<p>실험 결과</p>", parent_id: "" });
await master.page.goto(`${BASE}/notes?open=${note.j.id}`); await settle(master.page, 1500);
const lockBtn = master.page.getByRole("button", { name: /제출|확인\(잠금\)|잠금/ }).first();
if (await lockBtn.count()) { await lockBtn.click(); await settle(master.page, 400); await answer(master.page); }
else await master.api(`/projects/notes/${note.j.id}/lock?lock=true&share=${PROF}`, "POST");
const n2 = (await master.api("/projects/notes")).j.find((x) => x.id === note.j.id);
chk(!!n2?.locked_at && n2.share_uids.includes(PROF), "석사: 노트 제출 → 지도교수 자동 공유", JSON.stringify({ locked: n2?.locked_at, share: n2?.share_uids }));
await prof.page.goto(`${BASE}/notes?open=${note.j.id}`); await settle(prof.page, 1500);
chk((await prof.page.locator(".notes-editor, main").first().innerText()).includes(`${TAG} 주간 연구노트`), "교수: ?open 링크로 그 노트가 열림");

// 5) 교수 부재 → 랩장 대결
const aw = await prof.api("/boards/approvals/away", "PUT", { start: today, end: today, to_uid: DELEG });
chk(aw.s === 200 && aw.j.active, "교수: 오늘 부재, 대결자=랩장");
const rep = await under.api("/boards/approvals", "POST", { type: "일반보고", title: `${TAG} 학부 보고`, content: "<p>보고</p>", approver_ids: [PROF] });
chk(rep.j?.steps?.[0]?.uid === DELEG, "학부생 보고가 랩장에게 자동 대결", JSON.stringify(rep.j?.steps));
chk(((await deleg.api("/boards/approvals/inbox")).j || []).some((a) => a.id === rep.j.id), "랩장 수신함에 대결 문서");
await prof.api("/boards/approvals/away", "DELETE");

// 6) 행정·교수 권한
const bk = await staff.api("/resource/bookings", "POST", { resource: "세미나실", date: today, start: "23:00", end: "23:30", title: `${TAG} 랩미팅` });
chk(bk.s === 201 || bk.s === 409, "행정조교 세미나실 예약 가능(시간 겹침 409 포함)", `${bk.s} ${bk.j?.detail || ""}`);
await staff.page.goto(`${BASE}/admin`); await settle(staff.page, 1200);
chk(await staff.page.locator('[data-testid="admin-tab-config"]').count() === 1 && await staff.page.locator('[data-testid="admin-tab-data"]').count() === 0, "행정: 환경설정(마스터데이터)만, 백업은 안 보임");
await prof.page.goto(`${BASE}/audit`); await settle(prof.page, 1500);
chk(!/접근 권한/.test(await prof.page.locator("main").innerText()), "교수: 감사로그 열람");
await deleg.page.goto(`${BASE}/admin`); await settle(deleg.page, 1000);
chk(/권한|접근/.test(await deleg.page.locator("main").innerText()), "랩장(위임)은 환경설정 접근 불가");

// 7) 졸업생 오프보딩 — 임시 학생 만들어 업무·결재를 걸고 행정이 비활성화
const grad = await prof.api("/members/users", "POST", { email: `${TAG.toLowerCase()}.grad@qa.kloud.zone`, name: `${TAG}졸업`, role: "master", temp_password: "TempPass!2026x" });
const GID = grad.j?.id;
await staff.api(`/projects/projects/${gid}`, "PATCH", { ...g.j, members: [PHD, MASTER, GID] });
const tk = await prof.api(`/projects/projects/${gid}/tasks`, "POST", { title: `${TAG} 졸업생 업무`, assignee_id: GID, status: "진행 중" });
const stuck = await master.api("/boards/approvals", "POST", { type: "일반보고", title: `${TAG} 졸업생 결재 대기`, content: "<p>x</p>", approver_ids: [GID] });
chk(!!GID && tk.s === 201 && stuck.s === 201, "졸업 예정 학생에게 업무·결재 걸기");
const of = (await staff.api(`/boards/approvals/of/${GID}`)).j;
chk(of.waiting_ids?.includes(stuck.j.id), "인계 요약에 멈춘 결재 id");
const ho = await staff.api("/boards/approvals/handover", "POST", { from_uid: GID, to_uid: PROF });
chk(ho.j?.moved >= 1, "멈춘 결재를 교수에게 일괄 인계", ho.j?.detail);
const deact = await staff.api(`/members/users/${GID}`, "PATCH", { active: false });
chk(deact.s === 200 && deact.j.active === false, "행정: 졸업생 비활성화");
let unassigned = false;
for (let i = 0; i < 20 && !unassigned; i++) { await staff.page.waitForTimeout(500); unassigned = ((await prof.api(`/projects/projects/${gid}/tasks`)).j || []).find((t) => t.id === tk.j.id)?.assignee_id === ""; }
chk(unassigned, "퇴실 이벤트 → 졸업생 업무 담당 해제");
chk(((await prof.api(`/projects/projects/${gid}`)).j.members || []).includes(GID), "과제 참여 기록은 보존");

for (const s of Object.values(sessions)) chk(s.errors.filter((e) => e.kind === "pageerror").length === 0, "화면 오류 없음", JSON.stringify(s.errors.filter((e) => e.kind === "pageerror")).slice(0, 200));

// 정리
await staff.api(`/funds/expenses/${draft?.id}`, "DELETE");
await prof.api(`/projects/publications/${pub.j.id}`, "DELETE");
await master.api(`/projects/notes/${note.j.id}/lock?lock=false`, "POST").catch(() => {});
await prof.api(`/projects/notes/${note.j.id}/lock?lock=false`, "POST");
await master.api(`/projects/notes/${note.j.id}`, "DELETE");
await prof.api(`/projects/projects/${gid}`, "DELETE");
if (bk.s === 201) await staff.api(`/resource/bookings/${bk.j.id}`, "DELETE");
for (const s of Object.values(sessions)) await s.ctx.close();
console.log(`\n결과: ${pass}/${pass + fail} 통과`);
await b.close();

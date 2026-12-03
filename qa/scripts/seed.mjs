// 검증용 데이터 준비·정리 도우미 — 시나리오가 로컬 데이터·오늘 날짜에 기대지 않도록
//  · kst(d): 오늘(KST)부터 d일 뒤 YYYY-MM-DD
//  · weekday(d): d일 뒤부터 가장 가까운 평일
//  · auth(email): API 헤더
//  · ids(H, path): 지금 있는 항목 id 집합(끝날 때 '새로 생긴 것'만 지우려고)
//  · Cleanup: 등록한 정리 작업을 역순으로 실행(실패해도 계속)
import { BASE, PW, login, j } from "./personas.mjs";

export const kst = (d = 0) => new Date(Date.now() + 9 * 3600e3 + d * 864e5).toISOString().slice(0, 10);
export function weekday(d = 0) {
  const t = new Date(Date.now() + 9 * 3600e3 + d * 864e5);
  while ([0, 6].includes(t.getUTCDay())) t.setUTCDate(t.getUTCDate() + 1);
  return t.toISOString().slice(0, 10);
}
export const stamp = Date.now().toString(36);
export async function auth(email) { return { Authorization: `Bearer ${(await login(email, PW)).access}` }; }
export const api = (H) => ({
  get: async (p) => (await j(BASE + p, { headers: H })).body,
  post: async (p, body = {}) => (await j(BASE + p, { method: "POST", headers: H, body: JSON.stringify(body) })),
  del: async (p) => (await j(BASE + p, { method: "DELETE", headers: H })),
  patch: async (p, body = {}) => (await j(BASE + p, { method: "PATCH", headers: H, body: JSON.stringify(body) })),
});
export async function ids(H, path) { const r = await api(H).get(path); return new Set((Array.isArray(r) ? r : []).map((x) => x.id)); }
/** before 이후 새로 생긴 항목 중 match 에 맞는 것 */
export async function added(H, path, before, match = () => true) {
  const r = await api(H).get(path);
  return (Array.isArray(r) ? r : []).filter((x) => !before.has(x.id) && match(x));
}

export class Cleanup {
  constructor() { this.jobs = []; }
  add(fn) { this.jobs.push(fn); }
  async run() { for (const f of this.jobs.reverse()) { try { await f(); } catch { /* 정리 실패는 검증 결과에 섞지 않는다 */ } } }
}

/** 올해를 덮는 연구과제 + 비목 예산(행정 권한). 연차 구간은 이벤트로 생기므로 예산이 잡힐 때까지 기다린다. */
export async function grantWithBudget(HS, { code, name, category = "재료비", allocated = 10_000_000 }) {
  const A = api(HS);
  const gp = (await A.post("/api/projects/projects", { kind: "grant", code, name, start: kst(-60), end: kst(300), meta: { year_start: kst(-60), year_end: kst(300) } })).body;
  if (!gp?.id) return null;
  for (let k = 0; k < 15; k++) {
    await new Promise((r) => setTimeout(r, 1000));
    if ((await A.post("/api/funds/budgets/set", { project_id: gp.id, category, allocated, reason: "검증" })).ok) break;
  }
  return gp;
}

// 온보딩 상태 — 계정 설정(prefs)의 "onboarding" 한 키에 둔다(다른 PC 에서도 이어짐).
//
//   tour      : "pending"(다음 화면에서 투어 시작) | "done"
//   checklist : "on"(대시보드에 '시작하기') | "off"(숨김)
//   visited   : 처음 쓰는 동안 들른 화면 — 체크리스트의 '가 보기' 항목 완료 판정
//   guides    : 처음 들를 때 자동으로 펼친 화면 안내(다시 자동으로 열지 않는다)
//
// 새 구성원은 첫 로그인 때 임시 비밀번호를 바꾸므로, 그 순간 시작한다(startOnboarding).
// 기존 구성원에게는 자동으로 뜨지 않고, 사용자 메뉴의 '처음 사용 안내'에서 언제든 연다.
import { useSyncExternalStore } from "react";
import { loadPrefs, onPrefsReady, peekPref, setPref } from "../../api/prefs";

export interface Onboarding {
  tour?: "pending" | "done";
  checklist?: "on" | "off";
  visited?: string[];
  guides?: string[];
}
const KEY = "onboarding";
const subs = new Set<() => void>();
let ready = false;
let snap: Onboarding = {};

function refresh() {
  ready = true;
  snap = peekPref<Onboarding>(KEY) || {};
  subs.forEach((f) => f());
}
let wired = false;
function wire() {
  if (wired) return;
  wired = true;
  loadPrefs();
  onPrefsReady(refresh);
}

export function useOnboarding(): { ready: boolean; state: Onboarding; active: boolean } {
  wire();
  const s = useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => snap);
  const r = useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => ready);
  // 처음 쓰는 중 = 투어 대기 중이거나 체크리스트를 켜 둔 동안
  return { ready: r, state: s, active: s.tour === "pending" || s.checklist === "on" };
}

export function updateOnboarding(patch: Partial<Onboarding>) {
  snap = { ...snap, ...patch };
  setPref(KEY, snap);
  subs.forEach((f) => f());
}

/** 첫 로그인(임시 비밀번호 변경) 직후 — 투어를 띄우고 체크리스트를 켠다. */
export function startOnboarding() {
  updateOnboarding({ tour: "pending", checklist: "on", visited: [], guides: [] });
}

export function markVisited(path: string) {
  if (!(snap.tour === "pending" || snap.checklist === "on")) return;   // 처음 쓰는 동안만 기록
  if ((snap.visited || []).includes(path)) return;
  updateOnboarding({ visited: [...(snap.visited || []), path] });
}

export function markGuideShown(path: string) {
  if ((snap.guides || []).includes(path)) return;
  updateOnboarding({ guides: [...(snap.guides || []), path] });
}

/** 로그아웃 — 다음 사람 상태가 섞이지 않게 */
export function resetOnboardingCache() {
  ready = false; snap = {}; wired = false;
  subs.forEach((f) => f());
}

export type Audience = "student" | "prof" | "staff";
export function audienceOf(role?: string): Audience | null {
  if (role === "prof") return "prof";
  if (role === "staff") return "staff";
  if (role === "phd" || role === "master" || role === "under") return "student";
  return null;                       // 시스템 관리자는 업무 안내 대상이 아니다
}

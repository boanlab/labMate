// 화면 인쇄(출력물) — 어느 화면이든 인쇄 버튼(또는 Ctrl+P)으로 지금 보는 기록을 종이·PDF 로 낸다.
//
// - 인쇄하는 동안에는 페이지로 나뉜 목록이 모든 행을 펼친다(usePrinting → useAutoPageSize·DataTable 등).
// - 메뉴·버튼 같은 화면 장치는 styles.css 의 @media print 가 숨기고, 맨 위에 출력 머리말(연구실·출력자·출력 일시)을 붙인다.
// - 연구노트·회의록·결재처럼 서식이 있는 문서는 따로 서식 인쇄(printDoc)를 쓴다.
import { useSyncExternalStore } from "react";
import { flushSync } from "react-dom";

let printing = false;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

function set(v: boolean) {
  if (printing === v) return;
  printing = v;
  // 인쇄 미리보기는 이벤트 직후의 화면을 찍는다 — React 가 '전부 펼친' 화면을 그리고 나서 넘어가야 한다
  flushSync(emit);
}

if (typeof window !== "undefined") {
  window.addEventListener("beforeprint", () => set(true));      // Ctrl+P·브라우저 메뉴 인쇄도
  window.addEventListener("afterprint", () => set(false));
}

export function usePrinting(): boolean {
  return useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => printing);
}

/** 지금 화면을 인쇄한다(목록은 모든 행). */
export function printPage() {
  set(true);
  try {
    window.print();
  } finally {
    // window.print 가 바로 돌아오는 브라우저(일부 모바일)도 있어 afterprint 를 못 받으면 잠시 뒤 되돌린다
    setTimeout(() => set(false), 1000);
  }
}

/** 페이지로 나뉜 목록: 인쇄 중이면 전체. */
export function pageSlice<T>(rows: T[], page: number, size: number, all: boolean): T[] {
  return all ? rows : rows.slice(page * size, page * size + size);
}

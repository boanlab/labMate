// 휴가·연구비 집행을 자동 상신할 때의 결재자 — 지도교수 → 행정 → 위임 연구원 순(본인 제외).
// 최종 승인은 서버(boards)가 지도교수·행정·위임만 받는다. 관리자 계정은 결재 화면을 쓰지 않으므로 고르지 않는다.
export interface ApproverCandidate { id: string; role: string; delegated_admin?: boolean; active?: boolean; }

export function pickApprover<T extends ApproverCandidate>(users: T[], meId?: string): T | undefined {
  const ok = (u: T) => u.id !== meId && u.active !== false;
  return users.find((u) => ok(u) && u.role === "prof")
    || users.find((u) => ok(u) && u.role === "staff")
    || users.find((u) => ok(u) && !!u.delegated_admin && u.role !== "admin");
}

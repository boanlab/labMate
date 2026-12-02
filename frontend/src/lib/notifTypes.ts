// 알림 종류 — 구성원이 종류별로 끌 수 있다(계정 설정 'notif_mute' 에 끈 종류의 key 목록).
// 서버 알림의 kind 를 사람이 알아보는 묶음으로 나눈다. MCP(get_notifications)도 같은 묶음을 쓴다
// (backend/services/mcp/app/tools.py 의 NOTIF_TYPES 와 맞춰 둘 것).
export interface NotifType { key: string; label: string; hint: string; kinds: string[] }

export const NOTIF_TYPES: NotifType[] = [
  { key: "work", label: "업무·과제", hint: "업무 배정·마감 임박, 마일스톤, 과제 종료, 실적 확인", kinds: ["task", "project"] },
  { key: "approval", label: "결재", hint: "결재 요청·승인·반려", kinds: ["approval"] },
  { key: "notice", label: "공지", hint: "새 공지, 필독 공지 미확인", kinds: ["notice"] },
  { key: "meeting", label: "회의록", hint: "참석자 지정, 내 할 일(액션)", kinds: ["meeting"] },
  { key: "note", label: "연구노트", hint: "노트 공유·댓글", kinds: ["note"] },
  { key: "board", label: "게시판", hint: "내 글의 댓글·삭제", kinds: ["comment", "post"] },
  { key: "event", label: "일정", hint: "일정 초대·변경", kinds: ["event"] },
  { key: "leave", label: "휴가·근태", hint: "휴가 승인 요청·결과, 근태 정정", kinds: ["leave", "attendance"] },
  { key: "funds", label: "연구비·인건비", hint: "집행 지급, 품의 초안, 인건비 지급확정, 연차 마감", kinds: ["expense", "budget", "payroll"] },
  { key: "booking", label: "예약", hint: "예약 변경·취소", kinds: ["booking"] },
];

const KIND_TO_TYPE: Record<string, string> = Object.fromEntries(NOTIF_TYPES.flatMap((t) => t.kinds.map((k) => [k, t.key])));

/** 끈 종류에 속한 알림인지. 묶음에 없는 kind 는 끌 수 없다(항상 보인다). */
export function isMuted(kind: string | undefined, mute: string[]): boolean {
  const t = kind ? KIND_TO_TYPE[kind] : undefined;
  return !!t && mute.includes(t);
}

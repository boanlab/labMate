// 첨부·링크를 <a href> 에 넣기 전 검사 — 서버(labmate_common.uploads.clean_*)와 같은 규칙.
// 첨부는 우리가 저장한 /uploads/… 만, 링크는 http(s) 와 앱 안 경로만. 나머지(javascript: 등)는 막는다.
export function safeFileUrl(u?: string | null): string | undefined {
  return typeof u === "string" && u.startsWith("/uploads/") && !u.includes("..") ? u : undefined;
}
export function safeLink(u?: string | null): string | undefined {
  const s = (u || "").trim();
  const low = s.toLowerCase();
  return low.startsWith("http://") || low.startsWith("https://") || (s.startsWith("/") && !s.startsWith("//")) ? s : undefined;
}

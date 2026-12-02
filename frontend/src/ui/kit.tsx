import { ReactNode } from "react";
import { dateKST } from "../lib/date";
import { confirmDialog } from "./dialog";

export function Kpi({ label, value, sub, tone, onClick, testid }: { label: string; value: ReactNode; sub?: string; tone?: "blue" | "green" | "amber" | "red"; onClick?: () => void; testid?: string }) {
  return (
    <div className={"kpi" + (tone ? ` k-${tone}` : "")} onClick={onClick} style={onClick ? { cursor: "pointer" } : undefined} data-testid={testid}>
      <div className="l">{label}</div>
      <div className="n">{value}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}

export function Card({ title, extra, children, pad = true, testid }: { title?: ReactNode; extra?: ReactNode; children: ReactNode; pad?: boolean; testid?: string }) {
  return (
    <div className="card" data-testid={testid}>
      {title && <div className="card-h"><span className="card-t">{title}</span>{extra}</div>}
      {pad ? <div className="bd">{children}</div> : children}
    </div>
  );
}

export function PageHeader({ crumb, title, action, testid }: { crumb?: string; title: string; action?: ReactNode; testid?: string }) {
  return (
    <div className="page-head" data-testid={testid}>
      <div>{crumb && <div className="crumb">{crumb}</div>}<h1>{title}</h1></div>
      {action}
    </div>
  );
}

export const won = (n: number) => (n || 0).toLocaleString() + "원";

// 필수 입력 표시 — 라벨 옆 빨간 별표
export function Req() { return <span style={{ color: "var(--bad-text)", marginLeft: 1 }} title="필수 입력">*</span>; }

// 라벨 옆 '?' — 보충 설명은 평소엔 숨기고, 마우스를 올리거나 눌렀을 때만 보인다
// (label 안에 있어도 누를 때 입력칸으로 포커스가 넘어가지 않게 막는다)
export function Hint({ children }: { children: string }) {
  return <span className="hint" tabIndex={0} role="note" aria-label={children} data-tip={children} data-testid="hint"
    onClick={(e) => { e.preventDefault(); e.stopPropagation(); }}>?</span>;
}

// 작성/수정 이력 표시 — 작성자·작성일 (+ 수정됐으면 수정자·수정일)
export function AuthorMeta({ by, updatedBy, createdAt, updatedAt, nameOf, className = "muted small" }: {
  by?: string; updatedBy?: string; createdAt?: string | null; updatedAt?: string | null; nameOf: (id: string) => string; className?: string;
}) {
  const c = dateKST(createdAt), u = dateKST(updatedAt);
  const edited = (!!updatedBy && updatedBy !== by) || (!!u && !!c && u !== c);
  return (
    <span className={className}>
      작성 {nameOf(by || "")}{c ? ` · ${c}` : ""}
      {edited ? ` · 수정 ${nameOf(updatedBy || by || "")}${u ? ` · ${u}` : ""}` : ""}
    </span>
  );
}

// 진행 상태 배지 색 규칙(진행 중=녹색·예정=대기·완료=회색)
const STATUS_BADGE: Record<string, string> = { "진행 중": "s-ok", "진행": "s-ok", "예정": "s-wait", "완료": "s-mute" };
export const statusClass = (s: string) => "badge " + (STATUS_BADGE[s] || "s-info");

// 공용 필터 칩(선택 시 채움 + 선택적 카운트)
export function Chips({ value, onChange, items, testid }: {
  value: string; onChange: (v: string) => void;
  items: { key: string; label?: string; count?: number }[]; testid?: string;
}) {
  return (
    <div className="fchips" data-testid={testid} style={{ marginBottom: 0 }}>
      {items.map((it) => (
        <button key={it.key} type="button" data-testid={testid ? `${testid}-${it.key}` : undefined}
          className={"chip" + (value === it.key ? " on" : "")} onClick={() => onChange(it.key)}>
          {it.label ?? it.key}{it.count != null && <span className="chip-n">{it.count}</span>}
        </button>
      ))}
    </div>
  );
}

// ── 작성 중 이탈 보호 ───────────────────────────────────────────────
// 폼 토글·모달 닫기 시 스냅샷과 달라졌으면 확인을 받는다.

/** 폼을 열 때의 상태를 문자열로 굳혀 둔다(수정 모드 포함). */
/** 첨부 허용 형식 — 서버 목록(labmate_common/uploads.py)과 같게 유지. */
export const ATTACH_ACCEPT =
  ".pdf,.hwp,.hwpx,.doc,.docx,.xls,.xlsx,.xlsm,.ppt,.pptx,.odt,.ods,.odp,.rtf,.txt,.md,.csv,.tsv," +
  ".png,.jpg,.jpeg,.gif,.webp,.bmp,.heic,.heif,.tif,.tiff," +
  ".zip,.7z,.tar,.gz,.tgz,.bz2,.xz,.json,.yaml,.yml,.bib,.log";

export const formSnapshot = (v: unknown) => JSON.stringify(v);

/** 닫아도 되는지 확인. 변경된 내용이 없으면 곧바로 true. */
export async function confirmDiscard(dirty: boolean): Promise<boolean> {
  if (!dirty) return true;
  return confirmDialog("작성 중인 내용을 버리고 닫을까요?", { danger: true, ok: "버리고 닫기", cancel: "계속 작성" });
}

/** 금액 한글 표기 — 1500000000 → "15억 원"(자릿수 오입력 방지용 보조 표시). */
export function wonKo(n: number): string {
  const v = Math.floor(Math.abs(Number(n) || 0));
  if (v < 10000) return "";
  let rest = v;
  let out = "";
  for (const [unit, label] of [[1e12, "조"], [1e8, "억"], [1e4, "만"]] as [number, string][]) {
    const q = Math.floor(rest / unit);
    if (q) { out += `${q.toLocaleString()}${label} `; rest -= q * unit; }
  }
  if (rest) out += rest.toLocaleString();
  return (n < 0 ? "-" : "") + out.trim() + "원";
}

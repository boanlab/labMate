// 브라우저 confirm/alert/prompt 대체용 자체 디자인 팝업
import { useEffect, useState } from "react";

type Kind = "confirm" | "alert" | "prompt";
// 확인창은 한 줄 질문(message) + 필요하면 흐린 보충 설명(detail). 버튼은 '확인' 대신 하는 일(ok: "삭제", "승인")로.
interface Opts { title?: string; detail?: string; ok?: string; cancel?: string; danger?: boolean }
interface Req extends Opts { kind: Kind; message: string; def?: string; resolve: (v: any) => void; }
let _push: ((r: Req) => void) | null = null;

export function confirmDialog(message: string, opts?: Opts): Promise<boolean> {
  return new Promise((resolve) => _push ? _push({ kind: "confirm", message, ...opts, resolve }) : resolve(window.confirm(opts?.detail ? `${message}\n${opts.detail}` : message)));
}
export function alertDialog(message: string, opts?: Opts): Promise<void> {
  return new Promise((resolve) => _push ? _push({ kind: "alert", message, ...opts, resolve }) : (window.alert(message), resolve()));
}
export function promptDialog(message: string, def = "", opts?: Opts): Promise<string | null> {
  return new Promise((resolve) => _push ? _push({ kind: "prompt", message, def, ...opts, resolve }) : resolve(window.prompt(message, def)));
}

export function DialogHost() {
  const [q, setQ] = useState<Req[]>([]);
  const [val, setVal] = useState("");
  useEffect(() => { _push = (r) => setQ((cur) => [...cur, r]); return () => { _push = null; }; }, []);
  const cur = q[0];
  useEffect(() => { if (cur?.kind === "prompt") setVal(cur.def || ""); }, [cur]);
  if (!cur) return null;
  const finish = (result: any) => { cur.resolve(result); setQ((c) => c.slice(1)); };
  const cancel = () => finish(cur.kind === "confirm" ? false : cur.kind === "prompt" ? null : undefined);
  const ok = () => finish(cur.kind === "confirm" ? true : cur.kind === "prompt" ? val : undefined);
  return (
    <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) cancel(); }}>
      <div className="modal" style={{ width: 420, maxWidth: "92%" }} data-testid="app-dialog">
        {cur.title && <div className="modal-h"><b>{cur.title}</b></div>}
        <div className="modal-b">
          <div className="dlg-msg">{cur.message}</div>
          {cur.detail && <div className="dlg-detail">{cur.detail}</div>}
          {cur.kind === "prompt" && <input autoFocus data-testid="dialog-input" value={val} onChange={(e) => setVal(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") ok(); if (e.key === "Escape") cancel(); }} style={{ marginTop: 10 }} />}
        </div>
        <div className="modal-f">
          {cur.kind !== "alert" && <button className="btn ghost" data-testid="dialog-cancel" onClick={cancel}>{cur.cancel || "취소"}</button>}
          <button className="btn primary" data-testid="dialog-ok" style={cur.danger ? { background: "var(--bad)", borderColor: "var(--bad)" } : undefined} onClick={ok} autoFocus={cur.kind !== "prompt"}>{cur.ok || "확인"}</button>
        </div>
      </div>
    </div>
  );
}
